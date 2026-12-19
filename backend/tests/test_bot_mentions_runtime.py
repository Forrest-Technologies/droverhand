"""A person's bot mention through the real runtime with a scripted model (RunExecutor.Mentions.cs end to end)."""

import json
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from aiohttp import web
from test_run_shaping_postgres import _chunks, _world

from drover.data import DatabasePool
from drover.threads.handoff import reference_text
from drover.worker import guardrails, steering
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime

RESEARCHER_SAYS = "Researcher found the answer."


async def test_a_mention_runs_the_mentioned_bot_and_the_answer_reaches_the_asking_model(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        client, prefix = world.client, world.prefix
        connection = await database.fetchval(
            "SELECT model_connection_id FROM bots WHERE id=$1::uuid", world.bot
        )
        made = await client.post(
            prefix + "/bots",
            json={
                "name": "Researcher",
                "instructions": "You research.",
                "modelConnectionId": str(connection),
                "model": "local-test",
            },
        )
        assert made.status_code in (200, 201), made.text
        researcher = made.json()["id"]

        def answer(body: dict[str, Any]) -> web.Response:
            system = " ".join(
                str(m.get("content")) for m in body["messages"] if m["role"] == "system"
            )
            said = RESEARCHER_SAYS if "You research." in system else "Thanks, noted."
            return _chunks({"role": "assistant", "content": said}, "stop")

        world.reply[0] = answer
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        text = "Ask @Researcher please."
        sent = await client.post(
            f"{prefix}/threads/{thread}/messages",
            json={
                "text": text,
                "references": [
                    {"kind": "bot", "id": researcher, "start": 4, "length": len("@Researcher")}
                ],
            },
        )
        assert sent.status_code == 202, sent.text
        run = UUID(sent.headers["location"].rsplit("/", 1)[1])
        assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()

        assert await database.fetchval("SELECT status FROM runs WHERE id=$1", run) == "completed"
        child = await database.fetchrow(
            "SELECT id,status,bot_id FROM runs WHERE parent_run_id=$1", run
        )
        assert child is not None and child["status"] == "completed"
        assert str(child["bot_id"]) == researcher

        # The mentioned bot keeps a handoff note in its main conversation with the person.
        note = await database.fetchval(
            """SELECT parts FROM messages WHERE parts->0->>'type'='handoff'
               AND parts->0->>'child_run_id'=$1""",
            str(child["id"]),
        )
        assert note is not None
        handoff = json.loads(note)[0]
        assert handoff["answer"] == RESEARCHER_SAYS and handoff["outcome"] == "done"

        # As .NET's first model call: the quoted handoff is added to the person's message
        # (AddMentionResults); the call and result this pass stored are not shown to it.
        asked = world.called[-1]["messages"]
        assert not [m for m in asked if m["role"] == "tool" or m.get("tool_calls")]
        content = [m for m in asked if m["role"] == "user"][-1]["content"]
        said = (
            content
            if isinstance(content, str)
            else "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
        )
        assert said.startswith("Ask ")
        assert reference_text(handoff) in said
        # The stored history keeps the call and its result for later turns, as .NET's does.
        stored = await database.fetch(
            """SELECT role FROM messages WHERE run_id=$1 AND parts->0->>'call_id' LIKE 'mention-%'
               ORDER BY position""",
            run,
        )
        assert [r["role"] for r in stored] == ["assistant", "tool"]
        assert (
            await database.fetchval(
                """SELECT parts->0->>'text' FROM messages WHERE run_id=$1 AND role='assistant'
               ORDER BY position DESC LIMIT 1""",
                run,
            )
            == "Thanks, noted."
        )
        assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", run), (
            "a mention's answer is untrusted text"
        )


async def test_a_rewritten_steering_mention_is_checked_again_before_the_recipient_runs(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BotMentionTests.A_rewritten_steering_mention_is_checked_again_before_the_recipient_runs.

    The person changes the steering message while its arrival check runs (there, while a decision
    model is asked; here, right after the check). The mention's source changed, so it is deferred: it
    is not given to the model, starts no child, and waits for a run of its own, whose check blocks it.
    """
    async with _world(database, app_pool) as world:
        client, prefix = world.client, world.prefix
        connection = await database.fetchval(
            "SELECT model_connection_id FROM bots WHERE id=$1::uuid", world.bot
        )
        made = await client.post(
            prefix + "/bots",
            json={
                "name": "Researcher",
                "instructions": "You research.",
                "modelConnectionId": str(connection),
                "model": "local-test",
            },
        )
        researcher = made.json()["id"]
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,conditions)
            SELECT gen_random_uuid(),space_id,id,'No blocked text',true,0,'message_arrives','block',
                '[{"kind":"text_contains","entries":["blocked"]}]' FROM bots WHERE id=$1::uuid""",
            world.bot,
        )
        thread = (await client.put(f"{prefix}/bots/{world.bot}/main-thread")).json()["id"]
        pending: list[UUID] = []

        async def answer(body: dict[str, Any]) -> web.Response:
            if not any(m["role"] == "tool" for m in body["messages"]):
                sent = await client.post(
                    f"{prefix}/threads/{thread}/messages",
                    json={
                        "text": "Ask @Researcher safely.",
                        "references": [{"kind": "bot", "id": researcher, "start": 4, "length": 11}],
                    },
                )
                assert sent.status_code == 202, sent.text
                pending.append(UUID(sent.json()["message"]["id"]))
                call = {
                    "index": 0,
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "time_now", "arguments": "{}"},
                }
                return _chunks({"role": "assistant", "tool_calls": [call]}, "tool_calls")
            return _chunks({"role": "assistant", "content": "The first turn finished."}, "stop")

        checked = guardrails.check_arrivals

        async def changed_meanwhile(*args: Any, **kwargs: Any) -> None:
            await checked(*args, **kwargs)
            await database.execute(
                """UPDATE messages SET parts='[{"type":"text","text":"Ask blocked"}]',
                   edited_at=now() WHERE id=$1""",
                pending[0],
            )

        monkeypatch.setattr(steering, "check_arrivals", changed_meanwhile)
        world.reply[0] = answer
        root = await world.run(thread, "Start the lookup.")
        monkeypatch.setattr(steering, "check_arrivals", checked)

        assert (await world.status(root))["status"] == "completed"
        assert not await database.fetchval(
            "SELECT count(*) FROM runs WHERE root_run_id=$1 AND id<>$1", root
        ), "the changed mention starts no child"
        assert "Ask" not in json.dumps(world.called[-1]["messages"])
        assert await database.fetchval(
            "SELECT position IS NULL FROM messages WHERE id=$1", pending[0]
        )
        deferred = await database.fetchval(
            "SELECT id FROM runs WHERE trigger_message_id=$1", pending[0]
        )
        assert deferred is not None, "the deferred message waits for a run of its own"
        assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()
        refused = await world.status(deferred)
        assert refused["status"] == "failed"
        assert json.loads(refused["error"])["code"] == "blocked_by_rule"
        assert not await database.fetchval(
            "SELECT count(*) FROM runs WHERE parent_run_id IS NOT NULL AND thread_id<>$1::uuid",
            thread,
        )
