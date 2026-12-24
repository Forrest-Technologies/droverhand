"""PostgreSQL API, RLS, sys function, delivery, receipt, policy, and upgrade tests for Expo push."""

from __future__ import annotations

import json
import logging
import secrets
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from conftest import connect_test_database
from cryptography.fernet import Fernet
from fastapi import FastAPI

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import (
    DatabasePool,
    MigrationVerdict,
    read_migration_state,
)
from drover.ids import uuid7
from drover.policy import DEFAULT, Policy, PolicyError
from drover.push.expo_channel import (
    ExpoPushReceipt,
    ExpoPushSendResult,
    PushOutcome,
)
from drover.push.expo_service import ExpoPushReceipts
from drover.push.jobs import PushQueue, Wake
from drover.schema import (
    _INTRO,
    _STEPS,
    MIGRATION_IDS,
    PYTHON_MIGRATIONS,
    configure_database,
    migrate,
)
from drover.upgrade.state import MARKER_SQL, record
from drover.vault import Vault
from drover.worker.ledger import Claim


class FakeExpoChannel:
    kind = "expo-fake"

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.references: dict[str, str | None] = {}
        self.outcomes: dict[str, ExpoPushSendResult] = {}
        self.receipts: list[ExpoPushReceipt] = []

    async def send(self, token: str, reference: str | None = None) -> ExpoPushSendResult:
        self.sent.append(token)
        self.references[token] = reference
        return self.outcomes.get(token, ExpoPushSendResult(PushOutcome.DELIVERED, "ticket-fake-1"))

    async def read_receipts(self, ticket_ids: Sequence[str]) -> list[ExpoPushReceipt]:
        asked = set(ticket_ids)
        return [r for r in self.receipts if r.ticket_id in asked]


def _app(pool: DatabasePool, policy: Policy) -> FastAPI:
    return create_app(
        pool,
        Tickets([Fernet.generate_key()]),
        vault=Vault([secrets.token_bytes(32)]),
        policy=policy,
    )


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://drover.example.org",
    )


async def _sign_in(client: httpx.AsyncClient, email: str, password: str) -> None:
    csrf = await client.get("/api/antiforgery")
    assert csrf.status_code == 204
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
    created = (
        await accounts.create_first(email, label, password)
        if existing == 0
        else await accounts.register(email, label, password, None)
    )
    space_id = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id = $1 AND role = 'owner' LIMIT 1",
        created.user_id,
    )
    assert isinstance(space_id, UUID)
    return space_id, created.user_id, email, password


def test_allow_expo_push_policy_rule() -> None:
    assert DEFAULT.enabled("AllowExpoPush") is False
    hosted = Policy.resolve("hosted", protected_keys=True)
    assert hosted.enabled("AllowExpoPush") is False
    loosened = Policy.resolve("self_hosted", {"AllowExpoPush": "true"})
    assert loosened.enabled("AllowExpoPush") is True
    with pytest.raises(PolicyError):
        Policy.resolve("hosted", {"AllowExpoPush": "true"}, protected_keys=True)


@pytest.mark.asyncio
async def test_expo_routes_are_404_when_policy_is_off(
    app_pool: DatabasePool,
    database: asyncpg.Connection[asyncpg.Record],
) -> None:
    _, _, email, password = await _seed_person(database, app_pool, "expo-off")
    app = _app(app_pool, DEFAULT)
    installation = str(uuid7())
    async with _client(app) as alice, _client(app) as anon:
        await _sign_in(alice, email, password)
        assert (
            await alice.put(
                "/api/push/expo",
                json={"token": "ExponentPushToken[sample-off]", "installationId": installation},
            )
        ).status_code == 404
        assert (await alice.delete(f"/api/push/expo/{installation}")).status_code == 404
        assert (
            await anon.put(
                "/api/push/expo",
                json={"token": "ExponentPushToken[sample-off]", "installationId": installation},
            )
        ).status_code in {400, 401}


