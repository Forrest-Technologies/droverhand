import asyncio
import json
import secrets
from uuid import uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover import audit
from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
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


async def test_model_keys(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def unavailable(*args: object, **kwargs: object) -> bool:
        raise Problem(503)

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
        valid = {**body, "baseUrl": "https://example.org/v1"}
        with monkeypatch.context() as patch:
            patch.setattr(audit, "record", unavailable)
            assert (await client.post(path, json=valid)).status_code == 503
        assert await database.fetchval("SELECT count(*) FROM model_connections") == 0
        assert await database.fetchval("SELECT count(*) FROM secrets") == 0
        created = await client.post(path, json=valid)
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
        assert (await client.put(item + "/key", json={"apiKey": " "})).status_code == 400
        replacement = {"apiKey": secrets.token_urlsafe(24)}
        with monkeypatch.context() as patch:
            patch.setattr(audit, "record", unavailable)
            assert (await client.put(item + "/key", json=replacement)).status_code == 503
        assert await database.fetchval("SELECT secret_id FROM model_connections") == first["id"]
        assert await database.fetchval("SELECT count(*) FROM secrets") == 1
        replaced = await client.put(item + "/key", json=replacement)
        assert replaced.status_code == 200
        assert await database.fetchval("SELECT id FROM secrets") != first["id"]
        assert await database.fetchval("SELECT count(*) FROM secrets") == 1
        events = await database.fetch(
            """SELECT space_id,actor_kind,actor_id,action,target_kind,target_id,data::text AS data
               FROM audit_log WHERE action LIKE 'model.connection%' ORDER BY action"""
        )
        assert [event["action"] for event in events] == [
            "model.connection_created",
            "model.connection_key_set",
        ]
        for event in events:
            assert event["space_id"] == space
            assert event["actor_kind"] == "user" and event["actor_id"] == account.user_id
            assert event["target_kind"] == "model_connection"
            assert str(event["target_id"]) == created.json()["id"]
            assert json.loads(event["data"]) == {"kind": "openai_compatible", "changes": {}}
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


async def test_connection_audit_follows_committed_writes_in_each_space(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first("first@example.test", "First", secrets.token_urlsafe(24))
    other = await accounts.register(
        "second@example.test", "Second", secrets.token_urlsafe(24), None
    )
    membership = "SELECT space_id FROM memberships WHERE user_id=$1"
    space = await database.fetchval(membership, owner.user_id)
    second = await database.fetchval(membership, other.user_id)
    assert space != second
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        space,
        other.user_id,
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([secrets.token_bytes(32)]))
    first_auth = {"authorization": "Bearer " + tickets.issue("access", owner)}
    second_auth = {"authorization": "Bearer " + tickets.issue("access", other)}
    path = f"/api/spaces/{space}/model-connections"
    second_path = f"/api/spaces/{second}/model-connections"
    body = {"name": "Example", "kind": "openai_compatible", "baseUrl": "https://example.org/v1"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://localhost"
    ) as client:
        first = await client.post(path, headers=first_auth, json=body)
        another = await client.post(second_path, headers=second_auth, json=body)
        assert first.status_code == another.status_code == 201
        suffix = f"/{first.json()['id']}/key"
        change = {"apiKey": secrets.token_urlsafe(24)}
        denied = await client.put(path + suffix, headers=second_auth, json=change)
        assert denied.status_code == 403
        missing = await client.put(second_path + suffix, headers=second_auth, json=change)
        assert missing.status_code == 404
        # Each accepted PUT replaces the stored key, even for a repeated value.
        replies = await asyncio.gather(
            *(client.put(path + suffix, headers=first_auth, json=change) for _ in range(2))
        )
        assert [reply.status_code for reply in replies] == [200, 200]

    for tenant, actor, target, writes in [
        (space, owner.user_id, first.json()["id"], 2),
        (second, other.user_id, another.json()["id"], 0),
    ]:
        async with TenantScope(app_pool.raw_pool, TenantContext(tenant, actor)).begin() as work:
            events = await work.connection.fetch(
                """SELECT space_id,actor_id,target_id,action,data::text AS data
                   FROM audit_log WHERE action LIKE 'model.connection%' ORDER BY action"""
            )
        assert [row["action"] for row in events] == [
            "model.connection_created",
            *(["model.connection_key_set"] * writes),
        ]
        for row in events:
            assert row["space_id"] == tenant and row["actor_id"] == actor
            assert str(row["target_id"]) == target
            assert json.loads(row["data"]) == {"kind": "openai_compatible", "changes": {}}
