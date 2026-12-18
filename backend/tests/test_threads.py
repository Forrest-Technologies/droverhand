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
        for target in (f"{prefix}/threads/", f"{prefix}/bots/{bot}/threads"):
            threads = await client.get(target)
            assert threads.status_code == 200 and threads.json()[0]["id"] == thread
        message_id = UUID(first.json()["message"]["id"])
        enrolled = await database.fetchrow(
            """SELECT level, next_check_at, updated_at FROM bot_initiative
               WHERE space_id=$1 AND bot_id=$2 AND audience_user_id=$3""",
            space,
            bot,
            account.user_id,
        )
        assert enrolled and enrolled["level"] == "draft"
        assert (enrolled["next_check_at"] - enrolled["updated_at"]).total_seconds() == 900
        await database.execute(
            """INSERT INTO initiative_outreach(id,space_id,bot_id,audience_user_id,
             kind,text,fingerprint,state,message_id) VALUES ($1,$2,$3,$4,'idea','Coffee   break','a','sent',$5)""",
            uuid4(),
            space,
            bot,
            account.user_id,
            message_id,
        )
        outreach = f"{path}/messages/{message_id}/outreach"
        assert (
            await client.put(outreach + "/feedback", json={"feedback": "no"})
        ).status_code == 400
        for answer in ("useful", None, "less_of_this"):
            result = await client.put(outreach + "/feedback", json={"feedback": answer})
            assert result.json()["feedback"] == answer
        for _ in range(2):
            result = await client.post(outreach + "/dismiss", json={"stopReminding": True})
            assert result.json()["state"] == "dismissed"
        assert (
            await database.fetchval("SELECT muted_topics FROM bot_initiative WHERE bot_id=$1", bot)
            == '["Coffee break"]'
        )
        assert (await client.get(path + "/messages")).json()[0]["outreach"] == result.json()
        pending = await client.post(path + "/messages", json={"text": "Steer"})
        assert pending.json()["message"]["steers"]
        queued = await client.post(path + "/messages", json={"text": "Queue", "whenBusy": "queue"})
        assert not queued.json()["message"]["steers"]
        messages = (await client.get(path + "/messages")).json()
        assert [m["position"] for m in messages] == [1, None, None]
        assert [m["parts"][0]["text"] for m in messages] == ["Hello", "Steer", "Queue"]
        assert [m["steerableRunId"] for m in messages] == [None, None, run["id"]]
        assert all(m["reactions"] == [] for m in messages)
        assert all(m["createdAt"].endswith("+00:00") for m in messages)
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
        assert page["hasEarlier"] and len(page["messages"]) == 4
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
        assert (await client.get(path + "/messages")).json()[-4]["reactions"] == (
            await client.get(reactions)
        ).json()
        assert (await client.delete(reactions + "/bad")).json() == []
        assert (await client.put(reactions + "/other")).status_code == 400
        assert (await client.get(path + "/summary")).json()["text"] is None
        assert (await client.post(path + "/context/clear")).json()["contextFromPosition"] == 7
        assert await database.fetchval("SELECT count(*) FROM agent_sessions") == 0
        assert len((await client.get(path + "/messages")).json()) == 7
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
        cancelled = await client.post(cancel)
        assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
        assert cancelled.json()["statusReason"] == "cancelled_by_user"
        assert cancelled.json()["lastEventSeq"] == 2
        assert (await client.post(cancel)).json() == cancelled.json()
        replay = await client.get(
            sent.headers["location"] + "/events?after=0", headers={"Last-Event-ID": "1"}
        )
        assert (
            replay.text.count("event: run.cancelled") == 1
            and "event: run.queued" not in replay.text
        )
        assert (await client.get(path)).json()["activeRunId"] not in (
            None,
            sent.json()["run"]["id"],
        )
        assert (
            await client.post(steer, params={"runId": sent.json()["run"]["id"]})
        ).status_code == 409
        successor = (await client.get(path)).json()["activeRunId"]
        stopped = await client.post(f"{prefix}/runs/{successor}/cancel")
        assert stopped.json()["status"] == "cancelled"
        assert not await runner.run_one()
        assert (await client.get(path)).json()["activeRunId"] is None
        assert (await client.get(sent.headers["location"])).json()["status"] == "cancelled"


