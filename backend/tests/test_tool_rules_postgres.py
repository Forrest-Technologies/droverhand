"""Rules on tool calls and their results, as the reference engine applies them.

Ported from RunGovernor.RuleOnCall (before a call: the rule is written to the run's log with the
call's id, then a block refuses the call with the sentence that names the rule, and a stop ends
the run by the rule) and RunGovernor.RuleOnResult (after a call: RunRules.Check writes the rule,
a redaction leaves the result without what matched, and a block or a stop withholds the result
from the model; a stop also ends the run). RunSession.EndByRule cancels the run: the call the gate
refused never started, so no tool.completed is written for it (RunSession.CloseOpenWork closes only
started calls), and the model is not called again.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_event_parity_runs_postgres import _calls, _log, _then_done
from test_run_shaping_postgres import _world

from drover.agents.history import _tool_call_id
from drover.data import DatabasePool
from drover.decisions.client import Client, DecisionAnswer


async def _rule(
    world: Any,
    name: str,
    checkpoint: str,
    effect: str,
    conditions: Sequence[Mapping[str, object]],
) -> UUID:
    rule = uuid4()
    await world.database.execute(
        """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,
             conditions)
           VALUES($1,$2,$3,$4,true,0,$5,$6,$7::jsonb)""",
        rule,
        world.space,
        UUID(world.bot),
        name,
        checkpoint,
        effect,
        json.dumps(conditions),
    )
    return rule


_CLOCK = [{"kind": "tool_is", "tools": ["time.now"]}]


def _fired(log: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    return [data for kind, data in log if kind == "rule.fired"]


def _around_tools(log: list[tuple[str, dict[str, Any]]]) -> list[str]:
    return [kind for kind, _ in log if kind.startswith(("tool.", "rule.", "run.f", "run.c"))]


async def _clock_run(world: Any, arguments: dict[str, object] | None = None) -> tuple[UUID, str]:
    world.reply[0] = _then_done(_calls(("c1", "time_now", arguments or {})))
    thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()["id"]
    run = await world.run(thread, "What time is it?")
    return run, str(_tool_call_id(run, "c1"))


async def _failed_by(database: asyncpg.Connection, run: UUID, message: str) -> None:
    row = await database.fetchrow("SELECT status,status_reason,error FROM runs WHERE id=$1", run)
    assert row is not None
    assert (row["status"], row["status_reason"]) == ("failed", "stopped_by_rule")
    assert json.loads(row["error"]) == {"code": "stopped_by_rule", "message": message}


async def test_a_rule_that_blocks_a_call_refuses_it_with_a_sentence_that_names_the_rule(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunGovernor.RuleOnCall: the rule is recorded with the call's id (RunRules.Record), then the
    call is refused with "The rule "X" does not allow this: why." and the run goes on."""
    async with _world(database, app_pool) as world:
        rule = await _rule(world, "No clocks", "before_tool", "block", _CLOCK)
        run, call = await _clock_run(world)

        log = await _log(database, run)
        [fired] = _fired(log)
        assert fired == {
            "ruleId": str(rule),
            "ruleName": "No clocks",
            "checkpoint": "before_tool",
            "effect": "block",
            "why": fired["why"],
            "toolCallId": call,
        }
        assert fired["why"]
        assert _around_tools(log) == [
            "tool.requested",
            "rule.fired",
            "tool.completed",
            "run.completed",
        ]
        completed = next(data for kind, data in log if kind == "tool.completed")
        refusal = f'The rule "No clocks" does not allow this: {fired["why"]}.'
        assert (completed["outcome"], completed["isError"]) == ("refused", True)
        assert json.loads(completed["preview"]) == {"error": refusal}
        assert len(world.called) == 2
        handed = [m for m in world.called[1]["messages"] if m.get("role") == "tool"]
        assert json.loads(handed[0]["content"]) == {"error": refusal}
        assert (await world.status(run))["status"] == "completed"


