from __future__ import annotations

import asyncio
import hashlib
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
from drover.mcp.oauth import OAuthMetadata, RegisteredClient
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

        stale_state = "state-from-another-server-instance"
        stale_hash = hashlib.sha256(stale_state.encode()).hexdigest()
        await service.put_oauth_flow(space, owner.user_id, connection, stale_hash)
        stale_wrong_user = await client.get(
            "/oauth/mcp/callback",
            params={"state": stale_state, "code": "stale-code"},
            headers=authorization(other),
            follow_redirects=False,
        )
        assert stale_wrong_user.headers["location"] == "/?tool-sign-in=failed"
        assert await database.fetchval(
            "SELECT EXISTS(SELECT 1 FROM oauth_flows WHERE state_hash=$1)", stale_hash
        )
        stale_owner = await client.get(
            "/oauth/mcp/callback",
            params={"state": stale_state, "code": "stale-code"},
            headers=authorization(owner),
            follow_redirects=False,
        )
        assert parse_qs(urlsplit(stale_owner.headers["location"]).query) == {
            "tool-sign-in": ["failed"],
            "space": [str(space)],
            "connection": [str(connection)],
        }
        assert not await database.fetchval(
            "SELECT EXISTS(SELECT 1 FROM oauth_flows WHERE state_hash=$1)", stale_hash
        )

        await client.post(
            f"/api/spaces/{space}/tool-connections/{connection}/sign-in",
            headers=authorization(owner),
        )
        web_begin = await client.post(
            f"/api/spaces/{space}/tool-connections/{connection}/sign-in",
            headers=authorization(owner),
        )
        assert (
            await database.fetchval(
                "SELECT count(*) FROM oauth_flows WHERE tool_connection_id=$1", connection
            )
            == 1
        )
        web_state = parse_qs(urlsplit(web_begin.json()["authorizationUrl"]).query)["state"][0]
        anonymous = await client.get(
            "/oauth/mcp/callback",
            params={"state": web_state, "code": "web-code"},
            follow_redirects=False,
        )
        assert anonymous.status_code == 401
        wrong_browser = await client.get(
            "/oauth/mcp/callback",
            params={"state": web_state, "code": "web-code"},
            headers=authorization(other),
            follow_redirects=False,
        )
        assert wrong_browser.headers["location"] == "/?tool-sign-in=failed"
        web_finish = await client.get(
            "/oauth/mcp/callback",
            params={"state": web_state, "code": "web-code"},
            headers=authorization(owner),
            follow_redirects=False,
        )
        web_location = parse_qs(urlsplit(web_finish.headers["location"]).query)
        assert web_location == {
            "tool-sign-in": ["connected"],
            "space": [str(space)],
            "connection": [str(connection)],
        }
        signed_out = await client.delete(
            f"/api/spaces/{space}/tool-connections/{connection}/sign-in",
            headers=authorization(owner),
        )
        assert signed_out.status_code == 204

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