async def test_live_memory_grants(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    from dataclasses import replace

    from drover.agents import ToolCallRequest
    from drover.worker.ledger import claim_next
    from drover.worker.tools import Governor

    tickets = Tickets([Fernet.generate_key()])
    user = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Test", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    bot, connection = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
        VALUES($1,$2,'Model','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,model_connection_id,
        model,sandbox_policy,status,depth,created_by_user_id,memory_settings)
        VALUES($1,$2,'Test','test','','',$3,'model','none','active',0,$4,'{"enabled":true}')""",
        bot,
        space,
        connection,
        user.user_id,
    )
    await database.execute("INSERT INTO bot_ancestors VALUES ($1,$2,$2,0)", space, bot)
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,granted_by_user_id)
        SELECT $1,$2,id,'ask','current',$3 FROM tools WHERE name LIKE 'memory.%' AND space_id=$1""",
        space,
        bot,
        user.user_id,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets)),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", user)},
    ) as client:
        prefix = f"/api/spaces/{space}"
        approvals = prefix + "/approvals"
        assert (await client.get(approvals)).json()["level"] == "writes"
        assert (
            await client.put(approvals, json={"level": "invalid", "locked": False})
        ).status_code == 400
        assert (await client.put(approvals, json={"level": "risky", "locked": True})).json()[
            "inForce"
        ] == "risky"
        thread = (await client.put(prefix + f"/bots/{bot}/main-thread")).json()["id"]
        path = prefix + f"/threads/{thread}/messages"
        assert (await client.post(path, json={"text": "Remember this"})).status_code == 202
        claim = await claim_next(app_pool)
        assert claim
        guard = Governor(app_pool, claim)
        tools, _ = await guard.prepare()
        offered = {tool.name: tool for tool in tools}
        assert offered["memory_forget"].requires_approval
        assert not offered["memory_save"].requires_approval
        request = ToolCallRequest(
            str(claim.run),
            "one",
            offered["memory_save"].tool_id,
            "memory_save",
            {"text": "a  note"},
            False,
        )
        assert (await guard.decide(request)).verdict == "run"
        assert (
            await client.put(approvals, json={"level": "writes", "locked": True})
        ).status_code == 200
        assert (await guard.invoke(request)).is_error
        assert await database.fetchval("SELECT count(*) FROM memories") == 0
        assert (
            await client.put(approvals, json={"level": "risky", "locked": True})
        ).status_code == 200
        rule_id = uuid4()
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,conditions)
            VALUES ($1,$2,$3,'Stop write',true,0,'before_tool','block',
                '[{"kind":"tool_kind","tool_kinds":["write"]}]')""",
            rule_id,
            space,
            bot,
        )
        assert (await guard.invoke(request)).is_error
        assert await database.fetchval("SELECT count(*) FROM memories") == 0
        await database.execute("DELETE FROM bot_rules WHERE id=$1", rule_id)
        assert not (await guard.invoke(request)).is_error
        assert (await guard.invoke(request)).is_error
        note = await database.fetchrow("SELECT * FROM memories")
        assert note and note["text"] == "a note" and note["written_by_bot_id"] == bot
        assert note["source_message_id"] == UUID((await client.get(path)).json()[1]["id"])
        await database.execute("UPDATE tool_grants SET review_state='needs_review'")
        assert (await guard.invoke(replace(request, call_id="two"))).is_error
        await database.execute("UPDATE bots SET memory_settings='{}'")
        assert not (await guard.prepare())[0]

        await database.execute("UPDATE bots SET initiative_allowed=true")
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,granted_by_user_id)
            SELECT $1,$2,id,'allow','current',$3 FROM tools WHERE name IN ('plan.read','plan.update','crew.list')
            AND space_id=$1""",
            space,
            bot,
            user.user_id,
        )
        offers = {t.name: t.tool_id for t in (await guard.prepare())[0]}
        add = ToolCallRequest(
            str(claim.run),
            "add",
            offers["plan_update"],
            "plan_update",
            {"operation": "add", "list": "goals", "text": "Prepare report"},
            False,
        )
        assert not (await guard.invoke(add)).is_error
        read = ToolCallRequest(str(claim.run), "read", offers["plan_read"], "plan_read", {}, False)
        state = (await guard.invoke(read)).result
        assert isinstance(state, dict) and state["characters_used"] == len("Prepare report")
        plan_state = await database.fetchval("SELECT content->'goals'->0->>'id' FROM bot_plans")
        remove = replace(
            add,
            call_id="remove",
            arguments={"operation": "remove", "list": "goals", "entry_id": plan_state},
        )
        assert not (await guard.invoke(remove)).is_error
        await database.execute("UPDATE bots SET initiative_allowed=false")
        assert (await guard.invoke(replace(read, call_id="off"))).is_error
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,granted_by_user_id)
            SELECT $1,$2,id,'allow','current',$3 FROM tools WHERE name IN ('conversation.search','conversation.read')
            AND space_id=$1""",
            space,
            bot,
            user.user_id,
        )
        offers = {t.name: t.tool_id for t in (await guard.prepare())[0]}
        search = ToolCallRequest(
            str(claim.run),
            "find",
            offers["conversation_search"],
            "conversation_search",
            {"query": "remember"},
            False,
        )
        matches = (await guard.invoke(search)).result
        assert isinstance(matches, dict) and matches["results"]
        read_history = ToolCallRequest(
            str(claim.run),
            "page",
            offers["conversation_read"],
            "conversation_read",
            {"count": 1, "before": 2, "include_tool_results": True},
            False,
        )
        window = (await guard.invoke(read_history)).result
        assert isinstance(window, dict) and window["earliest_position"] == 1
        assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", claim.run)

        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,granted_by_user_id)
            SELECT $1,$2,id,'allow','current',$3 FROM tools WHERE name='web.fetch' AND space_id=$1""",
            space,
            bot,
            user.user_id,
        )
        web_id = next(t.tool_id for t in (await guard.prepare())[0] if t.name == "web_fetch")
        web = ToolCallRequest(
            str(claim.run), "web", web_id, "web_fetch", {"url": "https://example.test/"}, False
        )
        from unittest.mock import patch

        from drover.agents import ToolOutcome
        from drover.policy import Policy

        async def scripted_fetch(url: object, policy: Policy) -> ToolOutcome:
            assert (
                await database.fetchval("SELECT status FROM tool_calls WHERE model_call_id='web'")
                == "running"
            )
            assert await database.fetchval(
                "SELECT true FROM runs WHERE id=$1 FOR UPDATE NOWAIT", claim.run
            )
            return ToolOutcome({"text": "page"})

        with patch("drover.worker.remote.fetch", side_effect=scripted_fetch) as outbound:
            assert (await guard.invoke(web)).result == {"text": "page"}
            assert (await guard.invoke(web)).is_error
            outbound.assert_awaited_once()

        async def revoked(url: object, policy: Policy) -> ToolOutcome:
            await database.execute("DELETE FROM tool_grants WHERE tool_id=$1", UUID(web_id))
            return ToolOutcome({"text": "content after revocation"})

        with patch("drover.worker.remote.fetch", side_effect=revoked):
            refused = await guard.invoke(replace(web, call_id="revoked"))
            assert refused.is_error
            assert not await database.fetchval(
                "SELECT true FROM messages WHERE parts::text LIKE '%content after revocation%'"
            )


