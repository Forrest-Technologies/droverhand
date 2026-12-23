"""A tenant transaction ends and resets its session in one round trip, and never skips the reset."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio
from isolation_harness import server_dsn, shared_database

from drover.data import DatabasePool, TenantContext, TenantScope

pytestmark = pytest.mark.asyncio(loop_scope="module")

_RESET = "SELECT pg_advisory_unlock_all();"
_STATE = """SELECT coalesce(current_setting('drover.space_id', true), '') AS space,
                   current_setting('statement_timeout') AS timeout,
                   (SELECT count(*) FROM pg_locks
                     WHERE locktype='advisory' AND pid=pg_backend_pid()) AS locks,
                   (SELECT count(*) FROM pg_cursors WHERE is_holdable) AS cursors,
                   (SELECT count(*) FROM pg_listening_channels()) AS channels"""
_CLEAN = ("", "0", 0, 0, 0)


@pytest_asyncio.fixture(loop_scope="module")
async def pool() -> AsyncIterator[DatabasePool]:
    pool = await DatabasePool.open(server_dsn(shared_database()), max_size=1)
    try:
        yield pool
    finally:
        await pool.close()


def _scope(pool: DatabasePool) -> TenantScope:
    return TenantScope(pool.raw_pool, TenantContext(uuid4(), uuid4()))


async def _log(pool: DatabasePool) -> list[str]:
    """Every statement the pool's one connection sends from here on."""
    sent: list[str] = []
    async with pool.acquire() as connection:
        connection.add_query_logger(lambda query: sent.append(query.query))
    sent.clear()
    return sent


async def _state(pool: DatabasePool) -> tuple[object, ...]:
    async with pool.acquire() as connection:
        row = await connection.fetchrow(_STATE)
    assert row is not None
    return tuple(row)


async def _leave_session_state(
    connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
) -> None:
    """State that outlives a transaction: nothing in the server does this inside a scope."""
    await connection.execute("SELECT set_config('drover.space_id', $1, false)", str(uuid4()))
    await connection.execute("SET statement_timeout = '7s'")
    await connection.execute("SELECT pg_advisory_lock(77)")
    await connection.execute("LISTEN left_behind")
    await connection.execute("DECLARE held CURSOR WITH HOLD FOR SELECT 1")


@pytest.mark.parametrize("commits", [True, False])
async def test_a_scope_ends_and_resets_in_one_message(pool: DatabasePool, commits: bool) -> None:
    sent = await _log(pool)
    async with _scope(pool).begin() as work:
        await work.connection.fetchval("SELECT 1")
        if commits:
            await work.commit()

    assert [query.split()[0] for query in sent] == [
        "BEGIN;",
        "SELECT",
        "SELECT",
        "COMMIT;" if commits else "ROLLBACK;",
    ]
    assert _RESET in sent[-1]


@pytest.mark.parametrize("commits", [True, False])
async def test_session_state_left_in_a_scope_never_reaches_the_next_use(
    pool: DatabasePool, commits: bool
) -> None:
    async with _scope(pool).begin() as work:
        await _leave_session_state(work.connection)
        if commits:
            await work.commit()

    assert await _state(pool) == _CLEAN


async def test_a_statement_after_the_end_still_gets_the_reset_on_release(
    pool: DatabasePool,
) -> None:
    sent = await _log(pool)
    async with _scope(pool).begin() as work:
        kept = work.connection
        await work.commit()
        await kept.execute("SET statement_timeout = '7s'")

    assert sent[-1].startswith(_RESET)
    assert await _state(pool) == _CLEAN


async def test_a_statement_beside_the_end_still_gets_the_reset_on_release(
    pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = await _log(pool)
    execute = asyncpg.Connection.execute

    async def beside(
        connection: asyncpg.Connection[asyncpg.Record],
        query: str,
        *args: object,
        timeout: float | None = None,  # noqa: ASYNC109 - asyncpg's own signature.
    ) -> str:
        status = await execute(connection, query, *args, timeout=timeout)
        if query.startswith("COMMIT;"):
            await execute(connection, "SET statement_timeout = '7s'")
        return status

    monkeypatch.setattr(asyncpg.Connection, "execute", beside)
    async with _scope(pool).begin() as work:
        await work.commit()

    assert sent[-1].startswith(_RESET)
    assert await _state(pool) == _CLEAN


async def test_a_commit_the_database_refuses_raises_and_leaves_nothing(
    pool: DatabasePool,
) -> None:
    async with pool.acquire() as connection:
        await connection.execute(
            """CREATE TEMP TABLE deferred (id int UNIQUE DEFERRABLE INITIALLY DEFERRED);
               GRANT ALL ON deferred TO PUBLIC"""
        )
    with pytest.raises(asyncpg.UniqueViolationError):
        async with _scope(pool).begin() as work:
            await _leave_session_state(work.connection)
            await work.connection.execute("INSERT INTO deferred VALUES (1), (1)")
            await work.commit()

    async with pool.acquire() as connection:
        assert await connection.fetchval("SELECT count(*) FROM deferred") == 0
    assert await _state(pool) == _CLEAN


async def test_a_cancel_inside_a_scope_leaves_a_clean_connection(pool: DatabasePool) -> None:
    async def held() -> None:
        async with _scope(pool).begin() as work:
            await _leave_session_state(work.connection)
            started.set()
            await work.connection.execute("SELECT pg_sleep(30)")

    started = asyncio.Event()
    task = asyncio.create_task(held())
    async with asyncio.timeout(10):
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await _state(pool) == _CLEAN


async def test_a_plain_connection_keeps_its_session_lock_across_transactions(
    pool: DatabasePool,
) -> None:
    async with pool.acquire() as connection:
        await connection.execute("SELECT pg_advisory_lock(78)")
        async with connection.transaction():
            await connection.fetchval("SELECT 1")
        assert await connection.fetchval(
            "SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND pid=pg_backend_pid()"
        )

    assert await _state(pool) == _CLEAN
