"""What a person's bots do on their own has a daily limit, and the settings say what was used (#2090)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, time, timedelta, tzinfo
from decimal import Decimal
from typing import Any, Self
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from fixed_authentication import FixedAuthentication
from test_initiative_outreach import _say
from test_run_shaping_postgres import _world
from test_schedules_postgres import _seed

from drover.accounts.credentials import Identity
from drover.data import DatabasePool
from drover.models.connections import costs_nothing
from drover.policy import DEFAULT, Policy
from drover.runs.usage import usage_routes
from drover.schedules.contracts import (
    DailyBudgetBody,
    InitiativeKindsBody,
    PersonInitiativeResponse,
    QuietHoursBody,
    SetInitiativeLeadRequest,
    UpdateInitiativeRequest,
)
from drover.schedules.dispatch import InitiativeDispatcher
from drover.schedules.service import Access, Initiative, ScheduleProblem
from drover.worker.execute import Runner
from drover.worker.ledger import Claim
from drover.worker.runtime import Runtime

type Person = tuple[Access, UUID]
NEW_YORK = ZoneInfo("America/New_York")


@pytest.fixture
async def person(database: asyncpg.Connection[Any]) -> Person:
    """Someone whose lead is due for a check, and who never opened the settings."""
    access, bot = await _seed(database)
    await _enable(database, access, bot)
    return access, bot


async def _enable(database: asyncpg.Connection[Any], access: Access, bot: UUID) -> None:
    await _say(database, access.space_id, bot, access.user_id, "Hello.")
    await database.execute(
        """INSERT INTO person_initiative(space_id,audience_user_id,lead_bot_id,quiet_hours,
             zone_known,introduced_at)
           VALUES($1,$2,$3,'{"start":"00:00","end":"00:00","time_zone":"America/New_York"}',
             true,now())""",
        access.space_id,
        access.user_id,
        bot,
    )


async def _run(
    database: asyncpg.Connection[Any],
    person: Person,
    trigger: str,
    parent: UUID | None = None,
) -> UUID:
    access, bot = person
    thread, run = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,title)
           VALUES($1,$2,$3,$4,$3,'delegation','Sample')""",
        thread,
        access.space_id,
        access.user_id,
        bot,
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,parent_run_id,
             root_run_id,depth,status,tainted,attempt,last_event_seq)
           VALUES($1::uuid,$2,$3,$4,$5,$6,$7::uuid,coalesce($7::uuid,$1::uuid),0,'completed',false,0,0)""",
        run,
        access.space_id,
        thread,
        bot,
        access.user_id,
        trigger,
        parent,
    )
    return run


async def _used(
    database: asyncpg.Connection[Any],
    person: Person,
    run: UUID,
    cost: str | None,
    *,
    at: datetime | None = None,
    connection: UUID | None = None,
    currency: str = "USD",
) -> None:
    access, bot = person
    await database.execute(
        """INSERT INTO usage_records(id,space_id,run_id,root_run_id,bot_id,model_connection_id,model,
             input_tokens,output_tokens,cached_tokens,cost,currency,principal_user_id,created_at)
           SELECT $1,$2,r.id,r.root_run_id,$3,
             coalesce($4,(SELECT id FROM model_connections WHERE space_id=$2 LIMIT 1)),
             'test',100,20,0,$5,$9,$6,$7 FROM runs r WHERE r.id=$8""",
        uuid4(),
        access.space_id,
        bot,
        connection,
        None if cost is None else Decimal(cost),
        access.user_id,
        at or datetime.now(UTC),
        run,
        currency,
    )


async def _connection(
    database: asyncpg.Connection[Any], person: Person, kind: str, address: str | None = None
) -> UUID:
    found = uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,base_url,auth_kind,credential_scope,status)
           VALUES($1,$2,$3::text,$3::text,$4,'api_key','space','ready')""",
        found,
        person[0].space_id,
        kind,
        address,
    )
    return found


async def _pass_starts(
    database: asyncpg.Connection[Any], pool: DatabasePool, policy: Policy = DEFAULT
) -> bool:
    """Whether something that happened starts a planning pass now."""
    await database.execute("DELETE FROM awareness_events")
    await database.execute(
        """INSERT INTO awareness_events(id,space_id,audience_user_id,source,kind,dedupe_key,occurred_at)
           SELECT gen_random_uuid(),space_id,audience_user_id,'test','signed_call',gen_random_uuid()::text,now()
           FROM person_initiative"""
    )
    await database.execute(
        "UPDATE person_initiative SET next_check_at=now()-interval '1 minute',events_seen_at=now()"
    )
    return await InitiativeDispatcher(pool, policy).run_due() == 1