async def test_shared_oauth_rechecks_admin_and_signout_during_exchange(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@mcp.test", "Owner", "correct horse battery staple"
    )
    admin = await accounts.register(
        f"{uuid4()}@mcp.test", "Admin", "correct horse battery staple", None
    )
    space = cast(
        UUID,
        await database.fetchval("SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id),
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'admin')",
        uuid4(),
        space,
        admin.user_id,
    )
    vault = Vault([b"g" * 32])
    service = McpConnections(app_pool, vault, DEFAULT)
    created = await service.create(
        space,
        owner.user_id,
        ConnectionBody(
            name="Shared OAuth",
            url="https://tools.example.test/mcp",
            authKind="oauth",
            clientId="shared-client",
            issuer="https://login.example.test",
            signInScope="space",
        ),
    )
    connection = cast(UUID, created.connection["id"])
    started = [asyncio.Event(), asyncio.Event()]
    release = [asyncio.Event(), asyncio.Event()]
    exchanges = 0

    async def discover(issuer: str, *, allow_private_network: bool) -> OAuthMetadata:
        del issuer, allow_private_network
        return OAuthMetadata(
            "https://login.example.test",
            "https://login.example.test/authorize",
            "https://login.example.test/token",
        )

    async def exchange(*args: object, **kwargs: object) -> dict[str, object]:
        nonlocal exchanges
        del args, kwargs
        index = exchanges
        exchanges += 1
        started[index].set()
        await release[index].wait()
        return {"access_token": f"synthetic-{index}", "token_type": "Bearer"}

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
        first = await client.post(
            f"/api/spaces/{space}/tool-connections/{connection}/sign-in",
            headers=authorization(owner),
        )
        first_state = parse_qs(urlsplit(first.json()["authorizationUrl"]).query)["state"][0]
        first_callback = asyncio.create_task(
            client.get(
                "/oauth/mcp/callback",
                params={"state": first_state, "code": "first"},
                headers=authorization(owner),
                follow_redirects=False,
            )
        )
        await started[0].wait()
        await database.execute(
            "UPDATE memberships SET role='member' WHERE space_id=$1 AND user_id=$2",
            space,
            owner.user_id,
        )
        release[0].set()
        assert "tool-sign-in=failed" in (await first_callback).headers["location"]
        assert not await database.fetchval(
            "SELECT EXISTS(SELECT 1 FROM tool_connection_credentials WHERE tool_connection_id=$1)",
            connection,
        )

        await database.execute(
            "UPDATE memberships SET role='owner' WHERE space_id=$1 AND user_id=$2",
            space,
            owner.user_id,
        )
        second = await client.post(
            f"/api/spaces/{space}/tool-connections/{connection}/sign-in",
            headers=authorization(owner),
        )
        second_state = parse_qs(urlsplit(second.json()["authorizationUrl"]).query)["state"][0]
        second_callback = asyncio.create_task(
            client.get(
                "/oauth/mcp/callback",
                params={"state": second_state, "code": "second"},
                headers=authorization(owner),
                follow_redirects=False,
            )
        )
        await started[1].wait()
        signed_out = await client.delete(
            f"/api/spaces/{space}/tool-connections/{connection}/sign-in",
            headers=authorization(admin),
        )
        assert signed_out.status_code == 204
        release[1].set()
        assert "tool-sign-in=failed" in (await second_callback).headers["location"]
        assert not await database.fetchval(
            "SELECT EXISTS(SELECT 1 FROM tool_connection_credentials WHERE tool_connection_id=$1)",
            connection,
        )


async def test_dynamic_oauth_client_store_rechecks_admin_after_registration(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@mcp.test", "Owner", "correct horse battery staple"
    )
    space = cast(
        UUID,
        await database.fetchval("SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id),
    )
    vault = Vault([b"d" * 32])
    service = McpConnections(app_pool, vault, DEFAULT)
    created = await service.create(
        space,
        owner.user_id,
        ConnectionBody(
            name="Dynamic OAuth",
            url="https://tools.example.test/mcp",
            authKind="oauth",
            signInScope="space",
        ),
    )
    connection = cast(UUID, created.connection["id"])
    started, release = asyncio.Event(), asyncio.Event()

    async def discover(issuer: str, *, allow_private_network: bool) -> OAuthMetadata:
        del issuer, allow_private_network
        return OAuthMetadata(
            "https://tools.example.test",
            "https://tools.example.test/authorize",
            "https://tools.example.test/token",
            "https://tools.example.test/register",
        )

    async def register(*args: object, **kwargs: object) -> RegisteredClient:
        del args, kwargs
        started.set()
        await release.wait()
        return RegisteredClient("registered-client", "registered-secret")

    monkeypatch.setattr("drover.mcp.routes.discover_oauth", discover)
    monkeypatch.setattr("drover.mcp.routes.register_client", register)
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

    def authorization() -> dict[str, str]:
        return {"authorization": "Bearer " + tickets.issue("access", owner)}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://drover.example.test"
    ) as client:
        beginning = asyncio.create_task(
            client.post(
                f"/api/spaces/{space}/tool-connections/{connection}/sign-in",
                headers=authorization(),
            )
        )
        await started.wait()
        await database.execute(
            "UPDATE memberships SET role='member' WHERE space_id=$1 AND user_id=$2",
            space,
            owner.user_id,
        )
        release.set()
        assert (await beginning).status_code == 403

    oauth = await database.fetchval("SELECT oauth FROM tool_connections WHERE id=$1", connection)
    assert not oauth
    assert not await database.fetchval(
        "SELECT EXISTS(SELECT 1 FROM secrets WHERE space_id=$1 AND kind='oauth_client_secret')",
        space,
    )


