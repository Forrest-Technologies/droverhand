import secrets
from uuid import uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import Policy
from drover.vault import Vault


def test_rotation_and_substitution() -> None:
    key = secrets.token_bytes(32)
    old = Vault([key])
    current = Vault([secrets.token_bytes(32), key])
    space, secret, audience = uuid4(), uuid4(), uuid4()
    text = secrets.token_urlsafe(24)
    blob = old.seal(space, secret, audience, "model_key", text)
    assert current.open(space, secret, audience, "model_key", blob) == text
    for context in [
        (space, secret, audience, "oauth_tokens"),
        (uuid4(), secret, audience, "model_key"),
        (space, uuid4(), audience, "model_key"),
        (space, secret, uuid4(), "model_key"),
    ]:
        with pytest.raises(ValueError, match="unavailable"):
            current.open(*context, blob)
    with pytest.raises(ValueError, match="unavailable"):
        current.open(space, secret, audience, "model_key", blob[:-1])


async def test_model_keys(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    account = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=create_app(
                app_pool,
                tickets,
                vault=vault,
                policy=Policy.load({"Drover__Policy__Rules__MaxModelsPerConnection": "1"}),
            )
        ),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", account)},
    ) as client:
        path = f"/api/spaces/{space}/model-connections"
        key = secrets.token_urlsafe(30)
        body = {"name": " Example ", "kind": "openai_compatible", "apiKey": key}
        for url in [
            "http://user:pw@example.org",
            "https://example.org?token=bad",
            "file:///etc",
            "invalid",
            "https://example.org:99999",
        ]:
            assert (await client.post(path, json={**body, "baseUrl": url})).status_code == 400
        created = await client.post(path, json={**body, "baseUrl": "https://example.org/v1"})
        assert created.status_code == 201 and key not in created.text
        assert (await client.get(path)).json() == [created.json()]
        item = path + "/" + created.json()["id"]
        assert created.json()["hasKey"] is True
        first = await database.fetchrow("SELECT id,ciphertext FROM secrets")
        assert first and key.encode() not in first["ciphertext"]
        async with TenantScope(
            app_pool.raw_pool, TenantContext(space, account.user_id)
        ).begin() as work:
            assert await vault.reveal(work, space, first["id"], "model_key") == key
            with pytest.raises(ValueError):
                await vault.reveal(work, space, first["id"], "model_key", audience=account.user_id)
        replaced = await client.put(item + "/key", json={"apiKey": secrets.token_urlsafe(24)})
        assert replaced.status_code == 200
        assert await database.fetchval("SELECT id FROM secrets") != first["id"]
        assert await database.fetchval("SELECT count(*) FROM secrets") == 1
        settings = item + "/model-settings"
        assert (
            await client.put(
                settings, json={"model": "abc", "capabilities": {"reasoningEfforts": ["high"]}}
            )
        ).status_code == 400
        assert (await client.get(item + "/models")).json() == []
        changed = await client.put(
            settings,
            json={
                "model": "abc",
                "capabilities": {
                    "contextSize": 302,
                    "reasoning": True,
                    "reasoningEfforts": ["HIGH", "high"],
                },
                "pricing": {"currency": "eur", "inputPerMillion": 0.000001},
            },
        )
        assert changed.status_code == 200
        denied = await client.put(
            settings, json={"model": "second", "capabilities": {"contextSize": 302}}
        )
        assert denied.status_code == 400 and "already holds 1" in denied.json()["title"]
        assert changed.json()["operatorSet"] == [
            "contextSize",
            "reasoning",
            "reasoningEfforts",
            "inputPerMillion",
        ]
        assert changed.json()["price"]["currency"] == "EUR"
        assert changed.json()["capabilities"]["reasoningEfforts"] == ["high"]
        assert (
            await client.put(item + "/models/vision", json={"model": "abc", "readsImages": True})
        ).json()["capabilities"]["vision"]
        assert (
            await client.put(item + "/models/voice", json={"model": "abc", "textToSpeech": True})
        ).json()["capabilities"]["voiceSetByOperator"]
        assert (await client.delete(settings, params={"model": "abc"})).status_code == 204
        assert (await client.get(item + "/models")).json()[0]["operatorSet"] == []
        assert (await client.delete(item)).status_code == 204
        assert (await client.get(path)).json() == []
        assert await database.fetchval("SELECT count(*) FROM secrets") == 0
