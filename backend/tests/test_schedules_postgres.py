from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.schedules.contracts import (
    BotScheduleBody,
    DailyBudgetBody,
    InitiativeKindsBody,
    QuietHoursBody,
    UpdateInitiativeRequest,
)
from drover.schedules.cron import CronProblem, next_occurrences
from drover.schedules.dispatch import InitiativeDispatcher, ScheduleDispatcher
from drover.schedules.service import Access, Initiative, Schedules


async def _seed(database: asyncpg.Connection[Any]) -> tuple[Access, UUID]:
    space_id, user_id, connection_id, bot_id = uuid4(), uuid4(), uuid4(), uuid4()
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
           security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,'owner','OWNER','owner@schedules.test','OWNER@SCHEDULES.TEST',true,$2,$3,false,false,false,0)""",
        user_id,
        uuid4().hex,
        uuid4().hex,
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Schedules',$2)",
        space_id,
        f"schedules-{space_id.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        space_id,
        user_id,
    )
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,default_model,status)
           VALUES($1,$2,'Primary','openai','none','space','test','ready')""",
        connection_id,
        space_id,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,model_connection_id,
           model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Planner','planner','','Plan carefully.',$3,'test','none','active',0,$4)""",
        bot_id,
        space_id,
        connection_id,
        user_id,
    )
    return Access(space_id, user_id, "owner"), bot_id


def _time_body(*, enabled: bool = True) -> BotScheduleBody:
    return BotScheduleBody(
        cron="*/20 9-17 * * 1-5",
        timeZone="America/New_York",
        prompt="Review the queue.",
        threadMode="new_thread",
        enabled=enabled,
    )


def test_cron_checks_ranges_dst_and_impossible_dates() -> None:
    found = next_occurrences(
        "*/20 9-17 * * 1-5", "America/New_York", datetime(2026, 12, 18, tzinfo=UTC)
    )
    assert len(found) == 3
    assert found[1] - found[0] == timedelta(minutes=20)
    try:
        next_occurrences("0 0 30 2 *", "UTC", datetime(2026, 1, 1, tzinfo=UTC))
    except CronProblem as error:
        assert str(error).startswith("That time never comes")
    else:
        raise AssertionError("An impossible date was accepted.")


async def test_schedule_crud_run_once_and_call_secret(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    service = Schedules(app_pool, DEFAULT)
    schedule = await service.create(access, bot_id, _time_body())
    assert schedule is not None and schedule.nextRunAt is not None
    queued = await service.run_once(access, bot_id, schedule.id)
    assert queued is not None
    assert await database.fetchval("SELECT status FROM runs WHERE id=$1", queued[1]) == "queued"

    call = await service.create(
        access,
        bot_id,
        BotScheduleBody(
            cron=None,
            timeZone=None,
            prompt="Read the payload.",
            threadMode="new_thread",
            enabled=True,
            trigger="call",
        ),
    )
    assert call is not None and call.callSecret and call.callPath
    assert not await service.receive_call(
        call.callPath.rsplit("/", 1)[-1], "wrong", b'{"ok":false}'
    )
    assert await service.receive_call(
        call.callPath.rsplit("/", 1)[-1], call.callSecret, b'{"ok":true}'
    )
    deliveries = await service.deliveries(access, call.id, None, None)
    assert deliveries is not None
    assert deliveries.deliveries[0].outcome == "started"
    call_run = await database.fetchrow(
        """SELECT r.tainted,r.requires_call_approval,m.parts::text parts
           FROM runs r JOIN messages m ON m.id=r.trigger_message_id WHERE r.id=$1""",
        deliveries.deliveries[0].runId,
    )
    assert call_run is not None
    assert call_run["tainted"] and call_run["requires_call_approval"]
    assert '"type": "text"' in call_run["parts"]
    assert '"type": "call_body"' in call_run["parts"]
    reread = await service.list_bot(access, bot_id)
    assert reread is not None
    assert next(item for item in reread if item.id == call.id).callSecret is None


async def test_dispatch_claim_is_durable_and_not_replayed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    schedule = await Schedules(app_pool, DEFAULT).create(access, bot_id, _time_body())
    assert schedule is not None
    await database.execute(
        "UPDATE bot_schedules SET next_run_at=now()-interval '1 minute' WHERE id=$1", schedule.id
    )
    dispatcher = ScheduleDispatcher(app_pool)
    assert await dispatcher.run_due() == 1
    assert await dispatcher.run_due() == 0
    assert await database.fetchval("SELECT count(*) FROM runs WHERE trigger='schedule'") == 1


async def test_initiative_defaults_settings_pause_and_dispatch(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    service = Initiative(app_pool, DEFAULT)
    defaults = await service.get(access, bot_id, "America/New_York")
    assert defaults is not None and defaults.level == "draft"
    changed = await service.set(
        access,
        bot_id,
        UpdateInitiativeRequest(
            level="act",
            sources=["conversations", "notes"],
            quietHours=QuietHoursBody(start="21:00", end="07:00", timeZone="America/New_York"),
            briefTime="08:00",
            dailyBudget=DailyBudgetBody(cost=None, tokens=1000),
            actAfterUntrusted="ask",
            mutedTopics=["  duplicate  topic ", "duplicate topic"],
            kinds=InitiativeKindsBody(),
            dreamApply="review",
        ),
    )
    assert changed is not None and changed.level == "act"
    assert changed.mutedTopics == ["duplicate topic"]
    paused = await service.pause(access, bot_id, True, None)
    assert paused is not None and paused.pausedUntil is not None
    await service.pause(access, bot_id, False, None)
    await database.execute(
        """UPDATE bot_initiative SET next_check_at=now()-interval '1 minute',next_brief_at=NULL,
           fingerprint='OLD' WHERE bot_id=$1""",
        bot_id,
    )
    dispatcher = InitiativeDispatcher(app_pool)
    assert await dispatcher.run_due() == 1
    assert await dispatcher.run_due() == 0
    assert await database.fetchval("SELECT count(*) FROM threads WHERE origin='initiative'") == 1
