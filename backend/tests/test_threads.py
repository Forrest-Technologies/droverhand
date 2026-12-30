import asyncio
import json
import secrets
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from conftest import connect_test_database
from cryptography.fernet import Fernet
from test_connectors_postgres import _seed
from test_message_send_keys import _ready
from test_run_stream import until

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.files import FileSettings
from drover.http import Problem
from drover.rules.suggestions import briefs as suggestion_briefs
from drover.runs.repository import Runs
from drover.runs.signals import USER_CHANNEL
from drover.threads.activity import reactions
from drover.threads.outreach import attach
from drover.threads.service import Threads, message_view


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
        first = await client.post(
            path + "/messages", json={"text": "Hello"}, headers={"time-zone": "Asia/Tokyo"}
        )
        assert first.status_code == 202
        zone = "SELECT quiet_hours->>'time_zone' FROM person_initiative"
        assert await database.fetchval(zone) == "Asia/Tokyo"
        run = first.json()["run"]
        assert run["status"] == "queued" and run["lastEventSeq"] == 1
        assert (await client.get(first.headers["location"])).json() == run
        for target in (f"{prefix}/threads/", f"{prefix}/bots/{bot}/threads"):
            threads = await client.get(target)
            assert threads.status_code == 200 and threads.json()[0]["id"] == thread
        message_id = UUID(first.json()["message"]["id"])
        enrolled = await database.fetchrow(
            """SELECT level, next_check_at, updated_at FROM person_initiative
               WHERE space_id=$1 AND lead_bot_id=$2 AND audience_user_id=$3""",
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
            await database.fetchval(
                "SELECT muted_topics FROM person_initiative WHERE lead_bot_id=$1", bot
            )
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
        from drover.worker.runtime import Replies

        model = _ScriptedChatClient([[Content.from_text("Reply")]])

        async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
            key = SessionKey(str(claim.space), str(claim.user), str(claim.thread), str(claim.bot))
            history = await PostgresCanonicalHistory(app_pool, key, str(claim.run)).load()
            async for event in AgentRuntime().execute(
                RunRequest(str(claim.run), key, history),
                model,
                _Governor(),
                PostgresSessionStore(app_pool),
                Replies(app_pool, claim, (), None, None),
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
                Replies(app_pool, claim, (), None, None),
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
        # A refused call ends its row failed (ToolGate.Finish), and a call id whose row ended is
        # never run again (ToolCallLedger.Claim), so each refused attempt is a call of its own.
        assert (await guard.invoke(replace(request, call_id="held-back"))).is_error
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
        assert (await guard.invoke(replace(request, call_id="blocked"))).is_error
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
        plan_state = await database.fetchval("SELECT content->'goals'->0->>'id' FROM person_plans")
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


async def test_inbox_leaves_out_removed_bots_but_keeps_their_history(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    from drover.bots.service import Access, Bots

    seed = await _seed(database)
    threads = Threads(app_pool, seed.space, seed.owner)
    main = await threads.create(seed.bot, main=True)
    bots = Bots(app_pool)
    access = Access(seed.space, seed.owner)
    await bots.set_status(access, seed.bot, "paused")
    assert {row["id"] for row in await threads.list_threads()} == {main["id"], seed.thread}
    assert (await threads.create(seed.bot, main=True))["id"] == main["id"]

    assert await bots.remove(access, seed.bot, None)
    assert await threads.list_threads() == []
    assert await threads.list_threads(bot=seed.bot) == []
    with pytest.raises(Problem) as removed:
        await threads.create(seed.bot, main=True)
    assert removed.value.status == 404
    with pytest.raises(Problem) as sides:
        await threads.side_chats(seed.bot, None, None)
    assert sides.value.status == 404
    assert (await threads.list_threads(seed.thread))[0]["botId"] == seed.bot
    assert (await threads.list_threads(UUID(str(main["id"]))))[0]["botId"] == seed.bot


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


@pytest.mark.parametrize("keyed", [False, True])
async def test_a_post_signals_its_author_once_and_only_when_it_is_kept(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    keyed: bool,
) -> None:
    client, account, space, _bot, path = await _ready(database, app_pool, tmp_path)
    await client.aclose()
    thread = UUID(path.split("/")[-2])
    threads = Threads(app_pool, space, account.user_id)
    heard: list[tuple[str, object]] = []

    def notified(_connection: object, _process: int, channel: str, payload: object) -> None:
        heard.append((channel, payload))

    async def post() -> UUID:
        heard.clear()
        run, _ = await threads.send(
            thread,
            "Hello",
            False,
            request_key=uuid4() if keyed else None,
            payload_hash=bytes(32) if keyed else None,
        )
        return run

    async def kept() -> list[int]:
        return [
            await database.fetchval(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed names
            for table in ("messages", "runs", "person_initiative", "message_send_keys")
        ]

    def signal(run: UUID) -> tuple[str, str]:
        told = {
            "spaceId": space.hex,
            "userId": account.user_id.hex,
            "kind": "thread.changed",
            "threadId": str(thread),
            "runId": str(run),
        }
        return USER_CHANNEL, json.dumps(told, separators=(",", ":"))

    channels = (USER_CHANNEL, "drover_runs")
    for channel in channels:
        await database.add_listener(channel, notified)
    try:
        # The run is read last, after everything a post writes and signals.
        with monkeypatch.context() as patched:
            patched.setattr(Runs, "read", AsyncMock(side_effect=RuntimeError("no answer")))
            with pytest.raises(RuntimeError, match="no answer"):
                await post()
        assert await kept() == [0, 0, 0, 0]
        assert heard == []

        started = await post()
        assert await kept() == [1, 1, 1, int(keyed)]
        assert heard == [("drover_runs", ""), signal(started)]

        # A message that waits for the run in progress starts nothing, and still signals.
        assert await post() == started
        assert await kept() == [2, 1, 1, 2 * int(keyed)]
        assert heard == [signal(started)]
    finally:
        for channel in channels:
            await database.remove_listener(channel, notified)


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
    assert not await database.fetchval("SELECT true FROM person_initiative")
    await database.execute("UPDATE bots SET initiative_allowed=true WHERE id=$1", seed.bot)
    await start(Policy.resolve(overrides={"InitiativeCheckMinutes": "40"}))
    assert await database.fetchval(
        "SELECT next_check_at=updated_at+interval '40 minutes' FROM person_initiative"
    )
    await database.execute("UPDATE person_initiative SET level='off',next_check_at=NULL")
    await start()
    assert await database.fetchval(
        "SELECT level='off' AND next_check_at IS NULL FROM person_initiative"
    )


async def test_first_posts_at_the_same_time_wait_for_one_enrolment_and_are_all_kept(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    service = Threads(app_pool, seed.space, seed.owner)
    threads = [UUID(str((await service.create(seed.bot, main=False))["id"])) for _ in range(2)]
    other = await connect_test_database(await database.fetchval("SELECT current_database()"))
    try:
        enrolling = other.transaction()
        await enrolling.start()
        await other.execute(
            "INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id) VALUES($1,$2,$3)",
            seed.space,
            seed.bot,
            seed.owner,
        )
        holder = other.get_server_pid()

        async def both_wait() -> bool:
            waiting = await database.fetchval(
                """SELECT count(*) FROM pg_stat_clear_snapshot(),pg_stat_activity
                   WHERE $1=ANY(pg_blocking_pids(pid)) AND query LIKE '%person_initiative%'""",
                holder,
            )
            return bool(waiting == 2)

        posts = [asyncio.create_task(service.send(thread, "Start", True)) for thread in threads]
        async with asyncio.timeout(30):
            await until(both_wait)
            await enrolling.rollback()
            answers = await asyncio.gather(*posts)
    finally:
        await other.close()
    assert await database.fetchval("SELECT count(*) FROM person_initiative") == 1
    assert {run for run, _ in answers} == {
        row["id"] for row in await database.fetch("SELECT id FROM runs WHERE status='queued'")
    }
    assert [
        row["title"]
        for row in await database.fetch("SELECT title FROM threads WHERE id=ANY($1)", threads)
    ] == ["Start", "Start"]


# The thread summary query as it was before it picked its threads first (kept to prove the
# responses did not change by one byte).
_FIELDS_BEFORE = """
SELECT t.*, active.id active_id, recent.id finished_id, recent.status finished_status,
       recent.started_at, recent.finished_at, mine.status mine_status, mine.finished_at mine_finished,
       mine.id mine_id, mine.error mine_error, seen.seen_at,
       mine.status='waiting' AND (mine.status_reason IS DISTINCT FROM 'awaiting_approval'
         OR EXISTS(SELECT 1 FROM runs child JOIN tool_calls c ON c.run_id=child.id
            WHERE child.root_run_id=mine.id AND c.status='pending_approval')) awaiting,
       EXISTS(SELECT 1 FROM messages m LEFT JOIN runs r ON m.run_id=r.id
              WHERE m.thread_id=t.id AND m.shelved_at IS NULL AND m.role='assistant'
              AND m.position>coalesce(seen.seen_through_position,0)
              AND ((r.principal_user_id=sys.current_user_id() AND r.parent_run_id IS NULL)
                   OR (m.run_id IS NULL AND m.author_bot_id<>t.bot_id)
                   OR m.mark='initiative')) has_new
FROM threads t
LEFT JOIN thread_reads seen ON seen.thread_id=t.id AND seen.audience_user_id=sys.current_user_id()
LEFT JOIN LATERAL (SELECT id FROM runs WHERE thread_id=t.id AND parent_run_id IS NULL AND status IN
                    ('queued','running','waiting') ORDER BY id LIMIT 1) active ON true
LEFT JOIN LATERAL (SELECT * FROM runs WHERE thread_id=t.id AND parent_run_id IS NULL
                    AND bot_id=t.bot_id AND active.id IS NULL AND $1::uuid IS NOT NULL AND finished_at IS NOT NULL ORDER BY finished_at DESC,id DESC LIMIT 1) recent ON true
LEFT JOIN LATERAL (SELECT * FROM runs WHERE thread_id=t.id AND parent_run_id IS NULL
                    AND principal_user_id=sys.current_user_id() ORDER BY id DESC LIMIT 1) mine ON true
WHERE ($1::uuid IS NULL OR t.id=$1) AND ($2::uuid IS NULL OR t.bot_id=$2)
  AND ($1 IS NOT NULL OR t.archived_at IS NULL)
  AND ($3::uuid IS NULL OR t.project_id=$3)
  AND ($1 IS NOT NULL OR $2 IS NOT NULL OR $3 IS NOT NULL OR t.owner_user_id=sys.current_user_id())
ORDER BY t.last_activity_at DESC,t.id DESC LIMIT 200

"""
_SIDE_CHATS_BEFORE = (
    _FIELDS_BEFORE.partition("ORDER BY t.last_activity_at")[0]
    + """
              AND NOT t.is_main AND t.project_id IS NULL AND t.origin<>'delegation'
              AND ($4::timestamptz IS NULL OR (t.last_activity_at,t.id)<($4,$5::uuid))
              ORDER BY t.last_activity_at DESC,t.id DESC LIMIT 31"""
)


async def test_the_thread_lists_answer_byte_for_byte_as_before_the_query_picked_its_threads_first(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime, timedelta

    from drover.threads import service as threads

    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, file_settings=FileSettings(tmp_path))
    account = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Sample", secrets.token_urlsafe(24)
    )
    user = account.user_id
    space = await database.fetchval("SELECT id FROM spaces")
    connection = uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES ($1,$2,'Sample','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    bots = [uuid4(), uuid4()]
    for number, bot in enumerate(bots):
        await database.execute(
            """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                 model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
               VALUES ($1,$2,$3,$4,'','',$5,'sample','none','active',0,$6)""",
            bot,
            space,
            f"Sample {number}",
            f"sample{number}",
            connection,
            user,
        )
    tie = datetime(2026, 12, 1, 12, tzinfo=UTC)
    created: list[UUID] = []
    # 75 side chats on the first bot (three pages), with groups of five that share one time.
    for index in range(75):
        thread = uuid4()
        created.append(thread)
        await database.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,
                 last_activity_at,title,archived_at)
               VALUES ($1,$2,$3,$4,$3,'chat',$5,$6,$7)""",
            thread,
            space,
            user,
            bots[index % 3 == 0],
            tie - timedelta(minutes=index // 5),
            None if index % 4 else f"Sample chat {index}",
            tie if index == 7 else None,
        )
    states = ["completed", "failed", "running", "waiting", "queued", "cancelled"]
    for index, thread in enumerate(created[:60]):
        if index % 6 == 5:
            continue  # an empty thread: no run and no message
        bot = await database.fetchval("SELECT bot_id FROM threads WHERE id=$1", thread)
        for step in range(index % 3 + 1):
            run = uuid4()
            state = states[(index + step) % len(states)]
            started = tie - timedelta(hours=index, minutes=step)
            await database.execute(
                """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,
                     root_run_id,depth,status,status_reason,tainted,attempt,last_event_seq,
                     started_at,finished_at,error)
                   VALUES ($1,$2,$3,$4,$5,'message',$1,0,$6,$7,false,1,3,$8,$9,$10)""",
                run,
                space,
                thread,
                bot,
                user,
                state,
                "awaiting_approval" if state == "waiting" and index % 2 else None,
                started,
                started + timedelta(seconds=30)
                if state in ("completed", "failed", "cancelled")
                else None,
                '{"code":"unreachable","message":"Sample failure."}' if state == "failed" else None,
            )
            await database.execute(
                """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,run_id,position)
                   VALUES ($1,$2,$3,$4,'assistant',$5,$6)""",
                uuid4(),
                space,
                user,
                thread,
                run,
                step + 1,
            )
        if index % 4 == 1:
            await database.execute(
                """INSERT INTO thread_reads(space_id,audience_user_id,thread_id,
                     seen_through_position,seen_at) VALUES ($1,$2,$3,$4,$5)""",
                space,
                user,
                thread,
                index % 3,
                tie,
            )

    async def answers() -> list[bytes]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
            headers={"authorization": "Bearer " + tickets.issue("access", account)},
        ) as client:
            prefix = f"/api/spaces/{space}"
            paths = [f"{prefix}/threads", *(f"{prefix}/bots/{bot}/threads" for bot in bots)]
            paths += [f"{prefix}/threads/{thread}" for thread in created[::4]]
            bodies = []
            for path in paths:
                response = await client.get(path)
                assert response.status_code == 200, path
                bodies.append(response.content)
            for bot in bots:
                page = f"{prefix}/bots/{bot}/side-chats"
                while page:
                    response = await client.get(page)
                    assert response.status_code == 200
                    bodies.append(response.content)
                    older = response.json()["older"]
                    page = (
                        f"{prefix}/bots/{bot}/side-chats?"
                        + httpx.QueryParams(
                            beforeActivityAt=older["lastActivityAt"], beforeId=older["id"]
                        ).__str__()
                        if older
                        else ""
                    )
            return bodies

    after = await answers()
    monkeypatch.setattr(threads, "_LIST", _FIELDS_BEFORE)
    monkeypatch.setattr(threads, "_FIELDS", _FIELDS_BEFORE)
    monkeypatch.setattr(threads, "_SIDE_CHATS", _SIDE_CHATS_BEFORE)
    before = await answers()

    assert len(after) > 20
    assert after == before


async def test_a_page_of_a_long_thread_says_whether_more_came_before(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, account, space, bot, path = await _ready(database, app_pool, tmp_path)
    thread = UUID(path.split("/")[-2])

    async def page(query: str) -> tuple[int, int, bool]:
        answer = (await client.get(f"{path}/page?{query}")).json()
        said = [int(message["parts"][0]["text"]) for message in answer["messages"]]
        assert said == list(range(said[0], said[-1] + 1))
        return said[0], said[-1], answer["hasEarlier"]

    try:
        empty = (await client.get(path + "/page?limit=1")).json()
        assert empty["messages"] == [] and not empty["hasEarlier"]
        missing = path.replace(str(thread), str(uuid4()))
        assert (await client.get(missing + "/page?limit=1")).status_code == 404
        # The person wrote first and at 300; the bot wrote everything else.
        await database.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                                    author_user_id,author_bot_id,parts)
               SELECT gen_random_uuid(),$1,$2,$3,n,CASE WHEN n IN (1,300) THEN 'user'
                        ELSE 'assistant' END,
                      CASE WHEN n IN (1,300) THEN $2::uuid END,
                      CASE WHEN n NOT IN (1,300) THEN $4::uuid END,
                      jsonb_build_array(jsonb_build_object('type','text','text',n::text))
                 FROM generate_series(1,450) n""",
            space,
            account.user_id,
            thread,
            bot,
        )
        ids = {
            row["position"]: row["id"]
            for row in await database.fetch("SELECT id,position FROM messages")
        }
        assert await page("limit=1") == (300, 450, True)
        assert await page(f"limit=1&before={ids[300]}") == (100, 299, True)
        assert await page(f"limit=1&before={ids[202]}") == (2, 201, True)
        assert await page(f"limit=1&before={ids[201]}") == (1, 200, False)
        assert await page(f"limit=1&before={ids[100]}") == (1, 99, False)
        assert await page(f"from={ids[2]}") == (2, 450, True)
        assert await page(f"from={ids[1]}") == (1, 450, False)
    finally:
        await client.aclose()


async def _window_before(
    self: Threads,
    thread: UUID,
    before: UUID | None = None,
    from_id: UUID | None = None,
    around: UUID | None = None,
    limit: int | None = None,
) -> tuple[list[dict[str, object]], bool]:
    """Threads._window as it was when it read each thing beside the messages in a statement of its
    own (kept to prove the responses did not change by one byte)."""
    async with self.scope.begin() as work:
        db = work.connection
        cursor = before or from_id or around
        end = start = position = None
        earlier: bool | None = None
        if cursor:
            position = await db.fetchval(
                "SELECT position FROM messages WHERE thread_id=$1 AND id=$2 AND shelved_at IS NULL",
                thread,
                cursor,
            )
            if position is None:
                raise Problem(404)
        if before:
            end = position
        if from_id:
            start = position
        elif limit:
            window = await db.fetch(
                """SELECT role,position FROM messages WHERE thread_id=$1 AND position IS NOT NULL
                 AND shelved_at IS NULL AND ($2::int IS NULL OR position<$2) AND ($3::int IS NULL OR position<=$3)
                 ORDER BY position DESC LIMIT $4""",
                thread,
                end,
                position if around else None,
                200,
            )
            reached = 0 if around else limit - 1
            if len(window) > reached:
                start = next(
                    (r["position"] for r in window[reached:] if r["role"] == "user"),
                    window[-1]["position"],
                )
                earlier = window[-1]["position"] < start or None
            if len(window) < 200:
                earlier = bool(earlier)
        rows = await db.fetch(
            """SELECT m.*,r.principal_user_id,
              CASE WHEN m.author_user_id=sys.current_user_id() AND m.role='user'
                AND m.position IS NULL AND m.run_id IS NULL AND m.schedule_id IS NULL
                AND m.mark IS NULL AND NOT m.withheld AND m.deleted_at IS NULL AND NOT m.steers
              THEN (SELECT active.id FROM runs active WHERE active.thread_id=$1
                AND active.parent_run_id IS NULL AND active.cancel_requested_at IS NULL
                AND active.principal_user_id=sys.current_user_id()
                AND active.status IN ('queued','waiting','running') ORDER BY active.id LIMIT 1)
              END AS steerable_run_id
           FROM messages m LEFT JOIN runs r ON m.run_id=r.id
           WHERE m.thread_id=$1 AND m.shelved_at IS NULL AND
             ((m.position IS NULL AND $2::int IS NULL) OR (m.position>=coalesce($3::int,0) AND ($2 IS NULL OR m.position<$2)))
           ORDER BY m.position NULLS LAST,m.created_at,m.id""",
            thread,
            end,
            start,
        )
        if not rows and not await db.fetchval("SELECT true FROM threads WHERE id=$1", thread):
            raise Problem(404)
        if not rows or not rows[0]["position"] or not start:
            earlier = False
        elif earlier is None:
            earlier = bool(
                await db.fetchval(
                    "SELECT true FROM messages WHERE thread_id=$1 AND position<$2 AND shelved_at IS NULL LIMIT 1",
                    thread,
                    start,
                )
            )
        counts = await reactions(work, [r["id"] for r in rows], self.user)
        parents = [r["parent_id"] for r in rows if r["parent_id"]]
        siblings = await db.fetch(
            """SELECT parent_id,array_agg(id ORDER BY created_at,id) AS versions
            FROM messages WHERE thread_id=$1 AND position IS NOT NULL AND deleted_at IS NULL
            AND (parent_id=ANY($2::uuid[]) OR ($3 AND parent_id IS NULL))
            GROUP BY parent_id HAVING count(*)>1""",
            thread,
            parents,
            any(not r["parent_id"] for r in rows),
        )
        versions = {s["parent_id"]: s["versions"] for s in siblings}
        suggestions = await suggestion_briefs(work, [row["id"] for row in rows], self.user)
        rendered = [
            message_view(r)
            | {
                "reactions": counts.get(r["id"], []),
                "steerableRunId": r["steerable_run_id"],
                "versions": versions.get(r["parent_id"]) if r["position"] is not None else None,
                "suggestion": suggestions.get(r["id"]),
            }
            for r in rows
        ]
        await attach(db, rendered, self.user)
        return rendered, earlier


async def test_a_page_answers_byte_for_byte_as_when_each_thing_beside_it_had_a_statement(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime, timedelta

    client, account, space, bot, path = await _ready(database, app_pool, tmp_path)
    user, thread = account.user_id, UUID(path.split("/")[-2])
    old, empty, stranger, nothing = uuid4(), uuid4(), uuid4(), uuid4()
    noon = datetime(2026, 12, 1, 12, tzinfo=UTC)
    suffix = " It waits for your approval, and nothing is sent until you approve it."

    async def add(
        at: int | None,
        parent: UUID | None,
        *,
        where: UUID = thread,
        text: str = "",
        shelved: bool = False,
        deleted: bool = False,
        minutes: int = 0,
        withheld: bool = False,
    ) -> UUID:
        message = uuid4()
        mine = at is None or at % 7 == 1
        await database.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                 author_user_id,author_bot_id,parts,parent_id,shelved_at,deleted_at,created_at,
                 withheld,edited_at)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,
                 jsonb_build_array(jsonb_build_object('type','text','text',$9::text)),
                 $10,$11,$12,$13,$14,$15)""",
            message,
            space,
            user,
            where,
            at,
            "user" if mine else "assistant",
            user if mine else None,
            None if mine else bot,
            text or f"Sample {at}",
            parent,
            noon if shelved or deleted else None,
            noon if deleted else None,
            noon + timedelta(minutes=(at or 1000) + minutes),
            withheld,
            noon if minutes and not shelved else None,
        )
        return message

    # The line a person reads, with the versions an edit or a second answer left beside it.
    line: dict[int, UUID] = {}
    shelved: list[UUID] = []
    for at in range(1, 231):
        parent = line.get(at - 1)
        if at in (1, 5, 9, 120, 215, 230):
            shelved.append(await add(at, parent, shelved=True))
        if at in (1, 9, 215):
            shelved.append(await add(at, parent, shelved=True))
        if at in (9, 40, 200):
            # A removed version does not count: at 40 and 200 it leaves only one.
            await add(at, parent, deleted=True)
        line[at] = await add(
            at,
            parent,
            minutes=5 if at in (1, 5, 9, 120, 215, 230) else 0,
            text=f"A draft.{suffix}" if at == 226 else "",
        )
    waiting = [await add(None, None), await add(None, None, withheld=True, minutes=1)]

    # An old conversation whose messages name no parent, and one with no message.
    for other in (old, empty):
        await database.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,
                 last_activity_at) VALUES ($1,$2,$3,$4,$3,'chat',now())""",
            other,
            space,
            user,
            bot,
        )
    for at in range(1, 13):
        await add(at, None, where=old)

    run = uuid4()
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
             depth,status,tainted,attempt,last_event_seq)
           VALUES ($1,$2,$3,$4,$5,'message',$1,0,'running',false,1,3)""",
        run,
        space,
        thread,
        bot,
        user,
    )
    for at, by, key in (
        (3, user, "love"),
        (3, None, "love"),
        (3, None, "good"),
        (120, user, "question"),
        (227, None, "laugh"),
    ):
        await database.execute(
            """INSERT INTO message_reactions(id,space_id,audience_user_id,thread_id,message_id,
                 reactor_user_id,reactor_bot_id,key) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)""",
            uuid4(),
            space,
            user,
            thread,
            line[at],
            by,
            None if by else bot,
            key,
        )
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,
             email_confirmed,phone_number_confirmed,two_factor_enabled,lockout_enabled,
             access_failed_count)
           VALUES ($1,'other','OTHER','other@example.test','OTHER@EXAMPLE.TEST',true,false,false,
             false,0)""",
        stranger,
    )
    for at, whose, status, minute in (
        (8, user, "declined", 0),
        (8, user, "added", 1),
        (15, stranger, "declined", 0),
        (225, user, "waiting", 0),
    ):
        await database.execute(
            """INSERT INTO rule_suggestions(id,space_id,audience_user_id,thread_id,message_id,
                 bot_id,user_id,statement,statement_key,checkpoint,effect,status,created_at)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,repeat('a',64),'before_reply','ask',$9,$10)""",
            uuid4(),
            space,
            user,
            thread,
            line[at],
            bot,
            whose,
            f"Always ask ({status}).",
            status,
            noon + timedelta(minutes=minute),
        )
    tool, call = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,description,input_schema,definition_hash,
             sensitivity,state,first_seen_at,last_seen_at)
           VALUES ($1,$2,'builtin','mail.send','','{}','h','write','available',now(),now())""",
        tool,
        space,
    )
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
             tool_definition_hash,arguments,model_call_id,status,is_error)
           VALUES ($1,$2,$3,$4,$5,$6,'mail.send','h','{"to":"a"}','call-1','pending_approval',false)""",
        call,
        space,
        user,
        run,
        thread,
        tool,
    )
    for at, kind, ref in ((10, "idea", None), (226, "draft_ready", f"tool-call:{call}")):
        await database.execute(
            """INSERT INTO initiative_outreach(id,space_id,bot_id,audience_user_id,kind,text,ref,
                 fingerprint,state,message_id,draft_thread_id,run_id)
               VALUES ($1,$2,$3,$4,$5::varchar,'Sample',$6,$5::varchar,'sent',$7,$8,$9)""",
            uuid4(),
            space,
            bot,
            user,
            kind,
            ref,
            line[at],
            thread if ref else None,
            run if ref else None,
        )

    async def answers() -> list[tuple[str, int, bytes]]:
        asked = [path, *(f"{path}/page?limit={limit}" for limit in (1, 3, 50, 200))]
        for at in (1, 2, 6, 9, 10, 41, 121, 201, 202, 216, 230):
            asked += [f"{path}/page?limit=3&{way}={line[at]}" for way in ("before", "around")]
            asked.append(f"{path}/page?from={line[at]}")
        # Not on the line any more, not on it yet, and not in this conversation at all.
        asked += [f"{path}/page?from={message}" for message in (shelved[0], waiting[0], nothing)]
        for other in (old, empty, nothing):
            elsewhere = path.replace(str(thread), str(other))
            asked += [elsewhere, f"{elsewhere}/page?limit=1", f"{elsewhere}/page?limit=5"]
        found = []
        for target in asked:
            answer = await client.get(target)
            found.append((target, answer.status_code, answer.content))
        return found

    try:
        after = await answers()
        with monkeypatch.context() as patch:
            patch.setattr(Threads, "_window", _window_before)
            before = await answers()
        assert after == before

        # What is compared does hold each of the things a page shows beside its messages.
        whole = (await client.get(path)).json()
        assert len(whole) == 232
        assert [m["position"] for m in whole if m["versions"]] == [1, 5, 9, 120, 215, 230]
        assert [m["position"] for m in whole if m["reactions"]] == [3, 120, 227]
        assert [m["position"] for m in whole if m["suggestion"]] == [8, 225]
        assert whole[7]["suggestion"]["status"] == "added"
        assert [m["position"] for m in whole if m["outreach"]] == [10, 226]
        assert whole[225]["outreach"]["approval"]["state"] == "pending"
        assert whole[225]["parts"][0]["text"] == "A draft."
        assert [m["steerableRunId"] for m in whole[230:]] == [str(run), None]
        assert {status for _, status, _ in after} == {200, 404}
    finally:
        await client.aclose()
