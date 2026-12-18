from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from drover.accounts.credentials import Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import Accounts
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem, problem_reply
from drover.mcp import (
    ConnectionBody,
    GovernedMcp,
    McpAuthorizationError,
    McpCallStamp,
    McpConnections,
    McpRunContext,
)
from drover.mcp.oauth import OAuthMetadata
from drover.mcp.routes import mcp_routes
from drover.mcp.service import McpRefresh
from drover.policy import DEFAULT
from drover.vault import Vault


async def test_oauth_connection_keeps_client_secret_in_vault(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    user, space = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
           security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,'owner','OWNER','owner@mcp.test','OWNER@MCP.TEST',true,$2,$3,false,false,false,0)""",
        user,
        uuid4().hex,
        uuid4().hex,
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','MCP',$2)",
        space,
        f"mcp-{space.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        space,
        user,
    )
    service = McpConnections(app_pool, Vault([b"m" * 32]), DEFAULT)
    install = uuid4()
    await database.execute(
        """INSERT INTO extension_installs
           (id,space_id,package_id,name,description,content_hash,package,
            installed_by_user_id,installed_at,settings)
           VALUES($1,$2,'mcp-test','MCP test','Test','hash','{}',$3,now(),'{}')""",
        install,
        space,
        user,
    )
    created = await service.create(
        space,
        user,
        ConnectionBody(
            name="Documents",
            url="https://tools.example.test/mcp",
            authKind="oauth",
            clientId="client-id",
            clientSecret="client-secret",
            issuer="https://login.example.test",
        ),
        install_id=install,
        settings={"region": "test"},
    )
    identifier = cast(UUID, created.connection["id"])
    row = await database.fetchrow("SELECT oauth FROM tool_connections WHERE id=$1", identifier)
    assert row is not None
    assert "client-secret" not in json_text(row["oauth"])
    assert (
        await database.fetchval(
            "SELECT count(*) FROM secrets WHERE space_id=$1 AND kind='oauth_client_secret'", space
        )
        == 1
    )
    linked = await database.fetchrow(
        "SELECT tool_connection_id,settings FROM extension_installs WHERE id=$1", install
    )
    assert linked is not None and linked["tool_connection_id"] == identifier
    try:
        await service.remove(space, user, identifier)
    except ValueError:
        pass
    else:
        raise AssertionError("A linked connection was removed without its extension.")
    assert await service.remove(space, user, identifier, install_id=install)
    assert not await database.fetchval(
        "SELECT EXISTS(SELECT 1 FROM extension_installs WHERE id=$1)", install
    )
    assert not await database.fetchval(
        "SELECT EXISTS(SELECT 1 FROM secrets WHERE space_id=$1)", space
    )


def json_text(value: object) -> str:
    import json

    return json.dumps(value, default=str)


async def test_native_oauth_ticket_is_user_bound_and_one_use(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@mcp.test", "Owner", "correct horse battery staple"
    )
    other = await accounts.register(
        f"{uuid4()}@mcp.test", "Other", "correct horse battery staple", None
    )
    space = cast(
        UUID,
        await database.fetchval("SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id),
    )
    vault = Vault([b"n" * 32])
    service = McpConnections(app_pool, vault, DEFAULT)
    created = await service.create(
        space,
        owner.user_id,
        ConnectionBody(
            name="Native",
            url="https://tools.example.test/mcp",
            authKind="oauth",
            clientId="native-client",
            issuer="https://login.example.test",
        ),
    )
    connection = cast(UUID, created.connection["id"])

    async def discover(issuer: str, *, allow_private_network: bool) -> OAuthMetadata:
        del issuer, allow_private_network
        return OAuthMetadata(
            "https://login.example.test",
            "https://login.example.test/authorize",
            "https://login.example.test/token",
        )

    async def exchange(*args: object, **kwargs: object) -> dict[str, object]:
        del args, kwargs
        return {"access_token": "synthetic-access", "token_type": "Bearer"}

    async def refresh(
        self: McpConnections, space_id: UUID, user_id: UUID, connection_id: UUID
    ) -> McpRefresh:
        del self, space_id, user_id, connection_id
        return McpRefresh({}, (), None)

    monkeypatch.setattr("drover.mcp.routes.discover_oauth", discover)
    monkeypatch.setattr("drover.mcp.routes.exchange_code", exchange)
    monkeypatch.setattr(McpConnections, "refresh", refresh)
    tickets = Tickets([Fernet.generate_key()])
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        mcp_routes(
            Authentication(accounts, tickets),
            app_pool,
            vault,
            DEFAULT,
            public_base_url="https://drover.example.test",
        )
    )

    def authorization(identity: object) -> dict[str, str]:
        from drover.accounts.credentials import Identity

        return {"authorization": "Bearer " + tickets.issue("access", cast(Identity, identity))}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://drover.example.test"
    ) as client:
        begin = await client.post(
            f"/api/spaces/{space}/tool-connections/{connection}/sign-in",
            json={"returnTo": "com.forresttechnologies.drover.client"},
            headers=authorization(owner),
        )
        state = parse_qs(urlsplit(begin.json()["authorizationUrl"]).query)["state"][0]
        callback = await client.get(
            "/oauth/mcp/callback",
            params={"state": state, "code": "first-code"},
            follow_redirects=False,
        )
        ticket = parse_qs(urlsplit(callback.headers["location"]).query)["ticket"][0]
        wrong = await client.post(
            "/api/tool-sign-ins/finish",
            json={"ticket": ticket},
            headers=authorization(other),
        )
        assert wrong.json() == {"connected": False, "spaceId": None, "connectionId": None}
        assert not await database.fetchval(
            "SELECT EXISTS(SELECT 1 FROM oauth_flows WHERE tool_connection_id=$1)", connection
        )
        replay = await client.post(
            "/api/tool-sign-ins/finish",
            json={"ticket": ticket},
            headers=authorization(owner),
        )
        assert replay.json()["connected"] is False
        oversized = await client.post(
            "/api/tool-sign-ins/finish",
            json={"ticket": "x" * 4097},
            headers=authorization(owner),
        )
        assert oversized.json()["connected"] is False

        begin = await client.post(
            f"/api/spaces/{space}/tool-connections/{connection}/sign-in",
            json={"returnTo": "http://127.0.0.1:43210"},
            headers=authorization(owner),
        )
        state = parse_qs(urlsplit(begin.json()["authorizationUrl"]).query)["state"][0]
        callback = await client.get(
            "/oauth/mcp/callback",
            params={"state": state, "code": "second-code"},
            follow_redirects=False,
        )
        ticket = parse_qs(urlsplit(callback.headers["location"]).query)["ticket"][0]
        finished = await client.post(
            "/api/tool-sign-ins/finish",
            json={"ticket": ticket},
            headers=authorization(owner),
        )
        assert finished.json() == {
            "connected": True,
            "spaceId": str(space),
            "connectionId": str(connection),
        }
        assert (
            await database.fetchval(
                "SELECT count(*) FROM tool_connection_credentials WHERE tool_connection_id=$1",
                connection,
            )
            == 1
        )


@dataclass(frozen=True, slots=True)
class _ExecutionSeed:
    space: UUID
    user: UUID
    bot: UUID
    thread: UUID
    run: UUID
    tool: UUID
    tool_call: UUID


async def _seed_execution(database: asyncpg.Connection[Any], vault: Vault) -> _ExecutionSeed:
    seed = _ExecutionSeed(*(uuid4() for _ in range(7)))
    model, connection, secret = uuid4(), uuid4(), uuid4()
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
           security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,'worker','WORKER','worker@mcp.test','WORKER@MCP.TEST',true,$2,$3,false,false,false,0)""",
        seed.user,
        uuid4().hex,
        uuid4().hex,
    )
    await database.execute(
        """INSERT INTO spaces(id,kind,name,slug,settings)
           VALUES($1,'shared','MCP execution',$2,'{"allow_private_addresses":false}')""",
        seed.space,
        f"mcp-execution-{seed.space.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        seed.space,
        seed.user,
    )
    await database.execute(
        """INSERT INTO model_connections
           (id,space_id,name,kind,auth_kind,credential_scope,default_model,status)
           VALUES($1,$2,'Primary','openai','none','space','scripted','ready')""",
        model,
        seed.space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
           model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Worker','worker','','',$3,'scripted','none','active',0,$4)""",
        seed.bot,
        seed.space,
        model,
        seed.user,
    )
    await database.execute(
        "INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance) VALUES($1,$2,$2,0)",
        seed.space,
        seed.bot,
    )
    await database.execute(
        """INSERT INTO tool_connections
           (id,space_id,name,slug,url,transport,auth_kind,credential_scope,trust,status,protocol_mode)
           VALUES($1,$2,'Documents','documents','https://tools.example.test/mcp','streamable_http',
                  'header','space','untrusted','ready','automatic')""",
        connection,
        seed.space,
    )
    await database.execute(
        """INSERT INTO secrets
           (id,space_id,audience_user_id,kind,ciphertext,created_by_user_id)
           VALUES($1,$2,$3,'tool_header',$4,$5)""",
        secret,
        seed.space,
        UUID(int=0),
        vault.seal(
            seed.space,
            secret,
            UUID(int=0),
            "tool_header",
            '{"name":"authorization","value":"synthetic-secret"}',
        ),
        seed.user,
    )
    await database.execute(
        """INSERT INTO tool_connection_credentials
           (id,space_id,audience_user_id,tool_connection_id,secret_id,status)
           VALUES($1,$2,$3,$4,$5,'active')""",
        uuid4(),
        seed.space,
        UUID(int=0),
        connection,
        secret,
    )
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,tool_connection_id,name,description,input_schema,
           definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           VALUES($1,$2,'mcp',$3,'documents.read','Read a document','{}','definition-one',
                  'write','available',now(),now())""",
        seed.tool,
        seed.space,
        connection,
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
           VALUES($1,$2,$3,'allow','current')""",
        seed.space,
        seed.bot,
        seed.tool,
    )
    await database.execute(
        """INSERT INTO threads
           (id,space_id,audience_user_id,bot_id,owner_user_id,origin,last_activity_at)
           VALUES($1,$2,$3,$4,$3,'chat',now())""",
        seed.thread,
        seed.space,
        seed.user,
        seed.bot,
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,depth,
           status,tainted,attempt,lease_owner,lease_expires_at,last_event_seq)
           VALUES($1,$2,$3,$4,$5,'message',$1,0,'running',false,1,'worker-one',
                  now()+interval '5 minutes',0)""",
        seed.run,
        seed.space,
        seed.thread,
        seed.bot,
        seed.user,
    )
    await database.execute(
        """INSERT INTO tool_calls
           (id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,arguments,status,is_error,
            tool_definition_hash,model_call_id)
           VALUES($1,$2,$3,$4,$5,$6,'documents.read','{"document":"one"}','running',false,
                  'definition-one','model-call-one')""",
        seed.tool_call,
        seed.space,
        seed.user,
        seed.run,
        seed.thread,
        seed.tool,
    )
    return seed


async def test_governed_execution_rechecks_authority_and_taint(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    vault = Vault([b"x" * 32])
    seed = await _seed_execution(database, vault)
    bridge = GovernedMcp(vault, DEFAULT)
    context = McpRunContext(
        seed.run,
        seed.bot,
        seed.thread,
        seed.space,
        seed.user,
        "worker-one",
        1,
    )
    stamp = McpCallStamp(
        seed.tool_call,
        seed.tool,
        "documents.read",
        "definition-one",
        {"document": "one"},
    )

    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        prepared = await bridge.prepare(work, context, stamp)
    assert prepared.endpoint.allow_private_network is False
    assert prepared.endpoint.headers == {"authorization": "synthetic-secret"}
    assert "synthetic-secret" not in repr(prepared)
    assert prepared.taints_run is True

    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        with pytest.raises(McpAuthorizationError):
            await bridge.prepare(
                work,
                context,
                McpCallStamp(
                    seed.tool_call,
                    seed.tool,
                    "documents.read",
                    "changed-definition",
                    {"document": "one"},
                ),
            )

    await database.execute(
        "UPDATE tool_grants SET review_state='needs_review' WHERE tool_id=$1", seed.tool
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        with pytest.raises(McpAuthorizationError):
            await bridge.prepare(work, context, stamp)

    await database.execute(
        "UPDATE tool_grants SET review_state='current' WHERE tool_id=$1", seed.tool
    )
    await database.execute("UPDATE runs SET tainted=true WHERE id=$1", seed.run)
    await database.execute(
        """UPDATE tools SET annotations='{"readOnlyHint":true}'::jsonb WHERE id=$1""",
        seed.tool,
    )
    await database.execute(
        """UPDATE tool_connections SET trust='trusted'
             WHERE id=(SELECT tool_connection_id FROM tools WHERE id=$1)""",
        seed.tool,
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        trusted_read = await bridge.prepare(work, context, stamp)
    assert trusted_read.taints_run is False

    await database.execute(
        """UPDATE tool_connections SET trust='untrusted'
             WHERE id=(SELECT tool_connection_id FROM tools WHERE id=$1)""",
        seed.tool,
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        with pytest.raises(McpAuthorizationError):
            await bridge.prepare(work, context, stamp)

    await database.execute(
        """UPDATE tool_calls SET status='approved',approval_request_id='approval-one',decided_at=now()
           WHERE id=$1""",
        seed.tool_call,
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        approved = await bridge.prepare(
            work,
            context,
            McpCallStamp(
                seed.tool_call,
                seed.tool,
                "documents.read",
                "definition-one",
                {"document": "one"},
                approved=True,
            ),
        )
    assert approved.tool_call_id == seed.tool_call
