"""A refused model call names its cause with the code the previous server gave it."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import AsyncIterator, Callable
from decimal import Decimal
from uuid import uuid4

import asyncpg
import pytest
from test_agents_postgres import _seed
from test_initiative_limit_postgres import _connection, _run, _used
from test_mcp_postgres import _seed_execution

from drover.agents import ToolCallRequest, ToolOutcome
from drover.agents.events import AgentEvent, RunFinished, UsageRecorded
from drover.data import DatabasePool
from drover.limits import RunLimit, Selection
from drover.policy import DEFAULT, Policy
from drover.providers.failures import ProviderError
from drover.schedules.service import Access
from drover.threads.service import _CAUSES
from drover.vault import Vault
from drover.worker.delegation import begin
from drover.worker.execute import Runner
from drover.worker.ledger import Claim
from drover.worker.meter import Meter, Refused
from drover.worker.runtime import require_sign_in


async def _meter(
    database: asyncpg.Connection[asyncpg.Record], pool: DatabasePool
) -> tuple[Meter, Claim]:
    world = await _seed(database)
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        world.space,
        world.user,
    )
    await database.execute(
        """UPDATE runs SET lease_owner='test',lease_expires_at=now()+interval '5 minutes'
           WHERE id=$1""",
        world.run,
    )
    connection = await database.fetchval(
        "SELECT model_connection_id FROM bots WHERE id=$1", world.bot
    )
    claim = Claim(
        world.run, world.space, world.user, "test", 1, world.thread, world.bot, world.user
    )
    return Meter(pool, claim, DEFAULT, Selection.create(connection, "scripted", {})), claim


async def _refusal(meter: Meter) -> Refused:
    with pytest.raises(RunLimit) as caught:
        await meter.before_inference()
    assert isinstance(caught.value, Refused)
    return caught.value


async def _limit(database: asyncpg.Connection[asyncpg.Record], claim: Claim, **limits: int) -> None:
    await database.execute(
        "UPDATE bots SET run_limits=$2::jsonb WHERE id=$1", claim.bot, json.dumps(limits)
    )


async def _usage(
    database: asyncpg.Connection[asyncpg.Record], claim: Claim, **usage: object
) -> None:
    await database.execute(
        "UPDATE runs SET usage=$2::jsonb WHERE id=$1", claim.run, json.dumps(usage)
    )


async def test_a_call_within_every_limit_is_counted(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    meter, claim = await _meter(database, app_pool)
    await meter.before_inference()
    assert (
        await database.fetchval("SELECT usage->>'model_calls' FROM runs WHERE id=$1", claim.run)
        == "1"
    )


async def test_meter_refreshes_budget_from_recorded_usage_before_each_call(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    meter, claim = await _meter(database, app_pool)
    await _limit(database, claim, max_steps=3, max_tokens=1500)
    await meter.before_inference()
    first = meter.budget
    assert first is not None and first.calls == 0 and not first.final
    await _usage(
        database, claim, model_calls=2, metered_calls=1, input_tokens=500, output_tokens=50
    )
    await meter.before_inference()
    last = meter.budget
    assert last is not None and last.final
    assert (last.calls, last.steps, last.tokens, last.token_limit, last.unmetered) == (
        2,
        3,
        550,
        1500,
        1,
    )
    assert (await _refusal(meter)).code == "step_limit"


async def test_the_step_and_token_limits_say_what_was_used_and_what_is_allowed(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    meter, claim = await _meter(database, app_pool)
    await _limit(database, claim, max_steps=2, max_tokens=1500)
    await _usage(database, claim, model_calls=2, metered_calls=2)
    steps = await _refusal(meter)
    assert (str(steps), steps.status_reason) == ("step_limit", "step_limit")
    assert steps.error == {
        "code": "step_limit",
        "message": "This work stopped after 2 model calls, the most it may make. "
        "The limit is in the bot's settings, under Limits.",
        "limit": {"kind": "model_calls", "used": 2, "cap": 2},
    }

    await _usage(
        database, claim, model_calls=1, metered_calls=1, input_tokens=1200, output_tokens=345
    )
    tokens = await _refusal(meter)
    assert (str(tokens), tokens.status_reason) == ("token_limit", "token_limit")
    assert tokens.error == {
        "code": "token_limit",
        "message": "This work stopped after it used 1,545 tokens. It may use 1,500. "
        "The limit is in the bot's settings, under Limits.",
        "limit": {"kind": "tokens", "used": 1545, "cap": 1500},
    }


async def test_calls_that_report_no_tokens_stop_with_the_unmetered_call_limit(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    meter, claim = await _meter(database, app_pool)
    cap = DEFAULT.limit("MaxUnmeteredModelCallsPerRun")
    await _usage(database, claim, model_calls=cap + 3, metered_calls=3)
    refused = await _refusal(meter)
    assert (str(refused), refused.status_reason) == ("unmetered_call_limit",) * 2
    assert refused.error == {
        "code": "unmetered_call_limit",
        "message": f"This work stopped after {cap} model calls that reported no token use. "
        "Set a model-call limit for the bot, or ask the operator to raise this one.",
        "limit": {"kind": "unmetered_model_calls", "used": cap, "cap": cap},
    }
    assert _CAUSES["unmetered_call_limit"] == "budget_reached"
    assert "unmetered_limit" not in _CAUSES


async def test_a_spent_tree_budget_stops_the_next_model_call(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    # Stricter than the reference, which asks only when work is handed over.
    meter, claim = await _meter(database, app_pool)
    cents = DEFAULT.limit("MaxDelegationTreeCostCents")
    await _usage(database, claim, model_calls=1, metered_calls=1, cost=(cents - 1) / 100)
    await meter.before_inference()

    await _usage(database, claim, model_calls=2, metered_calls=2, cost=cents / 100)
    refused = await _refusal(meter)
    assert (str(refused), refused.status_reason) == ("budget_exceeded",) * 2
    assert refused.limit == {"kind": "cost", "used": cents, "cap": cents}
    assert (
        await database.fetchval("SELECT usage->>'model_calls' FROM runs WHERE id=$1", claim.run)
        == "2"
    )


@pytest.mark.parametrize("child_cost", ["0.50", "0.60"])
async def test_tree_currency_mismatch_refuses_before_reserving_a_call(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool, child_cost: str
) -> None:
    meter, claim = await _meter(database, app_pool)
    person = (Access(claim.space, claim.user, "owner"), claim.bot)
    await database.execute(
        """UPDATE spaces SET settings=settings||'{"max_delegation_tree_cost_cents":100}'
           WHERE id=$1""",
        claim.space,
    )
    await _used(database, person, claim.run, "0.45")
    await _usage(database, claim, model_calls=1, metered_calls=1, input_tokens=100, cost=0.45)
    child = await _run(database, person, "delegation", claim.run)
    await _used(database, person, child, child_cost)
    await database.execute("UPDATE usage_records SET currency='EUR' WHERE run_id=$1", child)
    await database.execute(
        "UPDATE runs SET usage=jsonb_build_object('cost',$2::numeric) WHERE id=$1",
        child,
        Decimal(child_cost),
    )

    refused = await _refusal(meter)
    assert refused.status_reason == "budget_exceeded"
    assert refused.error == {
        "code": "budget_exceeded",
        "message": "This chain of tasks used models priced in more than one currency, "
        "so its cost cannot be checked against the limit.",
    }
    assert (
        await database.fetchval("SELECT usage->>'model_calls' FROM runs WHERE id=$1", claim.run)
        == "1"
    )
    await _limit(database, claim, max_tokens=100)
    assert (await _refusal(meter)).code == "token_limit"


async def test_tree_currency_within_one_run_only_blocks_a_capped_tree(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    meter, claim = await _meter(database, app_pool)
    async with claim.begin(app_pool) as work:
        run = await claim.lock(work)
        for step, currency in enumerate(("EUR", "USD"), start=1):
            selected = Selection.create(
                meter.selected.connection,
                meter.selected.model,
                {"currency": currency, "inputPerMillion": 500_000},
            )
            await Runner.record_model_usage(
                work, claim, run, selected, UsageRecorded(1, 0, 0, 0), step
            )
        await work.commit()

    assert (await _refusal(meter)).code == "budget_exceeded"
    unlimited = Policy.resolve(overrides={"MaxDelegationTreeCostCents": "No limit"})
    await Meter(app_pool, claim, unlimited, meter.selected).before_inference()


@pytest.mark.parametrize("currency", ["EUR", "usd"])
async def test_tree_currency_ignores_unpriced_and_included_calls(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool, currency: str
) -> None:
    meter, claim = await _meter(database, app_pool)
    person = (Access(claim.space, claim.user, "owner"), claim.bot)
    await _used(database, person, claim.run, "0.45")
    await database.execute(
        "UPDATE usage_records SET currency=$2 WHERE run_id=$1", claim.run, currency
    )
    if currency == "usd":
        await _used(database, person, claim.run, "0.10")
    await _usage(database, claim, cost=0.55 if currency == "usd" else 0.45)
    await _used(database, person, claim.run, None)
    plan = await _connection(database, person, "copilot_signin")
    await _used(database, person, claim.run, "0", connection=plan)
    await meter.before_inference()


@pytest.mark.parametrize(
    ("change", "code", "message"),
    [
        (
            "UPDATE bots SET status='paused'",
            "bot_unavailable",
            "This bot is paused or removed, so it cannot answer.",
        ),
        (
            "DELETE FROM memberships",
            "thread_not_visible",
            "The run's thread is no longer visible to the person it acts for.",
        ),
        (
            "UPDATE bots SET model='another'",
            "model_unavailable",
            "The bot's model connection is missing or this server has no adapter for it.",
        ),
    ],
)
async def test_a_run_that_may_no_longer_call_its_model_fails_with_the_reference_code(
    change: str,
    code: str,
    message: str,
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    meter, _ = await _meter(database, app_pool)
    await database.execute(change)
    refused = await _refusal(meter)
    assert str(refused) == code
    assert refused.status_reason is None, "a refusal is an error, not a reason"
    assert refused.error == {"code": code, "message": message}


async def test_a_planning_pass_stops_with_initiative_off_when_initiative_is_off(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    meter, claim = await _meter(database, app_pool)
    await database.execute("UPDATE runs SET trigger='initiative' WHERE id=$1", claim.run)
    refused = await _refusal(meter)
    assert str(refused) == "initiative_off" and refused.status_reason is None
    assert refused.error == {
        "code": "initiative_off",
        "message": "Initiative is off or paused for this person, so the planning pass did not run.",
    }


async def _handoff(
    database: asyncpg.Connection[asyncpg.Record], pool: DatabasePool
) -> tuple[Claim, ToolCallRequest]:
    seed = await _seed_execution(database, Vault([b"x" * 32]))
    await database.execute("UPDATE bots SET accepts_bot_requests=true WHERE id=$1", seed.bot)
    parent = Claim(
        seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user
    )
    child = uuid4()
    await database.execute(
        """INSERT INTO bots(id,parent_bot_id,space_id,name,handle,description_for_bots,instructions,
        model_connection_id,model,sandbox_policy,status,depth,created_by_user_id,accepts_bot_requests)
        SELECT $1,id,space_id,'Child','child','','',model_connection_id,model,'none','active',1,
        created_by_user_id,true FROM bots WHERE id=$2""",
        child,
        seed.bot,
    )
    return parent, ToolCallRequest(
        str(seed.run),
        "call",
        str(uuid4()),
        "delegate",
        {"task": "Find it", "bot_id": str(child)},
        True,
    )


async def _refused_handoff(
    pool: DatabasePool, parent: Claim, request: ToolCallRequest
) -> dict[str, object]:
    async with parent.begin(pool) as work:
        outcome = await begin(work, parent, DEFAULT, uuid4(), request)
    assert isinstance(outcome, ToolOutcome) and outcome.is_error
    assert isinstance(outcome.result, dict)
    return dict(outcome.result)


async def test_a_handoff_that_would_loop_is_refused_as_loop_detected(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    parent, request = await _handoff(database, app_pool)
    to_itself = ToolCallRequest(
        request.run_id,
        request.call_id,
        request.tool_id,
        "message_bot",
        {"task": "Find it", "bot_id": str(parent.bot)},
        True,
    )
    name = await database.fetchval("SELECT name FROM bots WHERE id=$1", parent.bot)
    assert await _refused_handoff(app_pool, parent, to_itself) == {
        "error": f"{name} is already working on this chain of tasks. "
        "Handing it this task would make a loop.",
        "reason": "loop_detected",
    }


async def test_a_handoff_over_a_budget_is_refused_as_budget_exceeded_with_which_budget(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    parent, request = await _handoff(database, app_pool)
    cents = DEFAULT.limit("MaxDelegationTreeCostCents")
    await database.execute(
        "UPDATE runs SET usage=$2::jsonb WHERE id=$1",
        parent.run,
        json.dumps({"cost": cents // 100}),
    )
    assert await _refused_handoff(app_pool, parent, request) == {
        "error": f"This chain of tasks has spent its budget: it cost {cents // 100}.00, "
        f"and MaxDelegationTreeCostCents is {cents}.",
        "reason": "budget_exceeded",
        "detail": "cost",
    }

    await database.execute("UPDATE runs SET usage='{}'::jsonb WHERE id=$1", parent.run)
    await database.execute(
        "UPDATE bots SET run_limits='{\"max_delegations\":0}'::jsonb WHERE id=$1", parent.bot
    )
    assert await _refused_handoff(app_pool, parent, request) == {
        "error": "This bot has handed work over as often as it may in one run: its limit is 0. "
        "Finish with what has come back.",
        "reason": "budget_exceeded",
        "detail": "handoffs",
        "used": 0,
        "cap": 0,
    }

    await database.execute("UPDATE runs SET is_bot_request=true WHERE id=$1", parent.run)
    assert await _refused_handoff(app_pool, parent, request) == {
        "error": "This conversation allows no further requests. "
        "Reply now with what you know and any blocker.",
        "reason": "advice_limit",
    }

    await database.execute(
        """UPDATE spaces SET settings=settings||'{"max_runs_per_delegation_tree":1}'::jsonb"""
    )
    assert await _refused_handoff(app_pool, parent, request) == {
        "error": "This chain of tasks has as many runs as it may have: "
        "MaxRunsPerDelegationTree is 1.",
        "reason": "budget_exceeded",
        "detail": "runs",
    }

    await database.execute(
        """UPDATE spaces SET settings=settings||'{"max_delegation_depth":0}'::jsonb"""
    )
    assert await _refused_handoff(app_pool, parent, request) == {
        "error": "This chain of tasks is as deep as it may go: MaxDelegationDepth is 0.",
        "reason": "budget_exceeded",
        "detail": "depth",
    }


async def _ended(
    database: asyncpg.Connection[asyncpg.Record], claim: Claim
) -> tuple[str, str | None, dict[str, object] | None, dict[str, object]]:
    """How the run ended: its row's status, reason and error, and its last event's data."""
    row = await database.fetchrow(
        "SELECT status,status_reason,error FROM runs WHERE id=$1", claim.run
    )
    event = await database.fetchrow(
        "SELECT type,data FROM run_events WHERE run_id=$1 ORDER BY seq DESC LIMIT 1", claim.run
    )
    assert row and event and event["type"] == "run." + row["status"]
    error = json.loads(row["error"]) if row["error"] else None
    return row["status"], row["status_reason"], error, json.loads(event["data"])


def _calls_the_model(meter: Meter) -> Callable[[Claim], AsyncIterator[AgentEvent]]:
    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        await meter.before_inference()
        yield RunFinished("completed")

    return execute


async def test_a_run_stopped_by_a_limit_keeps_the_limit_as_its_reason_and_its_error(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    meter, claim = await _meter(database, app_pool)
    await _limit(database, claim, max_steps=2)
    await _usage(database, claim, model_calls=2, metered_calls=2)
    await Runner(app_pool, _calls_the_model(meter)).run(claim)
    message = (
        "This work stopped after 2 model calls, the most it may make. "
        "The limit is in the bot's settings, under Limits."
    )
    status, reason, error, event = await _ended(database, claim)
    assert (status, reason) == ("failed", "step_limit")
    assert error == {
        "code": "step_limit",
        "message": message,
        "limit": {"kind": "model_calls", "used": 2, "cap": 2},
    }
    assert (event["status"], event["reason"]) == ("failed", "step_limit")
    assert event["error"] == {"kind": "step_limit", "message": message}


@pytest.mark.parametrize(
    ("change", "code", "message"),
    [
        (
            "UPDATE bots SET status='paused'",
            "bot_unavailable",
            "This bot is paused or removed, so it cannot answer.",
        ),
        (
            "DELETE FROM memberships",
            "thread_not_visible",
            "The run's thread is no longer visible to the person it acts for.",
        ),
        (
            "UPDATE bots SET model='another'",
            "model_unavailable",
            "The bot's model connection is missing or this server has no adapter for it.",
        ),
    ],
)
@pytest.mark.parametrize("moment", ["before the run starts", "before a model call"])
async def test_a_refused_run_fails_with_the_error_alone_and_no_status_reason(
    moment: str,
    change: str,
    code: str,
    message: str,
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    meter, claim = await _meter(database, app_pool)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        if moment == "before a model call":
            await database.execute(change)
        await meter.before_inference()
        yield RunFinished("completed")

    if moment == "before the run starts":
        await database.execute(change)
    await Runner(app_pool, execute).run(claim)
    status, reason, error, event = await _ended(database, claim)
    assert (status, reason) == ("failed", None), "a refusal is an error, not a reason"
    assert error == {"code": code, "message": message}
    assert (event["status"], event["reason"]) == ("failed", None)
    assert event["error"] == {"kind": code, "message": message}


async def test_a_run_that_fails_unexpectedly_is_internal_and_logged(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, claim = await _meter(database, app_pool)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        raise ValueError("a bug in this server")
        yield RunFinished("completed")

    with caplog.at_level(logging.ERROR):
        await Runner(app_pool, execute).run(claim)
    status, reason, error, event = await _ended(database, claim)
    assert (status, reason) == ("failed", None)
    assert error == {
        "code": "internal",
        "message": "The run failed unexpectedly. The server log has the details.",
    }
    assert event["error"] == {"kind": "internal", "message": error["message"]}
    assert "Run failed unexpectedly" in caplog.text


async def test_a_connection_that_cannot_be_set_up_keeps_its_own_sentence(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    _, claim = await _meter(database, app_pool)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        raise ProviderError("The Claude plan needs the Claude runner, and this server has none.")
        yield RunFinished("completed")

    await Runner(app_pool, execute).run(claim)
    status, reason, error, event = await _ended(database, claim)
    assert (status, reason) == ("failed", None)
    assert error == {
        "code": "model_unavailable",
        "message": "The Claude plan needs the Claude runner, and this server has none.",
    }
    assert event["error"] == {"kind": "model_unavailable", "message": error["message"]}


async def test_a_run_cancelled_at_a_model_call_ends_cancelled_without_an_error(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    meter, claim = await _meter(database, app_pool)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        await database.execute("UPDATE runs SET cancel_requested_at=now() WHERE id=$1", claim.run)
        await meter.before_inference()
        yield RunFinished("completed")

    await Runner(app_pool, execute).run(claim)
    status, reason, error, event = await _ended(database, claim)
    assert (status, reason, error) == ("cancelled", "cancelled_by_user", None)
    assert event["error"] is None


async def _sign_in(
    database: asyncpg.Connection[asyncpg.Record], claim: Claim, status: str, label: str | None
) -> None:
    connection = await database.fetchval(
        "SELECT model_connection_id FROM bots WHERE id=$1", claim.bot
    )
    secret = uuid4()
    await database.execute(
        """INSERT INTO secrets(id,space_id,audience_user_id,kind,ciphertext,created_by_user_id)
           VALUES($1,$2,$3,'oauth_tokens',$4,$3)""",
        secret,
        claim.space,
        claim.user,
        os.urandom(48),  # Never opened: the check reads the credential's state, not its tokens.
    )
    await database.execute(
        """INSERT INTO model_connection_credentials
           (id,space_id,audience_user_id,model_connection_id,secret_id,status,account_label)
           VALUES($1,$2,$3,$4,$5,$6,$7)
           ON CONFLICT (space_id,model_connection_id,audience_user_id)
           DO UPDATE SET status=excluded.status,account_label=excluded.account_label""",
        uuid4(),
        claim.space,
        claim.user,
        connection,
        secret,
        status,
        label,
    )


async def test_a_person_who_is_not_signed_in_or_whose_sign_in_ended_is_told_which(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    _, claim = await _meter(database, app_pool)
    connection = await database.fetchval(
        "SELECT model_connection_id FROM bots WHERE id=$1", claim.bot
    )

    async def refusal() -> Refused | None:
        async with claim.begin(app_pool) as work:
            try:
                await require_sign_in(work, claim, connection, "Scripted", "Bot")
            except Refused as refused:
                return refused
        return None

    required = {
        "code": "sign_in_required",
        "message": "Bot answers with Scripted, which each person signs in to with their own "
        "account. Sign in with yours to talk to it.",
    }
    never = await refusal()
    assert never and never.error == required and never.status_reason is None

    await _sign_in(database, claim, "needs_sign_in", None)
    signed_out = await refusal()
    assert signed_out and signed_out.error == required, "a row kept after a sign-out"

    await _sign_in(database, claim, "needs_sign_in", "sample@example.test")
    ended = await refusal()
    assert ended and ended.status_reason is None
    assert ended.error == {
        "code": "sign_in_ended",
        "message": "Your Scripted sign-in has ended. Sign in again to talk to Bot.",
    }

    await _sign_in(database, claim, "active", "sample@example.test")
    assert await refusal() is None

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        async with claim.begin(app_pool) as work:
            await require_sign_in(work, claim, connection, "Scripted", "Bot")
        yield RunFinished("completed")

    await _sign_in(database, claim, "needs_sign_in", "sample@example.test")
    await Runner(app_pool, execute).run(claim)
    status, reason, error, event = await _ended(database, claim)
    assert (status, reason) == ("failed", None)
    assert error == ended.error
    assert event["error"] == {"kind": "sign_in_ended", "message": ended.error["message"]}
