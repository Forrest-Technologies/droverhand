"""The same fenced work appears once per participant and never in another principal's chat."""

import asyncio
import json
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from aiohttp import web
from test_agent_card_contracts import _member, _thread
from test_event_parity_runs_postgres import _calls
from test_run_shaping_postgres import _chunks, _world

from drover.data import DatabasePool
from drover.runs.signals import USER_CHANNEL
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime


@pytest.mark.parametrize(
    ("tool", "ending"),
    [
        ("delegate", "done"),
        ("message_bot", "done"),
        ("delegate", "failed"),
        ("message_bot", "stopped"),
    ],
)
async def test_nested_exchange_from_side_chat(
    database: asyncpg.Connection, app_pool: DatabasePool, tool: str, ending: str
) -> None:
    async with _world(database, app_pool) as w:
        link = await database.fetchval(
            "SELECT model_connection_id FROM bots WHERE id=$1::uuid", w.bot
        )
        bots = [w.bot]
        for name in ("Scout", "Reviewer"):
            made = await w.client.post(
                w.prefix + "/bots",
                json={
                    "name": name,
                    "instructions": "Act as " + name,
                    "modelConnectionId": str(link),
                    "model": "local-test",
                    "parentBotId": bots[-1],
                },
            )
            bots.append(made.json()["id"])
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
            SELECT space_id,b,id,'allow','current' FROM tools CROSS JOIN unnest($1::uuid[]) b
            WHERE name=$2 ON CONFLICT (space_id,bot_id,tool_id) DO UPDATE SET effect='allow',review_state='current'""",
            bots[:2],
            tool,
        )
        lead = await _thread(w)
        scout, reviewer = [
            (await w.client.put(f"{w.prefix}/bots/{b}/main-thread")).json()["id"] for b in bots[1:]
        ]
        side = (
            await w.client.post(f"{w.prefix}/bots/{w.bot}/threads", json={"title": "Route"})
        ).json()["id"]

        async def page(thread: str, **query: str) -> dict[str, Any]:
            response = await w.client.get(
                f"{w.prefix}/threads/{thread}/messages/page", params={"exchanges": "true", **query}
            )
            assert response.status_code == 200, response.text
            data: dict[str, Any] = response.json()
            return data

        started = asyncio.Event()
        release = asyncio.Event()

        async def answer(body: dict[str, Any]) -> Any:
            messages = body["messages"]
            system = " ".join(str(m["content"]) for m in messages if m["role"] == "system")
            if "Act as Reviewer" in system:
                started.set()
                await release.wait()
                if ending == "failed":
                    return web.json_response(
                        {"error": {"message": "private provider detail"}}, status=422
                    )
                return _chunks({"role": "assistant", "content": "East gate."}, "stop")
            middle = "Act as Scout" in system
            if messages[-1]["role"] == "user":
                return _calls(
                    (
                        "gate" if middle else "path",
                        tool,
                        {
                            "bot_id": bots[2 if middle else 1],
                            "task": "Which gate?" if middle else "Which path?",
                        },
                    )
                )
            return _chunks(
                {
                    "role": "assistant",
                    "content": "River path." if middle else "Take the river path.",
                },
                "stop",
            )

        w.reply[0] = answer
        signals: list[str] = []

        def notified(_connection: object, _process: int, _channel: str, payload: object) -> None:
            signal = json.loads(str(payload))
            if signal["kind"] == "thread.changed":
                signals.append(signal["threadId"])

        await database.add_listener(USER_CHANNEL, notified)
        sent = await w.client.post(
            f"{w.prefix}/threads/{side}/messages", json={"text": "Plan the route."}
        )
        run = UUID(sent.headers["location"].rsplit("/", 1)[1])
        worker = asyncio.create_task(Runner(w.pool, Runtime(w.pool, w.vault).execute).run_one())
        try:
            await asyncio.wait_for(started.wait(), 8)
            active = (await page(scout))["exchanges"]
            assert [e["text"] for e in active] == ["Which path?", "Which gate?"]
            assert [e["incoming"] for e in active] == [True, False]
            assert all(e["outcome"] == "running" for e in active)
            assert {lead, scout, reviewer, side} <= set(signals)
            if ending == "stopped":
                cancel = await w.client.post(f"{w.prefix}/runs/{run}/cancel")
                assert cancel.status_code == 200
            signals.clear()
            async with _member(w, database, app_pool) as other:
                assert (
                    await other.get(f"{w.prefix}/threads/{scout}/messages/page?exchanges=true")
                ).status_code == 404
                own = (await other.put(f"{w.prefix}/bots/{bots[1]}/main-thread")).json()["id"]
                assert not (
                    await other.get(f"{w.prefix}/threads/{own}/messages/page?exchanges=true")
                ).json()["exchanges"]
        finally:
            release.set()
            await asyncio.wait_for(worker, 10)
            await database.remove_listener(USER_CHANNEL, notified)
        if ending != "done":
            result = (await page(scout))["exchanges"]
            assert len(result) == 3
            assert result[-1]["reply"] and result[-1]["outcome"] == ending
            assert not result[-1]["text"]
            receiver = await page(reviewer)
            assert receiver["messages"][0]["parts"][0]["handoff"]["outcome"] == ending
            assert "private provider detail" not in str(receiver)
            return
        assert (await w.status(run))["status"] == "completed"
        assert {lead, scout, reviewer, side} <= set(signals)
        root = await page(lead)
        assert root["messages"] == []
        ask, reply = root["exchanges"]
        assert [ask["text"], reply["text"]] == ["Which path?", "River path."]
        assert ask["childRunId"] == reply["childRunId"] == active[0]["childRunId"]
        assert not ask["reply"] and reply["reply"]
        origin = await page(side)
        assert [e["id"] for e in origin["exchanges"]] == [ask["id"], reply["id"]]
        assert [e["afterPosition"] for e in origin["exchanges"]] == [2, 2]
        assert origin["messages"][1]["parts"][0]["separateRequest"]
        assert (await page(lead, before=ask["id"]))["exchanges"] == []
        assert (await page(lead, **{"from": reply["id"]}))["hasEarlier"]
        assert (await page(lead, limit="1"))["hasEarlier"]
        assert (await page(lead, before=reply["id"]))["exchanges"] == [ask]
        assert (await page(lead, **{"from": ask["id"]})) == root
        assert (await page(lead)) == root
        middle = await page(scout)
        assert [e["text"] for e in middle["exchanges"]] == [
            "Which path?",
            "Which gate?",
            "East gate.",
        ]
        (note,) = middle["messages"]
        assert note["parts"][0]["separateRequest"]
        assert note["parts"][0]["handoff"]["answer"] == "River path."
        assert [e["text"] for e in (await page(reviewer))["exchanges"]] == ["Which gate?"]
        assert not (await w.client.get(f"{w.prefix}/threads/{scout}")).json()["attention"]["hasNew"]
