"""What a tool call row's cleared_at says, and how the worker reads a person's approval.

Ported from the reference engine. ToolCall.ClearedAt is written by ToolCallLedger.Clear alone,
when a rule check lets a held call go on with no person; it never stands for a person's
approval (JudgedAskTests: a call a person was asked about keeps ClearedAt null). Which answers
an execution hands over is read from the log and the conversation, never from a mark on the
row: RunExecutor.LoadRun takes the approval requests the run last went to wait on
(ReadLastApprovalRequests) whose call has no result in the conversation (ListAnsweredCalls),
and answers each from its row (ToAnswers). The card limit counts every earlier card call of
the run (RunContext.EarlierCallsOfSameTool; RunConversationTests.
The_card_limit_carries_across_an_approval_pause_and_resume), and the reply quote is the latest
successful reply_to call of the run (RunExecutor.ApplyReplyQuote, ListSuccessfulCalls).
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from aiohttp import web
from test_event_parity_runs_postgres import _calls
from test_run_shaping_postgres import _chunks, _World, _world

from drover.agents.history import _tool_call_id
from drover.data import DatabasePool
from drover.worker.execute import Runner
from drover.worker.ledger import Claim
from drover.worker.runtime import Runtime
from drover.worker.tools import Governor

_CARD: dict[str, object] = {"kind": "replies", "title": "Next step", "replies": ["Yes", "No"]}


def _script(*responses: web.Response) -> Any:
    """The model's replies in order, then "Done" for every call after them."""
    left = list(responses)

    def answer(body: dict[str, Any]) -> web.Response:
        if left:
            return left.pop(0)
        return _chunks({"role": "assistant", "content": "Done"}, "stop")

    return answer


async def _ask(database: asyncpg.Connection, bot: str, name: str) -> None:
    await database.execute(
        """UPDATE tool_grants SET effect='ask' WHERE bot_id=$1
           AND tool_id IN (SELECT id FROM tools WHERE name=$2)""",
        UUID(bot),
        name,
    )


async def _thread(world: _World) -> str:
    created = await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")
    return str(created.json()["id"])


async def _decide(world: _World, call: UUID, approved: bool) -> None:
    decided = await world.client.post(
        f"{world.prefix}/tool-calls/{call}/decision", json={"approved": approved}
    )
    assert decided.status_code == 200, decided.text


async def _resume(world: _World) -> None:
    assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()


async def _claim(database: asyncpg.Connection, run: UUID) -> Claim:
    """The run as an execution that has just taken its lease holds it."""
    owner = "worker-" + uuid4().hex
    row = await database.fetchrow(
        """WITH taken AS (
             UPDATE runs SET status='running',lease_owner=$2,attempt=attempt+1,
               lease_expires_at=clock_timestamp()+interval '5 minutes'
             WHERE id=$1 RETURNING *)
           SELECT r.space_id,r.principal_user_id,r.thread_id,r.bot_id,r.attempt,
             h.audience_user_id
           FROM taken r JOIN threads h ON h.id=r.thread_id""",
        run,
        owner,
    )
    assert row is not None
    return Claim(
        run,
        row["space_id"],
        row["principal_user_id"],
        owner,
        row["attempt"],
        row["thread_id"],
        row["bot_id"],
        row["audience_user_id"],
    )


