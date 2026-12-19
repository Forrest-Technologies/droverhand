"""Multiplex committed job and run wakeups onto one listener per backend pool."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import UUID

import asyncpg

JOB_CHANNEL = "drover_connector_jobs"
RUN_WAKE_CHANNEL = "drover_runs"
RECONNECT_SECONDS = 5.0

_LOG = logging.getLogger(__name__)


def _gone(connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record]) -> bool:
    """Whether the server session behind a pinned connection has ended."""
    try:
        return connection.is_closed()
    except asyncpg.InterfaceError:
        # The pool takes a dropped connection back by itself; its proxy then refuses every call.
        return True


class JobWakes:
    """Hold at most one pinned connection, shared by job waiters and the run dispatcher.

    A notification carries no tenant data, only "look now". A lost one costs a poll
    interval, never correctness.
    """

    def __init__(self, pool: asyncpg.Pool[asyncpg.Record]) -> None:
        self._pool = pool
        self._lock = asyncio.Lock()
        self._waiters: dict[UUID, set[asyncio.Event]] = {}
        self._connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record] | None = None
        self._run_wake: Callable[[], None] | None = None
        self._runs_listening = False
        self._dropped = asyncio.Event()

    def wake(self, key: UUID) -> None:
        for waiter in self._waiters.get(key, ()):
            waiter.set()

    def _receive(self, connection: object, process: int, channel: str, payload: object) -> None:
        del connection, process, channel
        if not isinstance(payload, str):
            return
        try:
            self.wake(UUID(hex=payload))
        except ValueError:
            return

    def _receive_run(self, connection: object, process: int, channel: str, payload: object) -> None:
        del connection, process, channel, payload
        if self._run_wake is not None:
            self._run_wake()

    def _terminated(self, connection: object) -> None:
        del connection
        self._dropped.set()

    async def _attach(self) -> bool:
        """Listen on a live connection. The lock is held. False when the pool is too small."""
        if self._connection is not None and _gone(self._connection):
            await self._detach()
        # Leave capacity for the scheduler, stream listener and a tenant transaction.
        if self._connection is None and self._pool.get_max_size() >= 4:
            connection = await self._pool.acquire()
            try:
                await connection.add_listener(JOB_CHANNEL, self._receive)
                connection.add_termination_listener(self._terminated)
            except BaseException:
                await self._pool.release(connection)
                raise
            self._dropped.clear()
            self._runs_listening = False
            self._connection = connection
        if self._connection is None:
            return False
        if self._run_wake is not None and not self._runs_listening:
            await self._connection.add_listener(RUN_WAKE_CHANNEL, self._receive_run)
            self._runs_listening = True
        return True

    async def _detach(self) -> None:
        """Return the connection to the pool. The lock is held."""
        connection, self._connection = self._connection, None
        listened, self._runs_listening = self._runs_listening, False
        if connection is None:
            return
        if _gone(connection):
            # Nothing to stop listening to, and the pool already has the connection back.
            return
        try:
            connection.remove_termination_listener(self._terminated)
            await connection.remove_listener(JOB_CHANNEL, self._receive)
            if listened:
                await connection.remove_listener(RUN_WAKE_CHANNEL, self._receive_run)
        finally:
            await self._pool.release(connection)

    @asynccontextmanager
    async def listen(self, key: UUID, *, remote: bool) -> AsyncIterator[asyncio.Event]:
        waiter = asyncio.Event()
        async with self._lock:
            if remote:
                await self._attach()
            self._waiters.setdefault(key, set()).add(waiter)
        try:
            yield waiter
        finally:
            async with self._lock:
                group = self._waiters[key]
                group.discard(waiter)
                if not group:
                    del self._waiters[key]
                if not self._waiters and self._run_wake is None:
                    await self._detach()

    async def listen_for_runs(
        self,
        wake: Callable[[], None],
        *,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        """Call ``wake`` for every queued-run notification until cancelled.

        Reconnects when the connection drops; the dispatcher's poll covers the gap. Returns
        at once when the pool is too small to pin a connection, which leaves the poll alone.
        """
        if self._run_wake is not None:
            raise RuntimeError("The run wake listener is already running.")
        self._run_wake = wake
        try:
            while True:
                try:
                    async with self._lock:
                        listening = await self._attach()
                    if not listening:
                        _LOG.info("The pool is too small to listen for runs; polling only")
                        return
                    # Anything queued while nobody listened is waiting in the table, so look now.
                    wake()
                    await self._dropped.wait()
                    _LOG.warning("The run notification connection dropped; reconnecting")
                except Exception as error:  # noqa: BLE001 - the listener reconnects after any failure.
                    _LOG.warning(
                        "Listening for runs failed (%s); reconnecting", type(error).__name__
                    )
                await sleep(RECONNECT_SECONDS)
        finally:
            self._run_wake = None
            async with self._lock:
                if not self._waiters:
                    await self._detach()
                elif self._connection is not None and self._runs_listening:
                    self._runs_listening = False
                    if not _gone(self._connection):
                        await self._connection.remove_listener(RUN_WAKE_CHANNEL, self._receive_run)
