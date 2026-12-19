"""A run's tool and step events as the reference engine writes them.

Ported from the reference engine: RunSession.RequestTool and CompleteTool (with MarkRefused),
ToolCallIds.For, AgentEventTranslator (tool.requested when the model asks),
RunExecutor.RecoveryEvents (an open step whose message reached the thread), RunSession.CloseOpenWork
for a child stopped with its parent, and ThreadLine.EndOpenDescendants' order.
"""

from __future__ import annotations

import hashlib
import json
from uuid import UUID, uuid4

import asyncpg
from agent_framework import Content
from test_agents_runtime import _ScriptedChatClient
from test_mcp_postgres import _seed_execution
from test_run_stream import Seed, events, scripted, seed_runs

from drover.agents import AgentRuntime, RunRequest, SessionKey, ToolCallRequest
from drover.agents.events import RunFinished
from drover.agents.history import _tool_call_id
from drover.agents.sessions import MemorySessionStore
from drover.catalog import seed_tools
from drover.data import DatabasePool
from drover.vault import Vault
from drover.worker.cancellation import request_cancel
from drover.worker.execute import Runner
from drover.worker.ledger import Claim
from drover.worker.tools import Governor


def _for(run: UUID, call: str) -> UUID:
    """ToolCallIds.For, written out: SHA-256 of the run's .NET bytes and the call id, version 8."""
    raw = bytearray(hashlib.sha256(run.bytes_le + call.encode()).digest()[:16])
    raw[7] = (raw[7] & 0x0F) | 0x80
    raw[8] = (raw[8] & 0x3F) | 0x80
    return UUID(bytes_le=bytes(raw))


def test_tool_call_ids_match_the_reference_derivation() -> None:
    """ToolCallIds.For: Guid.ToByteArray is the little-endian layout, and new Guid(bytes) reads
    it back the same way, so the version nibble lands in the third group."""
    run = UUID("0193f7a2-1c4e-7d10-9a3b-5c6d7e8f9a0b")
    made = _tool_call_id(run, "call_1")
    assert made == _for(run, "call_1") != _tool_call_id(run, "call_2")
    assert made.version == 8 and made.variant == "specified in RFC 4122"


def test_tool_call_ids_match_vectors_worked_out_by_hand() -> None:
    """ToolCallIds.For against vectors derived without this code: no .NET SDK was available, so
    each is SHA-256 (coreutils sha256sum) of Guid.ToByteArray of the run (a2 f7 93 01 4e 1c 10
    7d 9a 3b 5c 6d 7e 8f 9a 0b) and the call id's UTF-8 bytes. Of the first 16 bytes, byte 7
    becomes (b & 0x0F) | 0x80 and byte 8 (b & 0x3F) | 0x80; new Guid(bytes).ToString() writes
    bytes 3..0, 5..4 and 7..6 reversed, then 8..15 in order.

    call_1: 59 0d 2c f7 a9 52 21 [11>81] [0b>8b] 89 e6 09 3a c9 5a 47
    toolu_01A09q90qw90lq917835lq9: 7d 61 dc 59 b1 75 4a [9e>8e] [06>86] 0e a9 da 41 26 3c 9b
    日本 (e6 97 a5 e6 9c ac): 10 ae 89 d4 c3 63 34 [61>81] [ad>ad] e5 6e 20 4d aa 55 b6
    """
    run = UUID("0193f7a2-1c4e-7d10-9a3b-5c6d7e8f9a0b")
    assert run.bytes_le.hex() == "a2f793014e1c107d9a3b5c6d7e8f9a0b"
    assert str(_tool_call_id(run, "call_1")) == "f72c0d59-52a9-8121-8b89-e6093ac95a47"
    assert (
        str(_tool_call_id(run, "toolu_01A09q90qw90lq917835lq9"))
        == "59dc617d-75b1-8e4a-860e-a9da41263c9b"
    )
    assert str(_tool_call_id(run, "日本")) == "d489ae10-63c3-8134-ade5-6e204daa55b6"


