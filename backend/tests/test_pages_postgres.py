"""Pages: list, open, keep, refresh without a model, ask, and audience."""

from __future__ import annotations

import json
import secrets
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.catalog import sync_builtins_if_changed
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.pages.store import write_output


async def _client(app: object, tickets: Tickets, identity: Identity) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),  # type: ignore[arg-type]
        base_url="https://app.example.test",
        headers={"authorization": "Bearer " + tickets.issue("access", identity)},
    )


async def _seed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> tuple[Identity, Identity, UUID, UUID]:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await accounts.register(
        f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), None
    )
    space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        space,
        member.user_id,
    )
    connection, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES($1,$2,'Pages','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,state,
                                      capabilities,operator_capabilities,last_seen_at)
           VALUES($1,$2,'text','Text','available','{}','{}',now())""",
        space,
        connection,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                            model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'atlas','atlas','','',$3,'text','private','active',0,$4)""",
        bot,
        space,
        connection,
        owner.user_id,
    )
    await database.execute(
        "INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance) VALUES($1,$2,$2,0)",
        space,
        bot,
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        await sync_builtins_if_changed(work, space)
        await work.commit()
    return owner, member, space, bot


async def _thread(database: asyncpg.Connection[Any], space: UUID, user: UUID, bot: UUID) -> UUID:
    thread = uuid4()
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,
           last_activity_at,is_main) VALUES($1,$2,$3,$4,$3,'chat',now(),false)""",
        thread,
        space,
        user,
        bot,
    )
    return thread


async def _grant(
    database: asyncpg.Connection[Any], space: UUID, bot: UUID, tool: str, effect: str
) -> None:
    tool_id = await database.fetchval(
        "SELECT id FROM tools WHERE space_id=$1 AND name=$2 AND source_kind='builtin'",
        space,
        tool,
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
           VALUES($1,$2,$3,$4,'current')
           ON CONFLICT (space_id, bot_id, tool_id) DO UPDATE SET effect=EXCLUDED.effect""",
        space,
        bot,
        tool_id,
        effect,
    )


async def test_a_kept_page_is_listed_opened_and_versioned(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    thread = await _thread(database, space, owner.user_id, bot)
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        first = await write_output(
            work.connection,
            space=space,
            thread=thread,
            bot=bot,
            audience=owner.user_id,
            name="weekly",
            title="Weekly figures",
            kind="board",
            text="This week",
            figures=[{"label": "Open", "value": "3"}],
            reads=[{"tool": "time.now", "arguments": {}, "figure": "Open"}],
            keep=True,
        )
        second = await write_output(
            work.connection,
            space=space,
            thread=thread,
            bot=bot,
            audience=owner.user_id,
            name="weekly",
            title="Weekly figures",
            kind="board",
            text="This week",
            figures=[{"label": "Open", "value": "4"}],
            reads=[{"tool": "time.now", "arguments": {}, "figure": "Open"}],
            keep=True,
        )
        await work.commit()
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets)
    async with await _client(app, tickets, owner) as client:
        listed = await client.get(f"/api/spaces/{space}/pages")
        opened = await client.get(f"/api/spaces/{space}/pages/{first['pageId']}")
        earlier = await client.get(
            f"/api/spaces/{space}/pages/{first['pageId']}", params={"version": 1}
        )
    assert listed.status_code == 200
    assert [row["title"] for row in listed.json()] == ["Weekly figures"]
    assert opened.status_code == 200
    assert opened.json()["version"] == 2
    assert opened.json()["body"]["figures"][0]["value"] == "4"
    assert earlier.json()["body"]["figures"][0]["value"] == "3"
    assert second["version"] == 2


async def test_refresh_reruns_a_granted_read_and_leaves_a_denied_figure(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    thread = await _thread(database, space, owner.user_id, bot)
    await _grant(database, space, bot, "time.now", "allow")
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        saved = await write_output(
            work.connection,
            space=space,
            thread=thread,
            bot=bot,
            audience=owner.user_id,
            name="clock",
            title="Clock",
            kind="board",
            text=None,
            figures=[{"label": "Now", "value": "old"}, {"label": "Other", "value": "kept"}],
            reads=[
                {"tool": "time.now", "arguments": {}, "figure": "Now"},
                {
                    "tool": "web.fetch",
                    "arguments": {"url": "https://example.test"},
                    "figure": "Other",
                },
            ],
            keep=True,
        )
        await work.commit()
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets)
    async with await _client(app, tickets, owner) as client:
        refreshed = await client.post(f"/api/spaces/{space}/pages/{saved['pageId']}/refresh")
    assert refreshed.status_code == 200
    body = refreshed.json()
    figures = {item["label"]: item["value"] for item in body["body"]["figures"]}
    assert figures["Now"] != "old"
    assert figures["Other"] == "kept"
    assert body["refreshNote"] == "Other could not be refreshed."
    assert body["version"] == 2


async def test_ask_opens_a_side_chat_with_the_page_as_quoted_reference(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    thread = await _thread(database, space, owner.user_id, bot)
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        saved = await write_output(
            work.connection,
            space=space,
            thread=thread,
            bot=bot,
            audience=owner.user_id,
            name="report",
            title="Weekly report",
            kind="markdown",
            text="Ship the notes.",
            figures=None,
            reads=None,
            keep=True,
        )
        await work.commit()
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets)
    async with await _client(app, tickets, owner) as client:
        asked = await client.post(
            f"/api/spaces/{space}/pages/{saved['pageId']}/ask", json={"text": "What changed?"}
        )
    assert asked.status_code == 200
    opened = asked.json()["threadId"]
    parts = json.loads(
        await database.fetchval("SELECT parts FROM messages WHERE thread_id=$1", UUID(opened))
    )
    assert parts[0]["type"] == "page_reference"
    assert parts[0]["title"] == "Weekly report"
    assert "Ship the notes." in parts[0]["excerpt"]
    assert parts[1] == {"type": "text", "text": "What changed?"}


async def test_a_member_who_cannot_read_the_conversation_cannot_open_its_page(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, bot = await _seed(database, app_pool)
    thread = await _thread(database, space, owner.user_id, bot)
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        saved = await write_output(
            work.connection,
            space=space,
            thread=thread,
            bot=bot,
            audience=owner.user_id,
            name="private",
            title="Private board",
            kind="board",
            text=None,
            figures=[{"label": "Open", "value": "1"}],
            reads=[],
            keep=True,
        )
        await work.commit()
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets)
    async with await _client(app, tickets, member) as client:
        listed = await client.get(f"/api/spaces/{space}/pages")
        opened = await client.get(f"/api/spaces/{space}/pages/{saved['pageId']}")
        refreshed = await client.post(f"/api/spaces/{space}/pages/{saved['pageId']}/refresh")
    assert listed.status_code == 200
    assert listed.json() == []
    assert opened.status_code == 404
    assert refreshed.status_code == 404


async def test_output_write_is_in_the_catalog_and_granted_to_a_new_space(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    _, _, space, bot = await _seed(database, app_pool)
    row = await database.fetchrow(
        "SELECT sensitivity FROM tools WHERE space_id=$1 AND name='output.write'", space
    )
    assert row is not None
    assert row["sensitivity"] == "read"
    await _grant(database, space, bot, "output.write", "allow")
    effect = await database.fetchval(
        """SELECT g.effect FROM effective_grants($1) g
             JOIN tools t ON t.id=g.tool_id WHERE t.name='output.write'""",
        bot,
    )
    assert effect == "allow"
    assert uuid7()
