"""Delegated child history stays readable while the child run is active.

Thread summaries omit child runs from activeRunId. A reader still sees the task,
then the finished reply, and never writes by reading. Another member cannot open
the child thread, and a child run cannot be watched as a root event stream.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

import asyncpg
from test_agent_card_contracts import _member, _messages, _thread
from test_event_parity_runs_postgres import _calls
from test_run_shaping_postgres import _chunks, _world

from drover.data import DatabasePool
from drover.threads.service import HANDOFF_READ_ONLY
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime


async def test_delegated_child_history_lifecycle_omits_active_run_and_refuses_writes(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        connection = await database.fetchval(
            "SELECT model_connection_id FROM bots WHERE id=$1::uuid", world.bot
        )
        made = await world.client.post(
            world.prefix + "/bots",
            json={
                "name": "Helper",
                "instructions": "You do the handed work.",
                "modelConnectionId": str(connection),
                "model": "local-test",
                "parentBotId": world.bot,
            },
        )
        assert made.status_code in (200, 201), made.text
        child = made.json()["id"]
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
               SELECT space_id,$1::uuid,id,'allow','current' FROM tools WHERE name='delegate'
               ON CONFLICT (space_id, bot_id, tool_id)
               DO UPDATE SET effect='allow', review_state='current'""",
            world.bot,
        )

        started = asyncio.Event()
        release = asyncio.Event()

        async def answer(body: dict[str, Any]) -> Any:
            system = " ".join(
                str(item.get("content")) for item in body["messages"] if item["role"] == "system"
            )
            if "You do the handed work." in system:
                started.set()
                await release.wait()
                return _chunks({"role": "assistant", "content": "Helper finished."}, "stop")
            if not any(item["role"] == "tool" for item in body["messages"]):
                return _calls(
                    ("hand", "delegate", {"bot_id": child, "task": "Find the missing total."})
                )
            return _chunks({"role": "assistant", "content": "The helper answered."}, "stop")

        world.reply[0] = answer
        thread = await _thread(world)
        sent = await world.client.post(
            f"{world.prefix}/threads/{thread}/messages", json={"text": "Ask the helper."}
        )
        assert sent.status_code == 202, sent.text
        run = UUID(sent.headers["location"].rsplit("/", 1)[1])
        worker = asyncio.create_task(
            Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()
        )
        try:
            await asyncio.wait_for(started.wait(), 10)
            child_run = await database.fetchrow(
                "SELECT id,thread_id,status FROM runs WHERE parent_run_id=$1", run
            )
            assert child_run is not None and child_run["status"] == "running"
            work = str(child_run["thread_id"])
            child_id = str(child_run["id"])

            opened = await world.client.get(f"{world.prefix}/threads/{work}")
            assert opened.status_code == 200, opened.text
            summary = opened.json()
            assert summary["id"] == work
            assert summary["isMain"] is False
            assert summary["activeRunId"] is None
            page = await world.client.get(f"{world.prefix}/threads/{work}/messages/page")
            assert page.status_code == 200, page.text
            texts = [
                part.get("text")
                for message in page.json()["messages"]
                for part in message["parts"]
                if part.get("kind") == "text"
            ]
            assert "Find the missing total." in texts
            watched = await world.client.get(f"{world.prefix}/runs/{child_id}/events")
            assert watched.status_code == 404
            before = await database.fetchval(
                "SELECT count(*) FROM messages WHERE thread_id=$1", child_run["thread_id"]
            )
            again = await world.client.get(f"{world.prefix}/threads/{work}/messages/page")
            assert again.status_code == 200, again.text
            after = await database.fetchval(
                "SELECT count(*) FROM messages WHERE thread_id=$1", child_run["thread_id"]
            )
            assert after == before
            blocked = await world.client.post(
                f"{world.prefix}/threads/{work}/messages", json={"text": "Change the work."}
            )
            assert blocked.status_code == 409, blocked.text
            assert blocked.json()["title"] == HANDOFF_READ_ONLY
            async with _member(world, database, app_pool) as member:
                hidden = await member.get(f"{world.prefix}/threads/{work}")
                assert hidden.status_code == 404
                hidden_page = await member.get(f"{world.prefix}/threads/{work}/messages/page")
                assert hidden_page.status_code == 404
        finally:
            release.set()
            await asyncio.wait_for(worker, 10)

        assert (await world.status(run))["status"] == "completed"
        finished = await world.client.get(f"{world.prefix}/threads/{work}")
        assert finished.status_code == 200, finished.text
        assert finished.json()["activeRunId"] is None
        shown = await _messages(world.client, world.prefix, work)
        assert any(
            part.get("text") == "Helper finished." for message in shown for part in message["parts"]
        )
