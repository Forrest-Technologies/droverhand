"""Share one read of a run tree's new events among everyone in this process watching it.

The reference server hands events to its watchers from memory (RunEventFeed and
RunEventHub). Here the worker writes events in another process, so a commit only
announces "look now". One reader per run tree answers that announcement with one
tenant read and hands the result to every watcher of the tree in this process. N
watchers of one run cost one read per wake, not N.

The reader reads as one of the watchers, so row-level security decides what it sees.
A watcher is handed only the events everyone in the space may see, or that are for
that watcher's own person, which is what its own read would return. Where the reader
could not see a sequence number, the event may be another watcher's, so that watcher
reads the table itself, as it does when it falls behind the buffer. Every frame is
encoded once, not once per watcher.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from anyio import CancelScope

from drover.data.pool import PoolBusyError
from drover.http import Stopping
from drover.runs.contracts import RunEvent
from drover.runs.repository import EVENT_PAGE_SIZE, Runs
from drover.runs.signals import Notifications

HEARTBEAT_SECONDS = 15.0
"""A quiet stream sends a comment this often, and a quiet tree reads the table this often."""

CHECK_SECONDS = 15.0
"""How long a stream may write before it checks its access again, as SessionGuard."""

CAPACITY = 512
"""Events a tree keeps for its watchers. A watcher further behind reads the table."""

BUSY_RETRY_SECONDS = 1.0
"""How long a read of the table that found no database connection free waits to be made again."""

UNDECIDED_CHECKS = 3
"""Access checks in a row that may find no connection free before the stream they are for ends."""

BUSY_READS = 30
"""Reads of the table in a row that may find no connection free before their stream ends."""

_LOG = logging.getLogger(__name__)

type Clock = Callable[[], float]


def frame(event: RunEvent) -> bytes:
    """The Server-Sent Events frame of one stored event: id is the root sequence, event the type."""
    data = json.dumps(event.model_dump(mode="json"), separators=(",", ":"))
    return f"id: {event.seq}\nevent: {event.type}\ndata: {data}\n\n".encode()


@dataclass(frozen=True, slots=True)
class _Entry:
    seq: int
    audience: UUID | None
    frame: bytes


class Watcher:
    """One stream's place in a tree. Woken when the tree has read something new."""

    def __init__(self, tree: _Tree, user_id: UUID) -> None:
        self.user_id = user_id
        self.seen = -1
        self.signal = asyncio.Event()
        self.revoked = False
        self.failure: BaseException | None = None
        # The tree's read as this person found no root run: this watcher reads the table itself.
        self.lost = False
        self._tree = tree

    def live(self, last_event: int) -> None:
        """This watcher has read the table to its end, which was ``last_event`` then.

        The tree starts there, not at the watcher's cursor, which a client may set ahead.
        """
        self.seen = max(self.seen, last_event)
        self._tree.start(last_event)

    def take(self) -> list[bytes] | None:
        """Frames read for this watcher since it was last handed some.

        None when the tree cannot answer for this watcher and it must read the table:
        it fell behind the buffer, or the reader could not see a number that may be its.
        """
        tree = self._tree
        if self.lost or self.seen < tree.base:
            return None
        for _, high, reader in tree.blind:
            if high > self.seen and reader != self.user_id:
                return None
        found: list[bytes] = []
        for entry in reversed(tree.entries):
            if entry.seq <= self.seen:
                break
            if entry.audience is None or entry.audience == self.user_id:
                found.append(entry.frame)
        found.reverse()
        self.seen = max(self.seen, tree.through)
        return found

    @property
    def ended(self) -> bool:
        """The root run has ended and this watcher has everything the tree read."""
        return self._tree.ended and self.seen >= self._tree.through

    def wake(self) -> None:
        self.signal.set()


