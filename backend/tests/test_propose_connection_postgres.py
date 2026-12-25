"""Approving a proposal creates one connection and no grant. A member cannot approve it."""

from __future__ import annotations

import json
import os
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.mcp.propose import connect
from drover.mcp.service import McpConnections, McpRefresh
from drover.policy import DEFAULT
from drover.vault import Vault
from drover.worker.ledger import Claim


async def _space(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, *, member: bool = False
) -> tuple[Identity, Identity | None, UUID, UUID, UUID, UUID]:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@propose.test", "Owner", "correct horse battery staple"
    )
    space = cast(
        UUID,
        await database.fetchval("SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id),
    )
    other = None
    if member:
        other = await accounts._create(
            f"{uuid4()}@propose.test",
            "Member",
            "correct horse battery staple",
            first=False,
            terms=None,
        )
        await database.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
            uuid4(),
            space,
            other.user_id,
        )
    model, bot, thread, run, message = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    principal = other.user_id if other is not None else owner.user_id
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES($1,$2,'Model','openai','none','space','ready')""",
        model,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,
                created_by_user_id)
           VALUES($1,$2,'Atlas','atlas','','',$3,'model','none','{}','active',0,$4)""",
        bot,
        space,
        model,
        owner.user_id,
    )
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin)
           VALUES($1,$2,$3,$4,$3,'chat')""",
        thread,
        space,
        principal,
        bot,
    )
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts)
           VALUES($1,$2,$3,$4,1,'user',$3,$5::jsonb)""",
        message,
        space,
        principal,
        thread,
        json.dumps([{"type": "text", "text": "Watch the inbox."}]),
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,
                trigger_message_id,root_run_id,depth,status,tainted,attempt,last_event_seq,usage,started_at)
           VALUES($1,$2,$3,$4,$5,'message',$6,$1,0,'waiting',false,1,1,'{}',now())""",
        run,
        space,
        thread,
        bot,
        principal,
        message,
    )
    return owner, other, space, bot, thread, run


async def test_approving_a_proposal_creates_one_connection_and_no_grant(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, _, space, bot, thread, run = await _space(database, app_pool)

    async def synthetic_refresh(
        self: McpConnections, space_id: UUID, user_id: UUID, connection_id: UUID
    ) -> McpRefresh:
        return McpRefresh(await self.get(space_id, user_id, connection_id), (), None)

    monkeypatch.setattr(McpConnections, "refresh", synthetic_refresh)
    claim = Claim(run, space, owner.user_id, "worker", 1, thread, bot, owner.user_id)
    outcome = await connect(
        app_pool,
        Vault([os.urandom(32)]),
        DEFAULT,
        claim,
        {"url": "https://tools.example.test/mcp", "name": "Docs", "purpose": "Look up pages."},
    )
    assert not outcome.is_error
    result = cast(dict[str, object], outcome.result)
    assert "search" not in json.dumps(result)
    assert result["message"] == "Connected. A person decides which of its tools you may use."
    connection = UUID(cast(str, result["connectionId"]))
    assert (
        await database.fetchval("SELECT count(*) FROM tool_connections WHERE id=$1", connection)
        == 1
    )
    assert (
        await database.fetchval(
            """SELECT count(*) FROM tool_grants g JOIN tools t ON t.id=g.tool_id
                WHERE t.tool_connection_id=$1""",
            connection,
        )
        == 0
    )
    again = await connect(
        app_pool,
        Vault([os.urandom(32)]),
        DEFAULT,
        claim,
        {"url": "https://tools.example.test/mcp", "name": "Docs"},
    )
    assert again.is_error


async def _waiting_call(
    database: asyncpg.Connection[Any], space: UUID, user: UUID, thread: UUID, run: UUID
) -> UUID:
    call = uuid4()
    tool = await database.fetchval(
        "SELECT id FROM tools WHERE space_id=$1 AND name='tools.propose_connection'", space
    )
    assert tool is not None
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
                arguments,status,is_error,started_at)
           VALUES($1,$2,$3,$4,$5,$6,'tools.propose_connection',$7::jsonb,'pending_approval',false,now())""",
        call,
        space,
        user,
        run,
        thread,
        tool,
        json.dumps({"url": "https://tools.example.test/mcp", "name": "Docs"}),
    )
    return call


async def test_a_member_cannot_approve_a_proposal(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    _, member, space, _bot, thread, run = await _space(database, app_pool, member=True)
    assert member is not None
    call = await _waiting_call(database, space, member.user_id, thread, run)
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([os.urandom(32)]))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as client,
    ):
        refused = await client.post(
            f"/api/spaces/{space}/tool-calls/{call}/decision",
            json={"approved": True},
            headers={"authorization": "Bearer " + tickets.issue("access", member)},
        )
        assert refused.status_code == 403
        assert await database.fetchval("SELECT count(*) FROM tool_connections") == 0


async def test_denial_stores_nothing(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    owner, _, space, _bot, thread, run = await _space(database, app_pool)
    call = await _waiting_call(database, space, owner.user_id, thread, run)
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([os.urandom(32)]))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as client,
    ):
        denied = await client.post(
            f"/api/spaces/{space}/tool-calls/{call}/decision",
            json={"approved": False},
            headers={"authorization": "Bearer " + tickets.issue("access", owner)},
        )
        assert denied.status_code == 200
        assert await database.fetchval("SELECT count(*) FROM tool_connections") == 0
        assert (
            await database.fetchval("SELECT status FROM tool_calls WHERE id=$1", call) == "denied"
        )
