"""Bounded asyncpg pool owned by one backend process."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg

from drover.data.wakes import JobWakes


class DatabasePool:
    """Own a bounded pool without exposing its connection string after startup."""

    def __init__(self, pool: asyncpg.Pool[asyncpg.Record]) -> None:
        self._pool = pool
        self._job_wakes = JobWakes(pool)

    @property
    def job_wakes(self) -> JobWakes:
        return self._job_wakes

    @classmethod
    async def open(
        cls,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 10,
        command_timeout_seconds: float = 30.0,
    ) -> DatabasePool:
        if min_size < 0 or max_size < 1 or min_size > max_size:
            raise ValueError("The database pool sizes are invalid.")
        if command_timeout_seconds <= 0:
            raise ValueError("The database command timeout must be positive.")

        pool = await asyncpg.create_pool(
            dsn=dsn,
            min_size=min_size,
            max_size=max_size,
            command_timeout=command_timeout_seconds,
        )
        return cls(pool)

    async def close(self) -> None:
        await self._pool.close()

    @asynccontextmanager
    async def acquire(
        self,
    ) -> AsyncIterator[asyncpg.pool.PoolConnectionProxy[asyncpg.Record]]:
        """Acquire one reset-on-release connection for startup and global checks."""
        connection = await self._pool.acquire()
        try:
            yield connection
        finally:
            await self._pool.release(connection)

    @property
    def raw_pool(self) -> asyncpg.Pool[asyncpg.Record]:
        """Return the pool for startup checks and TenantScope construction only."""
        return self._pool
