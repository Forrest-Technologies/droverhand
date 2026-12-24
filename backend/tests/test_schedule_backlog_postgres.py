"""A pass of the schedule loop sends everything that is due, up to its bounds, and nothing twice."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_schedules_postgres import _seed, _time_body

from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.schedules.dispatch import ScheduleDispatcher
from drover.schedules.service import Access, Schedules, _queue


async def _due(
    database: asyncpg.Connection[Any],
    pool: DatabasePool,
    access: Access,
    bot: UUID,
    count: int,
    *,
    minutes_ago: int = 1,
) -> list[UUID]:
    service = Schedules(pool, DEFAULT)
    made = []
    for _ in range(count):
        schedule = await service.create(access, bot, _time_body())
        assert schedule is not None
        made.append(schedule.id)
    await database.execute(
        """UPDATE bot_schedules SET next_run_at=now()-make_interval(mins=>$2)
           WHERE id=ANY($1::uuid[])""",
        made,
        minutes_ago,
    )
    return made


async def _second_space(database: asyncpg.Connection[Any], user: UUID) -> tuple[Access, UUID]:
    space, connection, bot = uuid4(), uuid4(), uuid4()
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Other',$2)",
        space,
        f"other-{space.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        space,
        user,
    )
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,
               default_model,status)
           VALUES($1,$2,'Primary','openai','none','space','test','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
               model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Other','other','','Plan carefully.',$3,'test','none','active',0,$4)""",
        bot,
        space,
        connection,
        user,
    )
    return Access(space, user, "owner"), bot


async def _sent(database: asyncpg.Connection[Any]) -> int:
    return int(await database.fetchval("SELECT count(*) FROM runs WHERE trigger='schedule'"))


async def test_one_pass_sends_more_than_one_claim_holds(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    other, other_bot = await _second_space(database, access.user_id)
    await _due(database, app_pool, access, bot, 6, minutes_ago=10)
    # Another space's schedule, due after all of those, goes in the same pass.
    (last,) = await _due(database, app_pool, other, other_bot, 1)
    assert await ScheduleDispatcher(app_pool).run_due(limit=2) == 7
    assert await _sent(database) == 7
    assert await database.fetchval(
        "SELECT next_run_at > now() FROM bot_schedules WHERE id=$1", last
    )


@pytest.mark.parametrize("bound, held", [("MAX_BATCHES", 2), ("PASS_SECONDS", 0.0)])
async def test_a_pass_is_bounded_and_the_next_takes_up_the_rest(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    bound: str,
    held: float,
) -> None:
    access, bot = await _seed(database)
    await _due(database, app_pool, access, bot, 7)
    first = 4 if bound == "MAX_BATCHES" else 2
    monkeypatch.setattr(ScheduleDispatcher, bound, held, raising=False)
    dispatcher = ScheduleDispatcher(app_pool)
    assert await dispatcher.run_due(limit=2) == first
    monkeypatch.undo()
    assert await dispatcher.run_due(limit=2) == 7 - first
    assert await _sent(database) == 7


async def test_passes_that_run_at_once_send_each_schedule_once(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = await _seed(database)
    await _due(database, app_pool, access, bot, 8)
    sent = await asyncio.gather(
        ScheduleDispatcher(app_pool).run_due(limit=3),
        ScheduleDispatcher(app_pool).run_due(limit=3),
    )
    assert sum(sent) == 8 and await _sent(database) == 8


async def test_a_schedule_that_fails_is_tried_once_in_a_pass(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    access, bot = await _seed(database)
    (failing,) = await _due(database, app_pool, access, bot, 1, minutes_ago=10)
    await _due(database, app_pool, access, bot, 4)

    async def refuse(*arguments: Any) -> Any:
        if arguments[3]["id"] == failing:
            raise RuntimeError("synthetic")
        return await _queue(*arguments)

    monkeypatch.setattr("drover.schedules.dispatch._queue", refuse)
    assert await ScheduleDispatcher(app_pool).run_due(limit=2) == 4
    assert (
        await database.fetchval("SELECT failed_attempts FROM bot_schedules WHERE id=$1", failing)
        == 1
    )
