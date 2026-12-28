"""Bounded asyncpg pool owned by one backend process."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import asyncpg

from drover.data.connections import ScopedConnection
from drover.data.migrations import board_upgrade
from drover.data.wakes import JobWakes

API_POOL_SIZE = 20
"""The API's listeners can hold four (run and person signals, connector jobs, the scheduler's
passes, tool connection changes). The rest run requests' short transactions, and with a worker and
every command lock this still fits PostgreSQL's default of 100 sessions."""
API_ACQUIRE_SECONDS = 10.0
"""How long the API makes anything wait for a connection before it gives up."""
# The server has over a thousand distinct statements, and asyncpg keeps 100 for each connection.
_STATEMENT_CACHE_SIZE = 512

if TYPE_CHECKING:
    _AsyncpgPool = asyncpg.Pool[asyncpg.Record]
else:
    # asyncpg's classes are generic in its type stubs only.
    _AsyncpgPool = asyncpg.Pool


class PoolBusyError(TimeoutError):
    """No connection came free within the time the pool lets a caller wait for one."""


class _Pool(_AsyncpgPool):
    """A pool that can give up on a connection instead of waiting for one without limit.

    ``_acquire`` is the one path ``await acquire()`` and ``async with acquire()`` both take, and
    bounding it there covers every transaction, a TenantScope's too. The wait is not asyncpg's
    ``acquire(timeout=...)``, which also becomes the time limit of the release.
    """

    wait_seconds: float | None = None

    async def _acquire(
        self,
        timeout: float | None,  # noqa: ASYNC109 - asyncpg's own signature.
    ) -> asyncpg.pool.PoolConnectionProxy[asyncpg.Record]:
        try:
            async with asyncio.timeout(self.wait_seconds) as wait:
                # Not in asyncpg's type stubs.
                connection: asyncpg.pool.PoolConnectionProxy[
                    asyncpg.Record
                ] = await super()._acquire(timeout)  # type: ignore[misc]
                return connection
        except TimeoutError as error:
            if not wait.expired():
                raise  # Something else timed out, such as opening a connection.
            raise PoolBusyError("No database connection came free in time.") from error


def worker_pool_size(workers: int) -> int:
    """Connections a worker process needs for ``workers`` concurrent root runs.

    A run tree writes one transaction at a time and may read in a second one (history, files,
    a child run) meanwhile: two per run. Eight more cover the claim, the shared listener and
    the maintenance loops (schedules, initiative, push, renewals, cleanup, sandbox sweep). The memory
    writes and summaries that follow ended runs have none of their own: they hold no connection while
    they wait for a service or a model, and take turns with the rest for their short transactions.
    """
    return 2 * workers + 8


def pool_size(environ: Mapping[str, str], default: int) -> int:
    """Database__MaxPoolSize, or ``default``. The server's max_connections must cover every process."""
    raw = environ.get("Database__MaxPoolSize")
    if raw is None or not raw.strip():
        return default
    try:
        size = int(raw)
    except ValueError:
        size = 0
    if not 2 <= size <= 1000:
        raise ValueError("Invalid Database__MaxPoolSize")
    return size


class DatabasePool:
    """Own a bounded pool without exposing its connection string after startup."""

    def __init__(self, pool: asyncpg.Pool[asyncpg.Record], *, dsn: str | None = None) -> None:
        self._pool = pool
        self._dsn = dsn
        self._side_pools: list[asyncpg.Pool[asyncpg.Record]] = []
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
        max_size: int = API_POOL_SIZE,
        command_timeout_seconds: float = 30.0,
        acquire_timeout_seconds: float | None = None,
    ) -> DatabasePool:
        if min_size < 0 or max_size < 1 or min_size > max_size:
            raise ValueError("The database pool sizes are invalid.")
        if command_timeout_seconds <= 0:
            raise ValueError("The database command timeout must be positive.")
        if acquire_timeout_seconds is not None and acquire_timeout_seconds <= 0:
            raise ValueError("The database acquire timeout must be positive.")

        # asyncpg.create_pool builds only its own class, so its two defaults are repeated here.
        pool = _Pool(
            dsn,
            min_size=min_size,
            max_size=max_size,
            max_queries=50_000,
            max_inactive_connection_lifetime=300.0,
            loop=None,
            connection_class=ScopedConnection,
            record_class=asyncpg.Record,
            command_timeout=command_timeout_seconds,
            # A cached SELECT * can change shape during the online expansion.
            statement_cache_size=0 if board_upgrade() else _STATEMENT_CACHE_SIZE,
        )
        pool.wait_seconds = acquire_timeout_seconds
        await pool
        return cls(pool, dsn=dsn)

    async def side_pool(self, max_size: int) -> asyncpg.Pool[asyncpg.Record]:
        """Open a separate pool on the same database for sessions held across long waits.

        Its connections are extra: they do not come out of this pool's ``max_size``, so the
        server's max_connections must cover them too. It opens none until one is asked for,
        drops idle ones after a minute, sets no command timeout, and is closed by ``close``.
        """
        if self._dsn is None:
            raise RuntimeError("This database pool was not opened from a connection string.")
        if max_size < 1:
            raise ValueError("The database pool sizes are invalid.")
        pool = await asyncpg.create_pool(
            dsn=self._dsn,
            min_size=0,
            max_size=max_size,
            max_inactive_connection_lifetime=60,
            command_timeout=None,
            statement_cache_size=0 if board_upgrade() else 100,
        )
        self._side_pools.append(pool)
        return pool

    async def close(self) -> None:
        side_pools, self._side_pools = self._side_pools, []
        try:
            for pool in side_pools:
                await pool.close()
        finally:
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