async def test_a_judged_rule_that_blocks_a_call_tells_the_bot_what_the_rule_says(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RunGovernor.RuleOnCall: a block by a rule written as a sentence tells the bot the
    sentence (ActiveRule.Judged.Statement), so it can do what the rule requires and try again."""
    async with _world(database, app_pool) as world:
        await database.execute(
            """INSERT INTO decision_connections (id,space_id,kind,model,status,
                 input_price_per_million) VALUES($1,$2,'typesafe','test','ready',2)""",
            uuid4(),
            world.space,
        )

        async def ask(*args: object, **kwargs: object) -> DecisionAnswer:
            return DecisionAnswer(
                {"q1": {"type": "noul", "noul": 0.95}, "q2": {"type": "noul", "noul": 0.05}}, 100
            )

        monkeypatch.setattr(Client, "ask_metered", ask)
        statement = "Ask the person before reading the clock."
        await _rule(
            world,
            "Ask first",
            "before_tool",
            "block",
            [{"kind": "judged", "statement": statement}],
        )
        run, call = await _clock_run(world)

        log = await _log(database, run)
        [fired] = _fired(log)
        assert (fired["effect"], fired["toolCallId"]) == ("block", call)
        completed = next(data for kind, data in log if kind == "tool.completed")
        assert json.loads(completed["preview"]) == {
            "error": f'The rule "Ask first" does not allow this yet: {fired["why"]}. '
            f'The rule says: "{statement}" Do what it requires first, then try again.'
        }
        assert (await world.status(run))["status"] == "completed"


async def test_a_rule_that_stops_at_a_call_ends_the_run_before_the_call_runs(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunGovernor.RuleOnCall: a stop is recorded, then RunSession.EndByRule ends the run with
    "Stopped by the rule "X": why." (stopped_by_rule). The refused call never started, so the run's
    end closes nothing for it, it has no row, and the model is not called again."""
    async with _world(database, app_pool) as world:
        await _rule(world, "Stop at clocks", "before_tool", "stop", _CLOCK)
        run, call = await _clock_run(world)

        log = await _log(database, run)
        [fired] = _fired(log)
        assert (fired["checkpoint"], fired["effect"], fired["toolCallId"]) == (
            "before_tool",
            "stop",
            call,
        )
        assert _around_tools(log) == ["tool.requested", "rule.fired", "run.failed"]
        stopped = f'Stopped by the rule "Stop at clocks": {fired["why"]}.'
        await _failed_by(database, run, stopped)
        assert log[-1][1]["error"] == {"kind": "stopped_by_rule", "message": stopped}
        assert len(world.called) == 1
        assert not await database.fetchval("SELECT count(*) FROM tool_calls WHERE run_id=$1", run)


async def test_a_rule_that_blocks_a_result_withholds_it_from_the_model(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunGovernor.RuleOnResult: the tool ran, the rule is recorded between its start and its end
    (RunRules.Check), and what it answered is replaced by "The rule "X" withheld this tool's
    result: why." as an error, in the row, the log and what the model is handed."""
    async with _world(database, app_pool) as world:
        await _rule(world, "No times", "after_tool", "block", _CLOCK)
        run, call = await _clock_run(world)

        log = await _log(database, run)
        [fired] = _fired(log)
        assert (fired["checkpoint"], fired["effect"], fired["toolCallId"]) == (
            "after_tool",
            "block",
            call,
        )
        assert _around_tools(log) == [
            "tool.requested",
            "tool.started",
            "rule.fired",
            "tool.completed",
            "run.completed",
        ]
        withheld = {"error": f'The rule "No times" withheld this tool\'s result: {fired["why"]}.'}
        completed = next(data for kind, data in log if kind == "tool.completed")
        assert (completed["outcome"], completed["isError"]) == ("failed", True)
        assert json.loads(completed["preview"]) == withheld
        row = await database.fetchrow(
            "SELECT status,is_error,result FROM tool_calls WHERE id=$1", UUID(call)
        )
        assert row is not None
        assert (row["status"], row["is_error"], json.loads(row["result"])) == (
            "failed",
            True,
            withheld,
        )
        handed = [m for m in world.called[1]["messages"] if m.get("role") == "tool"]
        assert "utc" not in handed[0]["content"]
        assert (await world.status(run))["status"] == "completed"


async def test_a_rule_that_stops_at_a_result_ends_the_run_and_withholds_it(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunGovernor.RuleOnResult: a stop withholds the result as a block does, the call is completed
    with that sentence, and RunSession.EndByRule ends the run before the model is called again."""
    async with _world(database, app_pool) as world:
        await _rule(world, "Stop at times", "after_tool", "stop", _CLOCK)
        run, call = await _clock_run(world)

        log = await _log(database, run)
        [fired] = _fired(log)
        assert (fired["checkpoint"], fired["effect"], fired["toolCallId"]) == (
            "after_tool",
            "stop",
            call,
        )
        assert _around_tools(log) == [
            "tool.requested",
            "tool.started",
            "rule.fired",
            "tool.completed",
            "run.failed",
        ]
        withheld = {
            "error": f'The rule "Stop at times" withheld this tool\'s result: {fired["why"]}.'
        }
        completed = next(data for kind, data in log if kind == "tool.completed")
        assert json.loads(completed["preview"]) == withheld
        await _failed_by(database, run, f'Stopped by the rule "Stop at times": {fired["why"]}.')
        assert len(world.called) == 1
        assert "utc" not in json.dumps(
            await database.fetchval("SELECT result FROM tool_calls WHERE id=$1", UUID(call))
        )


async def test_a_rule_that_redacts_a_result_hands_on_what_is_left(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunGovernor.RuleOnResult: a redaction is recorded (RunRules.Check) and the result goes on
    without what matched, in the row, the log and what the model is handed."""
    async with _world(database, app_pool) as world:
        await _rule(
            world,
            "Hide the zone",
            "after_tool",
            "redact",
            [{"kind": "text_contains", "entries": ["Europe/Berlin"]}],
        )
        run, call = await _clock_run(world, {"time_zone": "Europe/Berlin"})

        log = await _log(database, run)
        [fired] = _fired(log)
        assert (fired["checkpoint"], fired["effect"], fired["toolCallId"]) == (
            "after_tool",
            "redact",
            call,
        )
        assert _around_tools(log) == [
            "tool.requested",
            "tool.started",
            "rule.fired",
            "tool.completed",
            "run.completed",
        ]
        completed = next(data for kind, data in log if kind == "tool.completed")
        assert completed["outcome"] == "completed"
        assert json.loads(completed["preview"])["time_zone"] == "[redacted]"
        result = json.loads(
            await database.fetchval("SELECT result FROM tool_calls WHERE id=$1", UUID(call))
        )
        assert result["time_zone"] == "[redacted]"
        handed = [m for m in world.called[1]["messages"] if m.get("role") == "tool"]
        assert "Europe/Berlin" not in handed[0]["content"]


async def test_a_rule_that_redacts_a_call_is_recorded_before_the_call_starts(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunGovernor.RuleOnCall records every effect but a person's approved ask, a redaction
    included, at the gate: before tool.started. The call runs with what the rule left."""
    async with _world(database, app_pool) as world:
        await _rule(
            world,
            "Hide the zone",
            "before_tool",
            "redact",
            [{"kind": "text_contains", "entries": ["Europe/Berlin"]}],
        )
        run, call = await _clock_run(world, {"time_zone": "Europe/Berlin"})

        log = await _log(database, run)
        [fired] = _fired(log)
        assert (fired["checkpoint"], fired["effect"], fired["toolCallId"]) == (
            "before_tool",
            "redact",
            call,
        )
        assert _around_tools(log) == [
            "tool.requested",
            "rule.fired",
            "tool.started",
            "tool.completed",
            "run.completed",
        ]
        requested = next(data for kind, data in log if kind == "tool.requested")
        assert requested["arguments"] == '{"time_zone":"[redacted]"}'
        row = await database.fetchval("SELECT arguments FROM tool_calls WHERE id=$1", UUID(call))
        assert json.loads(row) == {"time_zone": "[redacted]"}


async def test_a_stop_at_one_call_of_a_round_leaves_no_other_call_open(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunSession.EndByRule cancels the run mid-round: a call beside the stopped one either
    finished or is closed as cancelled by the run's end (RunSession.CloseOpenWork), the stopped
    call has no end and no row, and the model is not called again."""
    async with _world(database, app_pool) as world:
        await _rule(
            world,
            "Not Berlin",
            "before_tool",
            "stop",
            [{"kind": "text_contains", "entries": ["Europe/Berlin"]}],
        )
        world.reply[0] = _then_done(
            _calls(
                ("c1", "time_now", {"time_zone": "UTC"}),
                ("c2", "time_now", {"time_zone": "Europe/Berlin"}),
            )
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What time is it?")

        log = await _log(database, run)
        c1, c2 = str(_tool_call_id(run, "c1")), str(_tool_call_id(run, "c2"))
        [fired] = _fired(log)
        assert fired["toolCallId"] == c2
        await _failed_by(database, run, f'Stopped by the rule "Not Berlin": {fired["why"]}.')
        assert len(world.called) == 1
        ends = {
            data["toolCallId"]: data["outcome"] for kind, data in log if kind == "tool.completed"
        }
        starts = {data["toolCallId"] for kind, data in log if kind == "tool.started"}
        assert c2 not in ends and c2 not in starts
        assert starts <= set(ends)
        assert ends.get(c1) in {None, "completed", "cancelled"}
        assert not await database.fetchval(
            "SELECT count(*) FROM tool_calls WHERE run_id=$1 AND (status='running' OR id=$2)",
            run,
            UUID(c2),
        )