class _Tree:
    """The shared reader of one run tree in one space."""

    def __init__(
        self,
        runs: Runs,
        notifications: Notifications,
        space_id: UUID,
        root_run_id: UUID,
        poll_seconds: float,
        capacity: int,
    ) -> None:
        self.watchers: dict[Watcher, None] = {}
        self.entries: deque[_Entry] = deque()
        # Ranges (after, through] in which the reader, as the person named, missed a number.
        self.blind: deque[tuple[int, int, UUID]] = deque()
        self.base = 0
        self.through = -1
        self.ended = False
        self._runs = runs
        self._notifications = notifications
        self._space_id = space_id
        self._root_run_id = root_run_id
        self._poll_seconds = poll_seconds
        self._capacity = capacity
        self._started = asyncio.Event()
        self._wake = asyncio.Event()
        self._stack = AsyncExitStack()
        self._task: asyncio.Task[None] | None = None
        self._stopping = False

    async def open(self) -> None:
        # Listening starts before any watcher's first read, so no commit after it is missed.
        self._wake = await self._stack.enter_async_context(
            self._notifications.run(self._root_run_id)
        )
        self._task = asyncio.create_task(self._read_forever())

    async def close(self) -> None:
        """Stop reading. A read in flight finishes, so its transaction commits or rolls back.

        Cancelling it instead would hand the pool a connection still in a transaction.
        A read is bounded by the pool's command timeout.
        """
        task, self._task = self._task, None
        if task is not None:
            self._stopping = True
            self._started.set()
            self._wake.set()
            await asyncio.gather(task, return_exceptions=True)
        await self._stack.aclose()

    def start(self, seen: int) -> None:
        """Begin reading after the first watcher has caught up from the table."""
        if self.through < 0:
            self.base = self.through = seen
            self._started.set()
            # Anything committed between that watcher's read and now is read at once.
            self._wake.set()

    async def _read_forever(self) -> None:
        await self._started.wait()
        wait = self._poll_seconds
        while not self.ended and not self._stopping:
            try:
                await asyncio.wait_for(self._wake.wait(), wait)
            except TimeoutError:
                # A notification can be lost; the table cannot. This is also how a reader on
                # one server sees what a writer on a server it shares no listener with wrote.
                pass
            self._wake.clear()
            if self._stopping:
                return
            wait, through = self._poll_seconds, self.through
            try:
                changed = await self._read()
            except PoolBusyError:
                # Nothing is wrong with the tree or its watchers: the read is made again shortly.
                _LOG.warning(
                    "Reading run %s waited too long for a database connection", self._root_run_id
                )
                wait = min(BUSY_RETRY_SECONDS, self._poll_seconds)
                changed = self.through != through  # Pages before the busy one were kept.
            except Exception as error:  # noqa: BLE001 - every watcher of the read ends with it.
                _LOG.warning(
                    "Reading run %s for its watchers failed with %s",
                    self._root_run_id,
                    type(error).__name__,
                )
                for watcher in self.watchers:
                    watcher.failure = error
                    watcher.wake()
                continue
            if changed:
                for watcher in self.watchers:
                    watcher.wake()

    async def _read(self) -> bool:
        """Read every page after ``through``. True when watchers have something to look at."""
        changed = False
        while not self._stopping:
            watcher = next((found for found in self.watchers if not found.lost), None)
            if watcher is None:
                return changed
            reader = watcher.user_id
            after = self.through
            events, ended, last_event = await self._runs.tree_page(
                self._space_id, reader, self._root_run_id, after
            )
            if not events and ended and last_event == 0:
                # This person can no longer see the root run (tree_page's answer for no row).
                # Only their stream ends, through its own table read; the others read on.
                watcher.lost = True
                watcher.wake()
                continue
            full = len(events) == EVENT_PAGE_SIZE
            through = events[-1][0].seq if events else after
            if not full:
                # One snapshot: every number up to the run's last was committed, seen or not.
                through = max(through, last_event)
            if through - after != len(events):
                self.blind.append((after, through, reader))
            for event, audience in events:
                self._keep(_Entry(event.seq, audience, frame(event)))
            changed = changed or through > after
            self.through = through
            if not full:
                if ended:
                    self.ended = changed = True
                return changed
        return changed

    def _keep(self, entry: _Entry) -> None:
        if len(self.entries) == self._capacity:
            self.base = self.entries.popleft().seq
            while self.blind and self.blind[0][1] <= self.base:
                self.blind.popleft()
        self.entries.append(entry)