async def _governed(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> tuple[Claim, Governor, list[object]]:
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
    governor = Governor(app_pool, claim)
    tools, _ = await governor.prepare()
    return claim, governor, list(tools)


async def _run(
    app_pool: DatabasePool, claim: Claim, governor: Governor, tools: list[object], *turns: object
) -> None:
    key = SessionKey(str(claim.space), str(claim.user), str(claim.thread), str(claim.bot))
    request = RunRequest(str(claim.run), key, [], tools, ())  # type: ignore[arg-type]
    client = _ScriptedChatClient(list(turns))  # type: ignore[arg-type]
    async for _ in AgentRuntime().execute(request, client, governor, MemorySessionStore()):
        pass


async def _tool_events(
    database: asyncpg.Connection, run: UUID
) -> list[tuple[str, dict[str, object]]]:
    rows = await database.fetch(
        "SELECT type,data FROM run_events WHERE run_id=$1 AND type LIKE 'tool.%' ORDER BY seq",
        run,
    )
    return [(row["type"], json.loads(row["data"])) for row in rows]


async def test_every_call_of_a_response_is_requested_before_the_first_starts(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """AgentEventTranslator writes ToolCallRequested for each FunctionCallContent as the model's
    response streams in, and the gate starts a call only after. The row and every event carry
    ToolCallIds.For(run, call)."""
    claim, governor, tools = await _governed(database, app_pool)

    await _run(
        app_pool,
        claim,
        governor,
        tools,
        [
            Content.from_function_call("first", "time_now", arguments={}),
            Content.from_function_call("second", "time_now", arguments={"time_zone": "UTC"}),
        ],
        [Content.from_text("Done")],
    )

    found = await _tool_events(database, claim.run)
    first, second = _for(claim.run, "first"), _for(claim.run, "second")
    assert [kind for kind, _ in found[:2]] == ["tool.requested", "tool.requested"]
    assert [data["toolCallId"] for _, data in found[:2]] == [str(first), str(second)]
    assert sorted(kind for kind, _ in found[2:]) == ["tool.completed"] * 2 + ["tool.started"] * 2
    assert {data["toolCallId"] for _, data in found} == {str(first), str(second)}
    rows = await database.fetch(
        "SELECT id,model_call_id FROM tool_calls WHERE run_id=$1 ORDER BY model_call_id", claim.run
    )
    assert [(row["model_call_id"], row["id"]) for row in rows] == [
        ("first", first),
        ("model-call-one", rows[1]["id"]),
        ("second", second),
    ]
    assert found[1][1] == {
        "toolCallId": str(second),
        "toolName": "time.now",
        "title": found[0][1]["title"],
        "arguments": '{"time_zone":"UTC"}',
        "effect": "allow",
        "via": None,
    }


async def test_a_call_the_gate_refuses_is_requested_and_ends_refused(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunGovernor.Decide: session.MarkRefused(callId), so CompleteTool names the outcome
    "refused", with the refusal as its preview and no time. It never starts."""
    claim, governor, tools = await _governed(database, app_pool)
    await database.execute("DELETE FROM tool_grants WHERE bot_id=$1", claim.bot)

    await _run(
        app_pool,
        claim,
        governor,
        tools,
        [Content.from_function_call("late", "time_now", arguments={"time_zone": "UTC"})],
        [Content.from_text("Done")],
    )

    call = str(_for(claim.run, "late"))
    found = await _tool_events(database, claim.run)
    assert [kind for kind, _ in found] == ["tool.requested", "tool.completed"]
    assert found[0][1]["toolCallId"] == call
    assert found[0][1]["toolName"] == "time.now"
    assert found[0][1]["arguments"] == '{"time_zone":"UTC"}'
    assert found[1][1] == {
        "toolCallId": call,
        "outcome": "refused",
        "isError": True,
        "preview": '{"error":"This tool is no longer available."}',
        "durationMs": 0,
    }


async def test_a_step_whose_message_reached_the_thread_is_completed_on_recovery(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunExecutor.RecoveryEvents: an open step is announced with message.completed when its
    message is stored, and discarded only when it is not."""
    seed = await seed_runs(database)
    run = seed.runs[0]
    stored, lost = uuid4(), uuid4()
    thread = await database.fetchval("SELECT thread_id FROM runs WHERE id=$1", run)
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_bot_id,
           run_id,parts) VALUES($1,$2,$3,$4,1,'assistant',$5,$6,'[{"type":"text","text":"Hi"}]')""",
        stored,
        seed.space,
        seed.user,
        thread,
        seed.bot,
        run,
    )
    # Every root run's log begins with run.queued (Threads.queue).
    await _log(database, run, run, "run.queued", "{}")
    await _log_step(database, run, stored)

    assert await Runner(app_pool, scripted(RunFinished("completed"))).run_one()

    found = await events(database, run)
    assert [kind for kind, _ in found] == [
        "run.queued",
        "step.started",
        "run.started",
        "message.completed",
        "run.completed",
    ]
    message = found[3][1]["message"]
    assert isinstance(message, dict)
    assert message["id"] == str(stored)
    assert message["runPrincipalUserId"] == str(seed.user)

    # A step whose message never arrived is still discarded.
    await _log_step(database, run, lost)
    await database.execute(
        "UPDATE runs SET status='queued',finished_at=NULL,lease_owner=NULL WHERE id=$1", run
    )
    assert await Runner(app_pool, scripted(RunFinished("completed"))).run_one()
    again = await events(database, run)
    assert [kind for kind, _ in again[len(found) :]] == [
        "step.started",
        "run.started",
        "step.discarded",
        "run.completed",
    ]


async def _log_step(database: asyncpg.Connection, run: UUID, message: UUID) -> None:
    await database.execute(
        """WITH seq AS (UPDATE runs SET last_event_seq=last_event_seq+1 WHERE id=$1
             RETURNING last_event_seq)
           INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
           SELECT r.space_id,r.id,seq.last_event_seq,r.id,r.thread_id,r.principal_user_id,
             'step.started',jsonb_build_object('step',1,'messageId',$2::text,
               'estimatedInputTokens',NULL,'shortened',false)
           FROM runs r, seq WHERE r.id=$1""",
        run,
        str(message),
    )


async def _child(
    database: asyncpg.Connection, seed: Seed, parent: UUID, root: UUID, depth: int, status: str
) -> UUID:
    thread, run = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,last_activity_at)
           VALUES($1,$2,$3,$4,$3,'chat',now())""",
        thread,
        seed.space,
        seed.user,
        seed.bot,
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
           parent_run_id,depth,status,tainted,attempt,last_event_seq)
           VALUES($1,$2,$3,$4,$5,'delegation',$6,$7,$8,$9,false,1,0)""",
        run,
        seed.space,
        thread,
        seed.bot,
        seed.user,
        root,
        parent,
        depth,
        status,
    )
    return run


async def _log(database: asyncpg.Connection, root: UUID, run: UUID, kind: str, data: str) -> None:
    await database.execute(
        """WITH seq AS (UPDATE runs SET last_event_seq=last_event_seq+1 WHERE id=$1
             RETURNING last_event_seq)
           INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
           SELECT r.space_id,$1,seq.last_event_seq,r.id,r.thread_id,r.principal_user_id,$3,$4::jsonb
           FROM runs r, seq WHERE r.id=$2""",
        root,
        run,
        kind,
        data,
    )


async def test_a_running_child_stopped_with_its_parent_closes_what_it_left_open(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunSession.CloseOpenWork, as each child's own Finish writes it: the open step is discarded
    and a call that started and never returned is cancelled, before the child's run.cancelled.

    RunExecutor.Finish: a running child runs inside its parent's delegation call, so the stop
    reaches it first and its own Finish comes before its parent's (cancelled_by_parent,
    IsCancelledAbove). The parent then closes its own delegation call and ends, and only then
    ThreadLine.EndOpenDescendants sweeps the runs that were not running."""
    seed = await seed_runs(database)
    root = seed.runs[0]
    await database.execute(
        """UPDATE runs SET status='running',attempt=1,lease_owner='worker-one',
           lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        root,
    )
    child = await _child(database, seed, root, root, 1, "running")
    grandchild = await _child(database, seed, child, root, 2, "running")
    waiting = await _child(database, seed, root, root, 1, "waiting")
    step = json.dumps(
        {"step": 1, "messageId": str(uuid4()), "estimatedInputTokens": None, "shortened": False},
        separators=(",", ":"),
    )
    for kind, call in (("tool.requested", "d"), ("tool.started", "d")):
        await _log(database, root, root, kind, json.dumps({"toolCallId": call}))
    await _log(database, root, child, "step.started", step)
    for kind, call in (
        ("tool.requested", "a"),
        ("tool.started", "a"),
        ("tool.requested", "b"),
        ("tool.started", "b"),
        ("tool.completed", "b"),
    ):
        await _log(database, root, child, kind, json.dumps({"toolCallId": call}))
    claim = await _claim(database, root)
    await database.execute("UPDATE runs SET cancel_requested_at=now() WHERE id=$1", root)

    await Runner(app_pool, scripted())._finish(claim, None, "cancelled", "cancelled_by_user")

    rows = await database.fetch(
        """SELECT run_id,type,data FROM run_events WHERE root_run_id=$1
           AND type IN ('step.discarded','tool.completed','run.cancelled') ORDER BY seq""",
        root,
    )
    found = [(row["run_id"], row["type"], json.loads(row["data"])) for row in rows]
    assert [(run, kind) for run, kind, _ in found] == [
        (child, "tool.completed"),
        (grandchild, "run.cancelled"),
        (child, "step.discarded"),
        (child, "tool.completed"),
        (child, "run.cancelled"),
        (root, "tool.completed"),
        (root, "run.cancelled"),
        (waiting, "run.cancelled"),
    ]
    assert found[2][2] == json.loads(step)
    assert found[3][2] == {
        "toolCallId": "a",
        "outcome": "cancelled",
        "isError": True,
        "preview": "",
        "durationMs": 0,
    }
    assert found[5][2]["toolCallId"] == "d"
    assert [data["reason"] for _, kind, data in found if kind == "run.cancelled"] == [
        "cancelled_by_parent",
        "cancelled_by_parent",
        "cancelled_by_user",
        "cancelled_by_parent",
    ]


async def _claim(database: asyncpg.Connection, run: UUID) -> Claim:
    row = await database.fetchrow(
        """SELECT r.space_id,r.principal_user_id,r.thread_id,r.bot_id,t.audience_user_id
           FROM runs r JOIN threads t ON t.id=r.thread_id WHERE r.id=$1""",
        run,
    )
    assert row is not None
    return Claim(
        run,
        row["space_id"],
        row["principal_user_id"],
        "worker-one",
        1,
        row["thread_id"],
        row["bot_id"],
        row["audience_user_id"],
    )


async def test_a_cancelled_tree_reports_the_run_first_and_then_the_deepest_runs_beneath(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunService.Cancel: CancelledEvent(run), then ThreadLine.EndOpenDescendants, which lists the
    open runs beneath by depth descending, then id."""
    seed = await seed_runs(database)
    root = seed.runs[0]
    await database.execute("UPDATE runs SET status='waiting' WHERE id=$1", root)
    child = await _child(database, seed, root, root, 1, "waiting")
    grandchild = await _child(database, seed, child, root, 2, "waiting")
    claim = await _claim(database, root)

    async with claim.begin(app_pool) as work:
        run = await work.connection.fetchrow("SELECT * FROM runs WHERE id=$1 FOR UPDATE", root)
        assert run is not None
        await request_cancel(app_pool, work, run)
        await work.commit()

    found = await events(database, root)
    cancelled = await database.fetch(
        """SELECT run_id FROM run_events WHERE root_run_id=$1 AND type='run.cancelled'
           ORDER BY seq""",
        root,
    )
    assert [row["run_id"] for row in cancelled] == [root, grandchild, child]
    assert all(kind == "run.cancelled" for kind, _ in found)


async def test_a_governed_call_row_is_the_reference_id_of_its_run_and_call(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """ToolCallLedger and RunSession: the row and its events are ToolCallIds.For(run, callId), so
    every execution of the run, and the history, find the same row."""
    claim, governor, tools = await _governed(database, app_pool)
    (tool,) = [t for t in tools if getattr(t, "name", None) == "time_now"]

    await governor.invoke(
        ToolCallRequest(str(claim.run), "clock", tool.tool_id, "time_now", {}, False)  # type: ignore[attr-defined]
    )

    expected = _for(claim.run, "clock")
    assert (
        await database.fetchval(
            "SELECT id FROM tool_calls WHERE run_id=$1 AND model_call_id='clock'", claim.run
        )
        == expected
    )
    found = await _tool_events(database, claim.run)
    assert {data["toolCallId"] for _, data in found} == {str(expected)}
    assert [kind for kind, _ in found] == ["tool.requested", "tool.started", "tool.completed"]
