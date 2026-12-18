"""Bounded, best-effort push queue. Recheck tenant access and preferences on retries."""

import asyncio
import logging
from dataclasses import dataclass
from uuid import UUID

import asyncpg

from drover.data import DatabasePool
from drover.push.channel import Channel
from drover.push.service import Devices
from drover.worker.ledger import Claim

_KINDS = {"completed": "run.finished", "failed": "run.failed", "waiting": "approval.waiting"}


@dataclass(frozen=True, slots=True)
class Wake:
    claim: Claim
    kind: str


class PushQueue:
    def __init__(self, pool: DatabasePool, channel: Channel) -> None:
        self.pool = pool
        self.channel = channel
        self.pending: asyncio.Queue[Wake] = asyncio.Queue(maxsize=512)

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
                retry = None
                for delay in (0, 1, 5):
                    await asyncio.sleep(delay)
                    retry = await self.deliver(job, retry)
                    if not retry:
                        break
            except (asyncpg.PostgresError, OSError, ValueError) as error:
                logging.getLogger(__name__).warning(
                    "Push delivery failed (%s)", type(error).__name__
                )
            finally:
                self.pending.task_done()

    async def deliver(self, job: Wake, only: set[UUID] | None = None) -> set[UUID]:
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
                return set()
            if kind == "approval.waiting":
                calls = await db.fetch(
                    """SELECT tool_name FROM tool_calls WHERE thread_id=$1 AND status='pending_approval' AND cleared_at IS NULL""",
                    c.thread,
                )
                if not calls:
                    return set()
                if any(r["tool_name"].replace(".", "_") == "computer_ask_secret" for r in calls):
                    kind = "secret_input.waiting"
            rows = await db.fetch(
                "SELECT * FROM push_subscriptions WHERE user_id=$1 ORDER BY created_at DESC LIMIT 10",
                c.user,
            )
        devices = Devices(self.pool, c.user)
        targets = [r for r in rows if only is None or r["id"] in only]
        results = await asyncio.gather(
            *(devices.send(self.channel, r, kind, c.thread) for r in targets)
        )
        return {r["id"] for r, status in zip(targets, results, strict=True) if status == 503}
