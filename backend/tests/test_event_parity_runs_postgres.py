"""A run's event stream as the reference engine writes it, through a real worker and provider.

Ported from the reference engine: AgentEventTranslator.Translate (tool.requested for every
FunctionCallContent as the response streams in, and tool.completed for every
FunctionResultContent), RunSession.RequestTool and its Effect (a lookup tool is allowed, any
other name no run tool has is denied), RunExecutor.RecoveryEvents (a call a person denied is
closed with its row's outcome when the run goes on) and AgentEventTranslator.SettleHeldCalls with
ToolCallLedger.RecordPendingApproval (a held call the gate refuses keeps its row).
"""

from __future__ import annotations

import json
import secrets
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from aiohttp import web
from test_run_shaping_postgres import _chunks, _world
from test_run_stream import scripted, seed_runs

from drover.accounts.service import Accounts
from drover.agents.history import _tool_call_id
from drover.data import DatabasePool
from drover.worker.cancellation import request_cancel
from drover.worker.execute import Runner
from drover.worker.ledger import Claim, LeaseLost
from drover.worker.options import RunOptions
from drover.worker.runtime import Runtime


def _calls(*calls: tuple[str, str, dict[str, object]]) -> web.Response:
    return _chunks(
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "index": i,
                    "id": call,
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }
                for i, (call, name, arguments) in enumerate(calls)
            ],
        },
        "tool_calls",
    )


def _then_done(first: web.Response) -> Any:
    answered: list[int] = []

    def answer(body: dict[str, Any]) -> web.Response:
        answered.append(1)
        if len(answered) > 1:
            return _chunks({"role": "assistant", "content": "Done"}, "stop")
        return first

    return answer


async def _log(database: asyncpg.Connection, run: UUID) -> list[tuple[str, dict[str, Any]]]:
    rows = await database.fetch(
        "SELECT type,data FROM run_events WHERE run_id=$1 ORDER BY seq", run
    )
    return [(row["type"], json.loads(row["data"])) for row in rows]


def _tools(log: list[tuple[str, dict[str, Any]]]) -> list[tuple[str, str]]:
    return [(kind, data["toolCallId"]) for kind, data in log if kind.startswith("tool.")]


