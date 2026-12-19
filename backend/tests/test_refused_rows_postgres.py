"""The row a call the gate refuses outright leaves, as the reference engine writes it.

Ported from ToolGate.Decide (src/Drover.Agents/Governance/ToolGate.cs): a call the governor does
not let run, and a held call whose row does not match what was held, end through
ToolGate.Finish, which writes the call's tool_calls row through ToolCallLedger.Finish when the
tool is a catalog tool. ToolCallLedger.Finish makes the row when the call has none
(RunContext.NewToolCallRow: the run, thread and audience, the tool's id, the definition hash the
run was offered, the arguments redacted) and completes it (Complete): failed, with
{"error": reason} as its result, an error, started if it had not and finished now. A row the call
already has is completed whatever its status. A rule that stops the run cancels it first
(RunSession.EndByRule), so that call has no row (test_tool_rules_postgres).
"""

from __future__ import annotations

import json
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
from agent_framework import Content
from test_event_parity_postgres import _for, _governed, _run, _tool_events
from test_run_shaping_postgres import _world
from test_tool_rules_postgres import _clock_run, _fired, _rule

from drover.agents import ToolCallRequest, ToolDefinition, ToolOutcome
from drover.data import DatabasePool
from drover.worker.guardrails import counters
from drover.worker.ledger import Claim
from drover.worker.shaping import result_loader
from drover.worker.tools import Governor

_CLOCK: list[dict[str, object]] = [{"kind": "tool_is", "tools": ["time.now"]}]
_UNAUTHORIZED = "This call is not authorized."


async def _row(database: asyncpg.Connection, call: UUID) -> dict[str, Any]:
    row = await database.fetchrow("SELECT * FROM tool_calls WHERE id=$1", call)
    assert row is not None
    return dict(row)


async def _clock(database: asyncpg.Connection, space: object) -> asyncpg.Record:
    tool = await database.fetchrow(
        "SELECT id,definition_hash FROM tools WHERE space_id=$1 AND name='time.now'", space
    )
    assert tool is not None
    return tool


def _assert_refused(
    row: dict[str, Any], run: UUID, tool: asyncpg.Record, call: str, reason: str
) -> None:
    assert row["run_id"] == run
    assert (row["status"], row["is_error"]) == ("failed", True)
    assert json.loads(row["result"]) == {"error": reason}
    # The name the model was given (ToolCallLedger.Finish: NewToolCallRow(request.ToolName)).
    assert (row["tool_id"], row["tool_name"]) == (tool["id"], "time_now")
    assert row["tool_definition_hash"] == tool["definition_hash"]
    assert row["model_call_id"] == call
    assert row["approval_request_id"] is None
    assert row["started_at"] is not None
    assert row["finished_at"] is not None
    assert row["started_at"] <= row["finished_at"]