async def test_personal_signout_cancels_begin_waiting_for_discovery(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@mcp.test", "Owner", "correct horse battery staple"
    )
    space = cast(
        UUID,
        await database.fetchval("SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id),
    )
    vault = Vault([b"p" * 32])
    service = McpConnections(app_pool, vault, DEFAULT)
    created = await service.create(
        space,
        owner.user_id,
        ConnectionBody(
            name="Personal OAuth",
            url="https://tools.example.test/mcp",
            authKind="oauth",
            clientId="personal-client",
            issuer="https://login.example.test",
            signInScope="per_user",
        ),
    )
    connection = cast(UUID, created.connection["id"])
    started, release = asyncio.Event(), asyncio.Event()

    async def discover(issuer: str, *, allow_private_network: bool) -> OAuthMetadata:
        del issuer, allow_private_network
        started.set()
        await release.wait()
        return OAuthMetadata(
            "https://login.example.test",
            "https://login.example.test/authorize",
            "https://login.example.test/token",
        )

    monkeypatch.setattr("drover.mcp.routes.discover_oauth", discover)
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
    authorization = {"authorization": "Bearer " + tickets.issue("access", owner)}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://drover.example.test"
    ) as client:
        beginning = asyncio.create_task(
            client.post(
                f"/api/spaces/{space}/tool-connections/{connection}/sign-in",
                headers=authorization,
            )
        )
        await started.wait()
        assert await database.fetchval(
            "SELECT EXISTS(SELECT 1 FROM oauth_flows WHERE tool_connection_id=$1)", connection
        )
        signed_out = await client.delete(
            f"/api/spaces/{space}/tool-connections/{connection}/sign-in",
            headers=authorization,
        )
        assert signed_out.status_code == 204
        release.set()
        assert (await beginning).status_code == 403

    assert not await database.fetchval(
        "SELECT EXISTS(SELECT 1 FROM oauth_flows WHERE tool_connection_id=$1)", connection
    )
    assert not await database.fetchval(
        "SELECT EXISTS(SELECT 1 FROM tool_connection_credentials WHERE tool_connection_id=$1)",
        connection,
    )