@pytest.mark.asyncio
async def test_expo_registration_rls_token_transfer_and_validation(
    app_pool: DatabasePool,
    database: asyncpg.Connection[asyncpg.Record],
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, alice_id, alice_email, alice_password = await _seed_person(database, app_pool, "expo-alice")
    _, bob_id, bob_email, bob_password = await _seed_person(database, app_pool, "expo-bob")
    policy = Policy.resolve("self_hosted", {"AllowExpoPush": "true"})
    app = _app(app_pool, policy)
    installation = uuid7()
    push_addr = f"ExponentPushToken[sample-{secrets.token_hex(6)}]"

    async with _client(app) as alice, _client(app) as bob:
        await _sign_in(alice, alice_email, alice_password)
        await _sign_in(bob, bob_email, bob_password)

        with caplog.at_level(logging.DEBUG):
            put = await alice.put(
                "/api/push/expo",
                json={"token": push_addr, "installationId": str(installation)},
            )
            assert put.status_code == 204, put.text
            assert (await bob.delete(f"/api/push/expo/{installation}")).status_code == 204
            assert (
                await database.fetchval(
                    "SELECT count(*) FROM expo_push_registrations WHERE user_id = $1",
                    alice_id,
                )
                == 1
            )
            # Token transfer across accounts uses sys.release_expo_push_token.
            transfer = await bob.put(
                "/api/push/expo",
                json={"token": push_addr, "installationId": str(uuid7())},
            )
            assert transfer.status_code == 204, transfer.text
            assert (
                await database.fetchval(
                    "SELECT count(*) FROM expo_push_registrations WHERE user_id = $1",
                    alice_id,
                )
                == 0
            )
            assert (
                await database.fetchval(
                    "SELECT count(*) FROM expo_push_registrations WHERE user_id = $1",
                    bob_id,
                )
                == 1
            )
            assert push_addr not in caplog.text

        # Validation failures
        bad_token = await alice.put(
            "/api/push/expo",
            json={"token": "not-a-token", "installationId": str(uuid7())},
        )
        assert bad_token.status_code == 400
        assert bad_token.json()["errors"]["Token"] == [
            "This is not an Expo push token the server can use."
        ]
        assert (
            await alice.put(
                "/api/push/expo",
                json={"token": "ExponentPushToken[sample-ok]", "installationId": str(UUID(int=0))},
            )
        ).status_code == 400


@pytest.mark.asyncio
async def test_expo_delivery_and_receipt_polling(
    monkeypatch: pytest.MonkeyPatch,
    app_pool: DatabasePool,
    database: asyncpg.Connection[asyncpg.Record],
) -> None:
    space_id, user_id, email, password = await _seed_person(database, app_pool, "expo-worker")
    policy = Policy.resolve("self_hosted", {"AllowExpoPush": "true"})
    vault = Vault([secrets.token_bytes(32)])
    app = create_app(app_pool, Tickets([Fernet.generate_key()]), vault=vault, policy=policy)
    proof = str(uuid4())
    addr_ok = f"ExponentPushToken[sample-ok-{secrets.token_hex(4)}]"
    addr_gone = f"ExponentPushToken[sample-gone-{secrets.token_hex(4)}]"

    async with _client(app) as client:
        await _sign_in(client, email, password)
        conn = await client.post(
            f"/api/spaces/{space_id}/model-connections",
            json={
                "kind": "openai_compatible",
                "name": "Sample",
                "baseUrl": "https://models.example.org/v1",
                "apiKey": secrets.token_hex(16),
                "defaultModel": "sample-model",
            },
        )
        bot = await client.post(
            f"/api/spaces/{space_id}/bots",
            json={
                "name": "Helper",
                "instructions": "Answer.",
                "modelConnectionId": conn.json()["id"],
                "model": "sample-model",
            },
        )
        bot_id = UUID(bot.json()["id"])
        thread = await client.put(f"/api/spaces/{space_id}/bots/{bot_id}/main-thread")
        thread_id = UUID(thread.json()["id"])
        assert (
            await client.put(
                "/api/push/expo",
                headers={"Push-Preview-Key": proof},
                json={"token": addr_ok, "installationId": str(uuid7())},
            )
        ).status_code == 204
        assert (
            await client.put(
                "/api/push/expo", json={"token": addr_gone, "installationId": str(uuid7())}
            )
        ).status_code == 204

    fake = FakeExpoChannel()
    fake.outcomes[addr_ok] = ExpoPushSendResult(PushOutcome.DELIVERED, "ticket-ok-1")
    fake.outcomes[addr_gone] = ExpoPushSendResult(PushOutcome.SUBSCRIPTION_GONE, None)
    queue = PushQueue(app_pool, None, expo=fake, policy=policy, vault=vault)
    claim = Claim(
        run=uuid7(),
        space=space_id,
        user=user_id,
        owner="test-worker",
        attempt=0,
        thread=thread_id,
        bot=bot_id,
        audience=user_id,
    )
    for position, run, text in [(1, claim.run, "Original reply"), (2, uuid7(), "Later reply")]:
        await database.execute(
            """INSERT INTO runs
            (id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
             depth,status,tainted,attempt,last_event_seq)
            VALUES($1,$2,$3,$4,$5,'message',$1,0,'completed',false,1,0)""",
            run,
            space_id,
            thread_id,
            bot_id,
            user_id,
        )
        await database.execute(
            """INSERT INTO messages
            (id,space_id,audience_user_id,thread_id,position,role,run_id,parts)
            VALUES($1,$2,$3,$4,$5,'assistant',$6,$7::jsonb)""",
            uuid7(),
            space_id,
            user_id,
            thread_id,
            position,
            run,
            json.dumps([{"type": "text", "text": text}]),
        )
    web_retry, expo_retry = await queue.deliver_all(Wake(claim, "run.finished"))
    assert not web_retry and not expo_retry
    assert set(fake.sent) == {addr_ok, addr_gone}

    ref = fake.references[addr_ok]
    assert ref and str(user_id) not in ref and str(thread_id) not in ref
    assert fake.references[addr_gone] is None
    headers = {"Push-Reference": ref, "Push-Preview-Key": proof}
    async with _client(app) as extension:
        path = "/api/push/preview"
        assert (await extension.get(path)).status_code == 403
        for change in [{"Push-Reference": "X" + ref[1:]}, {"Push-Preview-Key": str(uuid4())}]:
            assert (await extension.get(path, headers=headers | change)).status_code == 403
        with monkeypatch.context() as patch:
            later = time.time() + 3700
            patch.setattr("drover.push.previews.time.time", lambda: later)
            assert (await extension.get(path, headers=headers)).status_code == 403
        result = await extension.get(path, headers=headers)
        assert result.status_code == 200
        assert "no-store" in result.headers["cache-control"]
        assert result.json() == {
            "kind": "run.finished",
            "botId": str(bot_id),
            "botName": "Helper",
            "spaceId": str(space_id),
            "threadId": str(thread_id),
            "replyText": None,
            "conversationTitle": None,
            "approvalTool": None,
        }
        rich = await extension.get(path + "?detailed=true", headers=headers)
        assert rich.json() == result.json() | {"replyText": "Original reply"}
        async with _client(app) as owner:
            await _sign_in(owner, email, password)
            mute = f"/api/spaces/{space_id}/bots/{bot_id}/notify"
            assert (await owner.put(mute, json={"notifies": False})).is_success
            assert (await extension.get(path, headers=headers)).status_code == 404
            assert (await owner.put(mute, json={"notifies": True})).is_success

    rows = await database.fetch(
        "SELECT id, token, pending_ticket_id FROM expo_push_registrations WHERE user_id = $1",
        user_id,
    )
    assert len(rows) == 1
    assert rows[0]["token"] == addr_ok
    assert rows[0]["pending_ticket_id"] == "ticket-ok-1"

    # Make the ticket due (>= 15 minutes old) and verify ExpoPushReceipts removes a gone device.
    await database.execute(
        "UPDATE expo_push_registrations SET ticketed_at = $2 WHERE id = $1",
        rows[0]["id"],
        datetime.now(UTC) - timedelta(minutes=20),
    )
    fake.receipts = [ExpoPushReceipt("ticket-ok-1", PushOutcome.SUBSCRIPTION_GONE)]
    handled = await ExpoPushReceipts(app_pool, fake, policy).check()
    assert handled == 1
    async with _client(app) as extension:
        assert (await extension.get(path, headers=headers)).status_code == 403
    assert (
        await database.fetchval(
            "SELECT count(*) FROM expo_push_registrations WHERE user_id = $1",
            user_id,
        )
        == 0
    )


@pytest.mark.asyncio
async def test_upgrade_from_dotnet_database_at_expo_migration_keeps_rows() -> None:
    name = "drover_expo_upg_" + uuid4().hex
    admin = await connect_test_database("postgres")
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            conn = await connect_test_database(name)
            try:
                await configure_database(conn)
                await conn.execute("SET ROLE drover_owner")
                # Apply only the .NET history through 20261218120000_ExpoPushChannel (no Python migrations).
                await conn.execute(_INTRO)
                for step in _STEPS:
                    if step.transactional:
                        async with conn.transaction():
                            for statement in step.statements:
                                await conn.execute(statement)
                    else:
                        for statement in step.statements:
                            await conn.execute(statement)
                await conn.execute("RESET ROLE")

                # Seed a user and an Expo registration row as the .NET server would leave them.
                user_id = uuid7()
                reg_id = uuid7()
                inst_id = uuid7()
                await conn.execute(
                    """INSERT INTO users (id, user_name, normalized_user_name, email, normalized_email,
                           email_confirmed, password_hash, security_stamp, concurrency_stamp,
                           phone_number_confirmed, two_factor_enabled, lockout_enabled, access_failed_count)
                       VALUES ($1, 'u@example.test', 'U@EXAMPLE.TEST', 'u@example.test', 'U@EXAMPLE.TEST',
                           true, 'hash', 'stamp', 'cstamp', false, false, false, 0)""",
                    user_id,
                )
                await conn.execute(
                    """INSERT INTO expo_push_registrations
                           (id, user_id, installation_id, token, created_at, updated_at)
                       VALUES ($1, $2, $3, 'ExponentPushToken[existing-dotnet-row]', now(), now())""",
                    reg_id,
                    user_id,
                    inst_id,
                )

                # Mark converted (as drover.upgrade does) and run Python migrate().
                await conn.execute(MARKER_SQL)
                await record(conn, "converted")
                await conn.execute("SET ROLE drover_owner")
                await migrate(conn)
                await conn.execute("RESET ROLE")

                state = await read_migration_state(
                    conn, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS
                )
                assert state.verdict is MigrationVerdict.UP_TO_DATE
                kept = await conn.fetchval(
                    "SELECT token FROM expo_push_registrations WHERE id = $1",
                    reg_id,
                )
                assert kept == "ExponentPushToken[existing-dotnet-row]"
            finally:
                await conn.close()
        finally:
            await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
    finally:
        await admin.close()
