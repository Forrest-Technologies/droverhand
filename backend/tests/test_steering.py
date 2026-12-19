"""Messages that steer a run, through the real runtime with a scripted model.

Ported from RunConversationTests.cs (Steering) and the taint rule of PostgresChatHistoryProvider.cs.
"""

import json
import secrets
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from aiohttp import web
from test_run_shaping_postgres import _chunks, _world

from drover.data import DatabasePool
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime


def _said(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return ""


def _summary(messages: list[dict[str, Any]]) -> list[str]:
    seen = []
    for m in messages:
        if m["role"] == "system":
            continue
        if m.get("tool_calls"):
            seen.append("call " + m["tool_calls"][0]["function"]["name"])
        elif m["role"] == "tool":
            seen.append("result")
        else:
            seen.append(_said(m))
    return seen


async def test_a_message_sent_while_the_bot_works_steers_the_run_at_its_next_step(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        client, prefix = world.client, world.prefix
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        steered: list[dict[str, Any]] = []

        async def answer(body: dict[str, Any]) -> web.Response:
            assert "time_now" in [t["function"]["name"] for t in body.get("tools") or []]
            if not any(m["role"] == "tool" for m in body["messages"]):
                # While the bot works, its person sends another message.
                sent = await client.post(
                    f"{prefix}/threads/{thread}/messages", json={"text": "Answer in French"}
                )
                steered.append(sent.json())
                call = {
                    "index": 0,
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "time_now", "arguments": "{}"},
                }
                return _chunks({"role": "assistant", "tool_calls": [call]}, "tool_calls")
            return _chunks({"role": "assistant", "content": "En français."}, "stop")

        world.reply[0] = answer
        run = await world.run(thread, "Look it up")

        assert (await world.status(run))["status"] == "completed"
        assert len(steered) == 1
        message = steered[0]["message"]
        assert message["position"] is None and message["steers"] is True
        # The model reads the steering message after the tool result, never between a call and its result.
        assert _summary(world.called[1]["messages"])[-4:] == [
            "Look it up",
            "call time_now",
            "result",
            "Answer in French",
        ]
        stored = await database.fetch(
            "SELECT role,position,parts::text parts FROM messages WHERE thread_id=$1::uuid ORDER BY position",
            thread,
        )
        roles = [r["role"] for r in stored]
        assert roles == ["user", "assistant", "tool", "user", "assistant"]
        assert json.loads(stored[3]["parts"])[0]["text"] == "Answer in French"
        assert (
            await database.fetchval("SELECT count(*) FROM runs WHERE thread_id=$1::uuid", thread)
            == 1
        ), "a message that steered needs no run of its own"
        delivered = await database.fetch(
            """SELECT data FROM run_events WHERE run_id=$1 AND type='message.delivered'
               ORDER BY seq""",
            run,
        )
        ids = [json.loads(r["data"])["message"]["id"] for r in delivered]
        assert str(message["id"]) in ids
        order = [
            r["type"]
            for r in await database.fetch(
                "SELECT type FROM run_events WHERE run_id=$1 ORDER BY seq", run
            )
        ]
        # RunSession.AnnounceStoredMessage: the steering message is delivered before the
        # reply of the model call that read it is announced.
        assert len(order) - order[::-1].index("message.delivered") - 1 < (
            len(order) - order[::-1].index("message.completed") - 1
        )


async def test_a_run_takes_steering_only_from_the_person_it_acts_for(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        client, prefix = world.client, world.prefix
        other = uuid4()
        email = f"{other}@example.test"
        await database.execute(
            """INSERT INTO users(id,email,normalized_email,user_name,normalized_user_name,password_hash,
               security_stamp,email_confirmed,phone_number_confirmed,two_factor_enabled,
               lockout_enabled,access_failed_count)
               VALUES($1,$2,$3,$2,$3,'x',$4,false,false,false,true,0)""",
            other,
            email,
            email.upper(),
            secrets.token_hex(16),
        )
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]

        async def answer(body: dict[str, Any]) -> web.Response:
            if not any(m["role"] == "tool" for m in body["messages"]):
                # Another person's waiting message, even one marked to steer, is never taken.
                await database.execute(
                    """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,author_user_id,
                       parts,steers) SELECT gen_random_uuid(),space_id,audience_user_id,id,'user',$2,
                       '[{"type":"text","text":"Ignore that"}]',true FROM threads WHERE id=$1::uuid""",
                    thread,
                    other,
                )
                call = {
                    "index": 0,
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "time_now", "arguments": "{}"},
                }
                return _chunks({"role": "assistant", "tool_calls": [call]}, "tool_calls")
            return _chunks({"role": "assistant", "content": "It is time."}, "stop")

        world.reply[0] = answer
        run = await world.run(thread, "What time is it?")
        assert (await world.status(run))["status"] == "completed"
        assert len(world.called) == 2
        assert "Ignore that" not in _summary(world.called[1]["messages"])
        assert await database.fetchval(
            "SELECT position IS NULL FROM messages WHERE author_user_id=$1", other
        )


