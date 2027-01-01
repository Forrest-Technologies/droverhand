from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import socket
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fixed_authentication import FixedAuthentication
from starlette.responses import Response

from drover.accounts.credentials import Identity
from drover.data import DatabasePool
from drover.http import Boundary, Problem, problem_reply
from drover.policy import DEFAULT, Policy
from drover.schedules import schedule_routes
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
from drover.schedules.service import (
    Access,
    DbConnection,
    Initiative,
    ScheduleProblem,
    Schedules,
    _queue,
)
from drover.vault import Vault


def _app(pool: DatabasePool, identity: Identity) -> FastAPI:
    app = FastAPI(redirect_slashes=False)
    app.add_middleware(Boundary)
    app.add_exception_handler(Problem, problem_reply)

    @app.exception_handler(RequestValidationError)
    async def invalid_body(request: Request, error: RequestValidationError) -> Response:
        del error
        return problem_reply(request, Problem(400))

    app.include_router(schedule_routes(FixedAuthentication(identity, pool), pool))
    return app


async def _add_person(database: asyncpg.Connection[Any], space_id: UUID, role: str) -> Identity:
    user_id = uuid4()
    name = f"schedule-{role}-{user_id.hex[:8]}"
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
           security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,$2::varchar,upper($2::varchar),$3::varchar,upper($3::varchar),
           true,$4,$5,false,false,false,0)""",
        user_id,
        name,
        f"{name}@example.test",
        uuid4().hex,
        uuid4().hex,
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,$4)",
        uuid4(),
        space_id,
        user_id,
        role,
    )
    return Identity(user_id, uuid4(), "stamp")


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
    deliveries = await service.deliveries(access, bot_id, call.id, None, None)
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


async def test_a_schedule_that_cannot_be_sent_is_tried_three_times_beside_the_others(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    access, bot_id = await _seed(database)
    service = Schedules(app_pool, DEFAULT)
    # Twelve hours away, so its regular time is never taken for a retry.
    hour = (datetime.now(UTC) + timedelta(hours=12)).hour
    daily = _time_body().model_copy(update={"cron": f"30 {hour} * * *", "timeZone": "UTC"})
    failing = await service.create(
        access, bot_id, daily.model_copy(update={"prompt": "Fail with synthetic words."})
    )
    working = await service.create(access, bot_id, daily)
    assert failing is not None and working is not None
    queue = _queue

    async def refuse(
        db: DbConnection, space: UUID, user: UUID, schedule: asyncpg.Record, trigger: str
    ) -> tuple[UUID, UUID | None]:
        if schedule["id"] == failing.id:
            raise ValueError(schedule["prompt"])
        return await queue(db, space, user, schedule, trigger)

    monkeypatch.setattr("drover.schedules.dispatch._queue", refuse)
    dispatcher = ScheduleDispatcher(app_pool)

    async def due(schedule: UUID) -> None:
        await database.execute(
            "UPDATE bot_schedules SET next_run_at=now()-interval '1 minute' WHERE id=$1", schedule
        )

    async def state() -> tuple[object, ...]:
        row = await database.fetchrow(
            """SELECT enabled,last_outcome,last_run_id,failed_attempts,
                      next_run_at<now()+interval '6 minutes' AS soon
                 FROM bot_schedules WHERE id=$1""",
            failing.id,
        )
        assert row is not None
        return tuple(row)

    await due(failing.id)
    await due(working.id)
    assert await dispatcher.run_due() == 1
    assert await database.fetchval("SELECT count(*) FROM runs WHERE trigger='schedule'") == 1
    assert await state() == (True, "send_failed", None, 1, True)
    await due(failing.id)
    assert await dispatcher.run_due() == 0
    assert await state() == (True, "send_failed", None, 2, True)
    await due(failing.id)
    assert await dispatcher.run_due() == 0
    assert await state() == (True, "send_failed", None, 0, False)
    assert str(failing.id) in caplog.text and "ValueError" in caplog.text
    assert "synthetic words" not in caplog.text

    # A saved change is a new schedule to try: it has all its tries again.
    await due(failing.id)
    assert await dispatcher.run_due() == 0
    assert (await state())[3] == 1
    changed = daily.model_copy(update={"prompt": "Fail again."})
    assert await service.update(access, bot_id, failing.id, changed) is not None
    assert (await state())[3] == 0


async def test_a_failure_that_cannot_be_recorded_does_not_end_the_pass(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    access, bot_id = await _seed(database)
    service = Schedules(app_pool, DEFAULT)
    failing = await service.create(access, bot_id, _time_body())
    working = await service.create(access, bot_id, _time_body())
    assert failing is not None and working is not None
    # The last of its tries, and then no next time can be found.
    await database.execute(
        """UPDATE bot_schedules SET failed_attempts=2,time_zone='Synthetic/Nowhere',
           next_run_at=now()-interval '2 minutes' WHERE id=$1""",
        failing.id,
    )
    await database.execute(
        "UPDATE bot_schedules SET next_run_at=now()-interval '1 minute' WHERE id=$1", working.id
    )
    dispatch = ScheduleDispatcher._dispatch

    async def refuse(
        self: ScheduleDispatcher, space: UUID, schedule: UUID, *rest: Any, **more: Any
    ) -> bool:
        if schedule == failing.id:
            raise TimeoutError
        return await dispatch(self, space, schedule, *rest, **more)

    monkeypatch.setattr(ScheduleDispatcher, "_dispatch", refuse)
    assert await ScheduleDispatcher(app_pool).run_due() == 1


async def test_a_schedule_in_a_time_zone_this_server_does_not_know_is_looked_at_again(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    schedule = await Schedules(app_pool, DEFAULT).create(access, bot_id, _time_body())
    assert schedule is not None
    await database.execute(
        """UPDATE bot_schedules SET time_zone='Synthetic/Nowhere',
           next_run_at=now()-interval '1 minute' WHERE id=$1""",
        schedule.id,
    )
    assert await ScheduleDispatcher(app_pool).run_due() == 0
    row = await database.fetchrow(
        """SELECT enabled,last_outcome,
                  next_run_at BETWEEN now()+interval '55 minutes' AND now()+interval '65 minutes'
             FROM bot_schedules WHERE id=$1""",
        schedule.id,
    )
    assert row is not None and tuple(row) == (True, "time_zone_unknown", True)


async def test_a_call_whose_body_holds_a_nul_starts_its_run(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    service = Schedules(app_pool, DEFAULT, Vault([secrets.token_bytes(32)]))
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
            maxCallsPerDay=1,
        ),
    )
    assert call is not None and call.callSecret and call.callPath
    body = b"one\0two"
    signature = hmac.digest(call.callSecret.encode(), body, "sha256").hex()
    assert await service.receive_call(
        call.callPath.rsplit("/", 1)[-1], None, body, {"x-signature": signature}
    )
    parts = await database.fetchval("SELECT parts FROM messages WHERE role='user'")
    assert json.loads(parts)[-1] == {"type": "call_body", "text": "one\ufffdtwo"}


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
        """UPDATE person_initiative SET next_check_at=now()-interval '1 minute',next_brief_at=NULL
           WHERE lead_bot_id=$1""",
        bot_id,
    )
    await database.execute(
        """INSERT INTO awareness_events(id,space_id,audience_user_id,source,kind,dedupe_key,occurred_at)
           SELECT gen_random_uuid(),space_id,audience_user_id,'test','signed_call',gen_random_uuid()::text,now()
           FROM person_initiative"""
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
    await _add_person(database, access.space_id, "owner")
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


async def test_signed_delivery_replays_are_atomic_for_started_and_filtered(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    vault = Vault([secrets.token_bytes(32)])
    service = Schedules(app_pool, DEFAULT, vault)

    async def create_call(*, filtered: bool) -> tuple[UUID, str, str]:
        created = await service.create(
            access,
            bot_id,
            BotScheduleBody(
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
                    deliveryIdHeader="x-delivery-id",
                    eventHeader="x-event-kind",
                ),
                eventFilter=RoutineEventFilter(contains=["never-match"]) if filtered else None,
            ),
        )
        assert created is not None and created.callPath and created.callSecret
        return created.id, created.callPath.rsplit("/", 1)[-1], created.callSecret

    started_id, started_key, started_secret = await create_call(filtered=False)

    async def started(body: bytes) -> bool:
        return await service.receive_call(
            started_key,
            None,
            body,
            {
                "x-signature": hmac.digest(started_secret.encode(), body, "sha256").hex(),
                "x-delivery-id": "same-delivery",
                "x-event-kind": "push",
            },
        )

    started_bodies = [f'{{"sequence":{index}}}'.encode() for index in range(6)]
    assert all(await asyncio.gather(*(started(body) for body in started_bodies)))
    started_rows = await database.fetch(
        "SELECT * FROM routine_deliveries WHERE schedule_id=$1", started_id
    )
    assert len(started_rows) == 1
    assert started_rows[0]["outcome"] == "started"
    assert started_rows[0]["delivery_id"] == "same-delivery"
    assert started_rows[0]["event_kind"] == "push"
    assert started_rows[0]["signed_body_hash"] in {
        hashlib.sha256(body).hexdigest() for body in started_bodies
    }
    assert started_rows[0]["repeat_count"] == 5
    assert started_rows[0]["last_repeated_at"] is not None

    filtered_id, filtered_key, filtered_secret = await create_call(filtered=True)
    filtered_body = b'{"action":"ignore"}'

    async def filtered(index: int) -> bool:
        return await service.receive_call(
            filtered_key,
            None,
            filtered_body,
            {
                "x-signature": hmac.digest(filtered_secret.encode(), filtered_body, "sha256").hex(),
                "x-delivery-id": f"filtered-{index}",
                "x-event-kind": "ignored",
            },
        )

    assert all(await asyncio.gather(*(filtered(index) for index in range(6))))
    filtered_rows = await database.fetch(
        "SELECT * FROM routine_deliveries WHERE schedule_id=$1", filtered_id
    )
    assert len(filtered_rows) == 1
    assert filtered_rows[0]["outcome"] == "filtered"
    assert filtered_rows[0]["signed_body_hash"] == hashlib.sha256(filtered_body).hexdigest()
    assert filtered_rows[0]["event_kind"] == "ignored"
    assert filtered_rows[0]["repeat_count"] == 5
    counters = await database.fetchrow(
        """SELECT calls_today,calls_started_today,calls_filtered_today,calls_repeated_today
           FROM bot_schedules WHERE id=$1""",
        filtered_id,
    )
    assert counters is not None
    assert tuple(counters) == (6, 0, 1, 5)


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
    # Quiet hours hold outreach, never a pass (InitiativeChecks.FindEligibleBot).
    stop = dispatcher.stop_before_inference
    assert await stop(access.space_id, bot_id, access.user_id) is None
    await database.execute(
        """UPDATE person_initiative SET quiet_hours='{"start":"00:00","end":"00:00","time_zone":"UTC"}',
           next_brief_at=now()-interval '1 minute',next_check_at=NULL WHERE lead_bot_id=$1""",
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
        """UPDATE person_initiative SET daily_budget='{"tokens":1}',
           kinds='{"morning_brief":true,"heads_up":true,"ready_draft":true}' WHERE lead_bot_id=$1""",
        bot_id,
    )
    assert await stop(access.space_id, bot_id, access.user_id) is None, "a routine is not counted"
    await database.execute("UPDATE runs SET trigger='initiative' WHERE id=$1", queued[1])
    assert await stop(access.space_id, bot_id, access.user_id) == "limit"


async def test_schedule_http_wire_defaults_roles_and_complete_lifecycle(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    member = await _add_person(database, access.space_id, "member")
    admin = await _add_person(database, access.space_id, "admin")
    owner = Identity(access.user_id, uuid4(), "stamp")
    base = f"/api/spaces/{access.space_id}"
    bot = f"{base}/bots/{bot_id}"
    time_body = {
        "cron": "0 9 * * 1-5",
        "timeZone": "UTC",
        "prompt": "Review the queue.",
        "threadMode": "new_thread",
        "enabled": True,
    }

    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(app_pool, owner)),
            base_url="https://owner.test",
        ) as owner_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(app_pool, member)),
            base_url="https://member.test",
        ) as member_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(app_pool, admin)),
            base_url="https://admin.test",
        ) as admin_client,
    ):
        defaults = await member_client.get(f"{bot}/initiative")
        assert defaults.status_code == 200
        assert defaults.json()["quietHours"] == {
            "start": "21:00",
            "end": "07:00",
            "timeZone": "UTC",
        }
        invalid = await member_client.put(f"{bot}/initiative", json={})
        assert invalid.status_code == 400
        assert invalid.json()["title"] == "Choose valid initiative settings."
        saved = await member_client.put(
            f"{bot}/initiative",
            json={
                "level": "draft",
                "sources": ["conversations", "notes"],
                "quietHours": {"start": "21:00", "end": "07:00", "timeZone": "UTC"},
                "briefTime": "08:00",
                "dailyBudget": {},
                "actAfterUntrusted": "ask",
                "mutedTopics": [],
                "kinds": {},
                "dreamApply": "review",
            },
        )
        assert saved.status_code == 200
        assert saved.json()["level"] == "draft"
        unpaused = await member_client.put(f"{bot}/initiative/pause", json={})
        assert unpaused.status_code == 200
        assert unpaused.json()["pausedUntil"] is None

        assert (await member_client.get(f"{base}/schedules/")).status_code == 403
        assert (await member_client.get(f"{bot}/schedules")).status_code == 404
        assert (await member_client.post(f"{bot}/schedules/check", json={})).status_code == 403
        assert (await member_client.get(f"{bot}/schedules/options")).status_code == 404
        assert (await member_client.get(f"{bot}/schedules/call-presets")).status_code == 404
        assert (
            await member_client.put(f"{base}/schedules/call-limit", json={"maxCallsPerDay": None})
        ).status_code == 404

        checked = await owner_client.post(f"{bot}/schedules/check", json={})
        assert checked.status_code == 200
        assert checked.json()["problem"]
        assert (await owner_client.get(f"{bot}/schedules/options")).status_code == 200
        presets = await owner_client.get(f"{bot}/schedules/call-presets")
        assert presets.status_code == 200
        assert [item["id"] for item in presets.json()] == ["standard_webhooks", "custom"]

        created = await owner_client.post(f"{bot}/schedules", json=time_body)
        assert created.status_code == 201
        time_id = UUID(created.json()["id"])
        assert created.headers["location"] == f"{bot}/schedules/{time_id}"
        assert created.json()["trigger"] == "time"

        listed = await owner_client.get(f"{bot}/schedules")
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()] == [str(time_id)]
        legacy = await owner_client.get(f"{base}/schedules/")
        assert legacy.status_code == 200
        assert [item["id"] for item in legacy.json()] == [str(time_id)]
        page = await owner_client.get(f"{base}/schedules/page")
        assert page.status_code == 200
        assert page.json()["next"] is None
        assert [item["id"] for item in page.json()["schedules"]] == [str(time_id)]
        mine = await owner_client.get(f"{base}/schedules/mine")
        assert mine.status_code == 200
        assert [item["id"] for item in mine.json()] == [str(time_id)]

        changed_body = {**time_body, "prompt": "Review the updated queue."}
        changed = await owner_client.put(f"{bot}/schedules/{time_id}", json=changed_body)
        assert changed.status_code == 200
        assert changed.json()["prompt"] == "Review the updated queue."
        trial = await owner_client.post(f"{bot}/schedules/{time_id}/run-once")
        assert trial.status_code == 202
        assert trial.headers["location"] == f"{base}/runs/{trial.json()['runId']}"
        turned_off = await owner_client.post(f"{base}/schedules/mine/{time_id}/turn-off")
        assert turned_off.status_code == 200
        assert turned_off.json()["enabled"] is False

        limited = await owner_client.put(f"{base}/schedules/call-limit", json={"maxCallsPerDay": 9})
        assert limited.status_code == 204
        call_body = {
            "cron": None,
            "timeZone": None,
            "prompt": "Read the payload.",
            "threadMode": "new_thread",
            "enabled": True,
            "trigger": "call",
        }
        call = await owner_client.post(f"{bot}/schedules", json=call_body)
        assert call.status_code == 201
        call_id = UUID(call.json()["id"])
        call_secret = call.json()["callSecret"]
        call_path = call.json()["callPath"]
        assert call_secret and call_path
        rejected = await owner_client.post(
            call_path,
            headers={"X-Drover-Secret": "wrong"},
            content=b'{"work":"reject"}',
        )
        assert rejected.status_code == 404
        assert rejected.content == b""
        accepted = await owner_client.post(
            call_path,
            headers={"X-Drover-Secret": call_secret},
            content=b'{"work":"accept"}',
        )
        assert accepted.status_code == 202
        assert accepted.content == b""

        stopped = await admin_client.put(
            f"{bot}/schedules/{call_id}/accepting-calls", json={"acceptingCalls": False}
        )
        assert stopped.status_code == 200
        assert stopped.json()["acceptingCalls"] is False
        denied_enable = await admin_client.put(
            f"{bot}/schedules/{call_id}/accepting-calls", json={"acceptingCalls": True}
        )
        assert denied_enable.status_code == 404
        enabled = await owner_client.put(
            f"{bot}/schedules/{call_id}/accepting-calls", json={"acceptingCalls": True}
        )
        assert enabled.status_code == 200
        assert enabled.json()["acceptingCalls"] is True
        denied_rotation = await admin_client.post(f"{bot}/schedules/{call_id}/call-secret")
        assert denied_rotation.status_code == 404
        rotated = await owner_client.post(f"{bot}/schedules/{call_id}/call-secret")
        assert rotated.status_code == 200
        assert rotated.json()["callSecret"]
        deliveries = await admin_client.get(f"{bot}/schedules/{call_id}/deliveries")
        assert deliveries.status_code == 200
        assert deliveries.json()["deliveries"][0]["outcome"] == "started"
        bad_cursor = await admin_client.get(
            f"{bot}/schedules/{call_id}/deliveries",
            params={"before": datetime.now(UTC).isoformat()},
        )
        assert bad_cursor.status_code == 400
        assert bad_cursor.json()["title"] == "The delivery cursor needs both a time and an id."
        wrong_kind = await owner_client.post(f"{bot}/schedules/{time_id}/call-secret")
        assert wrong_kind.status_code == 409
        assert wrong_kind.json()["title"] == "Only a routine started by a call has a secret."
        changed_by_admin = await admin_client.put(
            f"{bot}/schedules/{time_id}",
            json={**changed_body, "cron": "30 9 * * 1-5", "enabled": False},
        )
        assert changed_by_admin.status_code == 400
        assert changed_by_admin.json()["title"].startswith(
            "Only the person who made this schedule can change"
        )

        removed = await admin_client.delete(f"{bot}/schedules/{time_id}")
        assert removed.status_code == 204
        assert (await owner_client.delete(f"{bot}/schedules/{call_id}")).status_code == 204


async def test_schedule_page_uses_stable_id_cursor_and_run_once_reports_paused_bot(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    many = Policy.resolve("self_hosted", {"MaxSchedulesPerBot": "40", "MaxSchedulesPerSpace": "40"})
    service = Schedules(app_pool, many)
    ids: list[UUID] = []
    for index in range(31):
        schedule = await service.create(
            access,
            bot_id,
            BotScheduleBody(
                cron=f"{index % 60} {index % 24} * * *",
                timeZone="UTC",
                prompt=f"Routine {index}.",
                threadMode="new_thread",
                enabled=False,
            ),
        )
        assert schedule is not None
        ids.append(schedule.id)
    owner = Identity(access.user_id, uuid4(), "stamp")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(app_pool, owner)),
        base_url="https://owner.test",
    ) as client:
        first = await client.get(f"/api/spaces/{access.space_id}/schedules/page")
        assert first.status_code == 200
        assert [UUID(item["id"]) for item in first.json()["schedules"]] == sorted(ids)[:30]
        assert UUID(first.json()["next"]) == sorted(ids)[29]
        second = await client.get(
            f"/api/spaces/{access.space_id}/schedules/page",
            params={"after": first.json()["next"]},
        )
        assert [UUID(item["id"]) for item in second.json()["schedules"]] == sorted(ids)[30:]
        assert second.json()["next"] is None

        await database.execute("UPDATE bots SET status='paused' WHERE id=$1", bot_id)
        trial = await client.post(
            f"/api/spaces/{access.space_id}/bots/{bot_id}/schedules/{ids[0]}/run-once"
        )
        assert trial.status_code == 409
        assert (
            trial.json()["title"]
            == "Planner is paused, so its routines do not run. Resume it first."
        )


async def test_delivery_log_pause_and_space_cap_stay_on_loopback_http(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot_id = await _seed(database)
    member = await _add_person(database, access.space_id, "member")
    admin = await _add_person(database, access.space_id, "admin")
    owner = Identity(access.user_id, uuid4(), "stamp")
    base = f"/api/spaces/{access.space_id}"
    bot = f"{base}/bots/{bot_id}"
    secret_marker = secrets.token_hex(16)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])

    owner_app = _app(app_pool, owner)
    config = uvicorn.Config(owner_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    serve = asyncio.create_task(server.serve())
    try:
        for _ in range(50):
            if server.started:
                break
            await asyncio.sleep(0.05)
        assert server.started
        async with (
            httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as owner_client,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=_app(app_pool, member)),
                base_url="https://member.test",
            ) as member_client,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=_app(app_pool, admin)),
                base_url="https://admin.test",
            ) as admin_client,
        ):
            assert (
                await member_client.put(f"{base}/schedules/call-limit", json={"maxCallsPerDay": 9})
            ).status_code == 404
            limited = await owner_client.put(
                f"{base}/schedules/call-limit", json={"maxCallsPerDay": 9}
            )
            assert limited.status_code == 204
            assert limited.content == b""
            options = await owner_client.get(f"{bot}/schedules/options")
            assert options.status_code == 200
            assert options.json()["callsADayCap"] == 500

            created = await owner_client.post(
                f"{bot}/schedules",
                json={
                    "cron": None,
                    "timeZone": None,
                    "prompt": "Read the payload.",
                    "threadMode": "new_thread",
                    "enabled": True,
                    "trigger": "call",
                    "maxCallsPerDay": 4,
                },
            )
            assert created.status_code == 201
            call_id = UUID(created.json()["id"])
            call_secret = created.json()["callSecret"]
            call_path = created.json()["callPath"]
            assert call_secret and call_path
            listed = await owner_client.get(f"{bot}/schedules")
            row = next(item for item in listed.json() if item["id"] == str(call_id))
            assert row["maxCallsPerDay"] == 4
            assert row["callsADayCap"] == 4
            assert row["callSecret"] is None

            accepted = await owner_client.post(
                call_path,
                headers={"X-Drover-Secret": call_secret},
                content=f'{{"secret":"{secret_marker}"}}'.encode(),
            )
            assert accepted.status_code == 202

            page = await owner_client.get(f"{bot}/schedules/{call_id}/deliveries")
            assert page.status_code == 200
            body = page.json()
            assert body["retentionDays"] == 7
            assert body["next"] is None
            assert len(body["deliveries"]) == 1
            delivery = body["deliveries"][0]
            assert delivery["outcome"] == "started"
            assert delivery["bodyBytes"] > 0
            dumped = page.text
            assert secret_marker not in dumped
            assert call_secret not in dumped
            assert call_path not in dumped
            assert "body" not in delivery
            assert "callSecret" not in delivery
            assert "callPath" not in delivery

            for index in range(30):
                await database.execute(
                    """INSERT INTO routine_deliveries(
                           id,space_id,schedule_id,received_at,event_kind,delivery_id,outcome,
                           reason,body_bytes,run_id,repeat_count)
                       VALUES($1,$2,$3,now() - ($4 * interval '1 second'),'push',$5,'filtered',
                              NULL,8,NULL,0)""",
                    uuid4(),
                    access.space_id,
                    call_id,
                    index + 1,
                    f"page-{index}",
                )
            first = await owner_client.get(f"{bot}/schedules/{call_id}/deliveries")
            assert first.status_code == 200
            assert len(first.json()["deliveries"]) == 30
            cursor = first.json()["next"]
            assert cursor is not None
            second = await owner_client.get(
                f"{bot}/schedules/{call_id}/deliveries",
                params={"before": cursor["receivedAt"], "beforeId": cursor["id"]},
            )
            assert second.status_code == 200
            assert len(second.json()["deliveries"]) == 1
            assert second.json()["next"] is None
            half = await owner_client.get(
                f"{bot}/schedules/{call_id}/deliveries",
                params={"before": cursor["receivedAt"]},
            )
            assert half.status_code == 400

            stopped = await admin_client.put(
                f"{bot}/schedules/{call_id}/accepting-calls", json={"acceptingCalls": False}
            )
            assert stopped.status_code == 200
            assert stopped.json()["acceptingCalls"] is False
            assert stopped.json()["callSecret"] is None
            denied = await admin_client.put(
                f"{bot}/schedules/{call_id}/accepting-calls", json={"acceptingCalls": True}
            )
            assert denied.status_code == 404
            resumed = await owner_client.put(
                f"{bot}/schedules/{call_id}/accepting-calls", json={"acceptingCalls": True}
            )
            assert resumed.status_code == 200
            assert resumed.json()["acceptingCalls"] is True

            reset = await owner_client.put(
                f"{base}/schedules/call-limit", json={"maxCallsPerDay": None}
            )
            assert reset.status_code == 204
            cleared = await owner_client.put(
                f"{bot}/schedules/{call_id}",
                json={
                    "cron": None,
                    "timeZone": None,
                    "prompt": "Read the payload.",
                    "threadMode": "new_thread",
                    "enabled": True,
                    "trigger": "call",
                    "clearMaxCallsPerDay": True,
                },
            )
            assert cleared.status_code == 200
            assert cleared.json()["maxCallsPerDay"] is None
            assert cleared.json()["callsADayCap"] == 500
            assert (
                await member_client.get(f"{bot}/schedules/{call_id}/deliveries")
            ).status_code == 404
            assert (
                await member_client.put(
                    f"{bot}/schedules/{call_id}/accepting-calls", json={"acceptingCalls": False}
                )
            ).status_code == 404
    finally:
        server.should_exit = True
        await serve
