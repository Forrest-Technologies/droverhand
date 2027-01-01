from uuid import uuid4

import asyncpg
from test_schedules_postgres import _add_person, _seed

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import DEFAULT
from drover.worker.routines import routine


async def test_routine_tool_inherits_call_rollback_and_refuses_members(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    space, user = access.space_id, access.user_id
    scope = TenantScope(app_pool.raw_pool, TenantContext(space, user))
    create: dict[str, object] = {
        "operation": "add",
        "routine": {"prompt": "Check", "cron": "0 12 * * *", "time_zone": "UTC"},
    }
    async with scope.begin() as work:
        result = await routine(
            work, app_pool, DEFAULT, space, user, bot, "routine.manage_own", create
        )
        assert not result.is_error
        assert isinstance(result.result, dict)
        key = result.result["id"]
        listed = await routine(work, app_pool, DEFAULT, space, user, bot, "routine.list", {})
        assert isinstance(listed.result, dict) and listed.result["routines"] == [result.result]
        assert (
            await routine(
                work,
                app_pool,
                DEFAULT,
                space,
                user,
                bot,
                "routine.manage_descendant",
                {"bot_id": str(uuid4()), "operation": "remove", "id": key},
            )
        ).is_error
    assert not await database.fetchval("SELECT true FROM bot_schedules")
    await _add_person(database, space, "owner")
    await database.execute(
        "UPDATE memberships SET role='member' WHERE space_id=$1 AND user_id=$2",
        space,
        user,
    )
    async with scope.begin() as work:
        assert (
            await routine(work, app_pool, DEFAULT, space, user, bot, "routine.manage_own", create)
        ).is_error
