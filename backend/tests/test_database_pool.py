"""The process pool and the separate pools it hands out for long-held sessions."""

from __future__ import annotations

import os
from urllib.parse import quote, urlsplit, urlunsplit

import asyncpg
import pytest

from drover.data import DatabasePool


def test_dsn(name: str) -> str:
    raw = os.environ.get("DROVER_TEST_POSTGRES")
    if not raw:
        pytest.fail("DROVER_TEST_POSTGRES is required for database tests")
    if raw.startswith(("postgres://", "postgresql://")):
        return urlunsplit(urlsplit(raw)._replace(path="/" + name))
    options = {
        k.strip().lower(): v for key in raw.split(";") for k, sep, v in [key.partition("=")] if sep
    }
    return (
        f"postgresql://{quote(options['username'], safe='')}:{quote(options['password'], safe='')}"
        f"@{options['host']}:{options.get('port', '5432')}/{name}"
    )


test_dsn.__test__ = False  # type: ignore[attr-defined]


async def test_a_side_pool_is_separate_from_the_main_pool_and_closes_with_it(
    database: asyncpg.Connection,
) -> None:
    name = str(await database.fetchval("SELECT current_database()"))
    pool = await DatabasePool.open(test_dsn(name), min_size=1, max_size=2)
    try:
        side = await pool.side_pool(3)
        assert side is not pool.raw_pool
        assert (side.get_min_size(), side.get_max_size(), side.get_size()) == (0, 3, 0), (
            "opens no session until one is asked for"
        )

        held = [await side.acquire() for _ in range(3)]
        try:
            assert pool.raw_pool.get_size() == 1, "side sessions do not come out of the main pool"
            async with pool.acquire() as first, pool.acquire() as second:
                assert await first.fetchval("SELECT 1") == 1
                assert await second.fetchval("SELECT current_database()") == name
            assert await held[0].fetchval("SELECT current_database()") == name
            pids = {await connection.fetchval("SELECT pg_backend_pid()") for connection in held}
            assert len(pids) == 3
        finally:
            for connection in held:
                await side.release(connection)

        another = await pool.side_pool(1)
    finally:
        await pool.close()

    for closed in (side, another):
        with pytest.raises(asyncpg.InterfaceError):
            await closed.acquire()
    with pytest.raises(asyncpg.InterfaceError):
        await pool.raw_pool.acquire()


async def test_a_pool_wrapped_without_its_connection_string_hands_out_no_side_pool(
    app_pool: DatabasePool,
) -> None:
    with pytest.raises(RuntimeError):
        await DatabasePool(app_pool.raw_pool).side_pool(2)


async def test_board_rollout_can_change_row_shape_on_a_warm_connection(
    database: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DROVER_BOARD_UPGRADE", "1")
    name = str(await database.fetchval("SELECT current_database()"))
    pool = await DatabasePool.open(test_dsn(name), max_size=1)
    try:
        for connections in (pool.raw_pool, await pool.side_pool(1)):
            async with connections.acquire() as db, db.transaction():
                await db.execute("CREATE TEMP TABLE example AS SELECT 1 AS number")
                query = "SELECT * FROM example"
                row = await db.fetchrow(query)
                assert row and tuple(row) == (1,)
                await db.execute("ALTER TABLE example ADD COLUMN opt_in boolean DEFAULT false")
                row = await db.fetchrow(query)
                assert row and tuple(row) == (1, False)
    finally:
        await pool.close()