async def _settings(
    pool: DatabasePool, person: Person, policy: Policy = DEFAULT
) -> PersonInitiativeResponse:
    return await Initiative(pool, policy).get_person(person[0], "UTC")


def _choice(cost: str | None = None, tokens: int | None = None) -> UpdateInitiativeRequest:
    return UpdateInitiativeRequest(
        level="draft",
        sources=["conversations"],
        quietHours=QuietHoursBody(start="00:00", end="00:00", timeZone="America/New_York"),
        briefTime="08:00",
        dailyBudget=DailyBudgetBody(cost=None if cost is None else Decimal(cost), tokens=tokens),
        actAfterUntrusted="ask",
        mutedTopics=[],
        kinds=InitiativeKindsBody(),
        dreamApply="review",
    )


# --- what counts ----------------------------------------------------------------------------------


async def test_chat_and_routines_do_not_use_up_the_limit(
    person: Person, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    for trigger in ("message", "schedule"):
        run = await _run(database, person, trigger)
        await _used(database, person, run, "20")
        await _used(database, person, run, None)
    found = await _settings(app_pool, person)
    assert found.dailyBudget.cost == 5 and found.dailyBudget.tokens is None
    assert found.spend.cost == 0 and found.spend.inputTokens == 0
    assert not found.budgetSpent and found.budgetResetsAt is None
    assert await _pass_starts(database, app_pool)


async def test_a_pass_and_the_runs_it_started_use_up_the_limit_until_midnight(
    person: Person, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    root = await _run(database, person, "initiative")
    child = await _run(database, person, "delegation", root)
    today = datetime.combine(datetime.now(NEW_YORK).date(), time.min, NEW_YORK)
    # A second before midnight where the person is, which is hours into the day in UTC.
    await _used(database, person, root, "4", at=today - timedelta(seconds=1))
    await _used(database, person, root, "3", at=today, currency="usd")
    await _used(database, person, child, "1.99", at=today)
    found = await _settings(app_pool, person)
    assert found.spend.cost == Decimal("4.99") and not found.budgetSpent
    assert (found.spend.inputTokens, found.spend.outputTokens) == (200, 40)

    await _used(database, person, child, "0.01", at=today)
    found = await _settings(app_pool, person)
    assert found.budgetSpent and not found.spend.hasUnpricedCalls
    tomorrow = datetime.combine(today.date() + timedelta(days=1), time.min, NEW_YORK)
    assert found.budgetResetsAt == tomorrow
    messages = await database.fetchval("SELECT count(*) FROM messages")
    assert not await _pass_starts(database, app_pool)
    assert await database.fetchval("SELECT count(*) FROM messages") == messages, "nothing is said"

    later = InitiativeDispatcher(app_pool, clock=lambda: tomorrow.astimezone(UTC))
    access, bot = person
    assert await later.stop_before_inference(access.space_id, bot, access.user_id) is None


async def test_a_reached_limit_stops_the_work_a_pass_gave_to_another_bot(
    person: Person, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, _ = person
    stop = InitiativeDispatcher(app_pool).stop_before_inference
    assert await stop(access.space_id, None, access.user_id) is None
    await _used(database, person, await _run(database, person, "initiative"), "5")
    assert await stop(access.space_id, None, access.user_id) == "limit"


@pytest.mark.parametrize(
    ("kind", "address", "free"),
    [
        ("anthropic_signin", None, True),
        ("copilot_signin", None, True),
        ("openrouter_signin", None, False),
        ("poe_signin", None, False),
        ("openai", None, False),
        ("openai_compatible", "http://192.168.1.20:11434/v1", True),
        ("openai_compatible", "http://[fd00::1]:8080/v1", True),
        ("openai_compatible", "http://ollama:11434/v1", True),
        ("openai_compatible", "http://models.home.arpa/v1", True),
        ("openai_compatible", "https://models.example.com/v1", False),
        ("openai_compatible", "https://8.8.8.8/v1", False),
        ("openai_compatible", "https://local.example.com/v1", False),
        (None, None, False),
        ("openai_compatible", "not an address", False),
    ],
)
def test_a_call_without_a_price_is_free_only_through_a_plan_or_at_home(
    kind: str | None, address: str | None, free: bool
) -> None:
    assert costs_nothing(kind, address) is free


async def test_calls_through_a_plan_count_as_nothing(
    person: Person, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    plan = await _connection(database, person, "anthropic_signin")
    home = await _connection(database, person, "openai_compatible", "http://10.0.0.4:8000/v1")
    root = await _run(database, person, "initiative")
    for connection in (plan, home):
        await _used(database, person, root, None, connection=connection, currency="EUR")
    await _used(database, person, root, "0", currency="JPY")
    found = await _settings(app_pool, person)
    assert found.spend.cost == 0 and found.spend.hasZeroCostCalls
    assert found.spend.costByCurrency is None
    assert not found.spend.hasUnpricedCalls and not found.budgetSpent
    assert await _pass_starts(database, app_pool)


async def test_a_paid_call_without_a_price_uses_up_a_cost_limit_but_not_a_token_limit(
    person: Person, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    root = await _run(database, person, "initiative")
    await _used(database, person, root, None, currency="EUR")
    found = await _settings(app_pool, person)
    assert found.budgetSpent and found.spend.hasUnpricedCalls and not found.spend.hasZeroCostCalls
    assert found.spend.costByCurrency is None
    assert not await _pass_starts(database, app_pool)

    service = Initiative(app_pool, DEFAULT)
    assert not (await service.set_person(person[0], _choice(tokens=121))).budgetSpent
    assert (await service.set_person(person[0], _choice(tokens=120))).budgetSpent
    assert not (await service.set_person(person[0], _choice())).budgetSpent


@pytest.mark.parametrize(
    ("charges", "subtotal", "breakdown", "stop"),
    [
        ({"EUR": "1"}, ("EUR", "1"), None, None),
        ({"eur": "4", "EUR": "0.99", "USD": "0"}, ("EUR", "4.99"), None, None),
        ({"EUR": "5.00"}, ("EUR", "5.00"), None, "limit"),
        ({"USD": "4.99"}, ("USD", "4.99"), None, None),
        ({"USD": "5.00"}, ("USD", "5.00"), None, "limit"),
        ({"USD": "2", "EUR": "1"}, ("USD", "2"), {"EUR": 1, "USD": 2}, "currency_mismatch"),
        ({"GBP": "4", "EUR": "2"}, ("EUR", "2"), {"EUR": 2, "GBP": 4}, "currency_mismatch"),
    ],
    ids=["eur-one", "eur-below", "eur-at", "usd-below", "usd-at", "mixed-usd", "mixed-no-usd"],
)
async def test_daily_cost_limit_uses_the_charged_currency(
    person: Person,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    charges: dict[str, str],
    subtotal: tuple[str, str],
    breakdown: dict[str, int] | None,
    stop: str | None,
) -> None:
    access, bot = person
    root = await _run(database, person, "initiative")
    child = await _run(database, person, "delegation", root)
    for currency, cost in charges.items():
        await _used(database, person, child, cost, currency=currency)
    plan = await _connection(database, person, "anthropic_signin")
    await _used(database, person, root, None, connection=plan, currency="JPY")

    found = await _settings(app_pool, person)
    assert found.dailyBudget.cost == 5
    assert (found.spend.currency, found.spend.cost) == (subtotal[0], Decimal(subtotal[1]))
    assert found.spend.costByCurrency == breakdown
    assert found.spend.hasZeroCostCalls and not found.spend.hasUnpricedCalls
    assert found.budgetStopReason == stop
    assert found.budgetSpent is (stop is not None)
    assert await _pass_starts(database, app_pool) is (stop is None)

    gate = InitiativeDispatcher(app_pool).stop_before_inference
    assert await gate(access.space_id, bot, access.user_id) == stop
    assert await gate(access.space_id, None, access.user_id) == stop


@pytest.mark.parametrize(
    ("tokens", "maximum", "unpriced", "stop"),
    [
        (None, False, False, None),
        (241, False, False, None),
        (240, False, False, "limit"),
        (241, True, False, "currency_mismatch"),
        (240, True, False, "limit"),
        (None, True, True, "limit"),
    ],
    ids=[
        "unlimited",
        "tokens-available",
        "tokens-spent",
        "effective-cost",
        "token-first",
        "unpriced-first",
    ],
)
async def test_mixed_spend_only_pauses_when_a_cost_comparison_is_required(
    person: Person,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    tokens: int | None,
    maximum: bool,
    unpriced: bool,
    stop: str | None,
) -> None:
    access, _ = person
    root = await _run(database, person, "initiative")
    await _used(database, person, root, "2")
    await _used(database, person, root, "3", currency="JPY")
    if unpriced:
        await _used(database, person, root, None, currency="GBP")
    await Initiative(app_pool, DEFAULT).set_person(access, _choice(tokens=tokens))
    policy = (
        Policy.resolve(overrides={"MaxInitiativeDailyCostCents": "500"}) if maximum else DEFAULT
    )

    found = await _settings(app_pool, person, policy)
    assert (found.spend.currency, found.spend.cost) == ("USD", Decimal(2))
    assert found.spend.costByCurrency == {"JPY": Decimal(3), "USD": Decimal(2)}
    assert found.spend.hasUnpricedCalls is unpriced
    calls = 3 if unpriced else 2
    assert (found.spend.inputTokens, found.spend.outputTokens) == (100 * calls, 20 * calls)
    assert found.budgetStopReason == stop and found.budgetSpent is (stop is not None)
    assert await _pass_starts(database, app_pool, policy) is (stop is None)
    gate = InitiativeDispatcher(app_pool, policy).stop_before_inference
    assert await gate(access.space_id, None, access.user_id) == stop


@pytest.mark.parametrize(
    ("midnight", "hours"),
    [
        (datetime(2026, 3, 8, 5, tzinfo=UTC), 23),
        (datetime(2026, 11, 1, 4, tzinfo=UTC), 25),
    ],
    ids=["spring-forward", "fall-back"],
)
async def test_currency_mismatch_resets_at_local_midnight_across_dst(
    person: Person,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    midnight: datetime,
    hours: int,
) -> None:
    from drover.schedules import service

    access, _ = person
    root = await _run(database, person, "initiative")
    child = await _run(database, person, "delegation", root)
    await _used(database, person, root, "2", at=midnight)
    await _used(database, person, child, "3", at=midnight + timedelta(hours=1), currency="EUR")
    reset = midnight + timedelta(hours=hours)
    now = reset - timedelta(seconds=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> Self:
            return cls.fromtimestamp(now.timestamp(), tz)

    monkeypatch.setattr(service, "datetime", Clock)
    gate = InitiativeDispatcher(app_pool, clock=lambda: now).stop_before_inference
    found = await _settings(app_pool, person)
    assert found.budgetStopReason == "currency_mismatch" and found.budgetResetsAt == reset
    assert await gate(access.space_id, None, access.user_id) == "currency_mismatch"
    now = reset
    found = await _settings(app_pool, person)
    assert found.budgetStopReason is None and found.budgetResetsAt is None
    assert found.spend.cost == 0 and found.spend.costByCurrency is None
    assert await gate(access.space_id, None, access.user_id) is None


@pytest.mark.parametrize(
    ("usage", "choice", "subtotal", "breakdown", "reason"),
    [
        pytest.param([("USD", "4.99")], None, ("USD", 4.99), None, None, id="usd-below"),
        pytest.param([("USD", "5.00")], None, ("USD", 5), None, "budget_exceeded", id="usd-at"),
        pytest.param([("EUR", "4.99")], None, ("EUR", 4.99), None, None, id="eur-below"),
        pytest.param([("EUR", "5.00")], None, ("EUR", 5), None, "budget_exceeded", id="eur-at"),
        pytest.param(
            [("USD", "2"), ("EUR", "1")],
            None,
            ("USD", 2),
            {"EUR": 1, "USD": 2},
            "initiative_currency_mismatch",
            id="mixed-below",
        ),
        pytest.param(
            [("USD", "2"), ("EUR", "1")],
            _choice(),
            ("USD", 2),
            {"EUR": 1, "USD": 2},
            None,
            id="mixed-unlimited",
        ),
        pytest.param(
            [("EUR", None)], None, ("USD", 0), None, "budget_exceeded", id="unknown-price"
        ),
        pytest.param([("EUR", "0")], None, ("EUR", 0), None, None, id="zero-foreign"),
    ],
)
async def test_descendant_budget_gate_before_recording_provider(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    usage: list[tuple[str, str | None]],
    choice: UpdateInitiativeRequest | None,
    subtotal: tuple[str, float],
    breakdown: dict[str, int] | None,
    reason: str | None,
) -> None:
    async with _world(database, app_pool) as world:
        user = await database.fetchval(
            "SELECT user_id FROM memberships WHERE space_id=$1", world.space
        )
        access, bot = Access(world.space, user, "owner"), UUID(world.bot)
        person = (access, bot)
        await _enable(database, access, bot)
        if choice is not None:
            await Initiative(app_pool, DEFAULT).set_person(access, choice)

        paid = await _connection(database, person, "openai")
        root = await _run(database, person, "initiative")
        # The daily budget spans initiative trees. Keep the child's tree in one currency.
        for currency, cost in usage:
            run = root if currency == usage[0][0] else await _run(database, person, "initiative")
            await _used(database, person, run, cost, connection=paid, currency=currency)
        # Keep the token boundary exact in the token-choice cases.
        if choice is None:
            included = await _connection(database, person, "anthropic_signin")
            await _used(database, person, root, None, connection=included, currency="EUR")
        made = await world.client.post(
            f"{world.prefix}/bots/{bot}/threads", json={"title": "Descendant"}
        )
        assert made.status_code == 201, made.text
        thread = UUID(made.json()["id"])
        sent = await world.client.post(
            f"{world.prefix}/threads/{thread}/messages", json={"text": "Work"}
        )
        assert sent.status_code == 202, sent.text
        child = UUID(sent.headers["location"].rsplit("/", 1)[1])
        await database.execute(
            """UPDATE runs SET status='running',attempt=1,lease_owner='test',
               lease_expires_at=now()+interval '1 minute' WHERE id IN ($1,$2)""",
            root,
            child,
        )
        await database.execute(
            """UPDATE runs SET trigger='delegation',root_run_id=$1,parent_run_id=$1,depth=1
               WHERE id=$2""",
            root,
            child,
        )

        for route in ("me/initiative", f"bots/{bot}/initiative"):
            settings = await world.client.get(f"{world.prefix}/{route}")
            assert settings.status_code == 200, settings.text
            body = settings.json()
            spend = body["spend"]
            assert (spend["currency"], spend["cost"]) == subtotal
            assert spend.get("costByCurrency") == breakdown
            assert ("costByCurrency" in spend) is (breakdown is not None)
            assert spend["hasUnpricedCalls"] is any(cost is None for _, cost in usage)
            assert spend["hasZeroCostCalls"] is (choice is None)
            assert body["budgetSpent"] is (reason is not None)
            assert (body["budgetResetsAt"] is not None) is (reason is not None)
            if reason is None:
                assert "budgetStopReason" not in body
            else:
                expected = "currency_mismatch" if reason.endswith("currency_mismatch") else "limit"
                assert body["budgetStopReason"] == expected

        claim = Claim(child, world.space, user, "test", 1, thread, bot, user, root)
        await Runner(app_pool, Runtime(app_pool, world.vault).execute).run(claim)
        row = await world.status(child)
        assert len(world.called) == (1 if reason is None else 0)
        if reason is None:
            assert row["status"] == "completed", row["error"]
        else:
            assert row["status"] == "failed"
            error = json.loads(row["error"])
            assert error["code"] == reason
            assert (
                await database.fetchval("SELECT status_reason FROM runs WHERE id=$1", child)
                == reason
            )
            if reason == "initiative_currency_mismatch":
                assert (
                    "multiple currencies" in error["message"]
                    and "local midnight" in error["message"]
                )


@pytest.mark.parametrize(
    ("root_currency", "child_currency"), [("USD", "USD"), ("EUR", "EUR"), ("USD", "EUR")]
)
async def test_the_amount_is_the_one_usage_reports_for_the_same_runs(
    person: Person,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    root_currency: str,
    child_currency: str,
) -> None:
    access, bot_id = person
    root = await _run(database, person, "initiative")
    child = await _run(database, person, "delegation", root)
    paid = await database.fetchval("SELECT model_connection_id FROM bots WHERE id=$1", bot_id)
    plan = await _connection(database, person, "openai_signin")
    await _used(database, person, root, "0.123456789", currency=root_currency, connection=paid)
    await _used(database, person, child, "1.5", currency=child_currency, connection=paid)
    await _used(database, person, child, None, connection=plan)
    app = FastAPI()
    identity = Identity(access.user_id, uuid4(), "stamp")
    app.include_router(usage_routes(FixedAuthentication(identity, app_pool), app_pool))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://usage.test"
    ) as client:
        answer = await client.get(
            f"/api/spaces/{access.space_id}/usage",
            params={"period": "today", "zone": "America/New_York"},
        )
    assert answer.status_code == 200, answer.text
    usage = answer.json()
    (bot,) = usage["crew"]
    total = bot["own"]
    spend = (await _settings(app_pool, person)).spend
    by_currency = {
        row["currency"]: Decimal(str(row["cost"]))
        for row in usage["usageByModel"]
        if row["cost"] is not None
    }
    if root_currency == child_currency:
        assert spend.costByCurrency is None
        assert spend.currency == usage["currency"] == root_currency
        assert spend.cost == Decimal(str(total["cost"])) == by_currency[root_currency]
    else:
        assert spend.costByCurrency == by_currency
        assert spend.cost == by_currency[spend.currency]
    assert (spend.inputTokens, spend.outputTokens) == (total["inputTokens"], total["outputTokens"])


async def test_another_member_has_a_limit_of_their_own(
    person: Person, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, _ = person
    other = uuid4()
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
             security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,'other','OTHER','other@limit.test','OTHER@LIMIT.TEST',true,'a','b',false,false,false,0)""",
        other,
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        access.space_id,
        other,
    )
    await _used(database, person, await _run(database, person, "initiative"), "7")
    theirs = await _settings(app_pool, (Access(access.space_id, other, "member"), person[1]))
    assert theirs.spend.cost == 0 and not theirs.budgetSpent


# --- what the limit is ----------------------------------------------------------------------------


async def test_no_limit_is_a_choice_the_default_never_replaces(
    person: Person, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    access, bot = person
    service = Initiative(app_pool, DEFAULT)
    saved = await service.set_person(access, _choice())
    assert (saved.dailyBudget.cost, saved.dailyBudget.tokens) == (None, None)
    moved = await service.lead(access, SetInitiativeLeadRequest(botId=bot))
    assert moved is not None and moved.dailyBudget.cost is None
    await _used(database, person, await _run(database, person, "initiative"), "50")
    found = await _settings(app_pool, person)
    assert found.spend.cost == 50 and not found.budgetSpent
    assert await _pass_starts(database, app_pool)


async def test_a_person_may_go_above_the_default(person: Person, app_pool: DatabasePool) -> None:
    saved = await Initiative(app_pool, DEFAULT).set_person(person[0], _choice("80"))
    assert saved.dailyBudget.cost == 80


@pytest.mark.parametrize(("cents", "cost"), [("250", Decimal("2.5")), ("No limit", None)])
async def test_an_operator_sets_the_default(
    person: Person, app_pool: DatabasePool, cents: str, cost: Decimal | None
) -> None:
    policy = Policy.resolve(overrides={"InitiativeDailyCostCents": cents})
    assert (await _settings(app_pool, person, policy)).dailyBudget.cost == cost


@pytest.mark.parametrize("where", ["server", "space"])
async def test_nobody_goes_above_a_highest_limit(
    person: Person, database: asyncpg.Connection[Any], app_pool: DatabasePool, where: str
) -> None:
    access, _ = person
    await Initiative(app_pool, DEFAULT).set_person(access, _choice())
    policy = DEFAULT
    if where == "server":
        policy = Policy.resolve(overrides={"MaxInitiativeDailyCostCents": "300"})
    else:
        await database.execute(
            """UPDATE spaces SET settings=settings||'{"max_initiative_daily_cost_cents":300}'"""
        )
    service = Initiative(app_pool, policy)
    assert (await _settings(app_pool, person, policy)).dailyBudget.cost == 3, "no limit is lowered"
    for refused in (_choice(), _choice("3.01")):
        with pytest.raises(
            ScheduleProblem, match=r"allowed here is 3\.00 in the price list's currency"
        ):
            await service.set_person(access, refused)
    assert (await service.set_person(access, _choice("3"))).dailyBudget.cost == 3

    # A limit in tokens is the person's to choose, and the highest cost still holds.
    assert (await service.set_person(access, _choice(tokens=10**9))).dailyBudget.cost is None
    await _used(database, person, await _run(database, person, "initiative"), "3")
    assert (await _settings(app_pool, person, policy)).budgetSpent