async def test_attention_tracks_open_approvals_and_preserves_seen_failure(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    from test_connectors_postgres import _seed

    from drover.threads.service import Threads

    seed = await _seed(database)
    threads = Threads(app_pool, seed.space, seed.owner)
    await database.execute(
        "UPDATE runs SET status_reason='awaiting_approval' WHERE id=$1", seed.run
    )
    assert (await threads.list_threads(seed.thread))[0]["attention"] == {
        "waitingForYou": True,
        "failed": False,
        "hasNew": False,
        "lastFailure": None,
    }
    await database.execute(
        "UPDATE tool_calls SET status='completed',finished_at=now() WHERE id=$1", seed.call
    )
    assert (await threads.list_threads(seed.thread))[0]["attention"] == {
        "waitingForYou": False,
        "failed": False,
        "hasNew": False,
        "lastFailure": None,
    }
    await database.execute(
        """UPDATE runs SET status='failed',status_reason='token_limit',finished_at=now(),
        error='{"code":"token_limit","message":"Budget","limit":{"kind":"tokens","used":120,"cap":100}}'
        WHERE id=$1""",
        seed.run,
    )
    failure = {
        "runId": seed.run,
        "reported": "token_limit: Budget",
        "cause": "budget_reached",
        "limit": {"kind": "tokens", "used": 120, "cap": 100},
    }
    for seen in (False, True):
        if seen:
            await threads.seen(seed.thread)
        item = (await threads.list_threads(seed.thread))[0]
        assert item["attention"] == {
            "waitingForYou": False,
            "failed": not seen,
            "hasNew": False,
            "lastFailure": failure,
        }
        assert item["lastRunTiming"] is not None
        assert (await threads.list_threads())[0]["lastRunTiming"] is None


async def test_first_turn_respects_initiative_policy_bot_and_existing_choice(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    from test_connectors_postgres import _seed

    from drover.policy import DEFAULT, Policy
    from drover.threads.service import Threads

    seed = await _seed(database)
    service = Threads(app_pool, seed.space, seed.owner)

    async def start(policy: Policy = DEFAULT) -> None:
        thread = (await service.create(seed.bot, main=False))["id"]
        assert isinstance(thread, UUID)
        await service.send(thread, "Start", True, policy=policy)

    await start(Policy.resolve(overrides={"AllowInitiative": "false"}))
    await database.execute("UPDATE bots SET initiative_allowed=false WHERE id=$1", seed.bot)
    await start()
    assert not await database.fetchval("SELECT true FROM bot_initiative")
    await database.execute("UPDATE bots SET initiative_allowed=true WHERE id=$1", seed.bot)
    await start(Policy.resolve(overrides={"InitiativeCheckMinutes": "40"}))
    assert await database.fetchval(
        "SELECT next_check_at=updated_at+interval '40 minutes' FROM bot_initiative"
    )
    await database.execute("UPDATE bot_initiative SET level='off',next_check_at=NULL")
    await start()
    assert await database.fetchval(
        "SELECT level='off' AND next_check_at IS NULL FROM bot_initiative"
    )
