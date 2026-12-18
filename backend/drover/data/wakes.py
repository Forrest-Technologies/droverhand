"""Multiplex committed job wakeups onto one listener per backend pool."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

import asyncpg

JOB_CHANNEL = "drover_connector_jobs"


class JobWakes:
    def __init__(self, pool: asyncpg.Pool[asyncpg.Record]) -> None:
        self._pool = pool
        self._lock = asyncio.Lock()
        self._waiters: dict[UUID, set[asyncio.Event]] = {}
        self._connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record] | None = None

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

    @asynccontextmanager
    async def listen(self, key: UUID, *, remote: bool) -> AsyncIterator[asyncio.Event]:
        waiter = asyncio.Event()
        async with self._lock:
            # Leave capacity for the scheduler, stream listener and a tenant transaction.
            if remote and self._connection is None and self._pool.get_max_size() >= 4:
                connection = await self._pool.acquire()
                try:
                    await connection.add_listener(JOB_CHANNEL, self._receive)
                except BaseException:
                    await self._pool.release(connection)
                    raise
                self._connection = connection
            self._waiters.setdefault(key, set()).add(waiter)
        try:
            yield waiter
        finally:
            async with self._lock:
                group = self._waiters[key]
                group.discard(waiter)
                if not group:
                    del self._waiters[key]
                if not self._waiters and self._connection is not None:
                    connection, self._connection = self._connection, None
                    try:
                        if not connection.is_closed():
                            await connection.remove_listener(JOB_CHANNEL, self._receive)
                    finally:
                        await self._pool.release(connection)
