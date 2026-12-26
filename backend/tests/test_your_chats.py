"""Your chats through the HTTP boundary, the worker and PostgreSQL policies."""

import asyncio
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from aiohttp import web
from cryptography.fernet import Fernet
from test_awareness_postgres import _add, _claim
from test_mcp_postgres import _seed_execution
from test_run_shaping_postgres import _chunks, _world

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.agents import ToolCallRequest, ToolOutcome
from drover.app import create_app
from drover.awareness import events, evidence
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.meaning.indexer import _Index, _record, _Waiting
from drover.models.embeddings import EmbeddingBatch
from drover.policy import DEFAULT, Policy
from drover.push.service import Devices
from drover.schedules.service import Access
from drover.threads.handoff import plain_text, reference_text
from drover.threads.host import CHAT_TOOLS, chat_host
from drover.vault import Vault
from drover.worker.crew import crew_change
from drover.worker.delegation import begin
from drover.worker.execute import Runner
from drover.worker.ledger import Claim
from drover.worker.runtime import Runtime


async def test_personal_chats_stay_out_of_the_leads_plan_and_activity(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as w:
        user = await database.fetchval("SELECT id FROM users")
        access = Access(w.space, user, "owner")
        lead = await _claim(database, app_pool, access, UUID(w.bot))
        await _add(app_pool, lead, "Send Ana the scope")
        await database.execute("UPDATE runs SET status='completed' WHERE id=$1", lead.run)
        since = datetime.now(UTC)
        chat = (await w.client.post(w.prefix + "/chats")).json()["id"]
        run = await w.run(chat, "Personal chat only")
        assert (await w.status(run))["status"] == "completed"
        assert "Send Ana the scope" not in str(w.called)
        message = await database.fetchval("SELECT trigger_message_id FROM runs WHERE id=$1", run)
        async with lead.begin(app_pool) as work:
            db = work.connection
            await events.notice_activity(
                db, user, since - timedelta(minutes=1), datetime.now(UTC), conversations=True
            )
            assert await db.fetchval(
                "SELECT count(*) FROM awareness_events WHERE bot_id=$1", lead.bot
            )
            assert not await db.fetchval(
                "SELECT count(*) FROM awareness_events WHERE bot_id=$1", w.space
            )
            assert await evidence.find(db, user, lead.run, str(message)) is None


async def test_first_chats_are_private_and_stream_independently(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as w:
        await database.execute("UPDATE bots SET status='removed'")
        await database.execute(
            """UPDATE spaces SET settings=settings||'{"max_bots":1}'::jsonb WHERE id=$1""", w.space
        )
        obsolete = uuid4()
        await database.execute(
            """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status,default_model)
            VALUES ($1,$2,'A','openai_compatible','none','space','ready','other')""",
            obsolete,
            w.space,
        )
        await database.execute(
            """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,state,last_seen_at)
            VALUES ($1,$2,'removed','Sample','available',now())""",
            w.space,
            obsolete,
        )
        tickets = Tickets([Fernet.generate_key()])
        app = create_app(app_pool, tickets, vault=w.vault)
        member = await Accounts(app_pool)._create(
            f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), first=False, terms=None
        )
        await database.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
            uuid4(),
            w.space,
            member.user_id,
        )
        prefix = w.prefix
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
            headers={"authorization": "Bearer " + tickets.issue("access", member)},
        ) as client:
            assert (await client.get(prefix + "/chats")).json()["chats"] == []
            chats = await asyncio.gather(*(client.post(prefix + "/chats") for _ in range(2)))
            for result in chats:
                assert result.status_code == 201, result.text
                assert result.json()["isYours"]
            paths = [prefix + "/threads/" + r.json()["id"] for r in chats]
            assert paths[0] != paths[1]
            for route in ("/call", "/call/capabilities"):
                assert (await client.get(paths[0] + route)).status_code == 404
            assert await database.fetchval("SELECT count(*) FROM bots WHERE is_chat_host") == 1
            assert (await client.get(prefix + "/bots")).json() == []
            imported = await client.post(
                prefix + "/me/memory/import/save",
                json={"target": str(w.space), "texts": ["Sample"]},
            )
            assert imported.status_code == 404, imported.text
            for path, methods in app.openapi()["paths"].items():
                if "/bots/{bot_id}" not in path:
                    continue
                url = re.sub(
                    r"{[^}]+}",
                    str(uuid4()),
                    path.replace("{space_id}", str(w.space)).replace("{bot_id}", str(w.space)),
                )
                for method in methods:
                    assert (await client.request(method, url)).status_code == 404, (method, url)
            assert (
                await client.post(
                    paths[0] + "/messages",
                    json={
                        "text": "@chats",
                        "references": [
                            {"kind": "bot", "id": str(w.space), "start": 0, "length": 6}
                        ],
                    },
                )
            ).status_code == 400
            # An admin cannot see this private override when removing its connection.
            rules = paths[0] + "/attachment-rules"
            assert not (await client.get(rules)).json()["modelReadsImages"]
            await database.execute(
                """UPDATE model_catalog SET capabilities='{"vision":true}' WHERE model='removed'"""
            )
            picked = await client.put(paths[0] + "/model", json={"model": "removed"})
            assert picked.status_code == 200, picked.text
            assert (await client.get(rules)).json()["modelReadsImages"]
            assert (
                await database.fetchval(
                    "SELECT model_connection_id FROM threads WHERE id=$1",
                    UUID(chats[0].json()["id"]),
                )
                == obsolete
            )
            assert (
                await w.client.delete(f"{prefix}/model-connections/{obsolete}")
            ).status_code == 204
            assert not (await client.get(rules)).json()["modelReadsImages"]
            for i, path in enumerate(paths):
                sent = await client.post(path + "/messages", json={"text": f"Orchards {i}"})
                assert sent.status_code == 202, sent.text
            both = asyncio.Event()

            async def reply(body: dict[str, Any]) -> web.Response:
                if len(w.called) == 2:
                    both.set()
                await asyncio.wait_for(both.wait(), 5)
                return _chunks({"role": "assistant", "content": "Done"}, "stop")

            w.reply[0] = reply
            policy = Policy.load(
                {
                    "Drover__Policy__Rules__AllowWebTools": "false",
                    "Drover__Policy__Rules__AllowImageGeneration": "false",
                }
            )
            assert all(
                await asyncio.gather(
                    *(
                        Runner(app_pool, Runtime(app_pool, w.vault, policy).execute).run_one()
                        for _ in paths
                    )
                )
            )
            assert len(w.called) == 2
            assert await database.fetchval(
                "SELECT bool_and(model_connection_id IS NULL AND model IS NULL) FROM threads"
            )
            assert all(call["model"] == "local-test" for call in w.called)
            for call in w.called:
                names = {tool["function"]["name"] for tool in call["tools"]}
                assert names.isdisjoint({"web_search", "web_fetch", "image_create"})
                assert "time_now" in names and names <= {
                    tool.replace(".", "_") for tool in CHAT_TOOLS
                }
            assert (
                await database.fetchval("SELECT count(*) FROM runs WHERE status='completed'") == 2
            )
            assert not await database.fetchval("SELECT count(*) FROM person_initiative")
            assert len((await client.get(prefix + "/chats")).json()["chats"]) == 2
            assert len((await client.get(prefix + "/threads")).json()) == 2
            assert (await w.client.get(paths[0])).status_code == 404
            assert (await w.client.get(prefix + "/threads")).json() == []
            assert (await w.client.get(prefix + "/chats")).json()["chats"] == []
            for who in (client, w.client):
                hits = (
                    await who.post(prefix + "/threads/search", json={"query": "Orchards"})
                ).json()["hits"]
                assert len(hits) == (2 if who is client else 0)
                assert all(hit["botName"] == hit["threadTitle"] for hit in hits)
            wake = await Devices(app_pool, member.user_id).wake_text(
                w.space, "run.finished", UUID(chats[0].json()["id"]), True
            )
            assert wake and wake["conversationTitle"] == "Orchards 0"
            assert wake["botName"] == "Your chats" and "Orchards" not in str(wake["body"])
            standard = await Devices(app_pool, member.user_id).wake_text(
                w.space, "run.finished", UUID(chats[0].json()["id"]), False
            )
            assert standard and "Orchards" not in str(standard)
            export = await client.get(paths[0] + "/export?format=json")
            assert export.json()["botName"] == "Orchards 0"
            markdown = await client.get(paths[0] + "/export")
            assert markdown.text.startswith("# Orchards 0\n\nSaved ")
            usage = (await w.client.get(prefix + "/usage?period=today&zone=UTC")).json()["crew"]
            assert len(usage) == 1 and usage[0]["botName"] == "Your chats"
            assert usage[0]["own"]["inputTokens"] == 18
            # A different member can delete a connection between queueing and
            # running a regeneration, without seeing the thread to clear its override.
            answer = await database.fetchval(
                "SELECT id FROM messages WHERE role='assistant' AND thread_id=$1",
                UUID(chats[0].json()["id"]),
            )
            again = await client.post(f"{paths[0]}/messages/{answer}/regenerate")
            assert again.status_code == 202, again.text
            await database.execute(
                "UPDATE threads SET model_connection_id=$1,model='removed' WHERE id=$2",
                obsolete,
                UUID(chats[0].json()["id"]),
            )
            assert await Runner(app_pool, Runtime(app_pool, w.vault).execute).run_one()
            assert len(w.called) == 3 and w.called[-1]["model"] == "local-test"
            assert (await client.delete(paths[0] + "?onlyIfEmpty=true")).status_code == 409
            assert (await client.delete(paths[0])).status_code == 204
            draft = (await client.post(prefix + "/chats")).json()["id"]
            assert (
                await client.delete(f"{prefix}/threads/{draft}?onlyIfEmpty=true")
            ).status_code == 204