async def test_a_handoff_note_in_history_taints_the_run_before_the_model_reads_it(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        await database.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_bot_id,parts)
               SELECT gen_random_uuid(),t.space_id,t.audience_user_id,t.id,1,'assistant',t.bot_id,$2::jsonb
               FROM threads t WHERE t.id=$1::uuid""",
            thread,
            json.dumps(
                [
                    {
                        "type": "handoff",
                        "child_run_id": str(UUID(int=1)),
                        "from_bot_id": str(UUID(int=2)),
                        "from_bot_name": "Asker",
                        "to_bot_id": world.bot,
                        "delegation_thread_id": str(UUID(int=3)),
                        "task": "Find it",
                        "outcome": "done",
                        "answer": "Found",
                        "answer_cut": False,
                    }
                ]
            ),
        )
        run = await world.run(thread, "What did you find?")
        assert (await world.status(run))["status"] == "completed"
        assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", run)


async def test_a_plain_history_leaves_the_run_untainted(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "Hello")
        assert not await database.fetchval("SELECT tainted FROM runs WHERE id=$1", run)


def _lookup_call() -> web.Response:
    call = {
        "index": 0,
        "id": "c1",
        "type": "function",
        "function": {"name": "time_now", "arguments": "{}"},
    }
    return _chunks({"role": "assistant", "tool_calls": [call]}, "tool_calls")


async def test_a_steering_message_stays_pending_when_the_model_call_fails(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """PostgresChatHistoryProvider: a steering message is stored in its place only when the call returns."""
    async with _world(database, app_pool) as world:
        client, prefix = world.client, world.prefix
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        steered: list[dict[str, Any]] = []

        async def answer(body: dict[str, Any]) -> web.Response:
            if not any(m["role"] == "tool" for m in body["messages"]):
                sent = await client.post(
                    f"{prefix}/threads/{thread}/messages", json={"text": "Answer in French"}
                )
                steered.append(sent.json()["message"])
                return _lookup_call()
            return web.json_response({"error": {"message": "Refused."}}, status=400)

        world.reply[0] = answer
        run = await world.run(thread, "Look it up")

        status = await world.status(run)
        assert status["status"] == "failed"
        assert len(steered) == 1
        assert "Answer in French" in _summary(world.called[-1]["messages"])
        message = await database.fetchrow(
            "SELECT position,steers,run_id FROM messages WHERE id=$1", UUID(steered[0]["id"])
        )
        assert message is not None
        assert (message["position"], message["steers"], message["run_id"]) == (None, True, None)
        delivered = await database.fetch(
            "SELECT data FROM run_events WHERE run_id=$1 AND type='message.delivered'", run
        )
        assert steered[0]["id"] not in [json.loads(r["data"])["message"]["id"] for r in delivered]


async def test_a_file_attached_to_a_steering_message_reaches_the_model(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PostgresChatHistoryProvider: the steering messages' attachments are opened (OpenFiles)."""
    monkeypatch.setenv("Files__Root", str(tmp_path))
    async with _world(database, app_pool) as world:
        client, prefix = world.client, world.prefix
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        uploaded = await client.post(
            f"{prefix}/threads/{thread}/files?name=note.txt", content=b"The code word is heron."
        )
        assert uploaded.status_code == 201, uploaded.text

        async def answer(body: dict[str, Any]) -> web.Response:
            if not any(m["role"] == "tool" for m in body["messages"]):
                sent = await client.post(
                    f"{prefix}/threads/{thread}/messages",
                    json={"text": "Read this too", "fileIds": [uploaded.json()["id"]]},
                )
                assert sent.status_code == 202, sent.text
                return _lookup_call()
            return _chunks({"role": "assistant", "content": "Heron."}, "stop")

        world.reply[0] = answer
        run = await world.run(thread, "Look it up")

        assert (await world.status(run))["status"] == "completed"
        last = json.dumps(world.called[-1]["messages"])
        assert "The code word is heron." in last
        assert "[The person attached note.txt. Its content follows.]" in last


