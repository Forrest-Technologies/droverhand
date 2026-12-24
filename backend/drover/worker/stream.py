"""Coalesce streamed model text into bounded events for one run tree.

A model answers a few characters at a time. Writing every piece in its own
transaction costs a commit and a notification each, so the text of one message
part is buffered and written as one ``message.delta`` when the chunk reaches
``delta_flush_characters`` UTF-16 code units or ``delta_flush_interval`` has
passed since its first piece, whichever comes first, and always before any
other event of the tree, in that event's transaction. The log therefore keeps
the order things happened in, and replay and live delivery read the same rows.

The first words of a part do not wait for the interval. A step's first words are
written by the transaction that writes its ``step.started`` (``first``); those of
a later part are flushed as soon as they arrive (``at_once``), and are buffered
and tried again like any other chunk when that flush fails.

One writer at a time per tree: every transaction opened through a claim that
carries the stream holds the stream's gate from before it takes a connection
until it has ended, so the chunk an event carried is known to be stored, or
known to be still owed, before anything else is written.

Half of a surrogate pair at the end of a chunk is not written with it: a model
may send a character in two pieces, and the other half may be in the next one.
It waits, one per run, for the next text of its part, and is written before
anything else the run writes, where it is shown as a replacement.

What can be lost: only the one chunk still in memory, and waiting halves. The
chunk is younger than the flush interval and shorter than the size limit plus
one model piece. It is lost when the process dies, when the lease is lost, and
when the worker stops and releases the run, the cases in which the reference
server writes nothing more either. The next claim discards the step that text
belonged to. When the commit of an ending gets no answer, what it carried counts
as written: it may be, and no event is written twice. A timed flush is outside
this rule: one whose commit got no answer is sent again, so live text can repeat
until the stored reply replaces it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Self
from uuid import UUID

import asyncpg

from drover.data import (
    DatabasePool,
    TenantContext,
    TenantScope,
    TenantScopeError,
    TenantWork,
    database_was_away,
)
from drover.worker.ledger import Claim, LeaseLost, write_event
from drover.worker.options import RunOptions

_LOG = logging.getLogger(__name__)

# The longest wait before a timed flush that failed is tried again.
_LONGEST_RETRY_WAIT = 5.0

type Sleep = Callable[[float], Awaitable[object]]


def utf16_units(text: str) -> int:
    """Length as the reference counts it, so both servers cut a stream at the same place."""
    if text.isascii():
        return len(text)
    return len(text.encode("utf-16-le", "surrogatepass")) >> 1


@dataclass(slots=True, eq=False)
class _Chunk:
    claim: Claim
    message: UUID
    part: int
    kind: str
    pieces: list[str] = field(default_factory=list)
    units: int = 0
    timer: asyncio.Task[None] | None = None

    def same_part(self, claim: Claim, message: UUID, kind: str) -> bool:
        return self.claim.run == claim.run and self.message == message and self.kind == kind

    @property
    def text(self) -> str:
        return "".join(self.pieces)

    def data(self, text: str) -> dict[str, object]:
        return {
            "messageId": str(self.message),
            "partIndex": self.part,
            "kind": self.kind,
            "text": text,
        }

    def half(self) -> _Chunk | None:
        """The first half of a surrogate pair this ends with, as a chunk of its own."""
        last = self.pieces[-1][-1]
        if not "\ud800" <= last <= "\udbff":
            return None
        return _Chunk(self.claim, self.message, self.part, self.kind, [last], 1)


class RunStream:
    def __init__(
        self,
        pool: DatabasePool,
        options: RunOptions | None = None,
        *,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._pool = pool
        self._options = options or RunOptions()
        self._sleep = sleep
        self._gate = asyncio.Lock()
        self._chunk: _Chunk | None = None
        self._open: TenantWork | None = None
        self._carried = False
        # The half the carried chunk ended with, when it was not written.
        self._cut: _Chunk | None = None
        # The half of a surrogate pair each run's last chunk ended with.
        self._halves: dict[UUID, _Chunk] = {}
        self._undo: list[Callable[[], None]] = []
        self._timers: set[asyncio.Task[None]] = set()
        self._closed = False

    def scope(self, context: TenantContext) -> TenantScope:
        """A scope whose transactions take their turn at writing this tree."""
        return _GatedScope(self._pool.raw_pool, context, self)

    async def first(
        self, work: TenantWork, claim: Claim, message: UUID, part: int, kind: str, text: str
    ) -> None:
        """Write a part's first words in ``work``, after what ``carry`` wrote there. Half of a
        surrogate pair they end with waits for the part's next text, as a chunk's does."""
        if work is not self._open:
            raise TenantScopeError(
                "Run events are written in a transaction begun through the claim."
            )
        chunk = _Chunk(claim, message, part, kind, [text])
        half = chunk.half()
        if half is not None:
            text = text[:-1]
            self._halves[claim.run] = half

            def let_go() -> None:
                self._halves.pop(claim.run, None)

            self._undo.append(let_go)
        if text:
            await write_event(work, claim, "message.delta", chunk.data(text))

    async def delta(
        self,
        claim: Claim,
        message: UUID,
        part: int,
        kind: str,
        text: str,
        *,
        at_once: bool = False,
    ) -> None:
        """Add text to the part being streamed. Another part, message or run writes this one first.

        A chunk begun ``at_once`` is flushed without waiting for the interval. The caller does not
        wait for that flush either, so a database that is away is met as a timed flush meets it."""
        if not text or self._closed:
            return
        async with self._gate:
            if self._chunk is not None and not self._chunk.same_part(claim, message, kind):
                await self._flush()
            half = self._halves.get(claim.run)
            if half is not None:
                if half.same_part(claim, message, kind):
                    text = half.text + text
                else:
                    await self._write(half, half.text)
                del self._halves[claim.run]
            chunk = self._chunk
            if chunk is None:
                chunk = self._chunk = _Chunk(claim, message, part, kind)
                chunk.timer = asyncio.create_task(self._flush_later(chunk, at_once))
                self._timers.add(chunk.timer)
                chunk.timer.add_done_callback(self._timers.discard)
            chunk.pieces.append(text)
            chunk.units += utf16_units(text)
            if chunk.units >= self._options.delta_flush_characters:
                await self._flush()

    async def carry(self, work: TenantWork, writer: Claim) -> None:
        """Write the buffered chunk in ``work``, ahead of the event ``writer`` is about to add.

        The event may end the writer's own part, so the writer's text is written to its last half.
        """
        if work is not self._open:
            raise TenantScopeError(
                "Run events are written in a transaction begun through the claim."
            )
        waiting = self._halves.pop(writer.run, None)
        if waiting is not None:

            def owe() -> None:
                self._halves[writer.run] = waiting

            self._undo.append(owe)
            await write_event(work, waiting.claim, "message.delta", waiting.data(waiting.text))
        chunk = self._chunk
        if chunk is None or self._carried:
            return
        half = chunk.half() if chunk.claim.run != writer.run else None
        text = chunk.text[:-1] if half else chunk.text
        try:
            if text:
                await write_event(work, chunk.claim, "message.delta", chunk.data(text))
        except LeaseLost:
            if chunk.claim.run == writer.run:
                raise
            # The run that streamed this text has ended without it. The writer's own event
            # checks the tree's lease next, so nothing is hidden by letting this text go.
            self._drop(chunk)
            return
        self._carried = True
        self._cut = half

    def on_rollback(self, undo: Callable[[], None]) -> None:
        """Run ``undo`` if the open transaction ends without a commit, before another begins."""
        if self._open is None:
            raise TenantScopeError(
                "Run events are written in a transaction begun through the claim."
            )
        self._undo.append(undo)

    def forget(self, run: UUID | None) -> None:
        """Let the run's buffered text go, or with None that of the whole tree: writing it may be
        what failed, and the end of the run discards the step it belongs to."""
        if self._chunk is not None and run in {None, self._chunk.claim.run}:
            self._drop(self._chunk)
        if run is None:
            self._halves.clear()
        else:
            self._halves.pop(run, None)

    async def aclose(self) -> None:
        """Stop the timed flushes. Text still buffered is not written."""
        self._closed = True
        timers = tuple(self._timers)
        for timer in timers:
            timer.cancel()
        await asyncio.gather(*timers, return_exceptions=True)
        self._chunk = None
        self._halves.clear()

    async def _flush(self) -> None:
        """Write the chunk, but for a half it ends with. The gate is held by the caller."""
        chunk = self._chunk
        if chunk is None:
            return
        half = chunk.half()
        text = chunk.text[:-1] if half else chunk.text
        if text:
            await self._write(chunk, text)
        self._drop(chunk)
        if half is not None:
            self._halves[chunk.claim.run] = half

    async def _write(self, chunk: _Chunk, text: str) -> None:
        """Write a chunk's text in a transaction of its own."""
        scope = TenantScope(self._pool.raw_pool, TenantContext(chunk.claim.space, chunk.claim.user))
        async with scope.begin() as work:
            await write_event(work, chunk.claim, "message.delta", chunk.data(text))
            await work.commit()

    async def _flush_later(self, chunk: _Chunk, at_once: bool) -> None:
        """Write the chunk when the flush interval passes, or now, unless something wrote it first."""
        interval = self._options.delta_flush_interval
        wait = 0.0 if at_once else interval
        while True:
            if wait:
                await self._sleep(wait)
            try:
                async with self._gate:
                    if self._chunk is chunk:
                        await self._flush()
                return
            except LeaseLost:
                _LOG.debug("A timed flush of run %s found the run taken over", chunk.claim.run)
                return
            except Exception as error:  # noqa: BLE001 - the run's next write meets it again.
                # The chunk stays buffered: the next write carries it, or this timer does.
                if not database_was_away(error):
                    _LOG.warning(
                        "A timed flush of run %s was refused with %s; its next write will tell",
                        chunk.claim.run,
                        type(error).__name__,
                    )
                    return
                wait = min(wait * 2, _LONGEST_RETRY_WAIT) if wait else interval
                _LOG.warning(
                    "A timed flush of run %s failed with %s; trying again in %.1f s",
                    chunk.claim.run,
                    type(error).__name__,
                    wait,
                )

    def _drop(self, chunk: _Chunk) -> None:
        if self._chunk is chunk:
            self._chunk = None
        if chunk.timer is not None and chunk.timer is not asyncio.current_task():
            chunk.timer.cancel()

    def _entered(self, work: TenantWork) -> None:
        self._open = work
        self._carried = False
        self._cut = None

    def _ended(self, committed: bool) -> None:
        self._open = None
        undo, self._undo = self._undo, []
        if not committed:
            for owe in reversed(undo):
                owe()
        if self._carried:
            self._carried = False
            if committed and self._chunk is not None:
                if self._cut is not None:
                    self._halves[self._cut.claim.run] = self._cut
                self._drop(self._chunk)


