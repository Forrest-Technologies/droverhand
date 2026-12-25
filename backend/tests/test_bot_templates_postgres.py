"""Preview creates nothing. Create writes a bot, a skill, and a paused routine."""

from __future__ import annotations

import os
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


async def test_preview_creates_nothing_and_create_writes_bot_skill_and_paused_routine(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@templates.test", "Owner", "correct horse battery staple"
    )
    member = await accounts._create(
        f"{uuid4()}@templates.test",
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
    connection = uuid4()
    await database.execute(
        """INSERT INTO model_connections
           (id,space_id,name,kind,auth_kind,credential_scope,default_model,status)
           VALUES($1,$2,'Primary','openai','none','space','test-model','ready')""",
        connection,
        space,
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
        listed = await client.get(f"/api/spaces/{space}/bot-templates", headers=bearer(owner))
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()] == [
            "morning-brief",
            "inbox-helper",
            "research",
            "coding",
        ]
        member_list = await client.get(f"/api/spaces/{space}/bot-templates", headers=bearer(member))
        assert member_list.status_code == 403
        preview = await client.get(
            f"/api/spaces/{space}/bot-templates/inbox-helper", headers=bearer(owner)
        )
        assert preview.status_code == 200
        assert "url" in preview.json()["instructions"].lower()
        assert preview.json()["routine"]["enabled"] is False
        member_preview = await client.get(
            f"/api/spaces/{space}/bot-templates/inbox-helper", headers=bearer(member)
        )
        assert member_preview.status_code == 403
        missing = await client.get(
            f"/api/spaces/{space}/bot-templates/not-a-starter", headers=bearer(owner)
        )
        assert missing.status_code == 404
        assert await database.fetchval("SELECT count(*) FROM bots") == 0
        refused = await client.post(
            f"/api/spaces/{space}/bot-templates/inbox-helper",
            json={"name": "Mail", "modelConnectionId": str(connection), "model": "test-model"},
            headers=bearer(member),
        )
        assert refused.status_code == 403
        created = await client.post(
            f"/api/spaces/{space}/bot-templates/inbox-helper",
            json={"name": "Mail", "modelConnectionId": str(connection), "model": "test-model"},
            headers=bearer(owner),
        )
        assert created.status_code == 201
        body = created.json()
        bot_id = UUID(body["bot"]["id"])
        assert "url" in body["bot"]["instructions"].lower()
        assert body["scheduleEnabled"] is False
        assert (
            await database.fetchval("SELECT count(*) FROM bot_skills WHERE bot_id=$1", bot_id) == 1
        )
        assert (
            await database.fetchval(
                "SELECT enabled FROM bot_schedules WHERE id=$1", UUID(body["scheduleId"])
            )
            is False
        )
        assert (
            await database.fetchval(
                "SELECT owner_user_id FROM bot_schedules WHERE id=$1", UUID(body["scheduleId"])
            )
            == owner.user_id
        )
        assert await database.fetchval("SELECT count(*) FROM tool_connections") == 0
        assert (
            await database.fetchval(
                """SELECT count(*) FROM tool_grants g JOIN tools t ON t.id=g.tool_id
                    WHERE g.bot_id=$1 AND t.source_kind<>'builtin'""",
                bot_id,
            )
            == 0
        )
        request_id = uuid4()
        replay = await client.post(
            f"/api/spaces/{space}/bot-templates/inbox-helper",
            json={
                "name": "Mail",
                "modelConnectionId": str(connection),
                "model": "test-model",
                "requestId": str(request_id),
            },
            headers=bearer(owner),
        )
        assert replay.status_code == 201
        replay_again = await client.post(
            f"/api/spaces/{space}/bot-templates/inbox-helper",
            json={
                "name": "Mail",
                "modelConnectionId": str(connection),
                "model": "test-model",
                "requestId": str(request_id),
            },
            headers=bearer(owner),
        )
        assert replay_again.status_code == 201
        assert replay_again.json()["bot"]["id"] == replay.json()["bot"]["id"]
        assert replay_again.json()["skillId"] == replay.json()["skillId"]
        again = await client.post(
            f"/api/spaces/{space}/bot-templates/inbox-helper",
            json={"name": "Mail two", "modelConnectionId": str(connection), "model": "test-model"},
            headers=bearer(owner),
        )
        assert again.status_code == 201
        assert again.json()["bot"]["id"] != body["bot"]["id"]
        assert again.json()["skillId"] != body["skillId"]
        other = await accounts._create(
            f"{uuid4()}@templates.test",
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
        hidden = await client.get(f"/api/spaces/{space}/bots/{bot_id}", headers=bearer(other))
        assert hidden.status_code == 404
        hidden_elsewhere = await client.get(
            f"/api/spaces/{other_space}/bots/{bot_id}", headers=bearer(other)
        )
        assert hidden_elsewhere.status_code == 404
