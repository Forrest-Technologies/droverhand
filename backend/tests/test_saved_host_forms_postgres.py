"""Connections saved before a host form was refused: each says it needs attention, none crashes."""

from __future__ import annotations

import secrets
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.vault import Vault

# Forms an earlier server stored and this one refuses when a connection is saved: a host that
# only becomes an address once it is normalized, a legacy numeric host, and a zoned literal.
_FORMS = [
    "http://①②⑦.0.0.1:9/v1",
    "http://127。0。0。1:9/v1",
    "http://[fe80::1%25eth0]:9/v1",
    "http://exa mple.test/v1",
    "http://:9/v1",
    "not an address",
]


@pytest.mark.parametrize("stored", _FORMS)
async def test_a_saved_connection_with_a_refused_host_needs_attention(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, stored: str
) -> None:
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([secrets.token_bytes(32)]))
    owner = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        root = f"/api/spaces/{space}"
        key = secrets.token_urlsafe(30)
        model = await client.post(
            root + "/model-connections",
            json={
                "name": "Model",
                "kind": "openai_compatible",
                "apiKey": key,
                "baseUrl": "https://models.example.test/v1",
            },
        )
        assert model.status_code == 201, model.text
        tools = await client.post(
            root + "/tool-connections",
            json={"name": "Tools", "url": "https://tools.example.test/mcp", "authKind": "none"},
        )
        assert tools.status_code == 201, tools.text
        decision = await client.put(
            root + "/decision-model",
            json={
                "kind": "systemone_compatible",
                "model": "local-test",
                "address": "https://decisions.example.test/decision",
                "apiKey": key,
            },
        )
        assert decision.status_code == 200, decision.text
        await database.execute("UPDATE model_connections SET base_url=$1", stored)
        await database.execute("UPDATE tool_connections SET url=$1", stored)
        await database.execute("UPDATE decision_connections SET address=$1", stored)

        # Every list still answers, with the row as it is stored.
        listed = await client.get(root + "/model-connections")
        assert listed.status_code == 200 and listed.json()[0]["baseUrl"] == stored
        assert (await client.get(root + "/tool-connections")).status_code == 200
        assert (await client.get(root + "/decision-model")).status_code == 200
        assert (await client.get(root + "/status")).status_code in {200, 403, 404}

        # Using one fails that connection alone, as the reference server marks a connection
        # that did not answer: failed, to be tested again or replaced.
        item = f"{root}/model-connections/{model.json()['id']}"
        tested = await client.post(item + "/test")
        assert tested.status_code == 200, tested.text
        assert tested.json()["succeeded"] is False
        assert tested.json()["connection"]["status"] == "failed"
        refreshed = await client.post(item + "/models/refresh")
        assert refreshed.status_code == 200, refreshed.text

        tool_id = await database.fetchval("SELECT id FROM tool_connections")
        tool = f"{root}/tool-connections/{tool_id}"
        asked = await client.post(tool + "/refresh")
        assert asked.status_code == 200, asked.text
        assert asked.json()["connection"]["status"] == "failed"
        assert asked.json()["problem"] == "The tool server could not list its tools safely."
        assert (await client.get(tool + "/tools")).status_code == 200

        judged = await client.post(root + "/decision-model/test")
        assert judged.status_code == 200, judged.text
        assert judged.json()["succeeded"] is False
        assert judged.json()["connection"]["status"] == "failed"
        assert key not in tested.text + asked.text + judged.text
