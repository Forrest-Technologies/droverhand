from __future__ import annotations

import os
import secrets
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.vault import Vault


async def _seed(
    database: asyncpg.Connection[Any], pool: DatabasePool
) -> tuple[Identity, Identity, UUID, UUID, UUID]:
    accounts = Accounts(pool)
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
    connection, bot, project = uuid4(), uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections
        (id,space_id,name,kind,auth_kind,credential_scope,status)
        VALUES($1,$2,'Secrets','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
        model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
        VALUES($1,$2,'Secrets','secrets','','',$3,'model','private','active',0,$4)""",
        bot,
        space,
        connection,
        owner.user_id,
    )
    await database.execute(
        """INSERT INTO projects(id,space_id,name,description,instructions,bot_ids)
        VALUES($1,$2,'Project','','','{}')""",
        project,
        space,
    )
    return owner, member, space, bot, project


def _client(app: FastAPI, tickets: Tickets, identity: Identity) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", identity)},
    )


async def test_sandbox_secret_routes_keep_values_write_only_and_scoped(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, bot, project = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([os.urandom(32)])
    app = create_app(app_pool, tickets, vault=vault)
    prefix = f"/api/spaces/{space}"
    first_value = "first-value-never-returned"
    second_value = "second-value-never-returned"
    async with (
        _client(app, tickets, owner) as owner_client,
        _client(app, tickets, member) as member_client,
    ):
        assert (
            await owner_client.post(prefix + "/sandbox-secrets", content=b"x" * 131073)
        ).status_code == 413
        assert (
            await owner_client.put(
                prefix + f"/sandbox-secrets/{uuid4()}/scope", content=b"x" * 16385
            )
        ).status_code == 413
        refused = await owner_client.post(
            f"{prefix}/sandbox-secrets",
            json={
                "name": "RAW_TOKEN",
                "value": first_value,
                "mode": "raw",
                "scope": "space",
            },
        )
        assert refused.status_code == 400
        assert "must be confirmed" in refused.json()["title"]
        assert first_value not in refused.text

        created = await owner_client.post(
            f"{prefix}/sandbox-secrets",
            json={
                "name": "DEPLOY_TOKEN",
                "description": "Deploys builds",
                "value": first_value,
                "mode": "brokered",
                "hosts": ["API.Example.com."],
                "allowInQuery": False,
                "allowInBody": True,
                "scope": "bots",
                "botIds": [str(bot)],
            },
        )
        assert created.status_code == 201, created.text
        secret_id = UUID(created.json()["id"])
        expected_keys = {
            "id",
            "name",
            "description",
            "mode",
            "hosts",
            "allowInQuery",
            "allowInBody",
            "scope",
            "bots",
            "projectId",
            "projectName",
            "createdByUserId",
            "createdAt",
            "rotatedAt",
            "lastUsedAt",
        }
        safe = await owner_client.get(f"{prefix}/sandbox-secrets")
        assert safe.status_code == 200 and set(safe.json()[0]) == expected_keys
        assert set(created.json()) == expected_keys
        assert created.json()["hosts"] == ["api.example.com"]
        assert first_value not in created.text
        assert (await member_client.get(f"{prefix}/sandbox-secrets")).status_code == 403

        names = await member_client.get(f"{prefix}/bots/{bot}/sandbox/secrets")
        assert names.json() == [
            {
                "name": "DEPLOY_TOKEN",
                "description": "Deploys builds",
                "mode": "brokered",
                "hosts": ["api.example.com"],
                "from": "bot",
                "projectName": None,
            }
        ]

        rotated = await owner_client.put(
            f"{prefix}/sandbox-secrets/{secret_id}/value", json={"value": second_value}
        )
        assert rotated.status_code == 200
        assert second_value not in rotated.text
        secret_row = await database.fetchrow(
            "SELECT secret_id FROM sandbox_secrets WHERE id=$1", secret_id
        )
        assert secret_row is not None
        async with app_pool.acquire() as connection:
            await connection.execute("BEGIN")
            await connection.execute(
                "SELECT set_config('drover.space_id',$1,true),set_config('drover.user_id',$2,true)",
                str(space),
                str(owner.user_id),
            )
            ciphertext = await connection.fetchval(
                "SELECT ciphertext FROM secrets WHERE id=$1", secret_row["secret_id"]
            )
            await connection.execute("ROLLBACK")
        assert (
            vault.open(
                space, secret_row["secret_id"], UUID(int=0), "sandbox_environment", ciphertext
            )
            == second_value
        )

        raw = await owner_client.put(
            f"{prefix}/sandbox-secrets/{secret_id}/binding",
            json={"mode": "raw", "hosts": [], "confirmRawMode": True},
        )
        assert raw.status_code == 200
        widened = await owner_client.put(
            f"{prefix}/sandbox-secrets/{secret_id}/scope",
            json={"scope": "space"},
        )
        assert widened.status_code == 400
        widened = await owner_client.put(
            f"{prefix}/sandbox-secrets/{secret_id}/scope",
            json={"scope": "space", "confirmRawMode": True},
        )
        assert widened.status_code == 200

        project_secret = await owner_client.post(
            f"{prefix}/sandbox-secrets",
            json={
                "name": "PROJECT_KEY",
                "value": "project-value",
                "mode": "brokered",
                "hosts": ["project.example.com"],
                "scope": "project",
                "projectId": str(project),
            },
        )
        assert project_secret.status_code == 201
        names = (await member_client.get(f"{prefix}/bots/{bot}/sandbox/secrets")).json()
        assert [entry["name"] for entry in names] == ["DEPLOY_TOKEN", "PROJECT_KEY"]
        assert names[1]["projectName"] == "Project"

        history = await owner_client.get(f"{prefix}/sandbox-secrets/{secret_id}/history")
        assert history.status_code == 200
        assert [entry["action"] for entry in history.json()] == [
            "sandbox_secret.scope_changed",
            "sandbox_secret.binding_changed",
            "sandbox_secret.rotated",
            "sandbox_secret.created",
        ]
        audit = await database.fetchval(
            "SELECT string_agg(data::text,'') FROM audit_log WHERE target_id=$1", secret_id
        )
        assert first_value not in audit and second_value not in audit

        url = f"{prefix}/sandbox-secrets/{secret_id}/description"
        assert (await member_client.put(url, json={"description": "blocked"})).status_code == 403
        updated = await owner_client.put(url, json={"description": "Rotated build key"})
        assert updated.status_code == 200 and updated.json()["description"] == "Rotated build key"
        deleted = await owner_client.delete(f"{prefix}/sandbox-secrets/{secret_id}")
        assert deleted.status_code == 204
        assert not await database.fetchval(
            "SELECT true FROM sandbox_secrets WHERE id=$1", secret_id
        )
        assert not await database.fetchval(
            "SELECT true FROM secrets WHERE id=$1", secret_row["secret_id"]
        )
