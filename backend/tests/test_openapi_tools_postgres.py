"""Preview stores nothing. Create keeps picked operations as tools and no grant."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.vault import Vault

_PETS = (Path(__file__).parent / "fixtures" / "openapi" / "pets.json").read_text()


async def test_preview_stores_nothing_and_create_keeps_picked_operations(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@openapi.test", "Owner", "correct horse battery staple"
    )
    member = await accounts._create(
        f"{uuid4()}@openapi.test",
        "Member",
        "correct horse battery staple",
        first=False,
        terms=None,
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

    def bearer(identity: Identity) -> dict[str, str]:
        return {"authorization": "Bearer " + tickets.issue("access", identity)}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as client,
    ):
        preview = await client.post(
            f"/api/spaces/{space}/tool-connections/api-documents/preview",
            json={"document": _PETS},
            headers=bearer(owner),
        )
        assert preview.status_code == 200
        body = preview.json()
        reads = [
            item for item in body["operations"] if item["method"] == "GET" and item["supported"]
        ]
        assert reads and all(item["picked"] and item["sensitivity"] == "read" for item in reads)
        writes = [item for item in body["operations"] if item["method"] == "POST"]
        assert writes and all(
            not item["picked"] and item["sensitivity"] == "write" for item in writes
        )
        assert await database.fetchval("SELECT count(*) FROM tool_connections") == 0
        refused = await client.post(
            f"/api/spaces/{space}/tool-connections/api-documents/preview",
            json={"document": _PETS},
            headers=bearer(member),
        )
        assert refused.status_code == 403
        created = await client.post(
            f"/api/spaces/{space}/tool-connections/api-documents",
            json={
                "name": "Pets",
                "baseUrl": "https://pets.example.test",
                "document": _PETS,
                "operations": [{"key": "GET /pets", "sensitivity": "read"}],
                "headerName": "Authorization",
                "headerValue": "Bearer secret-token",
            },
            headers=bearer(owner),
        )
        assert created.status_code == 201
        connection = created.json()["connection"]
        assert connection["kind"] == "openapi"
        assert "secret-token" not in created.text
        tools = await client.get(
            f"/api/spaces/{space}/tool-connections/{connection['id']}/tools",
            headers=bearer(owner),
        )
        names = {item["name"] for item in tools.json()}
        assert names == {"listPets"}
        assert (
            await database.fetchval(
                """SELECT count(*) FROM tool_grants g JOIN tools t ON t.id=g.tool_id
                    WHERE t.tool_connection_id=$1""",
                UUID(connection["id"]),
            )
            == 0
        )
        listed = await client.get(
            f"/api/spaces/{space}/tool-connections/{connection['id']}/operations",
            headers=bearer(owner),
        )
        assert listed.status_code == 200
        picked = {item["key"] for item in listed.json()["operations"] if item["picked"]}
        assert picked == {"GET /pets"}
        updated = await client.put(
            f"/api/spaces/{space}/tool-connections/{connection['id']}/operations",
            json={"operations": [{"key": "GET /pets/{id}", "sensitivity": "read"}]},
            headers=bearer(owner),
        )
        assert updated.status_code == 200
        names = {item["name"] for item in updated.json()["tools"] if item["state"] == "available"}
        assert names == {"getPet"}
        version_two = await client.post(
            f"/api/spaces/{space}/tool-connections/api-documents/preview",
            json={"document": '{"swagger":"2.0","paths":{}}'},
            headers=bearer(owner),
        )
        assert version_two.status_code == 400
        assert "version 2" in version_two.json()["title"]
        stored = await database.fetchval(
            "SELECT document FROM tool_connection_documents WHERE tool_connection_id=$1",
            UUID(connection["id"]),
        )
        assert stored
        secret_rows = await database.fetch("SELECT ciphertext FROM secrets")
        assert all(b"secret-token" not in bytes(row["ciphertext"]) for row in secret_rows)