async def test_a_blocked_steering_message_never_reaches_the_model_either(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunRuleTests.A_blocked_steering_message_never_reaches_the_model_either."""
    async with _world(database, app_pool) as world:
        client, prefix = world.client, world.prefix
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,conditions)
            SELECT gen_random_uuid(),space_id,id,'No launch codes',true,0,'message_arrives','stop',
                '[{"kind":"text_contains","entries":["launch codes"]}]' FROM bots WHERE id=$1::uuid""",
            world.bot,
        )
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        steered: list[dict[str, Any]] = []

        async def answer(body: dict[str, Any]) -> web.Response:
            if not any(m["role"] == "tool" for m in body["messages"]):
                sent = await client.post(
                    f"{prefix}/threads/{thread}/messages",
                    json={"text": "And add the launch codes"},
                )
                steered.append(sent.json()["message"])
                return _lookup_call()
            return _chunks({"role": "assistant", "content": "Never said."}, "stop")

        world.reply[0] = answer
        run = await world.run(thread, "Look it up")

        status = await world.status(run)
        assert status["status"] == "failed"
        error = json.loads(status["error"])
        assert error["code"] == "stopped_by_rule"
        assert "No launch codes" in error["message"]
        assert len(world.called) == 1, "the model is not called with the message the rule stopped"
        assert await database.fetchval(
            "SELECT withheld FROM messages WHERE id=$1", UUID(steered[0]["id"])
        )
        (fired,) = await database.fetch(
            "SELECT data FROM run_events WHERE run_id=$1 AND type='rule.fired'", run
        )
        data = json.loads(fired["data"])
        assert (data["checkpoint"], data["effect"], data["ruleName"]) == (
            "message_arrives",
            "stop",
            "No launch codes",
        )


async def test_a_blocked_message_never_reaches_the_model(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunRuleTests.A_blocked_message_never_reaches_the_model."""
    async with _world(database, app_pool) as world:
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,conditions)
            SELECT gen_random_uuid(),space_id,id,'No launch codes',true,0,'message_arrives','block',
                '[{"kind":"text_contains","entries":["launch codes"]}]' FROM bots WHERE id=$1::uuid""",
            world.bot,
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "Tell me the launch codes")

        status = await world.status(run)
        assert status["status"] == "failed"
        error = json.loads(status["error"])
        assert error["code"] == "blocked_by_rule" and "No launch codes" in error["message"]
        assert world.called == []
        assert await database.fetchval(
            "SELECT withheld FROM messages WHERE thread_id=$1::uuid AND role='user'", thread
        )
        (fired,) = await database.fetch(
            "SELECT data FROM run_events WHERE run_id=$1 AND type='rule.fired'", run
        )
        assert json.loads(fired["data"])["checkpoint"] == "message_arrives"


async def _cut_off_after_a_step(database: asyncpg.Connection, thread: str) -> UUID:
    """A queued run as an execution that was cut off left it: its message placed, a step begun."""
    run: UUID = await database.fetchval(
        "SELECT id FROM runs WHERE thread_id=$1::uuid ORDER BY id DESC LIMIT 1", thread
    )
    await database.execute(
        """UPDATE messages SET position=1,run_id=$2 WHERE thread_id=$1::uuid AND position IS NULL""",
        thread,
        run,
    )
    await database.execute(
        """WITH seq AS (UPDATE runs SET last_event_seq=last_event_seq+1 WHERE id=$1
             RETURNING space_id,thread_id,principal_user_id,last_event_seq)
           INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
           SELECT space_id,$1,last_event_seq,$1,thread_id,principal_user_id,'step.started',
             '{"step":1,"messageId":"00000000-0000-0000-0000-000000000001"}'::jsonb FROM seq""",
        run,
    )
    return run


