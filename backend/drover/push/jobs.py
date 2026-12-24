"""Bounded, best-effort push queue. Recheck tenant access and preferences on retries.

Each device has a line of its own: one that does not answer delays no other, and each gets its
pushes one at a time, in the order they were made. Nothing is stored, so a push is lost when it is
still unsent as a stop's time runs out, or when the process is killed.
"""

import asyncio
import logging
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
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
_DELAYS = (0.0, 1.0, 5.0)
_SENDS = 16  # sends to providers under way at once
_READS = 2  # reads before a later turn; the worker's pool is shared with its other loops
_WAITING = 8  # unsent pushes one device may have
_OUTSTANDING = 256  # unsent pushes in all before no more are taken from the queue
_DRAIN_SECONDS = 8.0  # a container that is told to stop is killed after ten

type _Device = tuple[str, UUID]  # "web" or "expo", and the row's id


@dataclass(frozen=True, slots=True)
class Wake:
    claim: Claim
    kind: str


@dataclass(frozen=True, slots=True)
class _Targets:
    kind: str
    web: list[asyncpg.Record]
    expo: list[asyncpg.Record]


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
        self._sends = asyncio.Semaphore(_SENDS)
        self._reads = asyncio.Semaphore(_READS)
        self._stopping = asyncio.Event()
        self._unsent: set[asyncio.Task[None]] = set()
        self._behind: Counter[_Device] = Counter()
        self._last: dict[_Device, asyncio.Task[None]] = {}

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
        self._stopping.clear()
        job: Wake | None = None
        try:
            while True:
                while len(self._unsent) >= _OUTSTANDING:
                    await asyncio.wait(self._unsent, return_when=asyncio.FIRST_COMPLETED)
                job = await self.pending.get()
                await self._take_on(job)
                job = None
        except asyncio.CancelledError:
            await self._drain(job)
            raise

    async def _take_on(self, job: Wake) -> None:
        """Read who a push goes to and put it in each device's line. A cancel while it reads
        leaves nothing in any line, so the push can be taken on again."""
        try:
            targets = await self._targets(job)
        except (asyncpg.PostgresError, OSError, ValueError) as error:
            logging.getLogger(__name__).warning("Push delivery failed (%s)", type(error).__name__)
            return
        if targets is None:
            return
        for channel, rows in (("web", targets.web), ("expo", targets.expo)):
            for row in rows:
                self._line_up((channel, row["id"]), job, targets.kind, row)

    def _line_up(self, device: _Device, job: Wake, kind: str, row: asyncpg.Record) -> None:
        if self._behind[device] >= _WAITING:
            logging.getLogger(__name__).warning("Push queue full")
            return
        task = asyncio.create_task(self._push(device, job, kind, row, self._last.get(device)))
        self._behind[device] += 1
        self._last[device] = task
        self._unsent.add(task)
        task.add_done_callback(partial(self._finished, device))

    def _finished(self, device: _Device, task: asyncio.Task[None]) -> None:
        self._unsent.discard(task)
        self._behind[device] -= 1
        if not self._behind[device]:
            del self._behind[device], self._last[device]

    async def _push(
        self,
        device: _Device,
        job: Wake,
        kind: str,
        row: asyncpg.Record,
        before: asyncio.Task[None] | None,
    ) -> None:
        """One push to one device, after the one before it, with its retries."""
        try:
            if before is not None:
                await asyncio.wait({before})
            for attempt, delay in enumerate(_DELAYS):
                if delay:
                    await self._pause(delay)
                # What was read as the push was taken on is used only if it did not wait.
                waited = attempt > 0 or before is not None or self._sends.locked()
                async with self._sends:
                    if waited:
                        async with self._reads:
                            now = await self._targets(
                                job,
                                {device[1]} if device[0] == "web" else set(),
                                {device[1]} if device[0] == "expo" else set(),
                            )
                        if now is None or not (rows := now.web + now.expo):
                            return
                        kind, row = now.kind, rows[0]
                    if not await self._send(job.claim, device[0], kind, row):
                        return
        except Exception as error:  # noqa: BLE001 - one push that fails must not end the others.
            logging.getLogger(__name__).warning("Push delivery failed (%s)", type(error).__name__)

    async def _pause(self, seconds: float) -> None:
        """Wait before a retry. A stop ends the wait, so that the retries are still made."""
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await self._stopping.wait()

    async def _drain(self, job: Wake | None) -> None:
        """Send what is queued or under way before the process stops, for at most
        ``_DRAIN_SECONDS``. What a device has been sent is never sent to it again."""
        self._stopping.set()
        try:
            async with asyncio.timeout(_DRAIN_SECONDS):
                if job is not None:
                    await self._take_on(job)
                # Runs that end while the queue drains still submit to it.
                while self._unsent or not self.pending.empty():
                    if not self.pending.empty():
                        await self._take_on(self.pending.get_nowait())
                    else:
                        await asyncio.wait(self._unsent, timeout=0.1)
        except TimeoutError:
            logging.getLogger(__name__).warning(
                "%d pushes to devices were not sent before the stop, and %d queued ones",
                len(self._unsent),
                self.pending.qsize(),
            )
        finally:
            for task in self._unsent:
                task.cancel()
            if self._unsent:
                await asyncio.wait(self._unsent)

    async def deliver(self, job: Wake, only: set[UUID] | None = None) -> set[UUID]:
        web_retry, _ = await self.deliver_all(job, only, set())
        return web_retry

    async def deliver_all(
        self,
        job: Wake,
        only: set[UUID] | None = None,
        only_expo: set[UUID] | None = None,
    ) -> tuple[set[UUID], set[UUID]]:
        targets = await self._targets(job, only, only_expo)
        if targets is None:
            return set(), set()
        results = await asyncio.gather(
            *(self._send(job.claim, "web", targets.kind, row) for row in targets.web)
        )
        web_retry = {row["id"] for row, again in zip(targets.web, results, strict=True) if again}
        expo_retry: set[UUID] = set()
        if targets.expo:
            expo_retry = await self._deliver_expo(job.claim, targets.kind, targets.expo)
        return web_retry, expo_retry

    async def _targets(
        self, job: Wake, only: set[UUID] | None = None, only_expo: set[UUID] | None = None
    ) -> _Targets | None:
        """The devices to tell and what to tell them, or None when this push is no longer due."""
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
                return None
            if kind == "approval.waiting":
                calls = await db.fetch(
                    """SELECT tool_name FROM tool_calls WHERE thread_id=$1 AND status='pending_approval'""",
                    c.thread,
                )
                if not calls:
                    return None
                if any(r["tool_name"].replace(".", "_") == "computer_ask_secret" for r in calls):
                    kind = "secret_input.waiting"
            web_rows = (
                await db.fetch(
                    """SELECT * FROM push_subscriptions WHERE user_id=$1
                    AND (focused_until IS NULL OR focused_until <= now())
                    ORDER BY created_at DESC LIMIT 10""",
                    c.user,
                )
                if self.channel is not None and only != set()
                else []
            )
            expo_rows = (
                await db.fetch(
                    "SELECT id, token, preview_session FROM expo_push_registrations WHERE user_id=$1 ORDER BY created_at",
                    c.user,
                )
                if self._expo_on and only_expo != set()
                else []
            )
        return _Targets(
            kind,
            [r for r in web_rows if only is None or r["id"] in only],
            [r for r in expo_rows if only_expo is None or r["id"] in only_expo],
        )

    async def _send(self, claim: Claim, channel: str, kind: str, row: asyncpg.Record) -> bool:
        """Send to one device. True when it should be tried again."""
        if channel == "web" and self.channel is not None:
            devices = Devices(self.pool, claim.user)
            return await devices.send(self.channel, row, kind, claim.thread) == 503
        return bool(await self._deliver_expo(claim, kind, [row]))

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