async def test_a_call_a_rule_blocks_ends_with_a_failed_row(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """ToolGate.Decide: the governor refuses (RunGovernor.RuleOnCall, a block), so Finish writes
    the row failed with the rule's sentence, beside the events the refusal already wrote."""
    async with _world(database, app_pool) as world:
        await _rule(world, "No clocks", "before_tool", "block", _CLOCK)
        run, call = await _clock_run(world, {"time_zone": "UTC"})

        log = [
            (r["type"], json.loads(r["data"]))
            for r in await database.fetch(
                "SELECT type,data FROM run_events WHERE run_id=$1 ORDER BY seq", run
            )
        ]
        [fired] = _fired(log)
        refusal = f'The rule "No clocks" does not allow this: {fired["why"]}.'
        row = await _row(database, UUID(call))
        _assert_refused(row, run, await _clock(database, world.space), "c1", refusal)
        assert json.loads(row["arguments"]) == {"time_zone": "UTC"}
        assert row["thread_id"] == await database.fetchval(
            "SELECT thread_id FROM runs WHERE id=$1", run
        )
        completed = next(data for kind, data in log if kind == "tool.completed")
        assert (completed["toolCallId"], completed["outcome"]) == (call, "refused")
        assert (await world.status(run))["status"] == "completed"


async def test_a_call_whose_grant_is_gone_ends_with_a_failed_row_the_run_counts(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunGovernor.Decide refuses a call whose grant is gone; ToolGate.Finish writes its row.
    The row is one of the run's calls (RunSession.ToolCallCount counts a refused call) and
    tool_result_read reads its refusal (ToolResultReader reads any row with a result)."""
    claim, governor, tools = await _governed(database, app_pool)
    await database.execute("DELETE FROM tool_grants WHERE bot_id=$1", claim.bot)
    async with claim.begin(app_pool) as work:
        before = (await counters(work, claim))["tool_calls"]

    await _run(
        app_pool,
        claim,
        governor,
        tools,
        [Content.from_function_call("late", "time_now", arguments={"time_zone": "UTC"})],
        [Content.from_text("Done")],
    )

    reason = "This tool is no longer available."
    row = await _row(database, _for(claim.run, "late"))
    _assert_refused(row, claim.run, await _clock(database, claim.space), "late", reason)
    assert json.loads(row["arguments"]) == {"time_zone": "UTC"}
    assert [kind for kind, _ in await _tool_events(database, claim.run)] == [
        "tool.requested",
        "tool.completed",
    ]
    async with claim.begin(app_pool) as work:
        assert (await counters(work, claim))["tool_calls"] == before + 1
    assert await result_loader(app_pool, claim)("late") == (True, {"error": reason})


async def _invoke(
    governor: Governor, claim: Claim, tools: list[object], call: str, *, approved: bool = False
) -> ToolOutcome:
    [tool] = [t for t in cast("list[ToolDefinition]", tools) if t.name == "time_now"]
    return await governor.invoke(
        ToolCallRequest(
            run_id=str(claim.run),
            call_id=call,
            tool_id=tool.tool_id,
            tool_name="time_now",
            arguments={"time_zone": "UTC"},
            approved=approved,
        )
    )


async def _assert_unauthorized(
    database: asyncpg.Connection, claim: Claim, call: str, outcome: ToolOutcome
) -> dict[str, Any]:
    assert (outcome.result, outcome.is_error) == ({"error": _UNAUTHORIZED}, True)
    row = await _row(database, _for(claim.run, call))
    _assert_refused(row, claim.run, await _clock(database, claim.space), call, _UNAUTHORIZED)
    found = await _tool_events(database, claim.run)
    assert [kind for kind, _ in found] == ["tool.requested", "tool.started", "tool.completed"]
    assert found[2][1]["outcome"] == "failed"
    assert {data["toolCallId"] for _, data in found} == {str(row["id"])}
    return row


async def test_a_call_whose_grant_went_before_it_ran_ends_with_a_failed_row(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """The grant is read again as the call is made: gone, the call is refused (Decide), and
    Finish writes the row."""
    claim, governor, tools = await _governed(database, app_pool)
    await database.execute("DELETE FROM tool_grants WHERE bot_id=$1", claim.bot)

    row = await _assert_unauthorized(
        database, claim, "gone", await _invoke(governor, claim, tools, "gone")
    )
    assert json.loads(row["arguments"]) == {"time_zone": "UTC"}


async def test_a_call_that_needs_an_approval_nobody_gave_ends_with_a_failed_row(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """A grant of ask with no approval on record (ToolGate: ApprovalUnavailable or NotApproved)
    is refused, and Finish writes the row."""
    claim, governor, tools = await _governed(database, app_pool)
    await database.execute("UPDATE tool_grants SET effect='ask' WHERE bot_id=$1", claim.bot)

    await _assert_unauthorized(
        database, claim, "unasked", await _invoke(governor, claim, tools, "unasked")
    )


async def test_a_call_a_rule_blocks_as_it_is_made_ends_with_a_failed_row(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """The rules are read again as the call is made: a block refuses it (RuleOnCall), and
    Finish writes the row."""
    claim, governor, tools = await _governed(database, app_pool)
    await database.execute(
        """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,
             conditions) VALUES($4,$1,$2,'No clocks',true,0,'before_tool','block',$3::jsonb)""",
        claim.space,
        claim.bot,
        json.dumps(_CLOCK),
        uuid4(),
    )

    await _assert_unauthorized(
        database, claim, "ruled", await _invoke(governor, claim, tools, "ruled")
    )


async def test_a_refused_call_ends_the_row_it_already_has(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """ToolCallLedger.Finish completes the row the call has, whatever its status: a call a
    person approved whose grant went before it ran ends failed, and keeps who approved it."""
    claim, governor, tools = await _governed(database, app_pool)
    tool = await _clock(database, claim.space)
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
             arguments,status,is_error,model_call_id,approval_request_id,tool_definition_hash,
             decided_by_user_id,decided_at)
           VALUES($1,$2,$3,$4,$5,$6,'time.now','{"time_zone":"UTC"}','approved',false,'held',
             'request',
             $7,$3,now())""",
        _for(claim.run, "held"),
        claim.space,
        claim.audience,
        claim.run,
        claim.thread,
        tool["id"],
        tool["definition_hash"],
    )
    await database.execute("DELETE FROM tool_grants WHERE bot_id=$1", claim.bot)

    outcome = await _invoke(governor, claim, tools, "held", approved=True)

    assert outcome.result == {"error": _UNAUTHORIZED}
    row = await _row(database, _for(claim.run, "held"))
    assert (row["status"], row["is_error"]) == ("failed", True)
    assert json.loads(row["result"]) == {"error": _UNAUTHORIZED}
    assert (row["approval_request_id"], row["decided_by_user_id"]) == ("request", claim.audience)
    assert row["started_at"] is not None
    assert row["finished_at"] is not None