async def test_a_lookup_call_is_requested_when_the_model_asks_and_completed_when_it_returns(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """AgentEventTranslator: each FunctionCallContent is ToolCallRequested as the response
    streams, so a lookup call beside a governed one is requested first, in the model's order.
    Its FunctionResultContent comes with the batch's results, after the governed call ran
    (FunctionInvokingChatClient). RunSession.RequestTool: a lookup tool is in no catalog and
    is "allow"; CompleteTool: it never started, so it took no time."""
    async with _world(database, app_pool) as world:
        world.reply[0] = _then_done(
            _calls(("c1", "tool_result_read", {"id": "absent"}), ("c2", "time_now", {}))
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "Read it")

        log = await _log(database, run)
        c1, c2 = str(_tool_call_id(run, "c1")), str(_tool_call_id(run, "c2"))
        assert _tools(log) == [
            ("tool.requested", c1),
            ("tool.requested", c2),
            ("tool.started", c2),
            ("tool.completed", c2),
            ("tool.completed", c1),
        ]
        requested = next(data for kind, data in log if kind == "tool.requested")
        assert requested == {
            "toolCallId": c1,
            "toolName": "tool_result_read",
            "title": "tool_result_read",
            "arguments": '{"id":"absent"}',
            "effect": "allow",
            "via": None,
        }
        completed = [data for kind, data in log if kind == "tool.completed"][-1]
        assert (completed["outcome"], completed["isError"], completed["durationMs"]) == (
            "failed",
            True,
            0,
        )
        # The call and its result are kept in the conversation once each.
        kept = await database.fetch(
            "SELECT role FROM messages WHERE run_id=$1 AND parts::text LIKE '%tool_result_read%'",
            run,
        )
        assert [row["role"] for row in kept] == ["assistant"]


async def test_a_tool_the_model_invents_is_requested_as_denied_and_completed_with_its_answer(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunSession.Effect: a name that is neither a run tool nor a lookup tool is "deny", named as
    the model wrote it. FunctionInvokingChatClient answers it as not found, with no exception, so
    CompleteTool ends it "completed" with that answer as its preview. No row: no gate saw it."""
    async with _world(database, app_pool) as world:
        world.reply[0] = _then_done(_calls(("made", "made_up", {"x": 1})))
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "Do it")

        log = await _log(database, run)
        call = str(_tool_call_id(run, "made"))
        assert [(kind, data) for kind, data in log if kind.startswith("tool.")] == [
            (
                "tool.requested",
                {
                    "toolCallId": call,
                    "toolName": "made_up",
                    "title": "made_up",
                    "arguments": '{"x":1}',
                    "effect": "deny",
                    "via": None,
                },
            ),
            (
                "tool.completed",
                {
                    "toolCallId": call,
                    "outcome": "completed",
                    "isError": False,
                    "preview": 'Error: Requested function "made_up" not found.',
                    "durationMs": 0,
                },
            ),
        ]
        assert not await database.fetchval("SELECT count(*) FROM tool_calls WHERE run_id=$1", run)
        assert (await world.status(run))["status"] == "completed"


async def test_a_call_a_person_denied_is_completed_as_denied_when_the_run_goes_on(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """ApprovalService.Decide stores the denial as the row's result (ToolDecisions.Deny), and
    RunExecutor.RecoveryEvents closes the call the log never saw finish with what its row says,
    right after run.started. The framework's own rejected result is not said again
    (MarkSettled)."""
    async with _world(database, app_pool) as world:
        await database.execute(
            """UPDATE tool_grants SET effect='ask' WHERE bot_id=$1
               AND tool_id IN (SELECT id FROM tools WHERE name='time.now')""",
            UUID(world.bot),
        )
        world.reply[0] = _then_done(_calls(("held", "time_now", {})))
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What time is it?")
        assert (await world.status(run))["status"] == "waiting"
        call = _tool_call_id(run, "held")
        decided = await world.client.post(
            f"{world.prefix}/tool-calls/{call}/decision",
            json={"approved": False, "reason": "Not now"},
        )
        assert decided.status_code == 200, decided.text

        assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()

        log = await _log(database, run)
        kinds = [kind for kind, _ in log]
        resumed = kinds.index("run.started", kinds.index("tool.denied"))
        assert kinds[resumed + 1] == "tool.completed"
        assert log[resumed + 1][1] == {
            "toolCallId": str(call),
            "outcome": "denied",
            "isError": True,
            "preview": '{"error":"The person declined this call. They said: Not now"}',
            "durationMs": 0,
        }
        assert [c for k, c in _tools(log) if k == "tool.completed"] == [str(call)]
        assert (await world.status(run))["status"] == "completed"


async def test_a_held_call_refused_before_anyone_is_asked_keeps_its_row(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """AgentEventTranslator.RecordPendingApproval writes the held call's row as it streams in
    (ToolCallLedger.RecordPendingApproval: pending_approval, with the request and the model's call
    id). SettleHeldCalls then refuses it before a card (RefusesBeforeAsking), and
    ToolCallLedger.RefuseHeld completes that row as failed, with the refusal as its result. The
    events are tool.requested and tool.completed "failed", and nobody is asked."""
    async with _world(database, app_pool) as world:
        bot = UUID(world.bot)
        await database.execute(
            """UPDATE tool_grants SET effect='ask' WHERE bot_id=$1
               AND tool_id IN (SELECT id FROM tools WHERE name='time.now')""",
            bot,
        )
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,
                 conditions)
               VALUES(gen_random_uuid(),$1,$2,'No clocks',true,0,'before_tool','block',$3::jsonb)""",
            world.space,
            bot,
            json.dumps([{"kind": "tool_is", "tools": ["time.now"]}]),
        )
        world.reply[0] = _then_done(_calls(("held", "time_now", {"time_zone": "UTC"})))
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What time is it?")

        call = _tool_call_id(run, "held")
        log = await _log(database, run)
        tools = [(kind, data) for kind, data in log if kind.startswith("tool.")]
        assert [kind for kind, _ in tools] == ["tool.requested", "tool.completed"]
        assert (tools[1][1]["outcome"], tools[1][1]["isError"]) == ("failed", True)
        row = await database.fetchrow("SELECT * FROM tool_calls WHERE run_id=$1", run)
        assert row is not None
        assert row["id"] == call
        assert (row["status"], row["is_error"], row["model_call_id"], row["tool_name"]) == (
            "failed",
            True,
            "held",
            # The name the model was given (ToolCallLedger.RecordPendingApproval: call.Name).
            "time_now",
        )
        assert row["approval_request_id"] and row["started_at"] and row["finished_at"]
        assert json.loads(row["result"]) == json.loads(tools[1][1]["preview"])
        assert json.loads(row["arguments"]) == {"time_zone": "UTC"}
        assert row["decided_by_user_id"] is None
        assert (await world.status(run))["status"] == "completed"


async def test_a_space_admin_cancels_a_run_in_a_thread_they_cannot_see(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunService.Cancel: a space admin may stop any run of the space, even in a thread only its
    person sees. The run is asked to stop and its worker ends it, since only a thread that can be
    read is ended on the spot. The answer is the run's summary, as GET shows it to an admin, and
    nothing of the thread. A run of another space is not found."""
    async with _world(database, app_pool) as world:
        member = await Accounts(app_pool)._create(
            f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), first=False, terms=None
        )
        await database.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
            uuid4(),
            world.space,
            member.user_id,
        )
        thread, run = uuid4(), uuid4()
        await database.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,
                 title,last_activity_at)
               VALUES($1,$2,$3,$4,$3,'chat','Private plans',now())""",
            thread,
            world.space,
            member.user_id,
            UUID(world.bot),
        )
        await database.execute(
            """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
                 depth,status,tainted,attempt,last_event_seq)
               VALUES($1,$2,$3,$4,$5,'message',$1,0,'queued',false,0,0)""",
            run,
            world.space,
            thread,
            UUID(world.bot),
            member.user_id,
        )
        other = await seed_runs(database)

        stopped = await world.client.post(f"{world.prefix}/runs/{run}/cancel")

        assert stopped.status_code == 200, stopped.text
        body = stopped.json()
        assert (body["id"], body["status"]) == (str(run), "queued")
        assert "Private plans" not in stopped.text
        assert await database.fetchval(
            "SELECT cancel_requested_at IS NOT NULL FROM runs WHERE id=$1", run
        )
        foreign = await world.client.post(f"{world.prefix}/runs/{other.runs[0]}/cancel")
        assert foreign.status_code == 404
        assert not await database.fetchval(
            "SELECT cancel_requested_at IS NOT NULL FROM runs WHERE id=$1", other.runs[0]
        )

        # The worker ends it for its own person (the other space's run is not its business).
        await database.execute(
            "UPDATE runs SET status='completed',finished_at=now() WHERE id=$1", other.runs[0]
        )
        assert await Runner(app_pool, scripted()).run_one()
        state = await database.fetchrow("SELECT status,status_reason FROM runs WHERE id=$1", run)
        assert state is not None
        assert (state["status"], state["status_reason"]) == ("cancelled", "cancelled_by_user")
        assert [kind for kind, _ in await _log(database, run)][-1] == "run.cancelled"


async def test_a_cancelled_run_places_the_withheld_messages_waiting_behind_it(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """ThreadLine.RunEnded, as RunService.Cancel reaches it: the run's own message joins the
    conversation, then a pending message a rule withheld joins it where people read it and
    starts nothing (AppendMessages: the next positions, each the parent of the next, not
    steering), and the oldest other pending message starts the next run."""
    seed = await seed_runs(database)
    run = seed.runs[0]
    thread = await database.fetchval("SELECT thread_id FROM runs WHERE id=$1", run)
    own, withheld, waiting = uuid4(), uuid4(), uuid4()
    for message, later, held in ((own, 0, False), (withheld, 1, True), (waiting, 2, False)):
        await database.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                 author_user_id,parts,withheld,steers,created_at)
               VALUES($1,$2,$3,$4,NULL,'user',$3,'[{"type":"text","text":"Sample"}]',$5,true,
                 now()+make_interval(secs=>$6))""",
            message,
            seed.space,
            seed.user,
            thread,
            held,
            later,
        )
    await database.execute("UPDATE runs SET trigger_message_id=$2 WHERE id=$1", run, own)
    claim = Claim(run, seed.space, seed.user, "", 0, thread, seed.bot, seed.user)

    async with claim.begin(app_pool) as work:
        row = await work.connection.fetchrow("SELECT * FROM runs WHERE id=$1 FOR UPDATE", run)
        assert row is not None
        await request_cancel(app_pool, work, row)
        await work.commit()

    rows = await database.fetch(
        "SELECT id,position,parent_id,steers,withheld FROM messages WHERE thread_id=$1",
        thread,
    )
    placed = {r["id"]: (r["position"], r["parent_id"], r["steers"]) for r in rows}
    assert placed[own][0] == 1
    assert placed[withheld] == (2, own, False)
    assert placed[waiting][0] is None
    assert (
        await database.fetchval(
            "SELECT status FROM runs WHERE thread_id=$1 AND trigger_message_id=$2", thread, waiting
        )
        == "queued"
    )


async def test_the_answer_that_asks_for_a_held_call_is_kept_and_read_once_when_the_run_resumes(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """PostgresChatHistoryProvider.StoreChatHistoryAsync stores the model's reply when its call
    returns, before any call is decided: one assistant message, under the step's message id, of
    its words and its calls (MessageParts.ToMessage, keepReplyId, the bot's model). A held call
    waits for a person, and RunExecutor.Finish announces that stored reply (RunSession.
    AnnounceStoredMessage: message.completed) before run.waiting. The run that resumes reads it
    from its rows, so the model is given the words once, and the call it asked for is kept once."""
    async with _world(database, app_pool) as world:
        await database.execute(
            """UPDATE tool_grants SET effect='ask' WHERE bot_id=$1
               AND tool_id IN (SELECT id FROM tools WHERE name='time.now')""",
            UUID(world.bot),
        )
        asking = _chunks(
            {
                "role": "assistant",
                "content": "Checking the clock now.",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "held",
                        "type": "function",
                        "function": {"name": "time_now", "arguments": '{"time_zone":"UTC"}'},
                    }
                ],
            },
            "tool_calls",
        )
        world.reply[0] = _then_done(asking)
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What time is it?")
        assert (await world.status(run))["status"] == "waiting"

        call = _tool_call_id(run, "held")
        # The words stream as message.delta under the step's id; usage comes as the provider sends it.
        log = [
            (kind, data)
            for kind, data in await _log(database, run)
            if kind not in {"message.delta", "usage.recorded"}
        ]
        kinds = [kind for kind, _ in log]
        assert kinds[kinds.index("step.started") :] == [
            "step.started",
            "tool.requested",
            "tool.approval_requested",
            "message.completed",
            "run.waiting",
        ]
        step = log[kinds.index("step.started")][1]
        asked = [
            {"type": "text", "text": "Checking the clock now."},
            {
                "type": "tool_call",
                "tool_call_id": str(call),
                "call_id": "held",
                "tool_name": "time_now",
                "arguments": {"time_zone": "UTC"},
            },
        ]
        stored = await database.fetch(
            "SELECT id,role,parts,model,author_bot_id FROM messages WHERE run_id=$1", run
        )
        assert [(r["id"], r["role"], json.loads(r["parts"])) for r in stored] == [
            (UUID(step["messageId"]), "assistant", asked)
        ]
        assert (stored[0]["model"], str(stored[0]["author_bot_id"])) == ("local-test", world.bot)
        completed = log[kinds.index("message.completed")][1]["message"]
        assert (completed["id"], completed["role"]) == (step["messageId"], "assistant")
        assert [
            (p["kind"], p["text"], p["toolCallId"], p["toolName"], p["arguments"])
            for p in completed["parts"]
        ] == [
            ("text", "Checking the clock now.", None, None, None),
            ("tool_call", None, str(call), "time_now", '{"time_zone":"UTC"}'),
        ]

        decided = await world.client.post(
            f"{world.prefix}/tool-calls/{call}/decision", json={"approved": True}
        )
        assert decided.status_code == 200, decided.text
        assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()
        assert (await world.status(run))["status"] == "completed"

        resumed = world.called[-1]["messages"]
        spoken = [m for m in resumed if m["role"] != "system"]
        assert [(m["role"], m.get("content") or None) for m in spoken] == [
            ("user", "What time is it?"),
            ("assistant", "Checking the clock now."),
            ("tool", spoken[2]["content"]),
        ]
        assert [c["id"] for c in spoken[1]["tool_calls"]] == ["held"]
        rows = await database.fetch(
            "SELECT role,parts FROM messages WHERE run_id=$1 ORDER BY position", run
        )
        assert [(r["role"], [p["type"] for p in json.loads(r["parts"])]) for r in rows] == [
            ("assistant", ["text", "tool_call"]),
            ("tool", ["tool_result"]),
            ("assistant", ["text"]),
        ]


def _asks(text: str) -> web.Response:
    return _chunks(
        {
            "role": "assistant",
            "content": text,
            "tool_calls": [
                {
                    "index": 0,
                    "id": "held",
                    "type": "function",
                    "function": {"name": "time_now", "arguments": "{}"},
                }
            ],
        },
        "tool_calls",
    )


def _answered(messages: list[dict[str, Any]]) -> bool:
    """Every call the model is shown is followed by its result, as a provider requires."""
    waiting: set[str] = set()
    for message in messages:
        if message["role"] == "tool":
            waiting.discard(message["tool_call_id"])
            continue
        if waiting:
            return False
        waiting = {call["id"] for call in message.get("tool_calls") or []}
    return not waiting


async def test_a_declined_call_is_answered_in_the_thread_with_what_its_row_says(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """The run that resumes after a person declined is handed the framework's rejection, which
    StoreChatHistoryAsync stores with the row's result (ToolCallLedger.PreferRows): the call that
    asked is answered in the thread, before the reply, and a later run reads both."""
    async with _world(database, app_pool) as world:
        await database.execute(
            """UPDATE tool_grants SET effect='ask' WHERE bot_id=$1
               AND tool_id IN (SELECT id FROM tools WHERE name='time.now')""",
            UUID(world.bot),
        )
        world.reply[0] = _then_done(_asks("Checking."))
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What time is it?")
        call = _tool_call_id(run, "held")
        decided = await world.client.post(
            f"{world.prefix}/tool-calls/{call}/decision",
            json={"approved": False, "reason": "Not now"},
        )
        assert decided.status_code == 200, decided.text
        assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()
        assert (await world.status(run))["status"] == "completed"
        # The model is given the row's result too (ProvideChatHistoryAsync: PreferRows).
        assert [m["content"] for m in world.called[-1]["messages"] if m["role"] == "tool"] == [
            '{"error":"The person declined this call. They said: Not now"}'
        ]

        rows = await database.fetch(
            "SELECT role,parts FROM messages WHERE thread_id=$1 ORDER BY position", UUID(thread)
        )
        assert [(r["role"], [p["type"] for p in json.loads(r["parts"])]) for r in rows] == [
            ("user", ["text"]),
            ("assistant", ["text", "tool_call"]),
            ("tool", ["tool_result"]),
            ("assistant", ["text"]),
        ]
        assert json.loads(rows[2]["parts"]) == [
            {
                "type": "tool_result",
                "tool_call_id": str(call),
                "call_id": "held",
                "is_error": True,
                "result": {"error": "The person declined this call. They said: Not now"},
            }
        ]

        world.reply[0] = lambda body: _chunks({"role": "assistant", "content": "Ok"}, "stop")
        later = await world.run(thread, "Thanks")
        assert (await world.status(later))["status"] == "completed"
        assert _answered(world.called[-1]["messages"])
        assert (
            await database.fetchval(
                "SELECT count(*) FROM messages WHERE thread_id=$1 AND role='tool'", UUID(thread)
            )
            == 1
        )


async def test_a_call_left_unanswered_when_its_run_ended_is_answered_from_its_row(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """PostgresChatHistoryProvider.LoadAndRepair: a run that ended while its call waited for a
    person leaves the call in the thread with no result; ToolCallLedger.ExpirePendingApprovals
    gave its row one. The next run reads the history and stores that result, once, at the end of
    the thread, and the model is given it after the call (MessageOrder.ResultsAfterCalls)."""
    async with _world(database, app_pool) as world:
        await database.execute(
            """UPDATE tool_grants SET effect='ask' WHERE bot_id=$1
               AND tool_id IN (SELECT id FROM tools WHERE name='time.now')""",
            UUID(world.bot),
        )
        world.reply[0] = _then_done(_asks("Checking."))
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What time is it?")
        assert (await world.status(run))["status"] == "waiting"
        stopped = await world.client.post(f"{world.prefix}/runs/{run}/cancel")
        assert stopped.status_code == 200, stopped.text
        assert (await world.status(run))["status"] == "cancelled"

        world.reply[0] = lambda body: _chunks({"role": "assistant", "content": "Ok"}, "stop")
        later = await world.run(thread, "Never mind")
        assert (await world.status(later))["status"] == "completed"
        spoken = [m for m in world.called[-1]["messages"] if m["role"] != "system"]
        assert _answered(spoken)
        assert [m["role"] for m in spoken] == ["user", "assistant", "tool", "user"]
        assert spoken[2]["tool_call_id"] == "held"

        rows = await database.fetch(
            "SELECT role,run_id,parts FROM messages WHERE thread_id=$1 ORDER BY position",
            UUID(thread),
        )
        assert [r["role"] for r in rows] == ["user", "assistant", "user", "tool", "assistant"]
        assert rows[3]["run_id"] == later
        assert json.loads(rows[3]["parts"]) == [
            {
                "type": "tool_result",
                "tool_call_id": str(_tool_call_id(run, "held")),
                "call_id": "held",
                "is_error": True,
                "result": {"error": "The run ended before this call was approved."},
            }
        ]

        world.reply[0] = lambda body: _chunks({"role": "assistant", "content": "Again"}, "stop")
        await world.run(thread, "Once more")
        assert (
            await database.fetchval(
                "SELECT count(*) FROM messages WHERE thread_id=$1 AND role='tool'", UUID(thread)
            )
            == 1
        )


async def test_a_call_left_running_or_without_a_row_by_an_ended_run_is_answered_as_interrupted(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """ToolCallLedger.SettledOutcome, from PostgresChatHistoryProvider.LoadAndRepair: a call of an
    earlier run whose row is still running when that run has ended is completed as interrupted,
    and a call with no row at all is answered as interrupted. Both results are stored once at
    the end of the thread and the model reads each right after its call."""
    async with _world(database, app_pool) as world:
        await database.execute(
            """UPDATE tool_grants SET effect='ask' WHERE bot_id=$1
               AND tool_id IN (SELECT id FROM tools WHERE name='time.now')""",
            UUID(world.bot),
        )
        world.reply[0] = _then_done(_asks("Checking."))
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What time is it?")
        assert (await world.status(run))["status"] == "waiting"
        assert (await world.client.post(f"{world.prefix}/runs/{run}/cancel")).status_code == 200
        held, lost = _tool_call_id(run, "held"), _tool_call_id(run, "lost")
        # A worker that died mid-call leaves the row running; a call can also have no row.
        await database.execute(
            "UPDATE tool_calls SET status='running',result=NULL,finished_at=NULL WHERE id=$1", held
        )
        await database.execute(
            """UPDATE messages SET parts=parts||jsonb_build_array(jsonb_build_object(
                 'type','tool_call','tool_call_id',$2::text,'call_id','lost',
                 'tool_name','time_now','arguments','{}'::jsonb))
               WHERE run_id=$1 AND role='assistant'""",
            run,
            str(lost),
        )

        world.reply[0] = lambda body: _chunks({"role": "assistant", "content": "Ok"}, "stop")
        later = await world.run(thread, "Never mind")
        assert (await world.status(later))["status"] == "completed"
        spoken = [m for m in world.called[-1]["messages"] if m["role"] != "system"]
        assert _answered(spoken)
        assert [m["role"] for m in spoken] == ["user", "assistant", "tool", "tool", "user"]

        row = await database.fetchrow(
            "SELECT status,result,is_error,finished_at FROM tool_calls WHERE id=$1", held
        )
        assert row is not None
        assert (row["status"], json.loads(row["result"]), row["is_error"]) == (
            "interrupted",
            "interrupted, outcome unknown",
            True,
        )
        assert row["finished_at"] is not None
        rows = await database.fetch(
            "SELECT role,run_id,parts FROM messages WHERE thread_id=$1 ORDER BY position",
            UUID(thread),
        )
        assert [r["role"] for r in rows] == ["user", "assistant", "user", "tool", "assistant"]
        assert rows[3]["run_id"] == later
        assert json.loads(rows[3]["parts"]) == [
            {
                "type": "tool_result",
                "tool_call_id": str(call),
                "call_id": name,
                "is_error": True,
                "result": "interrupted, outcome unknown",
            }
            for call, name in ((held, "held"), (lost, "lost"))
        ]

        world.reply[0] = lambda body: _chunks({"role": "assistant", "content": "Again"}, "stop")
        await world.run(thread, "Once more")
        assert (
            await database.fetchval(
                "SELECT count(*) FROM messages WHERE thread_id=$1 AND role='tool'", UUID(thread)
            )
            == 1
        )


def _said_and_calls(text: str | None, *calls: tuple[str, str]) -> web.Response:
    delta: dict[str, object] = {
        "role": "assistant",
        "tool_calls": [
            {
                "index": i,
                "id": call,
                "type": "function",
                "function": {"name": name, "arguments": "{}"},
            }
            for i, (call, name) in enumerate(calls)
        ],
    }
    if text is not None:
        delta["content"] = text
    return _chunks(delta, "tool_calls")


async def test_a_held_call_asked_without_words_begins_its_step_before_it_is_requested(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunSession.BeginStep writes step.started before the model is called, words or none, so
    the reply that only asks for a held call is announced by the step that began it:
    step.started, then the call's tool.requested, then message.completed with the step's
    message id (RunExecutor.Finish: AnnounceStoredMessage), then run.waiting."""
    async with _world(database, app_pool) as world:
        await database.execute(
            """UPDATE tool_grants SET effect='ask' WHERE bot_id=$1
               AND tool_id IN (SELECT id FROM tools WHERE name='time.now')""",
            UUID(world.bot),
        )
        world.reply[0] = _then_done(_said_and_calls(None, ("held", "time_now")))
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What time is it?")
        assert (await world.status(run))["status"] == "waiting"

        log = await _log(database, run)
        kinds = [kind for kind, _ in log if kind not in {"usage.recorded", "message.delivered"}]
        assert kinds == [
            "run.queued",
            "run.started",
            "step.started",
            "tool.requested",
            "tool.approval_requested",
            "message.completed",
            "run.waiting",
        ]
        started = next(data for kind, data in log if kind == "step.started")
        completed = next(data for kind, data in log if kind == "message.completed")
        assert started["step"] == 1
        assert completed["message"]["id"] == started["messageId"]
        assert [part["kind"] for part in completed["message"]["parts"]] == ["tool_call"]
        stored = await database.fetch(
            "SELECT id FROM messages WHERE run_id=$1 AND role='assistant'", run
        )
        assert [str(row["id"]) for row in stored] == [started["messageId"]]


async def test_a_run_stopped_between_model_calls_keeps_what_the_calls_said(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """StoreChatHistoryAsync stores each model call's reply when the call returns, with its step's
    message id, and RunSession.AnnounceStoredMessage announces it before the next step. A stop
    asked for while the next call answers stores nothing of that call (RunSession.EndStep):
    its step is discarded (CloseOpenWork). Each model call is one step (MeteredModelClient)."""
    async with _world(database, app_pool) as world:
        answered: list[int] = []

        async def answer(body: dict[str, Any]) -> web.Response:
            answered.append(1)
            if len(answered) == 1:
                return _said_and_calls("Let me look.", ("c1", "time_now"))
            # A person stops the run while the model answers its second call.
            await database.execute(
                "UPDATE runs SET cancel_requested_at=now() WHERE status='running'"
            )
            return _said_and_calls(" Still looking.", ("c2", "time_now"))

        world.reply[0] = answer
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        # The stop is seen where the second call returns (RunSession.EndStep), never by the
        # lease watch's timing: the watch is not due during the run.
        sent = await world.client.post(
            f"{world.prefix}/threads/{thread}/messages", json={"text": "What time is it?"}
        )
        assert sent.status_code == 202, sent.text
        run = UUID(sent.headers["location"].rsplit("/", 1)[1])
        assert await Runner(
            world.pool,
            Runtime(world.pool, world.vault).execute,
            options=RunOptions(watch_interval=3600),
        ).run_one()
        assert (await world.status(run))["status"] == "cancelled"

        log = await _log(database, run)
        kinds = [kind for kind, _ in log if kind != "message.delta"]
        assert kinds == [
            "run.queued",
            "run.started",
            "step.started",
            "tool.requested",
            "usage.recorded",
            "message.completed",
            "tool.started",
            "tool.completed",
            "step.started",
            "tool.requested",
            "usage.recorded",
            "step.discarded",
            "run.cancelled",
        ]
        steps = [data for kind, data in log if kind == "step.started"]
        assert [step["step"] for step in steps] == [1, 2]
        completed = next(data for kind, data in log if kind == "message.completed")
        assert completed["message"]["id"] == steps[0]["messageId"]
        discarded = next(data for kind, data in log if kind == "step.discarded")
        assert discarded["messageId"] == steps[1]["messageId"]
        kept = json.loads(
            await database.fetchval(
                "SELECT parts FROM messages WHERE id=$1", UUID(completed["message"]["id"])
            )
        )
        assert [p["type"] for p in kept] == ["text", "tool_call"]
        assert kept[0] == {"type": "text", "text": "Let me look."}
        assert kept[1]["call_id"] == "c1"
        assert not await database.fetchval(
            "SELECT count(*) FROM messages WHERE id=$1", UUID(steps[1]["messageId"])
        )


async def _stored(database: asyncpg.Connection, thread: str) -> list[tuple[str, list[Any]]]:
    rows = await database.fetch(
        "SELECT role,parts FROM messages WHERE thread_id=$1::uuid ORDER BY position", thread
    )
    return [(row["role"], json.loads(row["parts"])) for row in rows]


async def test_each_model_call_is_a_step_whose_reply_is_stored_when_the_call_returns(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunEngineTests.A_run_completes_and_its_messages_tool_calls_usage_and_events_are_stored:
    each model call is a step (MeteredModelClient, RunSession.BeginStep), its reply is stored
    when the call returns under the step's message id, its words then its calls
    (PostgresChatHistoryProvider.StoreChatHistoryAsync, MessageParts.ToMessage), and announced
    before its call is decided (RunGovernor.Decide, RunSession.AnnounceStoredMessage). The
    round's results are one tool message, stored with the next reply."""
    async with _world(database, app_pool) as world:
        world.reply[0] = _then_done(
            _said_and_calls("Let me see.", ("c1", "time_now"), ("c2", "time_now"))
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What time is it?")
        assert (await world.status(run))["status"] == "completed"

        log = await _log(database, run)
        assert [kind for kind, _ in log if kind != "message.delta"] == [
            "run.queued",
            "run.started",
            "step.started",
            "tool.requested",
            "tool.requested",
            "usage.recorded",
            "message.completed",
            "tool.started",
            "tool.completed",
            "tool.started",
            "tool.completed",
            "step.started",
            "usage.recorded",
            "message.completed",
            "run.completed",
        ]
        steps = [data for kind, data in log if kind == "step.started"]
        assert [step["step"] for step in steps] == [1, 2]
        completed = [data["message"] for kind, data in log if kind == "message.completed"]
        assert [m["id"] for m in completed] == [step["messageId"] for step in steps]
        deltas = [
            (data["messageId"], data["text"]) for kind, data in log if kind == "message.delta"
        ]
        assert deltas == [(steps[0]["messageId"], "Let me see."), (steps[1]["messageId"], "Done")]
        usage = [data["step"] for kind, data in log if kind == "usage.recorded"]
        assert usage == [1, 2]

        stored = await _stored(database, thread)
        assert [(role, [p["type"] for p in parts]) for role, parts in stored] == [
            ("user", ["text"]),
            ("assistant", ["text", "tool_call", "tool_call"]),
            ("tool", ["tool_result", "tool_result"]),
            ("assistant", ["text"]),
        ]
        assert stored[1][1][0] == {"type": "text", "text": "Let me see."}
        assert [p["call_id"] for p in stored[1][1][1:]] == ["c1", "c2"]
        assert [p["call_id"] for p in stored[2][1]] == ["c1", "c2"]
        rows = {
            str(r["id"]): json.loads(r["result"])
            for r in await database.fetch("SELECT id,result FROM tool_calls WHERE run_id=$1", run)
        }
        assert all(p["result"] == rows[p["tool_call_id"]] for p in stored[2][1])
        assert stored[3][1] == [{"type": "text", "text": "Done"}]
        ids = await database.fetch(
            "SELECT id FROM messages WHERE run_id=$1 AND role='assistant' ORDER BY position", run
        )
        assert [str(r["id"]) for r in ids] == [step["messageId"] for step in steps]

        # The second call read the reply once and both results in one tool message.
        sent = [m for m in world.called[-1]["messages"] if m["role"] != "system"]
        assert [m["role"] for m in sent] == ["user", "assistant", "tool", "tool"]
        assert [c["id"] for c in sent[1]["tool_calls"]] == ["c1", "c2"]


async def test_a_worker_lost_after_a_call_returned_keeps_its_reply_and_answers_it_from_the_row(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunEngineTests.Killing_during_a_side_effecting_tool...: the reply of a model call that
    returned is stored already, so the next execution discards no step for it. A call whose row
    settled before the worker was lost is answered from its row when the history loads
    (PostgresChatHistoryProvider.LoadAndRepair, ToolCallLedger.SettledOutcome), this run's own
    included, and the call does not run again."""
    async with _world(database, app_pool) as world:
        answered: list[int] = []

        async def answer(body: dict[str, Any]) -> web.Response:
            answered.append(1)
            if len(answered) == 1:
                return _said_and_calls("Let me look.", ("c1", "time_now"))
            if len(answered) == 2:
                # The worker loses the run while its second call answers.
                await database.execute(
                    "UPDATE runs SET lease_owner='another' WHERE status='running'"
                )
                return _chunks({"role": "assistant", "content": "Lost"}, "stop")
            return _chunks({"role": "assistant", "content": "It is late."}, "stop")

        world.reply[0] = answer
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        with pytest.raises(LeaseLost):
            await world.run(thread, "What time is it?")
        run = UUID(
            await database.fetchval("SELECT id::text FROM runs WHERE thread_id=$1::uuid", thread)
        )
        await database.execute(
            "UPDATE runs SET lease_expires_at=now()-interval '1 second' WHERE id=$1", run
        )
        assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()
        assert (await world.status(run))["status"] == "completed"

        log = await _log(database, run)
        kinds = [kind for kind, _ in log if kind != "message.delta"]
        assert "step.discarded" not in kinds
        assert kinds.count("tool.started") == 1
        steps = [data for kind, data in log if kind == "step.started"]
        completed = [data["message"]["id"] for kind, data in log if kind == "message.completed"]
        assert completed == [steps[0]["messageId"], steps[-1]["messageId"]]

        stored = await _stored(database, thread)
        assert [(role, [p["type"] for p in parts]) for role, parts in stored] == [
            ("user", ["text"]),
            ("assistant", ["text", "tool_call"]),
            ("tool", ["tool_result"]),
            ("assistant", ["text"]),
        ]
        row = await database.fetchrow("SELECT status,result FROM tool_calls WHERE run_id=$1", run)
        assert row is not None
        assert row["status"] == "completed"
        assert stored[2][1][0]["result"] == json.loads(row["result"])
        assert stored[3][1] == [{"type": "text", "text": "It is late."}]


_WORD = "tangerine-41"


def _stream(*deltas: dict[str, Any], finish: str = "stop") -> web.Response:
    """A provider's answer in several chunks, as a stream splits it."""
    chunks: list[dict[str, Any]] = [
        {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in deltas
    ]
    chunks[-1]["choices"][0]["finish_reason"] = finish
    chunks.append(
        {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11}}
    )
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return web.Response(text=body, content_type="text/event-stream")


async def _reply_rule(world: Any, name: str, effect: str) -> UUID:
    rule = uuid4()
    await world.database.execute(
        """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,
             conditions)
           VALUES($1,$2,$3,$4,true,0,'before_reply',$5,$6::jsonb)""",
        rule,
        world.space,
        UUID(world.bot),
        name,
        effect,
        json.dumps([{"kind": "text_contains", "entries": [_WORD]}]),
    )
    return rule


def _fired(log: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    return [data for kind, data in log if kind == "rule.fired"]


async def test_a_redacted_streamed_reply_never_puts_the_matched_text_on_the_wire_or_in_the_thread(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunRuleTests.A_redacted_streamed_reply_never_puts_the_matched_text_on_the_wire_or_in_the_
    thread: the word split across two chunks is still found (ReplyRules holds the whole answer),
    the reply is stored and streamed as the rule leaves it, and the rule is written to the log
    (RunRules.Check: rule.fired) when the call returns, before its words are shown."""
    async with _world(database, app_pool) as world:
        rule = await _reply_rule(world, "Never say the word", "redact")
        world.reply[0] = lambda body: _stream(
            {"role": "assistant", "content": "The word is tange"},
            {"content": "rine-41, keep it safe."},
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What is the word?")
        assert (await world.status(run))["status"] == "completed"

        expected = "The word is [redacted], keep it safe."
        log = await _log(database, run)
        assert all("tange" not in json.dumps(data) for _, data in log)
        assert "".join(data["text"] for kind, data in log if kind == "message.delta") == expected
        assert [kind for kind, _ in log] == [
            "run.queued",
            "run.started",
            "step.started",
            "rule.fired",
            "message.delta",
            "usage.recorded",
            "message.completed",
            "run.completed",
        ]
        assert _fired(log) == [
            {
                "ruleId": str(rule),
                "ruleName": "Never say the word",
                "checkpoint": "before_reply",
                "effect": "redact",
                "why": _fired(log)[0]["why"],
                "toolCallId": None,
            }
        ]
        assert _fired(log)[0]["why"]
        assert await _stored(database, thread) == [
            ("user", [{"type": "text", "text": "What is the word?"}]),
            ("assistant", [{"type": "text", "text": expected}]),
        ]


async def test_a_blocked_reply_is_replaced_by_a_sentence_that_names_the_rule(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunRuleTests.A_blocked_reply_is_replaced_by_a_sentence_that_names_the_rule: RunGovernor.
    RuleOnReply answers a block with the sentence that names the rule and why, which is stored
    and shown in the reply's place, and the run goes on to complete."""
    async with _world(database, app_pool) as world:
        await _reply_rule(world, "Never say the word", "block")
        world.reply[0] = lambda body: _stream(
            {"role": "assistant", "content": "The word is tange"}, {"content": "rine-41."}
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What is the word?")
        status = await world.status(run)
        assert status["status"] == "completed"

        log = await _log(database, run)
        assert all("tange" not in json.dumps(data) for _, data in log)
        [fired] = _fired(log)
        assert (fired["checkpoint"], fired["effect"]) == ("before_reply", "block")
        withheld = f'[This reply was withheld by the rule "Never say the word": {fired["why"]}.]'
        assert [kind for kind, _ in log] == [
            "run.queued",
            "run.started",
            "step.started",
            "rule.fired",
            "message.delta",
            "usage.recorded",
            "message.completed",
            "run.completed",
        ]
        assert [data["text"] for kind, data in log if kind == "message.delta"] == [withheld]
        stored = await _stored(database, thread)
        assert stored[-1] == ("assistant", [{"type": "text", "text": withheld}])
        completed = next(data for kind, data in log if kind == "message.completed")
        assert completed["message"]["parts"][0]["text"] == withheld


async def test_a_stop_rule_on_a_reply_ends_the_run_and_keeps_the_reply_out(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunRuleTests.A_stop_rule_on_a_reply_ends_the_run_and_keeps_the_reply_out: a stop ends the
    run by the rule (RunSession.EndByRule): it fails with stopped_by_rule and the sentence that
    names the rule (RunExecutor.WhyItStopped), the reply is not stored, its step is discarded
    (CloseOpenWork), and no call the reply asked for runs."""
    async with _world(database, app_pool) as world:
        await _reply_rule(world, "Stop at the word", "stop")
        world.reply[0] = _then_done(
            _stream(
                {"role": "assistant", "content": f"The word is {_WORD}."},
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "time_now", "arguments": "{}"},
                        }
                    ]
                },
                finish="tool_calls",
            )
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What is the word?")

        log = await _log(database, run)
        assert all(_WORD not in json.dumps(data) for _, data in log)
        [fired] = _fired(log)
        assert (fired["checkpoint"], fired["effect"]) == ("before_reply", "stop")
        stopped = f'Stopped by the rule "Stop at the word": {fired["why"]}.'
        row = await database.fetchrow(
            "SELECT status,status_reason,error FROM runs WHERE id=$1", run
        )
        assert row is not None
        assert (row["status"], row["status_reason"]) == ("failed", "stopped_by_rule")
        assert json.loads(row["error"]) == {"code": "stopped_by_rule", "message": stopped}
        kinds = [kind for kind, _ in log if kind != "message.delta"]
        assert kinds == [
            "run.queued",
            "run.started",
            "step.started",
            "rule.fired",
            "tool.requested",
            "usage.recorded",
            "step.discarded",
            "run.failed",
        ]
        assert log[-1][1]["error"] == {"kind": "stopped_by_rule", "message": stopped}
        assert len(world.called) == 1
        assert not await database.fetchval(
            "SELECT count(*) FROM tool_calls WHERE run_id=$1 AND started_at IS NOT NULL", run
        )
        assert await _stored(database, thread) == [
            ("user", [{"type": "text", "text": "What is the word?"}])
        ]


async def test_the_reasoning_of_a_bot_with_a_rule_on_replies_is_kept_as_the_rule_leaves_it(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """ReplyRules.RuleSaid: the reasoning and the words of a reply are each ruled on as one
    whole, the reasoning first, and both are kept as the rules leave them, reasoning then
    words then calls (MessageParts.ToMessage). Each that a rule applies to is written to the
    log (RunRules.Check)."""
    async with _world(database, app_pool) as world:
        await _reply_rule(world, "Never say the word", "redact")
        world.reply[0] = lambda body: _stream(
            {"role": "assistant", "reasoning_content": "The word is tange"},
            {"reasoning_content": "rine-41, so I say it."},
            {"content": f"It is {_WORD}."},
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What is the word?")
        assert (await world.status(run))["status"] == "completed"

        log = await _log(database, run)
        assert all("tange" not in json.dumps(data) for _, data in log)
        assert [data["effect"] for data in _fired(log)] == ["redact", "redact"]
        assert [(data["kind"], data["text"]) for kind, data in log if kind == "message.delta"] == [
            ("reasoning", "The word is [redacted], so I say it."),
            ("text", "It is [redacted]."),
        ]
        assert (await _stored(database, thread))[-1] == (
            "assistant",
            [
                {"type": "reasoning", "text": "The word is [redacted], so I say it."},
                {"type": "text", "text": "It is [redacted]."},
            ],
        )


async def test_a_ruled_reply_is_shown_before_the_calls_it_asked_for(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """ReplyRules yields the ruled words as one update ahead of the held ones that carry the
    calls, so AgentEventTranslator writes rule.fired, then the words, then tool.requested, then
    the call's usage (UsageContent), all after step.started; the reply is announced before its
    call starts (RunGovernor.Decide)."""
    async with _world(database, app_pool) as world:
        await _reply_rule(world, "Never say the word", "redact")
        world.reply[0] = _then_done(
            _stream(
                {"role": "assistant", "content": f"Checking {_WORD}."},
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "time_now", "arguments": "{}"},
                        }
                    ]
                },
                finish="tool_calls",
            )
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What is the word?")
        assert (await world.status(run))["status"] == "completed"

        log = await _log(database, run)
        assert [kind for kind, _ in log] == [
            "run.queued",
            "run.started",
            "step.started",
            "rule.fired",
            "message.delta",
            "tool.requested",
            "usage.recorded",
            "message.completed",
            "tool.started",
            "tool.completed",
            "step.started",
            "message.delta",
            "usage.recorded",
            "message.completed",
            "run.completed",
        ]
        assert (await _stored(database, thread))[1][1][0] == {
            "type": "text",
            "text": "Checking [redacted].",
        }


async def test_a_resumed_round_hands_the_model_each_settled_call_as_its_row_says(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """A round of two held calls: the rules refuse one before anyone is asked (ToolCallLedger.
    RefuseHeld settles its row), and a person is asked about the other. Its answer is handed
    over alone (RunExecutor: ToAnswers reads the asked calls only), and whatever the framework
    made for the call that was refused, every model call is given the result its row says
    (PostgresChatHistoryProvider.ProvideChatHistoryAsync: ToolCallLedger.PreferRows). The round's
    results are stored once, from the rows, before the reply."""
    async with _world(database, app_pool) as world:
        bot = UUID(world.bot)
        await database.execute(
            """UPDATE tool_grants SET effect='ask' WHERE bot_id=$1
               AND tool_id IN (SELECT id FROM tools WHERE name='time.now')""",
            bot,
        )
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,
                 conditions)
               VALUES(gen_random_uuid(),$1,$2,'No Mars',true,0,'before_tool','block',$3::jsonb)""",
            world.space,
            bot,
            json.dumps([{"kind": "text_contains", "entries": ["Mars"]}]),
        )
        world.reply[0] = _then_done(
            _calls(
                ("held", "time_now", {"time_zone": "UTC"}),
                ("refused", "time_now", {"time_zone": "Mars"}),
            )
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "What time is it?")
        assert (await world.status(run))["status"] == "waiting"
        refused = await database.fetchrow(
            "SELECT status,result FROM tool_calls WHERE run_id=$1 AND model_call_id='refused'", run
        )
        assert refused is not None
        assert refused["status"] == "failed"
        said = json.loads(refused["result"])

        held = _tool_call_id(run, "held")
        decided = await world.client.post(
            f"{world.prefix}/tool-calls/{held}/decision", json={"approved": True}
        )
        assert decided.status_code == 200, decided.text
        assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()
        assert (await world.status(run))["status"] == "completed"
        assert len(world.called) == 2

        sent = [m for m in world.called[-1]["messages"] if m["role"] != "system"]
        assert [m["role"] for m in sent] == ["user", "assistant", "tool", "tool"]
        assert [c["id"] for c in sent[1]["tool_calls"]] == ["held", "refused"]
        answers = {m["tool_call_id"]: m["content"] for m in sent[2:]}
        row = await database.fetchval(
            "SELECT result FROM tool_calls WHERE run_id=$1 AND model_call_id='held'", run
        )
        assert json.loads(answers["held"]) == json.loads(row)
        assert answers["refused"] == json.dumps(said, separators=(",", ":"))

        stored = await _stored(database, thread)
        assert [(role, [p["type"] for p in parts]) for role, parts in stored] == [
            ("user", ["text"]),
            ("assistant", ["tool_call", "tool_call"]),
            ("tool", ["tool_result", "tool_result"]),
            ("assistant", ["text"]),
        ]
        assert [(p["call_id"], p["is_error"], p["result"]) for p in stored[2][1]] == [
            ("held", False, json.loads(row)),
            ("refused", True, said),
        ]
        log = await _log(database, run)
        assert [c for k, c in _tools(log) if k == "tool.completed"] == [
            str(_tool_call_id(run, "refused")),
            str(held),
        ]
