"""The log closes every tool call it opened: on a stop, and when a later execution takes a run up.

Ported from the reference engine: RunSession.CloseOpenWork and RunExecutor.RecoveryEvents.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_mcp_postgres import _seed_execution
from test_run_stream import Seed, Timers, events, scripted, seed_runs

from drover.agents import ToolCallRequest, ToolOutcome
from drover.agents.events import AgentEvent, RunFinished
from drover.agents.governance import JsonValue
from drover.catalog import seed_tools
from drover.data import DatabasePool
from drover.policy import DEFAULT, Policy
from drover.redaction import MARK
from drover.vault import Vault
from drover.worker.execute import Runner
from drover.worker.ledger import Claim, append
from drover.worker.tools import Governor


async def _tool(database: asyncpg.Connection, seed: Seed, name: str) -> UUID:
    tool = uuid4()
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
           definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           VALUES($1,$2,'builtin',$3::text,$3::text,$3::text,'{}',$3::text,'read','available',now(),now())""",
        tool,
        seed.space,
        name,
    )
    return tool


async def _call(
    database: asyncpg.Connection,
    seed: Seed,
    run: UUID,
    tool: UUID,
    name: str,
    status: str,
    result: object = None,
    *,
    seconds: float | None = None,
) -> UUID:
    call = uuid4()
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
           arguments,status,is_error,result,started_at,finished_at)
           SELECT $1,space_id,principal_user_id,id,thread_id,$3,$4::text,'{}',$5::text,$6,$7::jsonb,
             CASE WHEN $8::float8 IS NOT NULL THEN now()-make_interval(secs=>$8) END,
             CASE WHEN $8::float8 IS NOT NULL THEN now() END
           FROM runs WHERE id=$2""",
        call,
        run,
        tool,
        name,
        status,
        isinstance(result, dict) and "error" in result,
        None if result is None else json.dumps(result),
        seconds,
    )
    return call


async def _logged(database: asyncpg.Connection, run: UUID, *written: tuple[str, UUID]) -> None:
    """Events an earlier execution wrote."""
    for kind, call in written:
        await database.execute(
            """WITH seq AS (UPDATE runs SET last_event_seq=last_event_seq+1 WHERE id=$1
                 RETURNING last_event_seq)
               INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
               SELECT r.space_id,r.id,seq.last_event_seq,r.id,r.thread_id,r.principal_user_id,$2,
                 jsonb_build_object('toolCallId',$3::text)
               FROM runs r, seq WHERE r.id=$1""",
            run,
            kind,
            str(call),
        )


async def test_a_stopped_run_reports_each_call_that_never_returned_as_cancelled(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunSession.CloseOpenWork: ToolCompleted(id, "cancelled", true, "", 0) before run.cancelled."""
    seed = await seed_runs(database)
    tool = await _tool(database, seed, "time.now")
    timers = Timers()
    working = asyncio.Event()
    calls: list[UUID] = []

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        for status in ("completed", "running"):
            calls.append(await _call(database, seed, claim.run, tool, "time.now", status))
        async with claim.begin(app_pool) as work:
            await claim.lock(work)
            for call in calls:
                await append(work, claim, "tool.requested", {"toolCallId": call})
                await append(work, claim, "tool.started", {"toolCallId": call})
            await append(
                work,
                claim,
                "tool.completed",
                {
                    "toolCallId": calls[0],
                    "outcome": "completed",
                    "isError": False,
                    "preview": "",
                    "durationMs": 0,
                },
            )
            await work.commit()
        await database.execute("UPDATE runs SET cancel_requested_at=now() WHERE id=$1", claim.run)
        working.set()
        await asyncio.Event().wait()
        yield RunFinished("completed")

    running = asyncio.create_task(Runner(app_pool, execute, sleep=timers.sleep).run_one())
    await working.wait()
    await timers.asked(1.0)
    timers.fire(1.0)
    assert await running

    found = await events(database, seed.runs[0])
    assert [kind for kind, _ in found] == [
        "run.started",
        "tool.requested",
        "tool.started",
        "tool.requested",
        "tool.started",
        "tool.completed",
        "tool.completed",
        "run.cancelled",
    ]
    assert found[-2][1] == {
        "toolCallId": str(calls[1]),
        "outcome": "cancelled",
        "isError": True,
        "preview": "",
        "durationMs": 0,
    }