async def test_connection_http_contract_reports_caller_sign_in_and_enforces_scope(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@mcp.test", "Owner", "correct horse battery staple"
    )
    member = await accounts.register(
        f"{uuid4()}@mcp.test", "Member", "correct horse battery staple", None
    )
    space = cast(
        UUID,
        await database.fetchval("SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id),
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        space,
        member.user_id,
    )
    vault = Vault([b"s" * 32])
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

    shared_body = {
        "name": "Shared tools",
        "url": "https://tools.example.test/mcp",
        "authKind": "oauth",
        "clientId": "shared-client",
        "issuer": "https://login.example.test",
        "signInScope": "space",
    }
    personal_body = {
        **shared_body,
        "name": "Personal tools",
        "clientId": "personal-client",
        "signInScope": "per_user",
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://drover.example.test"
    ) as client:
        client_document = await client.get("/oauth/client.json")
        assert client_document.status_code == 200
        assert client_document.json()["client_id"] == (
            "https://drover.example.test/oauth/client.json"
        )
        assert client_document.json()["redirect_uris"] == [
            "https://drover.example.test/oauth/mcp/callback"
        ]

        invalid = await client.post(
            f"/api/spaces/{space}/tool-connections",
            json={**shared_body, "authKind": "unknown"},
            headers=authorization(owner),
        )
        assert invalid.status_code == 400
        invalid_secret = await client.post(
            f"/api/spaces/{space}/tool-connections",
            json={**shared_body, "clientSecret": "do-not-show\n"},
            headers=authorization(owner),
        )
        assert invalid_secret.status_code == 400
        assert "do-not-show" not in invalid_secret.text

        async def synthetic_refresh(
            self: McpConnections,
            space_id: UUID,
            user_id: UUID,
            connection_id: UUID,
        ) -> McpRefresh:
            return McpRefresh(await self.get(space_id, user_id, connection_id), (), None)

        monkeypatch.setattr(McpConnections, "refresh", synthetic_refresh)
        header = await client.post(
            f"/api/spaces/{space}/tool-connections",
            json={
                "name": "Header tools",
                "url": "https://tools.example.test/mcp",
                "authKind": "header",
                "headerName": "X-Test-Key",
                "headerValue": "synthetic-one",
            },
            headers=authorization(owner),
        )
        assert header.status_code == 201
        header_id = UUID(header.json()["connection"]["id"])
        updated = await client.put(
            f"/api/spaces/{space}/tool-connections/{header_id}",
            json={"trust": "trusted", "protocolMode": "stateless_only"},
            headers=authorization(owner),
        )
        assert updated.status_code == 200
        assert updated.json()["trust"] == "trusted"
        assert updated.json()["protocolMode"] == "stateless_only"
        replaced_header = await client.put(
            f"/api/spaces/{space}/tool-connections/{header_id}/header",
            json={"headerName": "X-Test-Key", "headerValue": "synthetic-two"},
            headers=authorization(owner),
        )
        assert replaced_header.status_code == 200
        assert replaced_header.json()["authKind"] == "header"
        invalid_header = await client.put(
            f"/api/spaces/{space}/tool-connections/{header_id}/header",
            json={"headerName": "Authorization", "headerValue": "Bearer secret\n"},
            headers=authorization(owner),
        )
        assert invalid_header.status_code == 400
        assert "secret" not in invalid_header.text
        tool_id = uuid4()
        await database.execute(
            """INSERT INTO tools
               (id,space_id,source_kind,tool_connection_id,name,title,description,input_schema,
                definition_hash,sensitivity,state,first_seen_at,last_seen_at,reviewed_definition)
               VALUES($1,$2,'mcp',$3,'documents.read','Read document','Read one document','{}',
                      'definition-two','read','available',now(),now(),
                      '{"title":"Old title","description":"Old description","inputSchema":"{}"}')""",
            tool_id,
            space,
            header_id,
        )
        listed_tools = await client.get(
            f"/api/spaces/{space}/tool-connections/{header_id}/tools",
            headers=authorization(member),
        )
        assert listed_tools.status_code == 200
        assert listed_tools.json()[0]["id"] == str(tool_id)
        stale_review = await client.post(
            f"/api/spaces/{space}/tool-connections/{header_id}/tools/{tool_id}/review",
            json={"definitionHash": "definition-one"},
            headers=authorization(owner),
        )
        assert stale_review.status_code == 409
        accepted_review = await client.post(
            f"/api/spaces/{space}/tool-connections/{header_id}/tools/{tool_id}/review",
            json={"definitionHash": "definition-two"},
            headers=authorization(owner),
        )
        assert accepted_review.status_code == 200
        assert accepted_review.json()["needsReview"] is False
        assert (
            await client.delete(
                f"/api/spaces/{space}/tool-connections/{header_id}",
                headers=authorization(owner),
            )
        ).status_code == 204

        shared = await client.post(
            f"/api/spaces/{space}/tool-connections",
            json=shared_body,
            headers=authorization(owner),
        )
        assert shared.status_code == 201
        shared_id = UUID(shared.json()["connection"]["id"])
        assert shared.json()["connection"]["signIn"] == "needs_sign_in"
        assert "clientSecret" not in shared.text
        unsigned_refresh = await client.post(
            f"/api/spaces/{space}/tool-connections/{shared_id}/refresh",
            headers=authorization(owner),
        )
        assert unsigned_refresh.status_code == 200
        assert unsigned_refresh.json()["connection"]["status"] == "pending"
        assert unsigned_refresh.json()["connection"]["signIn"] == "needs_sign_in"

        member_begin = await client.post(
            f"/api/spaces/{space}/tool-connections/{shared_id}/sign-in",
            headers=authorization(member),
        )
        assert member_begin.status_code == 403
        member_sign_out = await client.delete(
            f"/api/spaces/{space}/tool-connections/{shared_id}/sign-in",
            headers=authorization(member),
        )
        assert member_sign_out.status_code == 403

        service = McpConnections(app_pool, vault, DEFAULT)
        await service.store_oauth_tokens(
            space,
            owner.user_id,
            shared_id,
            UUID(int=0),
            {"access_token": "shared-access"},
        )
        member_list = await client.get(
            f"/api/spaces/{space}/tool-connections",
            headers=authorization(member),
        )
        assert member_list.json()[0]["signIn"] == "signed_in"
        await database.execute(
            """UPDATE tool_connection_credentials SET status='needs_reconnect'
                 WHERE tool_connection_id=$1""",
            shared_id,
        )
        reconnect_list = await client.get(
            f"/api/spaces/{space}/tool-connections",
            headers=authorization(owner),
        )
        assert reconnect_list.json()[0]["signIn"] == "needs_reconnect"

        invalid_update = await client.put(
            f"/api/spaces/{space}/tool-connections/{shared_id}",
            json={"trust": "unknown"},
            headers=authorization(owner),
        )
        assert invalid_update.status_code == 400
        forbidden_remove = await client.delete(
            f"/api/spaces/{space}/tool-connections/{shared_id}",
            headers=authorization(member),
        )
        assert forbidden_remove.status_code == 403
        removed = await client.delete(
            f"/api/spaces/{space}/tool-connections/{shared_id}",
            headers=authorization(owner),
        )
        assert removed.status_code == 204

        personal = await client.post(
            f"/api/spaces/{space}/tool-connections",
            json=personal_body,
            headers=authorization(owner),
        )
        personal_id = UUID(personal.json()["connection"]["id"])
        await service.store_oauth_tokens(
            space,
            owner.user_id,
            personal_id,
            owner.user_id,
            {"access_token": "personal-access"},
        )
        owner_list = await client.get(
            f"/api/spaces/{space}/tool-connections",
            headers=authorization(owner),
        )
        member_list = await client.get(
            f"/api/spaces/{space}/tool-connections",
            headers=authorization(member),
        )
        assert owner_list.json()[0]["signIn"] == "signed_in"
        assert member_list.json()[0]["signIn"] == "needs_sign_in"
        connected = await client.post(
            f"/api/spaces/{space}/tool-connections/{personal_id}/sign-in",
            headers=authorization(owner),
        )
        assert connected.json() == {
            "step": "connected",
            "authorizationUrl": None,
            "problem": None,
        }
        await service.store_oauth_tokens(
            space,
            member.user_id,
            personal_id,
            member.user_id,
            {"access_token": "member-access"},
        )
        credential_secrets = [
            row["secret_id"]
            for row in await database.fetch(
                """SELECT secret_id FROM tool_connection_credentials
                     WHERE tool_connection_id=$1""",
                personal_id,
            )
        ]
        assert len(credential_secrets) == 2
        removed_personal = await client.delete(
            f"/api/spaces/{space}/tool-connections/{personal_id}",
            headers=authorization(owner),
        )
        assert removed_personal.status_code == 204
        assert (
            await database.fetchval(
                "SELECT count(*) FROM tool_connection_credentials WHERE tool_connection_id=$1",
                personal_id,
            )
            == 0
        )
        assert (
            await database.fetchval(
                "SELECT count(*) FROM secrets WHERE id=ANY($1::uuid[])",
                credential_secrets,
            )
            == 0
        )

    unconfigured = FastAPI()
    unconfigured.add_exception_handler(Problem, problem_reply)
    unconfigured.include_router(
        mcp_routes(Authentication(accounts, tickets), app_pool, vault, DEFAULT)
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=unconfigured),
        base_url="https://drover.example.test",
    ) as client:
        missing_public_url = await client.post(
            f"/api/spaces/{space}/tool-connections",
            json=personal_body,
            headers=authorization(owner),
        )
    assert missing_public_url.status_code == 400
    assert "DROVER_PUBLIC_URL" in missing_public_url.text
    assert not await database.fetchval(
        "SELECT EXISTS(SELECT 1 FROM tool_connections WHERE name='Personal tools')"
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
