"""Which errors mean the database was away for a moment, told apart with asyncpg's own errors."""

from __future__ import annotations

import asyncio
import socket

import asyncpg
import pytest

from drover.data import DatabasePool, database_was_away, statement_was_cancelled


async def test_a_connection_or_pool_that_is_gone_is_a_database_that_was_away(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    pool = app_pool.raw_pool
    released = await pool.acquire()
    statement = await released.prepare("SELECT 1")
    await pool.release(released)
    with pytest.raises(asyncpg.InterfaceError) as raised:
        await released.fetchval("SELECT 1")
    assert database_was_away(raised.value)
    with pytest.raises(asyncpg.InterfaceError) as raised:
        await statement.fetchval()
    assert database_was_away(raised.value)

    async with pool.acquire() as connection:
        raw = connection._con  # type: ignore[attr-defined] # The proxy hides that it was closed.
        kept = await raw.prepare("SELECT 1")
        await raw.close()
        with pytest.raises(asyncpg.InterfaceError) as raised:
            await connection.fetchval("SELECT 1")
        assert database_was_away(raised.value)
        with pytest.raises(asyncpg.InterfaceError) as raised:
            await kept.fetchval()
        assert database_was_away(raised.value)

    await pool.close()
    with pytest.raises(asyncpg.InterfaceError) as raised:
        await pool.acquire()
    assert database_was_away(raised.value)


async def test_a_pool_that_is_closing_is_a_database_that_was_away(app_pool: DatabasePool) -> None:
    pool = app_pool.raw_pool
    held = await pool.acquire()
    closing = asyncio.create_task(pool.close())
    await asyncio.sleep(0)
    with pytest.raises(asyncpg.InterfaceError, match="pool is closing") as raised:
        await pool.acquire()
    assert database_was_away(raised.value)
    await pool.release(held)
    await closing


async def test_a_wrong_use_of_a_connection_is_not_a_database_that_was_away(
    database: asyncpg.Connection,
) -> None:
    with pytest.raises(asyncpg.InterfaceError) as raised:
        await database.fetchval("SELECT $1::int + $2::int", 1)
    assert not database_was_away(raised.value)
    with pytest.raises(asyncpg.DataError) as refused:
        await database.fetchval("SELECT $1::int", "one")
    assert not database_was_away(refused.value)

    busy = asyncio.create_task(database.fetchval("SELECT pg_sleep(0.2)"))
    await asyncio.sleep(0)
    with pytest.raises(asyncpg.InterfaceError, match="in progress") as raised:
        await database.fetchval("SELECT 1")
    await busy
    assert not database_was_away(raised.value)


async def test_a_network_error_counts_only_when_a_database_connection_met_it(
    database: asyncpg.Connection,
) -> None:
    with pytest.raises(TimeoutError) as slow:
        await database.fetchval("SELECT pg_sleep(5)", timeout=0.05)
    assert database_was_away(slow.value)

    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
    with pytest.raises(OSError) as refused:
        await asyncpg.connect(host="127.0.0.1", port=port, user="nobody", ssl=False)
    assert database_was_away(refused.value)

    with pytest.raises(OSError) as other:
        await asyncio.open_connection("127.0.0.1", port)
    assert not database_was_away(other.value)
    assert not database_was_away(TimeoutError())


@pytest.mark.parametrize(
    "error",
    [
        asyncpg.InvalidCachedStatementError("cached statement plan is invalid"),
        asyncpg.OutdatedSchemaCacheError("the schema changed"),
        asyncpg.ReadOnlySQLTransactionError("cannot execute UPDATE in a read-only transaction"),
        asyncpg.IdleInTransactionSessionTimeoutError("terminating connection"),
        asyncpg.TransactionTimeoutError("terminating connection"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_a_changed_schema_a_standby_and_an_ended_session_pass(error: Exception) -> None:
    assert database_was_away(error)


async def test_a_statement_that_ran_out_of_its_own_time_is_told_apart(
    database: asyncpg.Connection,
) -> None:
    with pytest.raises(asyncpg.QueryCanceledError) as raised:
        async with database.transaction():
            await database.execute("SET LOCAL statement_timeout='50ms'")
            await database.execute("SELECT pg_sleep(5)")
    assert statement_was_cancelled(raised.value)
    assert not statement_was_cancelled(asyncpg.AdminShutdownError("terminating connection"))


def test_an_error_that_replaced_another_answers_for_itself() -> None:
    def replaced(*, hidden: bool) -> Exception:
        try:
            try:
                raise asyncpg.ConnectionDoesNotExistError("connection was closed")
            except asyncpg.PostgresConnectionError:
                if hidden:
                    raise KeyError("a bug") from None
                raise KeyError("a bug")  # noqa: B904 - the implicit context is what is tested.
        except KeyError as error:
            return error

    assert database_was_away(replaced(hidden=False))
    assert not database_was_away(replaced(hidden=True))
