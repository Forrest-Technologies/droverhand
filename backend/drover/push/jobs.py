"""Bounded, best-effort push queue. Recheck tenant access and preferences on retries.

Each device has a line of its own: one that does not answer delays no other, and each gets its
pushes one at a time, in the order they were made. A line that is full drops its oldest push that
is not being sent. Nothing is stored, so a push is lost when it is still unsent as a stop's time
runs out, or when the process is killed.
"""

import asyncio
import logging
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID
from weakref import WeakValueDictionary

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
_SENDS_PER_PERSON = 4  # so that one person's devices cannot hold them all by not answering
_READS = 2  # reads before a later turn; the worker's pool is shared with its other loops
_UNSENT_PER_DEVICE = 8  # the one being sent and those behind it; the oldest behind it goes first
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


@dataclass(frozen=True, slots=True)
class _Push:
    job: Wake
    kind: str
    row: asyncpg.Record


@dataclass(frozen=True, slots=True)
class _Line:
    """What waits for one device behind the push that ``sender`` is sending."""

    waiting: deque[_Push]
    sender: asyncio.Task[None]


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
        self._people: WeakValueDictionary[UUID, asyncio.Semaphore] = WeakValueDictionary()
        self._lines: dict[_Device, _Line] = {}
        self._sent = asyncio.Event()

    @property
    def _expo_on(self) -> bool:
        return self.expo is not None and self.policy.enabled("AllowExpoPush")

    @property
    def _unsent(self) -> int:
        return sum(1 + len(line.waiting) for line in self._lines.values())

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
                while self._unsent >= _OUTSTANDING:
                    self._sent.clear()
                    await self._sent.wait()
                job = await self.pending.get()
                await self._take_on(job)
                job = None
        except asyncio.CancelledError:
            try:
                await self._drain(job)
            except Exception as error:  # noqa: BLE001 - it must not replace the cancel: the
                # supervisor would start the queue again, and the stop would never end.
                logging.getLogger(__name__).warning("Push drain failed (%s)", type(error).__name__)
            raise

    async def _take_on(self, job: Wake) -> None:
        """Read who a push goes to and put it in each device's line. A cancel while it reads
        leaves nothing in any line, so the push can be taken on again."""
        try:
            targets = await self._targets(job)
        except Exception as error:  # noqa: BLE001 - one push that fails must not end the others.
            logging.getLogger(__name__).warning("Push delivery failed (%s)", type(error).__name__)
            return
        if targets is None:
            return
        for channel, rows in (("web", targets.web), ("expo", targets.expo)):
            for row in rows:
                self._line_up((channel, row["id"]), _Push(job, targets.kind, row))

    def _line_up(self, device: _Device, push: _Push) -> None:
        line = self._lines.get(device)
        if line is None:
            waiting: deque[_Push] = deque()
            sender = asyncio.create_task(self._send_in_turn(device, push, waiting))
            self._lines[device] = _Line(waiting, sender)
            return
        if 1 + len(line.waiting) >= _UNSENT_PER_DEVICE:
            dropped = line.waiting.popleft()
            logging.getLogger(__name__).warning(
                "Push queue full for a device: dropped %s for run %s",
                dropped.kind,
                dropped.job.claim.run,
            )
        line.waiting.append(push)

    async def _send_in_turn(self, device: _Device, push: _Push, waiting: deque[_Push]) -> None:
        """Send one device its pushes, until none waits."""
        # Kept for as long as one of the person's devices has a line.
        person = self._people.setdefault(push.job.claim.user, asyncio.Semaphore(_SENDS_PER_PERSON))
        try:
            await self._push(device, push, person, waited=False)
            while waiting:
                push = waiting.popleft()
                self._sent.set()
                await self._push(device, push, person, waited=True)
        finally:
            del self._lines[device]
            self._sent.set()

    async def _push(
        self, device: _Device, push: _Push, person: asyncio.Semaphore, *, waited: bool
    ) -> None:
        """One push to one device, with its retries."""
        job, kind, row = push.job, push.kind, push.row
        try:
            for attempt, delay in enumerate(_DELAYS):
                if delay:
                    await self._pause(delay)
                # What was read as the push was taken on is used only if it did not wait.
                stale = waited or attempt > 0 or person.locked() or self._sends.locked()
                async with person, self._sends:
                    if stale:
                        async with self._reads:
                            now = await self._targets(job, device)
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
                while self._lines or not self.pending.empty():
                    if not self.pending.empty():
                        await self._take_on(self.pending.get_nowait())
                    else:
                        await asyncio.wait(self._senders(), timeout=0.1)
        except TimeoutError:
            logging.getLogger(__name__).warning(
                "%d pushes to devices were not sent before the stop, and %d queued ones",
                self._unsent,
                self.pending.qsize(),
            )
        finally:
            if senders := self._senders():
                for sender in senders:
                    sender.cancel()
                await asyncio.wait(senders)
                self._lines.clear()  # A sender cancelled before it began has not cleared its own.

    def _senders(self) -> list[asyncio.Task[None]]:
        return [line.sender for line in self._lines.values()]

    async def _targets(self, job: Wake, device: _Device | None = None) -> _Targets | None:
        """The devices to tell, or the one asked about, and what to tell them. None when this
        push is no longer due."""
        channel, only = device or (None, None)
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
                    AND (focused_until IS NULL OR focused_until <= now()
                         OR (focused_thread_id IS NOT NULL AND focused_thread_id<>$2))
                    ORDER BY created_at DESC LIMIT 10""",
                    c.user,
                    c.thread,
                )
                if self.channel is not None and channel != "expo"
                else []
            )
            expo_rows = (
                await db.fetch(
                    "SELECT id, token, preview_session FROM expo_push_registrations WHERE user_id=$1 ORDER BY created_at",
                    c.user,
                )
                if self._expo_on and channel != "web"
                else []
            )
        return _Targets(
            kind,
            [r for r in web_rows if only is None or r["id"] == only],
            [r for r in expo_rows if only is None or r["id"] == only],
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
