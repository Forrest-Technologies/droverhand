"""Catalog routes, connect without an address, and a suggestion that makes no outbound call."""

from __future__ import annotations

import os
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.mcp.service import McpConnections, McpRefresh
from drover.vault import Vault


async def test_catalog_lists_connects_without_an_address_and_refuses_a_member(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@catalog.test", "Owner", "correct horse battery staple"
    )
    member = await accounts._create(
        f"{uuid4()}@catalog.test", "Member", "correct horse battery staple", first=False, terms=None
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
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([os.urandom(32)]))

    async def synthetic_refresh(
        self: McpConnections, space_id: UUID, user_id: UUID, connection_id: UUID
    ) -> McpRefresh:
        return McpRefresh(await self.get(space_id, user_id, connection_id), (), None)

    monkeypatch.setattr(McpConnections, "refresh", synthetic_refresh)

    def bearer(identity: object) -> dict[str, str]:
        from drover.accounts.credentials import Identity

        return {"authorization": "Bearer " + tickets.issue("access", cast(Identity, identity))}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as client,
    ):
        listed = await client.get(f"/api/spaces/{space}/tool-catalog", headers=bearer(owner))
        assert listed.status_code == 200
        entries = listed.json()
        assert len(entries) >= 4
        assert all("url" not in item for item in entries)
        refused = await client.post(
            f"/api/spaces/{space}/tool-catalog/learn-docs/connect",
            json={"url": "https://evil.example.test/mcp"},
            headers=bearer(owner),
        )
        assert refused.status_code in {400, 422}
        member_connect = await client.post(
            f"/api/spaces/{space}/tool-catalog/learn-docs/connect",
            json={},
            headers=bearer(member),
        )
        assert member_connect.status_code == 403
        connected = await client.post(
            f"/api/spaces/{space}/tool-catalog/learn-docs/connect",
            json={},
            headers=bearer(owner),
        )
        assert connected.status_code == 201
        body = connected.json()["connection"]
        assert body["catalogEntryId"] == "learn-docs"
        assert urlsplit(body["url"]).hostname == "learn.microsoft.com"
        grants = await database.fetchval(
            "SELECT count(*) FROM tool_grants g JOIN tools t ON t.id=g.tool_id WHERE t.tool_connection_id=$1",
            UUID(body["id"]),
        )
        assert grants == 0
        again = await client.get(f"/api/spaces/{space}/tool-catalog", headers=bearer(owner))
        marked = next(item for item in again.json() if item["id"] == "learn-docs")
        assert marked["connected"] is True


async def test_catalog_hides_another_space_and_refuses_when_tool_connections_are_off(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    from drover.policy import Policy

    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@catalog-off.test", "Owner", "correct horse battery staple"
    )
    space = cast(
        UUID,
        await database.fetchval("SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id),
    )
    other = await accounts._create(
        f"{uuid4()}@other-catalog.test",
        "Other",
        "correct horse battery staple",
        first=False,
        terms=None,
    )
    other_space = uuid4()
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Other',$2)",
        other_space,
        f"other-{other_space.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        other_space,
        other.user_id,
    )
    tickets = Tickets([Fernet.generate_key()])
    hosted = Policy.resolve("hosted", {}, protected_keys=True, terms="1")
    app = create_app(app_pool, tickets, vault=Vault([os.urandom(32)]))
    off = create_app(app_pool, tickets, vault=Vault([os.urandom(32)]), policy=hosted)

    def bearer(identity: object) -> dict[str, str]:
        from drover.accounts.credentials import Identity

        return {"authorization": "Bearer " + tickets.issue("access", cast(Identity, identity))}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as client,
    ):
        hidden = await client.get(f"/api/spaces/{space}/tool-catalog", headers=bearer(other))
        assert hidden.status_code == 404
        hidden_connect = await client.post(
            f"/api/spaces/{space}/tool-catalog/learn-docs/connect",
            json={},
            headers=bearer(other),
        )
        assert hidden_connect.status_code == 404
    async with (
        off.router.lifespan_context(off),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=off), base_url="https://localhost"
        ) as client,
    ):
        listed = await client.get(f"/api/spaces/{space}/tool-catalog", headers=bearer(owner))
        connected = await client.post(
            f"/api/spaces/{space}/tool-catalog/learn-docs/connect",
            json={},
            headers=bearer(owner),
        )
        assert listed.status_code == 400
        assert connected.status_code == 400
        assert listed.json()["title"] == "Tool connections are turned off on this server."
        assert connected.json()["title"] == "Tool connections are turned off on this server."