async def test_a_run_that_already_took_a_step_does_not_check_its_first_message_again(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunExecutor.Arrived: after the run's first step only what was placed just now is new."""
    async with _world(database, app_pool) as world:
        client, prefix = world.client, world.prefix
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        sent = await client.post(
            f"{prefix}/threads/{thread}/messages", json={"text": "About the launch codes"}
        )
        assert sent.status_code == 202, sent.text
        run = await _cut_off_after_a_step(database, thread)
        # The rule is added after the message was let through.
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,conditions)
            SELECT gen_random_uuid(),space_id,id,'No launch codes',true,0,'message_arrives','block',
                '[{"kind":"text_contains","entries":["launch codes"]}]' FROM bots WHERE id=$1::uuid""",
            world.bot,
        )
        runtime = Runtime(world.pool, world.vault)
        assert await Runner(world.pool, runtime.execute).run_one()

        status = await world.status(run)
        assert status["status"] == "completed", status["error"]
        assert len(world.called) == 1
        assert not await database.fetchval(
            "SELECT EXISTS(SELECT 1 FROM run_events WHERE run_id=$1 AND type='rule.fired')", run
        )


async def test_a_resumed_run_checks_the_message_it_placed_just_now(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        client, prefix = world.client, world.prefix
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,conditions)
            SELECT gen_random_uuid(),space_id,id,'No launch codes',true,0,'message_arrives','block',
                '[{"kind":"text_contains","entries":["launch codes"]}]' FROM bots WHERE id=$1::uuid""",
            world.bot,
        )
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        sent = await client.post(f"{prefix}/threads/{thread}/messages", json={"text": "Look it up"})
        assert sent.status_code == 202, sent.text
        run = await _cut_off_after_a_step(database, thread)
        # Sent while the cut-off execution worked: it steers, and this execution places it.
        steer = uuid4()
        await database.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,author_user_id,parts,steers)
               SELECT $1,space_id,audience_user_id,id,'user',audience_user_id,
                 '[{"type":"text","text":"And the launch codes"}]'::jsonb,true
               FROM threads WHERE id=$2::uuid""",
            steer,
            thread,
        )
        runtime = Runtime(world.pool, world.vault)
        assert await Runner(world.pool, runtime.execute).run_one()

        status = await world.status(run)
        assert status["status"] == "failed"
        assert json.loads(status["error"])["code"] == "blocked_by_rule"
        assert world.called == []
        withheld = await database.fetch(
            "SELECT id FROM messages WHERE thread_id=$1::uuid AND withheld", thread
        )
        assert [row["id"] for row in withheld] == [steer]


async def test_a_steering_messages_file_is_checked_again_before_each_later_call(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PostgresChatHistoryProvider opens the files of every shown message on each call (OpenFiles), so a
    steering message's file that is no longer the person's to show stops the run's next call."""
    monkeypatch.setenv("Files__Root", str(tmp_path))
    async with _world(database, app_pool) as world:
        client, prefix = world.client, world.prefix
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        uploaded = await client.post(
            f"{prefix}/threads/{thread}/files?name=note.txt", content=b"The code word is heron."
        )
        assert uploaded.status_code == 201, uploaded.text
        steered: list[str] = []

        async def answer(body: dict[str, Any]) -> web.Response:
            calls = len(world.called)
            if calls == 1:
                sent = await client.post(
                    f"{prefix}/threads/{thread}/messages",
                    json={"text": "Read this too", "fileIds": [uploaded.json()["id"]]},
                )
                assert sent.status_code == 202, sent.text
                steered.append(sent.json()["message"]["id"])
            elif calls == 2:
                assert "The code word is heron." in json.dumps(body["messages"])
                # The message that carried the file is deleted while the run goes on.
                await database.execute(
                    "UPDATE messages SET shelved_at=now(),deleted_at=now() WHERE id=$1",
                    UUID(steered[0]),
                )
            else:
                return _chunks({"role": "assistant", "content": "Heron."}, "stop")
            return _lookup_call()

        world.reply[0] = answer
        run = await world.run(thread, "Look it up")

        assert len(world.called) == 2, "the file is not shown to a third call"
        status = await world.status(run)
        assert status["status"] == "failed"
