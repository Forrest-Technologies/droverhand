import asyncio
import secrets
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.files import FileSettings


async def test_durable_send(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, file_settings=FileSettings(tmp_path))
    accounts = Accounts(app_pool)
    account = await accounts.create_first(
        f"{uuid4()}@example.test", "Example", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    connection, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES ($1,$2,'Example','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,model_connection_id,
             model,sandbox_policy,status,depth,created_by_user_id)
           VALUES ($1,$2,'Example','example','','',$3,'example','none','active',0,$4)""",
        bot,
        space,
        connection,
        account.user_id,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", account)},
    ) as client:
        prefix = f"/api/spaces/{space}"
        main = f"{prefix}/bots/{bot}/main-thread"
        left, right = await asyncio.gather(client.put(main), client.put(main))
        assert left.status_code == right.status_code == 200
        thread = left.json()["id"]
        assert thread == right.json()["id"]
        path = f"{prefix}/threads/{thread}"
        first = await client.post(path + "/messages", json={"text": "Hello"})
        assert first.status_code == 202
        run = first.json()["run"]
        assert run["status"] == "queued" and run["lastEventSeq"] == 1
        assert (await client.get(first.headers["location"])).json() == run
        pending = await client.post(path + "/messages", json={"text": "Steer"})
        assert pending.json()["message"]["steers"]
        queued = await client.post(path + "/messages", json={"text": "Queue", "whenBusy": "queue"})
        assert not queued.json()["message"]["steers"]
        messages = (await client.get(path + "/messages")).json()
        assert [m["position"] for m in messages] == [1, None, None]
        assert [m["parts"][0]["text"] for m in messages] == ["Hello", "Steer", "Queue"]
        find = prefix + "/threads/search"
        assert (await client.post(find, json={"query": " "})).status_code == 400
        assert not (await client.post(find, json={"query": "Steer"})).json()["hits"]
        found = (await client.post(find, json={"query": "hello", "mineOnly": True})).json()
        (hit,) = found["hits"]
        assert hit["snippet"] == "Hello" and hit["matches"] == [{"start": 0, "length": 5}]
        cursor = {"sentAt": hit["sentAt"], "messageId": hit["messageId"]}
        assert not (await client.post(find, json={"query": "hello", "before": cursor})).json()[
            "hits"
        ]
        assert (await client.put(path + "/seen")).status_code == 204
        assert await database.fetchval("SELECT count(*) FROM runs") == 1
        assert await database.fetchval("SELECT type FROM run_events") == "run.queued"

        from collections.abc import AsyncIterator

        from agent_framework import Content
        from test_agents_runtime import _Governor, _ScriptedChatClient

        from drover.agents import (
            AgentEvent,
            AgentRuntime,
            PostgresCanonicalHistory,
            PostgresSessionStore,
            RunRequest,
            SessionKey,
        )
        from drover.worker.execute import Runner
        from drover.worker.ledger import Claim

        model = _ScriptedChatClient([[Content.from_text("Reply")]])

        async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
            key = SessionKey(str(claim.space), str(claim.user), str(claim.thread), str(claim.bot))
            history = await PostgresCanonicalHistory(app_pool, key, str(claim.run)).load()
            async for event in AgentRuntime().execute(
                RunRequest(str(claim.run), key, history),
                model,
                _Governor(),
                PostgresSessionStore(app_pool),
            ):
                yield event

        runner = Runner(app_pool, execute)
        assert await runner.run_one()
        again = await client.get(first.headers["location"])
        assert again.json()["status"] == "completed"
        assert model.requests[0][0].text == "Hello"
        replay = await client.get(
            first.headers["location"] + "/events", headers={"Last-Event-ID": "1"}
        )
        assert "event: run.started" in replay.text
        assert "event: run.queued" not in replay.text
        assert "event: message.completed" in replay.text
        assert "event: run.completed" in replay.text
        assert await database.fetchval("SELECT count(*) FROM agent_sessions") == 1

        await database.execute("INSERT INTO bot_ancestors VALUES ($1,$2,$2,0)", space, bot)
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,granted_by_user_id)
           SELECT $1,$2,id,'ask','current',$3 FROM tools WHERE name='time.now' AND space_id=$1""",
            space,
            bot,
            account.user_id,
        )
        from drover.worker.tools import Governor

        model = _ScriptedChatClient(
            [
                [
                    Content.from_function_call(
                        "clock-1", "time_now", arguments={"time_zone": "Europe/Berlin"}
                    )
                ]
            ]
        )

        async def with_clock(claim: Claim) -> AsyncIterator[AgentEvent]:
            key = SessionKey(str(claim.space), str(claim.user), str(claim.thread), str(claim.bot))
            history = await PostgresCanonicalHistory(app_pool, key, str(claim.run)).load()
            governor = Governor(app_pool, claim)
            tools, approvals = await governor.prepare()
            assert tools
            async for event in AgentRuntime().execute(
                RunRequest(str(claim.run), key, history, tools, approvals),
                model,
                governor,
                PostgresSessionStore(app_pool),
            ):
                yield event

        assert await Runner(app_pool, with_clock).run_one()
        call = await database.fetchrow("SELECT * FROM tool_calls")
        assert call and call["status"] == "pending_approval"
        assert not await Runner(app_pool, with_clock).run_one()
        decide = f"{prefix}/tool-calls/{call['id']}/decision"
        decisions = await asyncio.gather(
            *(client.post(decide, json={"approved": True}) for _ in range(2))
        )
        assert sorted(response.status_code for response in decisions) == [200, 409]
        model = _ScriptedChatClient([[Content.from_text("Done")]])
        assert await Runner(app_pool, with_clock).run_one()
        assert await database.fetchval("SELECT status FROM tool_calls") == "completed"
        assert (
            await database.fetchval("SELECT result->>'time_zone' FROM tool_calls")
            == "Europe/Berlin"
        )
        assert (
            await database.fetchval("SELECT count(*) FROM run_events WHERE type='tool.started'")
            == 1
        )
        assert (
            await database.fetchval("SELECT status FROM runs WHERE id=$1", call["run_id"])
            == "completed"
        )
        events = await client.get(path + "/tool-events", params={"runs": str(call["run_id"])})
        assert [e["type"] for e in events.json()] == [
            "tool.requested",
            "tool.approval_requested",
            "tool.approved",
            "tool.started",
            "tool.completed",
        ]
        assert (await client.get(path + "/tool-events?runs=unknown")).status_code == 400
        page = (await client.get(path + "/messages/page?limit=1")).json()
        assert page["hasEarlier"] and len(page["messages"]) == 2
        current = page["messages"][0]["id"]
        prior = (await client.get(path + "/messages/page", params={"before": current})).json()
        assert len(prior["messages"]) == 3 and not prior["hasEarlier"]
        assert (await client.get(path + "/messages/page", params={"from": current})).json() == page
        assert (
            await client.get(path + "/messages/page", params={"around": page["messages"][1]["id"]})
        ).json() == page
        reactions = path + f"/messages/{current}/reactions"
        for key in ["good", "good", "bad"]:
            assert (await client.put(reactions + "/" + key)).json() == [
                {"key": key, "mine": True, "count": 1}
            ]
        assert (await client.get(path + "/messages")).json()[-2]["reactions"] == (
            await client.get(reactions)
        ).json()
        assert (await client.delete(reactions + "/bad")).json() == []
        assert (await client.put(reactions + "/other")).status_code == 400
        assert (await client.get(path + "/summary")).json()["text"] is None
        assert (await client.post(path + "/context/clear")).json()["contextFromPosition"] == 5
        assert await database.fetchval("SELECT count(*) FROM agent_sessions") == 0
        assert len((await client.get(path + "/messages")).json()) == 5
        assert (await client.post(path + "/context/restore")).json()["contextFromPosition"] is None

        side = await client.post(f"{prefix}/bots/{bot}/threads", json={"title": "Other"})
        assert side.status_code == 201
        assert (await client.get(f"{prefix}/bots/{bot}/side-chats")).json()["chats"][0][
            "id"
        ] == side.json()["id"]
        assert (await client.delete(path)).status_code == 409
        side_path = side.headers["location"]
        model = _ScriptedChatClient([[Content.from_text("Temporary")]])
        uploaded = await client.post(side_path + "/files?name=note.txt", content=b"temporary")
        assert uploaded.status_code == 201
        file_id = uploaded.json()["id"]
        stored = tmp_path / space.hex / UUID(file_id).hex
        assert stored.exists()
        side_message = await client.post(
            side_path + "/messages", json={"text": "Ephemeral", "fileIds": [file_id]}
        )
        assert side_message.status_code == 202
        assert (await client.delete(side_path)).status_code == 409
        assert await runner.run_one()
        versions = side_path + "/messages"

        async def visible() -> list[str]:
            return [item["parts"][0]["text"] for item in (await client.get(versions)).json()]

        original, reply = (await client.get(versions)).json()
        asked = versions + "/" + original["id"]
        answered = versions + "/" + reply["id"]
        assert (await client.put(asked, json={"text": "Blocked"})).status_code == 400
        assert (await client.put(answered, json={"text": "New", "was": "Wrong"})).status_code == 409
        assert (await client.put(answered, json={"text": "Changed", "was": "Temporary"})).json()[
            "edited"
        ]
        model = _ScriptedChatClient(
            [[Content.from_text("Other")], [Content.from_text("Edited response")]]
        )
        again = await client.post(answered + "/regenerate")
        assert again.status_code == 202 and again.json()["message"]["id"] == original["id"]
        assert await runner.run_one()
        assert await visible() == ["Ephemeral", "Other"]
        updated = (await client.get(versions)).json()[-1]
        assert updated["versions"] == [reply["id"], updated["id"]]
        assert (await client.post(answered + "/show")).status_code == 204
        assert await visible() == ["Ephemeral", "Changed"]
        removed = await client.delete(answered)
        assert removed.json()["ids"] == [reply["id"]] and removed.json()["undoUntil"]
        assert await visible() == ["Ephemeral", "Other"]
        assert (await client.post(answered + "/restore")).status_code == 204
        assert await visible() == ["Ephemeral", "Changed"]
        assert (await client.delete(asked)).status_code == 200
        assert await visible() == ["Changed"]
        assert (await client.post(asked + "/restore")).status_code == 204
        assert await visible() == ["Ephemeral", "Changed"]
        edited = await client.post(asked + "/edit", json={"text": "Revision"})
        assert edited.status_code == 202 and edited.json()["message"]["id"] != original["id"]
        assert await runner.run_one()
        assert await visible() == ["Revision", "Edited response"]
        assert (await client.post(asked + "/show")).status_code == 204
        assert await visible() == ["Ephemeral", "Changed"]
        copied = await client.post(answered + "/fork")
        assert copied.status_code == 201 and copied.json()["title"] == "Fork of Other"
        duplicate = copied.headers["location"]
        clone = (await client.get(duplicate + "/messages")).json()
        assert [item["parts"][0]["text"] for item in clone] == ["Ephemeral", "Changed"]
        assert all(item["runId"] is None and item["versions"] is None for item in clone)
        export = duplicate + "/export"
        change = duplicate + "/messages/" + clone[-1]["id"]
        secret = "sk-" + secrets.token_hex(20)
        untrusted = "![image](https://example.invalid/image) <script>bad</script> " + secret
        assert (await client.put(change, json={"text": untrusted})).status_code == 200
        assert (await client.get(export + "?format=bad")).status_code == 400
        saved = await client.get(export + "?format=json")
        assert saved.status_code == 200 and secret not in saved.text
        assert saved.json()["messages"][-1]["text"].endswith("[redacted]")
        assert saved.json()["messages"][0]["attachments"][0]["name"] == "note.txt"
        markdown = await client.get(export)
        assert markdown.headers["content-type"] == "text/markdown; charset=utf-8"
        assert "attachment" in markdown.headers["content-disposition"]
        assert "<script>" not in markdown.text and "![image]" not in markdown.text
        assert "Ephemeral" in markdown.text and secret not in markdown.text
        assert (await client.delete(duplicate)).status_code == 204
        assert (await client.delete(side_path)).status_code == 204
        assert not stored.exists()
        assert await database.fetchval("SELECT stored_file_bytes FROM spaces") == 0
        assert (await client.delete(side_path)).status_code == 404
        assert (await client.get(side_path + "/messages")).status_code == 404
        assert (await client.get(side_message.headers["location"])).status_code == 200
        assert (await client.get(side_message.headers["location"] + "/usage")).status_code == 404
        quote = {"threadId": thread, "messageId": current}
        references = [
            {"kind": "bot", "id": str(bot), "start": 3, "length": 2},
            {"kind": "conversation", "id": thread, "start": 6, "length": 2},
        ]
        sent = await client.post(
            path + "/messages", json={"text": "🌻 @a #b", "quote": quote, "references": references}
        )
        assert sent.status_code == 202
        parts = sent.json()["message"]["parts"]
        assert [p["kind"] for p in parts] == [
            "quote",
            "text",
            "bot_mention",
            "text",
            "thread_reference",
        ]
        assert parts[0]["text"] == "Queue"
        assert parts[2]["botMention"]["botId"] == str(bot)
        assert (await client.post(path + "/context/clear")).status_code == 409
        pending = await client.post(path + "/messages", json={"text": "Later", "whenBusy": "queue"})
        steer = path + "/messages/" + pending.json()["message"]["id"] + "/steer"
        assert (await client.post(steer, params={"runId": sent.json()["run"]["id"]})).json()[
            "steers"
        ]
        cancel = sent.headers["location"] + "/cancel"
        assert (await client.post(cancel)).status_code == 200
        assert (
            await client.post(steer, params={"runId": sent.json()["run"]["id"]})
        ).status_code == 409
        assert await runner.run_one()
        assert (await client.get(sent.headers["location"])).json()["status"] == "cancelled"