async def test_deleting_a_connection_moves_only_the_host(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as w:
        original = await database.fetchval("SELECT id FROM model_connections")
        other = uuid4()
        await database.execute(
            """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status,default_model)
           VALUES ($1,$2,'A','openai_compatible','none','space','ready','other')""",
            other,
            w.space,
        )
        await database.execute(
            """UPDATE spaces SET settings=settings||jsonb_build_object('max_bots',1,'bot_defaults',
               jsonb_build_object('model_connection_id',$1::uuid,'model','configured',
                                  'max_steps',1,'max_tokens',500,'max_delegations',0))""",
            other,
        )
        pending = uuid4()
        await database.execute(
            """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
               VALUES ($1,$2,'Blank','openai_compatible','none','space','ready')""",
            pending,
            w.space,
        )
        assert await database.fetchval("SELECT count(*) FROM bots WHERE status='active'") == 1
        made = await w.client.post(w.prefix + "/chats")
        assert made.status_code == 201, made.text
        assert await database.fetchval("SELECT model FROM bots WHERE is_chat_host") == "configured"
        assert await database.fetchval(
            """SELECT run_limits='{"max_steps":1,"max_tokens":500,"max_delegations":0}'::jsonb
               FROM bots WHERE is_chat_host"""
        )
        assert (await w.client.delete(f"{w.prefix}/model-connections/{other}")).status_code == 204
        assert (
            await database.fetchval("SELECT model_connection_id FROM bots WHERE is_chat_host")
            == original
        )
        assert await database.fetchval(
            "SELECT settings#>>'{bot_defaults,model_connection_id}' FROM spaces"
        ) == str(original)
        await database.execute("DELETE FROM tool_grants WHERE bot_id<>space_id")
        await database.execute("DELETE FROM bot_ancestors WHERE ancestor_bot_id<>space_id")
        await database.execute("DELETE FROM bots WHERE NOT is_chat_host")
        refused = await w.client.delete(f"{w.prefix}/model-connections/{original}")
        assert (
            refused.status_code == 409
            and "Your chats use this connection. Connect another model first." in refused.text
        )


async def test_bot_cannot_recruit_message_or_change_the_host(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await _seed_execution(database, Vault([secrets.token_bytes(32)]))
    parent = Claim(
        seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user
    )
    async with parent.begin(app_pool) as work:
        host = await chat_host(work, seed.space)
        for name in ("delegate", "message_bot"):
            request = ToolCallRequest(
                str(seed.run),
                name,
                str(uuid4()),
                name,
                {"bot_id": str(host), "task": "Check"},
                False,
            )
            denied = await begin(work, parent, DEFAULT, uuid4(), request)
            assert isinstance(denied, ToolOutcome) and denied.is_error
        change = await crew_change(
            work, app_pool, parent, DEFAULT, "crew.change", {"bot_id": str(host), "name": "Changed"}
        )
        assert change.is_error
        assert (
            await work.connection.fetchval("SELECT name FROM bots WHERE is_chat_host")
            == "Your chats"
        )


async def test_no_connection_and_restoring_missing_grants(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as w:
        await database.execute("UPDATE model_connections SET status='disabled'")
        refused = await w.client.post(w.prefix + "/chats")
        assert refused.status_code == 409 and "Connect a model first." in refused.text
        assert not await database.fetchval("SELECT true FROM bots WHERE is_chat_host")
        await database.execute("UPDATE model_connections SET status='ready',default_model=NULL")
        await database.execute(
            """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,state,last_seen_at,traits)
            SELECT space_id,id,model,model,'available',now(),traits FROM model_connections
            CROSS JOIN (VALUES ('a-voice',ARRAY['voice-only']),('b-chat',ARRAY[]::text[])) m(model,traits)"""
        )
        assert (await w.client.post(w.prefix + "/chats")).status_code == 201
        assert await database.fetchval("SELECT model FROM bots WHERE is_chat_host") == "b-chat"
        removed = await database.fetchval(
            """DELETE FROM tool_grants g USING tools t WHERE g.tool_id=t.id
            AND g.bot_id=g.space_id AND t.name='time.now' RETURNING g.tool_id"""
        )
        assert removed
        assert (await w.client.post(w.prefix + "/chats")).status_code == 201
        assert (
            await database.fetchval(
                "SELECT effect FROM tool_grants WHERE bot_id=space_id AND tool_id=$1", removed
            )
            == "allow"
        )


async def test_indexing_shared_notes_does_not_count_as_a_chat(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as w:
        await database.execute("UPDATE bots SET status='paused'")
        user = await database.fetchval("SELECT user_id FROM memberships WHERE space_id=$1", w.space)
        connection = await database.fetchval("SELECT id FROM model_connections")
        async with TenantScope(app_pool.raw_pool, TenantContext(w.space, user)).begin() as work:
            await chat_host(work, w.space)
            for bot, tokens in ((None, 3), (w.space, 7)):
                await _record(
                    work,
                    _Index(w.space, connection, "sample", False, 1),
                    user,
                    _Waiting(uuid4(), user, bot, "Sample", ()),
                    EmbeddingBatch((), 0, tokens, None, "USD", 0),
                )
            await work.commit()
        assert (
            await database.fetchval(
                "SELECT input_tokens FROM usage_records WHERE bot_id=$1", w.space
            )
            == 7
        )
        assert (
            await database.fetchval(
                "SELECT input_tokens FROM usage_records WHERE bot_id<>$1", w.space
            )
            == 3
        )


def test_the_mentioned_bot_remembers_who_asked() -> None:
    note = {"from_person": True, "from_bot_name": "You", "task": "Look up the weather"}
    assert plain_text(note).startswith("You asked")
    assert "The person asked" in reference_text(note)
    assert "From bot" not in reference_text(note)
    assert "From bot" in reference_text({**note, "from_person": False})


async def test_a_chat_file_is_found_by_the_chat_title_and_never_by_the_host(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as w:
        made = (await w.client.post(w.prefix + "/chats")).json()
        thread, message, file = UUID(made["id"]), uuid4(), uuid4()
        audience = await database.fetchval(
            "SELECT audience_user_id FROM threads WHERE id=$1", thread
        )
        await database.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,parts)
               VALUES($1,$2,$3,$4,1,'assistant','[]')""",
            message,
            w.space,
            audience,
            thread,
        )
        await database.execute(
            """INSERT INTO files(id,space_id,audience_user_id,storage_key,name,content_type,size,
                   sha256,created_by_bot_id,thread_id,message_id)
               VALUES($1,$2,$3,$4,'orchard.txt','text/plain',4,$5,$2,$6,$7)""",
            file,
            w.space,
            audience,
            file.hex,
            "0" * 64,
            thread,
            message,
        )
        for title, shown in ((None, "New chat"), ("Orchard plan", "Orchard plan")):
            await database.execute("UPDATE threads SET title=$2 WHERE id=$1", thread, title)
            library = (await w.client.get(w.prefix + "/files")).json()["entries"]
            assert [(row["file"]["id"], row["botName"]) for row in library] == [(str(file), shown)]
            found = await w.client.post(w.prefix + "/threads/search", json={"query": "orchard.txt"})
            assert [row["botName"] for row in found.json()["conversationFiles"]] == [shown]
        assert (await w.client.get(f"{w.prefix}/files?bot={w.space}")).status_code == 404
        assert (await w.client.get(f"{w.prefix}/bots/{w.space}/files")).status_code == 404