async def test_a_run_taken_up_again_settles_what_the_log_left_open(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunExecutor.RecoveryEvents: a call the log never saw finish is closed with what its row
    says, or as interrupted; one waiting on a person, a mention and a running delegation are not."""
    seed = await seed_runs(database)
    run = seed.runs[0]
    clock = await _tool(database, seed, "time.now")
    delegate = await _tool(database, seed, "delegate")
    finished = await _call(
        database, seed, run, clock, "time.now", "completed", {"utc": "now"}, seconds=1.5
    )
    denied = await _call(database, seed, run, clock, "time.now", "denied", {"error": "No."})
    cut = await _call(database, seed, run, clock, "time.now", "running")
    asking = await _call(database, seed, run, clock, "time.now", "pending_approval")
    approved = await _call(database, seed, run, clock, "time.now", "approved")
    child = await _call(database, seed, run, delegate, "delegate", "running")
    mention = await _call(database, seed, run, clock, "bot_mention", "running")
    done = await _call(database, seed, run, clock, "time.now", "completed", {"utc": "then"})
    await _logged(
        database,
        run,
        *[
            ("tool.requested", call)
            for call in (finished, denied, cut, asking, approved, child, mention, done)
        ],
        ("tool.completed", done),
    )

    assert await Runner(app_pool, scripted(RunFinished("completed"))).run_one()

    found = await events(database, run)
    assert [kind for kind, _ in found][9:] == [
        "run.started",
        "tool.completed",
        "tool.completed",
        "tool.completed",
        "run.completed",
    ]
    assert [data for _, data in found[10:13]] == [
        {
            "toolCallId": str(finished),
            "outcome": "completed",
            "isError": False,
            "preview": '{"utc":"now"}',
            "durationMs": 1500,
        },
        {
            "toolCallId": str(denied),
            "outcome": "denied",
            "isError": True,
            "preview": '{"error":"No."}',
            "durationMs": 0,
        },
        {
            "toolCallId": str(cut),
            "outcome": "interrupted",
            "isError": True,
            "preview": "interrupted, outcome unknown",
            "durationMs": 0,
        },
    ]

    # Settled once: the next execution finds nothing more to close.
    await database.execute(
        "UPDATE runs SET status='queued',finished_at=NULL,lease_owner=NULL WHERE id=$1", run
    )
    assert await Runner(app_pool, scripted(RunFinished("completed"))).run_one()
    again = await events(database, run)
    assert [kind for kind, _ in again][len(found) :] == ["run.started", "run.completed"]


async def test_a_governed_call_is_requested_and_kept_without_the_runs_secrets(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunSession.RequestTool writes redactor.Redact(arguments).GetRawText(), and the history keeps
    the call with its arguments redacted (WithRedactedArguments). CompleteTool says "failed" for
    an error and how long the call ran."""
    seed = await _seed_execution(database, Vault([b"t" * 32]))
    claim = Claim(
        seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user
    )
    async with claim.begin(app_pool) as work:
        await seed_tools(work, seed.space)
        await work.connection.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
            SELECT space_id,$1,id,'allow','current' FROM tools
            WHERE name IN ('time.now','conversation.show')""",
            seed.bot,
        )
        await work.commit()
    key = "run-key-" + uuid4().hex
    governor = Governor(
        app_pool,
        claim,
        Policy(DEFAULT.preset, dict(DEFAULT.values) | {"MaxCardsPerReply": "1"}, DEFAULT.terms),
    )
    governor.secrets = (key,)
    tools = {tool.name: tool for tool in (await governor.prepare())[0]}

    async def invoke(call: str, name: str, arguments: dict[str, JsonValue]) -> None:
        await governor.invoke(
            ToolCallRequest(str(seed.run), call, tools[name].tool_id, name, arguments, False)
        )

    await invoke("clock", "time_now", {"time_zone": f"Zone {key} é"})
    requested = json.loads(
        await database.fetchval(
            "SELECT data FROM run_events WHERE run_id=$1 AND type='tool.requested'", seed.run
        )
    )
    assert requested["arguments"] == '{"time_zone":"Zone ' + MARK + ' \\u00E9"}'
    kept = json.loads(
        await database.fetchval(
            "SELECT parts FROM messages WHERE run_id=$1 AND role='assistant'", seed.run
        )
    )
    assert kept[0]["arguments"] == {"time_zone": f"Zone {MARK} é"}
    assert key not in await database.fetchval(
        "SELECT string_agg(data::text,'') FROM run_events WHERE run_id=$1", seed.run
    )

    card: dict[str, JsonValue] = {"kind": "replies", "title": "Continue?", "replies": ["Yes", "No"]}
    await invoke("first", "conversation_show", card)
    await invoke("second", "conversation_show", card)
    completed = [
        json.loads(row["data"])
        for row in await database.fetch(
            "SELECT data FROM run_events WHERE run_id=$1 AND type='tool.completed' ORDER BY seq",
            seed.run,
        )
    ]
    assert [(done["outcome"], done["isError"]) for done in completed] == [
        ("completed", False),
        ("completed", False),
        ("failed", True),
    ]
    assert all(
        isinstance(done["durationMs"], int) and done["durationMs"] >= 0 for done in completed
    )


async def test_a_result_with_a_nul_is_kept_and_handed_over_as_it_is_stored(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed_execution(database, Vault([b"t" * 32]))
    claim = Claim(
        seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user
    )
    async with claim.begin(app_pool) as work:
        await seed_tools(work, seed.space)
        await work.connection.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
            SELECT space_id,$1,id,'allow','current' FROM tools WHERE name='time.now'""",
            seed.bot,
        )
        await work.commit()
    monkeypatch.setattr(
        "drover.worker.tools.read_time",
        lambda _: ToolOutcome({"text": "one\0two", "path": "C:\\u0000"}),
    )
    governor = Governor(app_pool, claim)
    [clock] = [tool for tool in (await governor.prepare())[0] if tool.name == "time_now"]
    answer = await governor.invoke(
        ToolCallRequest(str(seed.run), "clock", clock.tool_id, "time_now", {}, False)
    )
    kept = {"text": "one\ufffdtwo", "path": "C:\\u0000"}
    assert answer.result == kept
    row = await database.fetchrow(
        "SELECT status,result FROM tool_calls WHERE run_id=$1 AND model_call_id='clock'", seed.run
    )
    assert row is not None and row["status"] == "completed" and json.loads(row["result"]) == kept
