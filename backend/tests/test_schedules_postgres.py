from __future__ import annotations

import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest

from drover.data import DatabasePool
from drover.policy import DEFAULT, Policy
from drover.schedules.contracts import (
    BotScheduleBody,
    DailyBudgetBody,
    InitiativeKindsBody,
    QuietHoursBody,
    RoutineCallAuthRequest,
    RoutineEventFilter,
    UpdateInitiativeRequest,
)
from drover.schedules.cron import CronProblem, next_occurrences
from drover.schedules.dispatch import InitiativeDispatcher, ScheduleDispatcher
from drover.schedules.service import Access, Initiative, ScheduleProblem, Schedules
from drover.vault import Vault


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


async def test_minimum_interval_is_atomic_and_rechecked_at_dispatch(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    default = Schedules(app_pool, DEFAULT)
    first = await default.create(
        access,
        bot_id,
        BotScheduleBody(
            cron="0 * * * *",
            timeZone="UTC",
            prompt="First.",
            threadMode="new_thread",
            enabled=True,
        ),
    )
    second = await default.create(
        access,
        bot_id,
        BotScheduleBody(
            cron="15 * * * *",
            timeZone="UTC",
            prompt="Second.",
            threadMode="new_thread",
            enabled=True,
        ),
    )
    assert first is not None and second is not None
    strict = Policy.resolve("self_hosted", {"MinScheduleIntervalMinutes": "30"})
    with pytest.raises(ScheduleProblem, match="other routines"):
        await Schedules(app_pool, strict).create(
            access,
            bot_id,
            BotScheduleBody(
                cron="20 * * * *",
                timeZone="UTC",
                prompt="Rejected.",
                threadMode="new_thread",
                enabled=True,
            ),
        )
    await database.execute(
        "UPDATE bot_schedules SET next_run_at=now()-interval '1 minute' WHERE id=$1",
        first.id,
    )
    assert await ScheduleDispatcher(app_pool, strict).run_due() == 0
    assert not await database.fetchval("SELECT enabled FROM bot_schedules WHERE id=$1", first.id)


async def test_call_policy_authority_hmac_and_filter_precede_limits(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    vault = Vault([secrets.token_bytes(32)])
    service = Schedules(app_pool, DEFAULT, vault)
    call = await service.create(
        access,
        bot_id,
        BotScheduleBody(
            cron=None,
            timeZone=None,
            prompt="Process the signed event.",
            threadMode="new_thread",
            enabled=True,
            trigger="call",
            callAuth=RoutineCallAuthRequest(
                preset="custom",
                signatureHeader="x-signature",
                signedContent="body",
                encoding="hex",
                keyEncoding="utf8",
            ),
            eventFilter=RoutineEventFilter(contains=["ship"]),
            maxCallsPerDay=1,
        ),
    )
    assert call is not None and call.callSecret and call.callPath
    key = call.callSecret.encode()
    routine_key = call.callPath.rsplit("/", 1)[-1]
    ignored = b'{"action":"opened"}'
    assert await service.receive_call(
        routine_key,
        None,
        ignored,
        {"x-signature": hmac.digest(key, ignored, "sha256").hex()},
    )
    assert (
        await database.fetchval(
            "SELECT outcome FROM routine_deliveries WHERE schedule_id=$1", call.id
        )
        == "filtered"
    )
    assert await database.fetchval("SELECT count(*) FROM runs WHERE trigger='schedule'") == 0
    accepted = b'{"action":"ship"}'
    assert await service.receive_call(
        routine_key,
        None,
        accepted,
        {"x-signature": hmac.digest(key, accepted, "sha256").hex()},
    )
    assert await database.fetchval("SELECT count(*) FROM runs WHERE trigger='schedule'") == 1

    calls_off = Policy.resolve("self_hosted", {"AllowCallRoutines": "false"})
    assert not await Schedules(app_pool, calls_off, vault).receive_call(
        routine_key,
        None,
        accepted,
        {"x-signature": hmac.digest(key, accepted, "sha256").hex()},
    )
    await database.execute(
        "UPDATE memberships SET role='member' WHERE space_id=$1 AND user_id=$2",
        access.space_id,
        access.user_id,
    )
    assert not await service.receive_call(
        routine_key,
        None,
        accepted,
        {"x-signature": hmac.digest(key, accepted, "sha256").hex()},
    )
    assert (
        await database.fetchval("SELECT last_outcome FROM bot_schedules WHERE id=$1", call.id)
        == "owner_not_admin"
    )


async def test_initiative_quiet_budget_and_brief_kind_gate_inference(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    initiative = Initiative(app_pool, DEFAULT)
    dispatcher = InitiativeDispatcher(app_pool)
    now = datetime.now(UTC)
    start = (now - timedelta(minutes=30)).strftime("%H:%M")
    end = (now + timedelta(minutes=30)).strftime("%H:%M")
    await initiative.set(
        access,
        bot_id,
        UpdateInitiativeRequest(
            level="act",
            sources=["conversations"],
            quietHours=QuietHoursBody(start=start, end=end, timeZone="UTC"),
            briefTime="08:00",
            dailyBudget=DailyBudgetBody(),
            actAfterUntrusted="ask",
            mutedTopics=[],
            kinds=InitiativeKindsBody(morningBrief=False),
            dreamApply="review",
        ),
    )
    assert not await dispatcher.recheck_before_inference(access.space_id, bot_id, access.user_id)
    await database.execute(
        """UPDATE bot_initiative SET quiet_hours='{"start":"00:00","end":"00:00","time_zone":"UTC"}',
           next_brief_at=now()-interval '1 minute',next_check_at=NULL WHERE bot_id=$1""",
        bot_id,
    )
    assert await dispatcher.run_due() == 0
    assert await database.fetchval("SELECT count(*) FROM runs WHERE trigger='initiative'") == 0
    schedule = await Schedules(app_pool, DEFAULT).create(access, bot_id, _time_body())
    assert schedule is not None
    queued = await Schedules(app_pool, DEFAULT).run_once(access, bot_id, schedule.id)
    assert queued is not None and queued[1] is not None
    connection_id = await database.fetchval(
        "SELECT id FROM model_connections WHERE space_id=$1", access.space_id
    )
    await database.execute(
        """INSERT INTO usage_records(id,space_id,run_id,root_run_id,bot_id,model_connection_id,
           model,input_tokens,output_tokens,cached_tokens,cost,currency)
           VALUES($1,$2,$3,$3,$4,$5,'test',1,1,0,0,'USD')""",
        uuid4(),
        access.space_id,
        queued[1],
        bot_id,
        connection_id,
    )
    await database.execute(
        """UPDATE bot_initiative SET daily_budget='{"tokens":1}',
           kinds='{"morning_brief":true,"heads_up":true,"ready_draft":true}' WHERE bot_id=$1""",
        bot_id,
    )
    assert not await dispatcher.recheck_before_inference(access.space_id, bot_id, access.user_id)