async def test_a_call_a_person_approved_never_records_a_clear(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """JudgedAskTests.A_mixed_stop_answers_the_cleared_call_and_the_asked_call_together: the call
    a person was asked about keeps ClearedAt null, before and after it runs, and its row names who
    decided it (ToolCallLedger.WasApprovedByAPerson)."""
    async with _world(database, app_pool) as world:
        await _ask(database, world.bot, "time.now")
        world.reply[0] = _script(_calls(("held", "time_now", {})))
        run = await world.run(await _thread(world), "What time is it?")
        assert (await world.status(run))["status"] == "waiting"
        call = _tool_call_id(run, "held")
        await _decide(world, call, True)

        await _resume(world)

        assert (await world.status(run))["status"] == "completed"
        row = await database.fetchrow("SELECT * FROM tool_calls WHERE id=$1", call)
        assert row is not None
        assert (row["status"], row["is_error"]) == ("completed", False)
        assert row["decided_by_user_id"] is not None
        assert row["cleared_at"] is None


async def test_a_call_a_person_denied_never_records_a_clear(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """ToolDecisions.Deny writes the denial on the row; nothing marks it cleared when the run
    goes on and ends (ToolCallLedger.Clear is the only writer of ClearedAt)."""
    async with _world(database, app_pool) as world:
        await _ask(database, world.bot, "time.now")
        world.reply[0] = _script(_calls(("held", "time_now", {})))
        run = await world.run(await _thread(world), "What time is it?")
        call = _tool_call_id(run, "held")
        await _decide(world, call, False)

        await _resume(world)

        assert (await world.status(run))["status"] == "completed"
        row = await database.fetchrow("SELECT status,cleared_at FROM tool_calls WHERE id=$1", call)
        assert row is not None
        assert (row["status"], row["cleared_at"]) == ("denied", None)


async def test_only_the_requests_of_the_last_wait_are_answered_and_not_once_they_have_a_result(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunExecutor.ReadLastApprovalRequests: the requests between the run's last two waits are
    the ones handed over; one asked before an earlier wait is not, whatever its row says.
    ListAnsweredCalls: a request whose call already has a result in the conversation is not
    handed over again, as that would put a second result after later messages."""
    async with _world(database, app_pool) as world:
        await _ask(database, world.bot, "time.now")
        world.reply[0] = _script(
            _calls(("first", "time_now", {})), _calls(("second", "time_now", {}))
        )
        run = await world.run(await _thread(world), "What time is it?")
        first = _tool_call_id(run, "first")
        await _decide(world, first, True)
        await _resume(world)
        assert (await world.status(run))["status"] == "waiting"
        second = _tool_call_id(run, "second")
        await _decide(world, second, True)
        rows = {
            row["id"]: row
            for row in await database.fetch(
                "SELECT id,status,approval_request_id FROM tool_calls WHERE run_id=$1", run
            )
        }
        assert rows[first]["status"] == "completed"
        assert rows[second]["status"] == "approved"

        claim = await _claim(database, run)
        _, answers = await Governor(app_pool, claim).prepare()
        assert [(a.request_id, a.approved) for a in answers] == [
            (rows[second]["approval_request_id"], True)
        ]

        # Its call has a result in the conversation now: the answer is not handed over again.
        await database.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                 author_bot_id,run_id,parts)
               SELECT $1,space_id,audience_user_id,id,
                 (SELECT max(position)+1 FROM messages WHERE thread_id=$2),'tool',bot_id,$3,$4::jsonb
               FROM threads WHERE id=$2""",
            uuid4(),
            claim.thread,
            run,
            json.dumps(
                [
                    {
                        "type": "tool_result",
                        "tool_call_id": str(second),
                        "call_id": "second",
                        "is_error": False,
                        "result": {"ok": True},
                    }
                ]
            ),
        )
        _, answers = await Governor(app_pool, claim).prepare()
        assert answers == []


async def test_the_card_limit_carries_across_an_approval_pause_and_resume(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunConversationTests.The_card_limit_carries_across_an_approval_pause_and_resume: three
    cards before the pause, and the fourth after it is refused with the reference's sentence
    (ConversationCards.Write: "A reply can show at most 3 cards.")."""
    async with _world(database, app_pool) as world:
        await _ask(database, world.bot, "time.now")
        world.reply[0] = _script(
            _calls(
                ("card-1", "conversation_show", _CARD),
                ("card-2", "conversation_show", _CARD),
                ("card-3", "conversation_show", _CARD),
            ),
            _calls(("approval", "time_now", {})),
            _calls(("card-4", "conversation_show", _CARD)),
        )
        run = await world.run(await _thread(world), "Show the cards")
        assert (await world.status(run))["status"] == "waiting"
        cards = [_tool_call_id(run, f"card-{n}") for n in range(1, 5)]
        before = await database.fetch(
            "SELECT id,status FROM tool_calls WHERE id=ANY($1::uuid[])", cards
        )
        assert sorted(row["status"] for row in before) == ["completed"] * 3

        await _decide(world, _tool_call_id(run, "approval"), True)
        await _resume(world)

        assert (await world.status(run))["status"] == "completed"
        rows = {
            row["id"]: row
            for row in await database.fetch(
                "SELECT id,status,result FROM tool_calls WHERE id=ANY($1::uuid[])", cards
            )
        }
        assert [rows[c]["status"] for c in cards] == ["completed"] * 3 + ["failed"]
        assert json.loads(rows[cards[3]]["result"]) == {
            "error": "A reply can show at most 3 cards."
        }


async def test_the_reply_quotes_the_latest_reply_to_call_that_names_a_message(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunExecutor.ApplyReplyQuote: of the run's successful reply_to calls, newest first
    (ListSuccessfulCalls), the first whose result names a message is the one quoted
    (ConversationReply.SelectedMessage). A later call that only listed messages does not
    take the quote away."""
    async with _world(database, app_pool) as world:
        thread = await _thread(world)

        async def chosen() -> str:
            return str(
                await database.fetchval(
                    """SELECT id FROM messages WHERE thread_id=$1 AND role='user'
                       ORDER BY position DESC LIMIT 1""",
                    UUID(thread),
                )
            )

        script: list[Any] = []

        async def answer(body: dict[str, Any]) -> web.Response:
            script.append(1)
            if len(script) == 1:
                return _calls(("pick", "conversation_reply_to", {"message_id": await chosen()}))
            if len(script) == 2:
                return _calls(("list", "conversation_reply_to", {}))
            return _chunks({"role": "assistant", "content": "Here is my answer."}, "stop")

        world.reply[0] = answer
        run = await world.run(thread, "Please answer this one.")

        assert (await world.status(run))["status"] == "completed"
        parts = json.loads(
            await database.fetchval(
                """SELECT parts FROM messages WHERE run_id=$1 AND role='assistant'
                   ORDER BY position DESC LIMIT 1""",
                run,
            )
        )
        assert [part["type"] for part in parts] == ["quote", "text"]
        assert parts[0]["message_id"] == await chosen()


async def test_ask_rule_only_holds_the_matching_call(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,conditions)
               VALUES(gen_random_uuid(),$1,$2,'Review UTC',true,0,'before_tool','ask',$3::jsonb)""",
            world.space,
            UUID(world.bot),
            json.dumps([{"kind": "text_contains", "entries": ["UTC"]}]),
        )
        world.reply[0] = _script(
            _calls(("clear", "time_now", {"time_zone": "Europe/Paris"})),
            _calls(("review", "time_now", {"time_zone": "UTC"})),
        )
        run = await world.run(await _thread(world), "Check two time zones")
        assert (await world.status(run))["status"] == "waiting"
        calls = await database.fetch(
            "SELECT model_call_id,status,cleared_at FROM tool_calls WHERE run_id=$1 ORDER BY model_call_id",
            run,
        )
        assert [
            (row["model_call_id"], row["status"], row["cleared_at"] is not None) for row in calls
        ] == [("clear", "completed", True), ("review", "pending_approval", False)]
        await _decide(world, _tool_call_id(run, "review"), True)
        await _resume(world)
        assert (await world.status(run))["status"] == "completed"
