"""Member-readable call capabilities against real PostgreSQL and row-level security."""

from __future__ import annotations

import secrets
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import DEFAULT, Policy
from drover.vault import Vault


def _app(pool: DatabasePool, vault: Vault, policy: Policy = DEFAULT) -> FastAPI:
    return create_app(
        pool,
        Tickets([Fernet.generate_key()]),
        vault=vault,
        policy=policy,
    )


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://drover.example.org",
    )


async def _sign_in(client: httpx.AsyncClient, email: str, password: str) -> None:
    csrf = await client.get("/api/antiforgery")
    assert csrf.status_code == 204, csrf.text
    client.headers["X-XSRF-TOKEN"] = client.cookies["XSRF-TOKEN"]
    response = await client.post("/api/sign-in", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    client.headers["X-XSRF-TOKEN"] = client.cookies["XSRF-TOKEN"]


async def _seed_person(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    label: str,
) -> tuple[UUID, UUID, str, str]:
    email = f"{label}-{uuid4().hex[:8]}@example.test"
    password = f"Pass-{secrets.token_urlsafe(12)}"
    accounts = Accounts(app_pool)
    existing = await database.fetchval("SELECT count(*) FROM users")
    if existing == 0:
        created = await accounts.create_first(email, label, password)
    else:
        created = await accounts.register(email, label, password, None)
    space_id = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id = $1 AND role = 'owner' LIMIT 1",
        created.user_id,
    )
    assert isinstance(space_id, UUID)
    return space_id, created.user_id, email, password


async def _seed_member(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    space_id: UUID,
    label: str,
    role: str = "member",
) -> tuple[UUID, str, str]:
    email = f"{label}-{uuid4().hex[:8]}@example.test"
    password = f"Pass-{secrets.token_urlsafe(12)}"
    accounts = Accounts(app_pool)
    created = await accounts.register(email, label, password, None)
    await database.execute(
        "INSERT INTO memberships (id, space_id, user_id, role) VALUES ($1, $2, $3, $4)",
        uuid4(),
        space_id,
        created.user_id,
        role,
    )
    return created.user_id, email, password


async def _create_bot_and_thread(client: httpx.AsyncClient, space_id: UUID) -> tuple[UUID, UUID]:
    connection = await client.post(
        f"/api/spaces/{space_id}/model-connections",
        json={
            "kind": "openai_compatible",
            "name": "Sample",
            "baseUrl": "https://models.example.org/v1",
            "apiKey": secrets.token_hex(16),
            "defaultModel": "sample-model",
        },
    )
    assert connection.status_code == 201, connection.text
    bot = await client.post(
        f"/api/spaces/{space_id}/bots",
        json={
            "name": "Helper",
            "instructions": "Answer clearly.",
            "modelConnectionId": connection.json()["id"],
            "model": "sample-model",
        },
    )
    assert bot.status_code == 201, bot.text
    bot_id = UUID(bot.json()["id"])
    thread = await client.put(f"/api/spaces/{space_id}/bots/{bot_id}/main-thread")
    assert thread.status_code == 200, thread.text
    return bot_id, UUID(thread.json()["id"])


async def _store_avatar_key(
    app_pool: DatabasePool,
    vault: Vault,
    space_id: UUID,
    user_id: UUID,
    kind: str,
    value: str,
) -> None:
    scope = TenantScope(app_pool.raw_pool, TenantContext(space_id, user_id))
    async with scope.begin() as work:
        await vault.store(work, space_id, user_id, kind, value)
        await work.commit()


async def _delete_avatar_key(
    app_pool: DatabasePool,
    space_id: UUID,
    user_id: UUID,
    kind: str,
) -> None:
    scope = TenantScope(app_pool.raw_pool, TenantContext(space_id, user_id))
    async with scope.begin() as work:
        await work.connection.execute(
            "DELETE FROM secrets WHERE space_id = $1 AND audience_user_id = $2 AND kind = $3",
            space_id,
            UUID(int=0),
            kind,
        )
        await work.commit()


