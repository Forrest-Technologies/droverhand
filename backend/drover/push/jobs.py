"""Bounded, best-effort push queue. Recheck tenant access and preferences on retries."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import DEFAULT, Policy
from drover.push.channel import Channel
from drover.push.expo_channel import ExpoPushChannelProtocol, PushOutcome
from drover.push.previews import reference
from drover.push.service import Devices
from drover.vault import Vault
from drover.worker.ledger import Claim

_KINDS = {"completed": "run.finished", "failed": "run.failed", "waiting": "approval.waiting"}


@dataclass(frozen=True, slots=True)
class Wake:
    claim: Claim
    kind: str


class PushQueue:
    def __init__(
        self,
        pool: DatabasePool,
        channel: Channel | None,
        *,
        expo: ExpoPushChannelProtocol | None = None,
        policy: Policy = DEFAULT,
        vault: Vault | None = None,
    ) -> None:
        self.pool = pool
        self.channel = channel
        self.expo = expo
        self.policy = policy
        self.vault = vault
        self.pending: asyncio.Queue[Wake] = asyncio.Queue(maxsize=512)

    @property
    def _expo_on(self) -> bool:
        return self.expo is not None and self.policy.enabled("AllowExpoPush")

    def submit(self, claim: Claim, status: str) -> None:
        if status in _KINDS:
            try:
                self.pending.put_nowait(Wake(claim, _KINDS[status]))
            except asyncio.QueueFull:
                logging.getLogger(__name__).warning("Push queue full")

    async def serve(self) -> None:
        while True:
            job = await self.pending.get()
            try:
                retry: set[UUID] | None = None
                expo_retry: set[UUID] | None = None
                for delay in (0, 1, 5):
                    await asyncio.sleep(delay)
                    retry, expo_retry = await self.deliver_all(job, retry, expo_retry)
                    if not retry and not expo_retry:
                        break
            except (asyncpg.PostgresError, OSError, ValueError) as error:
                logging.getLogger(__name__).warning(
                    "Push delivery failed (%s)", type(error).__name__
                )
            finally:
                self.pending.task_done()

    async def deliver(self, job: Wake, only: set[UUID] | None = None) -> set[UUID]:
        web_retry, _ = await self.deliver_all(job, only, set())
        return web_retry

    async def deliver_all(
        self,
        job: Wake,
        only: set[UUID] | None = None,
        only_expo: set[UUID] | None = None,
    ) -> tuple[set[UUID], set[UUID]]:
        c = job.claim
        kind = job.kind
        async with c.begin(self.pool) as work:
            db = work.connection
            if not await db.fetchval(
                """SELECT true FROM threads t JOIN memberships m ON m.space_id=t.space_id AND m.user_id=$2
               WHERE t.id=$1 AND t.bot_id=$3 AND NOT EXISTS(SELECT FROM bot_push_mutes WHERE bot_id=$3 AND audience_user_id=$2)""",
                c.thread,
                c.user,
                c.bot,
            ):
                return set(), set()
            if kind == "approval.waiting":
                calls = await db.fetch(
                    """SELECT tool_name FROM tool_calls WHERE thread_id=$1 AND status='pending_approval'""",
                    c.thread,
                )
                if not calls:
                    return set(), set()
                if any(r["tool_name"].replace(".", "_") == "computer_ask_secret" for r in calls):
                    kind = "secret_input.waiting"
            web_rows = (
                await db.fetch(
                    """SELECT * FROM push_subscriptions WHERE user_id=$1
                    AND (focused_until IS NULL OR focused_until <= now())
                    ORDER BY created_at DESC LIMIT 10""",
                    c.user,
                )
                if self.channel is not None
                else []
            )
            expo_rows = (
                await db.fetch(
                    "SELECT id, token, preview_session FROM expo_push_registrations WHERE user_id=$1 ORDER BY created_at",
                    c.user,
                )
                if self._expo_on
                else []
            )
        web_retry: set[UUID] = set()
        if self.channel is not None and web_rows:
            devices = Devices(self.pool, c.user)
            targets = [r for r in web_rows if only is None or r["id"] in only]
            results = await asyncio.gather(
                *(devices.send(self.channel, r, kind, c.thread) for r in targets)
            )
            web_retry = {
                r["id"] for r, status in zip(targets, results, strict=True) if status == 503
            }
        expo_retry: set[UUID] = set()
        if self.expo is not None and self._expo_on and expo_rows:
            expo_targets = [r for r in expo_rows if only_expo is None or r["id"] in only_expo]
            expo_retry = await self._deliver_expo(c, kind, expo_targets)
        return web_retry, expo_retry

    async def _deliver_expo(self, claim: Claim, kind: str, rows: list[asyncpg.Record]) -> set[UUID]:
        if self.expo is None:
            return set()
        user_id = claim.user
        gone: list[UUID] = []
        later: set[UUID] = set()
        tickets: list[tuple[UUID, str]] = []
        now = datetime.now(UTC)
        for row in rows:
            reg_id: UUID = row["id"]
            try:
                ref = (
                    reference(
                        self.vault,
                        user_id,
                        reg_id,
                        row["preview_session"],
                        claim.space,
                        claim.thread,
                        claim.run,
                        kind,
                    )
                    if self.vault and row["preview_session"]
                    else None
                )
                result = await self.expo.send(str(row["token"]), ref)
            except Exception:
                logging.getLogger(__name__).exception(
                    "An Expo push to installation %s failed; it will be tried again", reg_id
                )
                later.add(reg_id)
                continue
            if result.outcome is PushOutcome.SUBSCRIPTION_GONE:
                gone.append(reg_id)
            elif result.outcome is PushOutcome.RETRY_LATER:
                later.add(reg_id)
            elif result.ticket_id is not None:
                tickets.append((reg_id, result.ticket_id))
        if tickets or gone:
            scope = TenantScope(self.pool.raw_pool, TenantContext(user_id=user_id))
            async with scope.begin() as work:
                for reg_id, ticket_id in tickets:
                    await work.connection.execute(
                        """UPDATE expo_push_registrations
                              SET pending_ticket_id = $2, ticketed_at = $3
                            WHERE id = $1""",
                        reg_id,
                        ticket_id,
                        now,
                    )
                if gone:
                    await work.connection.execute(
                        "DELETE FROM expo_push_registrations WHERE id = ANY($1::uuid[])",
                        gone,
                    )
                await work.commit()
            if gone:
                logging.getLogger(__name__).info(
                    "Forgot %d Expo installations the push service reports gone", len(gone)
                )
        return later
