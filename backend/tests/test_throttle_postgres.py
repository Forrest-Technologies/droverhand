import asyncio
import hashlib

from drover.data import DatabasePool
from drover.throttle import Limit, SharedWindows


async def test_two_api_processes_share_one_allowance(app_pool: DatabasePool) -> None:
    first = SharedWindows(app_pool, "test-shared", Limit(2))
    second = SharedWindows(app_pool, "test-shared", Limit(2))

    assert await first.permit("198.51.100.8")
    assert await second.permit("198.51.100.8")
    assert not await first.permit("198.51.100.8")
    assert await first.permit("198.51.100.9")


async def test_expired_shared_window_opens_again(app_pool: DatabasePool) -> None:
    windows = SharedWindows(app_pool, "test-expiry", Limit(1, 60))

    assert await windows.permit("198.51.100.8")
    assert not await windows.permit("198.51.100.8")
    async with app_pool.acquire() as connection:
        await connection.execute(
            "UPDATE rate_limit_windows SET expires_at=now()-interval '1 second' "
            "WHERE bucket='test-expiry'"
        )
    assert await windows.permit("198.51.100.8")


async def test_app_role_has_only_the_rate_limit_table_privileges_it_needs(
    app_pool: DatabasePool,
) -> None:
    async with app_pool.acquire() as connection:
        privileges = await connection.fetch(
            """SELECT privilege_type FROM information_schema.table_privileges
               WHERE table_schema='public' AND table_name='rate_limit_windows'
                 AND grantee=current_user"""
        )
        assert {row["privilege_type"] for row in privileges} == {
            "SELECT",
            "INSERT",
            "UPDATE",
            "DELETE",
        }


async def test_concurrent_admission_cannot_evict_a_live_window(app_pool: DatabasePool) -> None:
    windows = SharedWindows(app_pool, "capacity", Limit(1))
    keys = [
        str(i)
        for i in range(10000)
        if hashlib.sha256(f"capacity\0{str(i)!r}".encode()).digest()[0] == 0
    ][:2]
    assert len(keys) == 2
    async with app_pool.acquire() as connection:
        await connection.execute(
            """INSERT INTO rate_limit_windows(bucket,key_hash,expires_at,requests)
               SELECT 'capacity',decode('00','hex') || int4send(i),now()+interval '1 hour',1
               FROM generate_series(1,255) i"""
        )
    accepted = await asyncio.gather(*(windows.permit(key) for key in keys))
    assert sum(accepted) == 1
    assert not await windows.permit(keys[accepted.index(True)])
    async with app_pool.acquire() as connection:
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM rate_limit_windows WHERE bucket='capacity'"
            )
            == 256
        )
        await connection.execute(
            "UPDATE rate_limit_windows SET expires_at=now()-interval '1 minute' WHERE bucket='capacity'"
        )
    assert await windows.permit(keys[accepted.index(False)])