class _GatedScope(TenantScope):
    def __init__(
        self, pool: asyncpg.Pool[asyncpg.Record], context: TenantContext, stream: RunStream
    ) -> None:
        super().__init__(pool, context)
        self._stream = stream

    def begin(self) -> TenantWork:
        return _GatedWork(super().begin(), self._stream)


class _GatedWork(TenantWork):
    """A tenant transaction that waits for the tree's gate before it takes a connection.

    It delegates to the plain transaction it wraps and adds nothing to tenancy: the
    inner work still sets the tenant, rolls back unless committed and releases the
    connection. The gate is taken first so that no database lock is ever held while
    waiting for it.
    """

    def __init__(self, inner: TenantWork, stream: RunStream) -> None:
        # The wrapped work owns the connection and the scope token; the base state is unused.
        self._inner = inner
        self._stream = stream
        self._held = False
        self._done = False

    @property
    def connection(self) -> asyncpg.pool.PoolConnectionProxy[asyncpg.Record]:
        return self._inner.connection

    async def __aenter__(self) -> Self:
        try:
            await self._stream._gate.acquire()
        except BaseException:
            await self._inner.close()
            raise
        self._held = True
        try:
            await self._inner.__aenter__()
        except BaseException:
            self._release()
            raise
        self._stream._entered(self)
        return self

    async def commit(self) -> None:
        # A commit cut off before its answer came, by a cancel or a lost connection, may have been
        # kept. Only the server's own refusal says that nothing was.
        self._done = True
        try:
            await self._inner.commit()
        except asyncpg.PostgresError as error:
            self._done = isinstance(
                error, (asyncpg.PostgresConnectionError, asyncpg.OperatorInterventionError)
            )
            raise

    async def close(self) -> None:
        try:
            await self._inner.close()
        finally:
            self._release()

    def _release(self) -> None:
        if self._held:
            self._held = False
            self._stream._ended(self._done)
            self._stream._gate.release()