@pytest.mark.asyncio
async def test_member_reads_video_available_without_exposing_provider_settings(
    app_pool: DatabasePool,
    database: asyncpg.Connection[asyncpg.Record],
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    app = _app(app_pool, vault)
    space_id, owner_id, owner_email, owner_password = await _seed_person(
        database, app_pool, "capability-owner"
    )
    _, member_email, member_password = await _seed_member(
        database, app_pool, space_id, "capability-member", "member"
    )

    async with _client(app) as owner, _client(app) as member:
        await _sign_in(owner, owner_email, owner_password)
        await _sign_in(member, member_email, member_password)
        bot_id, _ = await _create_bot_and_thread(owner, space_id)

        member_thread = await member.put(f"/api/spaces/{space_id}/bots/{bot_id}/main-thread")
        assert member_thread.status_code == 200, member_thread.text
        thread_id = member_thread.json()["id"]

        avatar_key = secrets.token_hex(16)
        face_id = str(uuid4())
        await _store_avatar_key(app_pool, vault, space_id, owner_id, "simli_key", avatar_key)
        updated = await owner.put(
            f"/api/spaces/{space_id}/bots/{bot_id}/definition",
            json={"simliFaceId": face_id},
        )
        assert updated.status_code == 200, updated.text

        response = await member.get(f"/api/spaces/{space_id}/threads/{thread_id}/call/capabilities")
        assert response.status_code == 200, response.text
        assert response.json() == {"videoAvailable": True}
        assert avatar_key not in response.text
        assert face_id not in response.text

        assert (await member.get(f"/api/spaces/{space_id}/voice/simli")).status_code == 403
        assert (await member.get(f"/api/spaces/{space_id}/voice/talking-avatar")).status_code == 403
        assert (
            await member.put(
                f"/api/spaces/{space_id}/voice/simli/key",
                json={"apiKey": avatar_key},
            )
        ).status_code == 403


@pytest.mark.asyncio
async def test_unauthenticated_cross_space_and_private_thread_reads_are_refused(
    app_pool: DatabasePool,
    database: asyncpg.Connection[asyncpg.Record],
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    app = _app(app_pool, vault)
    alice_space, _, alice_email, alice_password = await _seed_person(
        database, app_pool, "capability-alice"
    )
    _, bob_email, bob_password = await _seed_member(
        database, app_pool, alice_space, "capability-bob", "admin"
    )
    eve_space, _, eve_email, eve_password = await _seed_person(database, app_pool, "capability-eve")

    async with (
        _client(app) as anon,
        _client(app) as owner,
        _client(app) as bob,
        _client(app) as eve,
    ):
        await _sign_in(owner, alice_email, alice_password)
        await _sign_in(bob, bob_email, bob_password)
        await _sign_in(eve, eve_email, eve_password)
        _, thread_id = await _create_bot_and_thread(owner, alice_space)

        path = f"/api/spaces/{alice_space}/threads/{thread_id}/call/capabilities"
        assert (await anon.get(path)).status_code == 401
        assert (await bob.get(path)).status_code == 404
        assert (await eve.get(path)).status_code == 404
        assert (
            await eve.get(f"/api/spaces/{eve_space}/threads/{thread_id}/call/capabilities")
        ).status_code == 404
        assert (
            await owner.get(f"/api/spaces/{alice_space}/threads/{uuid4()}/call/capabilities")
        ).status_code == 404


@pytest.mark.asyncio
async def test_video_unavailable_without_face_key_or_when_live_avatars_disabled(
    app_pool: DatabasePool,
    database: asyncpg.Connection[asyncpg.Record],
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    app = _app(app_pool, vault)
    disabled_app = _app(
        app_pool,
        vault,
        Policy.resolve("self_hosted", {"AllowLiveAvatars": "false"}),
    )
    space_id, owner_id, email, password = await _seed_person(
        database, app_pool, "capability-policy"
    )

    async with _client(app) as owner, _client(disabled_app) as on_disabled:
        await _sign_in(owner, email, password)
        await _sign_in(on_disabled, email, password)
        bot_id, thread_id = await _create_bot_and_thread(owner, space_id)
        path = f"/api/spaces/{space_id}/threads/{thread_id}/call/capabilities"

        assert (await owner.get(path)).json() == {"videoAvailable": False}

        await _store_avatar_key(
            app_pool, vault, space_id, owner_id, "simli_key", secrets.token_hex(16)
        )
        await owner.put(
            f"/api/spaces/{space_id}/bots/{bot_id}/definition",
            json={"simliFaceId": str(uuid4())},
        )
        assert (await owner.get(path)).json() == {"videoAvailable": True}

        await owner.put(
            f"/api/spaces/{space_id}/bots/{bot_id}/definition",
            json={"simliFaceId": ""},
        )
        assert (await owner.get(path)).json() == {"videoAvailable": False}

        await owner.put(
            f"/api/spaces/{space_id}/bots/{bot_id}/definition",
            json={"simliFaceId": str(uuid4())},
        )
        await _delete_avatar_key(app_pool, space_id, owner_id, "simli_key")
        assert (await owner.get(path)).json() == {"videoAvailable": False}

        await _store_avatar_key(
            app_pool, vault, space_id, owner_id, "simli_key", secrets.token_hex(16)
        )
        assert (await on_disabled.get(path)).json() == {"videoAvailable": False}
        assert (await owner.get(path)).json() == {"videoAvailable": True}


@pytest.mark.asyncio
async def test_talking_avatar_requires_matching_key_and_takes_precedence(
    app_pool: DatabasePool,
    database: asyncpg.Connection[asyncpg.Record],
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    app = _app(app_pool, vault)
    space_id, owner_id, email, password = await _seed_person(
        database, app_pool, "capability-talking"
    )

    async with _client(app) as owner:
        await _sign_in(owner, email, password)
        bot_id, thread_id = await _create_bot_and_thread(owner, space_id)
        path = f"/api/spaces/{space_id}/threads/{thread_id}/call/capabilities"

        await _store_avatar_key(
            app_pool, vault, space_id, owner_id, "talking_avatar_key", secrets.token_hex(16)
        )
        await _store_avatar_key(
            app_pool, vault, space_id, owner_id, "simli_key", secrets.token_hex(16)
        )
        await owner.put(
            f"/api/spaces/{space_id}/bots/{bot_id}/definition",
            json={"talkingAvatarId": "ava4", "simliFaceId": str(uuid4())},
        )
        assert (await owner.get(path)).json() == {"videoAvailable": True}

        await _delete_avatar_key(app_pool, space_id, owner_id, "talking_avatar_key")
        assert (await owner.get(path)).json() == {"videoAvailable": False}