class RunFeeds:
    """The run trees watched in this process, each with one shared reader."""

    def __init__(
        self,
        runs: Runs,
        notifications: Notifications,
        *,
        poll_seconds: float = HEARTBEAT_SECONDS,
        capacity: int = CAPACITY,
    ) -> None:
        self._runs = runs
        self._notifications = notifications
        self._poll_seconds = poll_seconds
        self._capacity = capacity
        self._lock = asyncio.Lock()
        self._trees: dict[tuple[UUID, UUID], _Tree] = {}

    @property
    def trees(self) -> int:
        return len(self._trees)

    @asynccontextmanager
    async def join(
        self, space_id: UUID, user_id: UUID, root_run_id: UUID
    ) -> AsyncIterator[Watcher]:
        """Watch a tree the caller has already checked the person may see.

        The watcher says where its reads of the table reached (``live``) and the tree reads on
        from there, so nothing committed before it joined or meanwhile is missed.
        """
        key = (space_id, root_run_id)
        async with self._lock:
            tree = self._trees.get(key)
            if tree is None:
                tree = _Tree(
                    self._runs,
                    self._notifications,
                    space_id,
                    root_run_id,
                    self._poll_seconds,
                    self._capacity,
                )
                await tree.open()
                self._trees[key] = tree
            watcher = Watcher(tree, user_id)
            tree.watchers[watcher] = None
        try:
            yield watcher
        finally:
            # A disconnected ASGI request remains cancelled at every await.
            with CancelScope(shield=True):
                async with self._lock:
                    tree.watchers.pop(watcher, None)
                    if not tree.watchers and self._trees.get(key) is tree:
                        del self._trees[key]
                        await tree.close()


class Guard:
    """Keeps an open stream tied to the access that opened it, as SessionGuard does.

    Before each write it checks again once ``interval`` has passed since the last check,
    or at once when a session of the person ended anywhere. The check covers the session
    and the space membership, so it ends a stream no later than the reference, which
    checks the session alone.

    A check that finds no database connection free decides nothing. Nothing is written until
    one is made, so what is sent never outlives a revocation by more than ``interval``, busy
    database or not. The interval is counted from ``checked``, the moment before the access
    that opened the stream was read, so the reads made while opening count against it too.
    The connection itself can stay open and silent longer: after
    ``UNDECIDED_CHECKS`` such checks in a row, ``interval`` apart, the stream ends. With the
    API's 10 seconds of waiting and the default interval that is a minute from the first.
    """

    def __init__(
        self,
        check: Callable[[], Awaitable[bool]],
        *,
        interval: float = CHECK_SECONDS,
        clock: Clock = time.monotonic,
        stopping: Stopping | None = None,
        checked: float | None = None,
    ) -> None:
        self._check = check
        self._interval = interval
        self._clock = clock
        self._stopping = stopping or Stopping()
        self._checked = clock() if checked is None else checked
        self.heard = False

    def hear(self, wake: Callable[[], None]) -> None:
        """A session of the person ended somewhere: check before anything else."""
        self.heard = True
        wake()

    async def may_write(self) -> bool:
        if not self.heard and self._clock() - self._checked < self._interval:
            return True
        return await self.check()

    async def check(self) -> bool:
        """Whether the stream goes on: False when access has ended, or could not be checked."""
        for attempt in range(UNDECIDED_CHECKS):
            if attempt:
                await self._stopping.pause(self._interval)
                if self._stopping.asked:
                    break
            self.heard = False
            try:
                allowed = await self._check()
            except PoolBusyError:
                _LOG.warning("A live stream's access check found no database connection free")
                continue
            self._checked = self._clock()
            return allowed
        return False
