"""Native refresh and access confirmation through the HTTP boundary."""

import secrets
import time
from uuid import uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.policy import Policy


async def test_refresh_quota_and_confirmed_reuse_across_replicas(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    accounts = Accounts(app_pool)
    email = f"{uuid4()}@example.test"
    password = secrets.token_urlsafe(24)
    owner = await accounts.create_first(email, "Sample", password)
    tickets = Tickets([Fernet.generate_key()])
    tokens = [tickets.issue("refresh", owner)]
    for _ in range(4):
        session = await accounts.sign_in(email, password, None)
        assert session
        tokens.append(tickets.issue("refresh", session))
    normal = create_app(app_pool, tickets)
    raised = create_app(
        app_pool,
        tickets,
        policy=Policy.load({"Drover__Policy__Rules__MaxNativeRefreshesPerMinute": "600"}),
    )
    path = "/api/native/refresh"
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=normal), base_url="https://localhost"
        ) as client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=raised), base_url="https://localhost"
        ) as other,
    ):
        for index in range(20):
            i = index % len(tokens)
            response = await client.post(path, json={"refreshToken": tokens[i]})
            assert response.status_code == 200
            tokens[i] = response.json()["refreshToken"]
        assert (
            await database.fetchval(
                "SELECT count(*) FROM rate_limit_windows WHERE bucket='sign-in'"
            )
            == 0
        )
        # Advance the shared counter to the boundary without depending on network throughput.
        assert (
            await database.execute(
                "UPDATE rate_limit_windows SET requests=120,expires_at=now()+interval '1 minute' WHERE bucket='native-refresh'"
            )
            == "UPDATE 1"
        )
        previous = {"refreshToken": tokens[0]}
        assert (await client.post(path, json=previous)).status_code == 429
        rotated = await other.post(path, json=previous)
        assert rotated.status_code == 200
        bearer = {"Authorization": "Bearer " + rotated.json()["accessToken"]}
        assert (await client.get("/api/session", headers=bearer)).status_code == 200
        assert (await other.post(path, json=previous)).status_code == 401
        assert (await client.get("/api/session", headers=bearer)).status_code == 401
        assert (await other.post(path, json={"refreshToken": tokens[1]})).status_code == 200


async def test_lost_legacy_reply_and_two_generation_reuse(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "Sample", secrets.token_urlsafe(24)
    )
    key = Fernet.generate_key()
    tickets = Tickets([key])
    app = create_app(app_pool, tickets)
    payload = f"refresh:{owner.user_id.hex}:{owner.session_id.hex}:{owner.stamp}".encode()
    legacy = Fernet(key).encrypt_at_time(payload, int(time.time()) - 3600).decode()
    path = "/api/native/refresh"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://localhost"
    ) as client:
        assert (await client.post(path, json={"refreshToken": legacy})).status_code == 200
        await database.execute(
            "UPDATE user_sessions SET last_seen_at=now()-interval '1 hour' WHERE id=$1",
            owner.session_id,
        )
        retry = await client.post(path, json={"refreshToken": legacy})
        assert retry.status_code == 200
        fresh = retry.json()["refreshToken"]
        current = tickets.read("refresh", fresh)
        assert current and current.refresh_generation == 1
        assert (await client.post(path, json={"refreshToken": fresh})).status_code == 200
        assert (await client.post(path, json={"refreshToken": legacy})).status_code == 401
        assert not await accounts.current(owner)
