"""PostgreSQL proof for private model sign-in credentials.

The last part ports ModelSignInRunTests' renewing during a run: each call is given its own
credential, a token that runs out while a run goes on is renewed before the next call, an
unexpired one is renewed once after a 401, and a key with no end that is refused ends the sign-in.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import asyncpg
import httpx
import pytest
from agent_framework import Content, Message
from aiohttp import web

from drover.accounts.credentials import hash_password
from drover.agents.renewing import authentication_rejection
from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.providers import OpenAICompatibleChatClient, OutboundConnections, ProviderError
from drover.providers.failures import from_status
from drover.providers.transport import SecureTransport
from drover.signins import protocols
from drover.signins.protocols import (
    OAuthTokens,
    ProtocolOrigins,
    SignInEndedError,
    SignInUnreachableError,
)
from drover.signins.service import ModelSignIns, _Attempt, load_signed_in_provider
from drover.vault import Vault
from drover.worker.meter import Refused
from drover.worker.runtime import signed_in_events


async def test_signed_in_provider_is_private_encrypted_and_removable(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    user = uuid4()
    other = uuid4()
    space = uuid4()
    for person in (user, other):
        email = f"{person}@example.test"
        await database.execute(
            """INSERT INTO users
               (id,email,normalized_email,user_name,normalized_user_name,password_hash,
                security_stamp,email_confirmed,phone_number_confirmed,two_factor_enabled,
                lockout_enabled,access_failed_count)
               VALUES($1,$2,$3,$2,$3,$4,$5,false,false,false,true,0)""",
            person,
            email,
            email.upper(),
            hash_password(secrets.token_urlsafe(20)),
            secrets.token_hex(16),
        )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'personal','Sample',$2)",
        space,
        f"sample-{space.hex}",
    )
    vault = Vault([secrets.token_bytes(32)])
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        space,
        user,
    )
    service = ModelSignIns(app_pool, vault, DEFAULT)
    attempt = _Attempt(
        attempt_id=uuid4(),
        space_id=space,
        user_id=user,
        kind="openrouter_signin",
        address="https://openrouter.ai/auth",
        redirect_uri="http://localhost:1455/auth/callback",
        wait="return",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
        state="state",
        nonce="nonce",
        verifier="verifier",
    )

    connection = await service._store(
        attempt,
        OAuthTokens("private-provider-token", account_label="Person"),
    )

    ciphertext = await database.fetchval(
        """SELECT s.ciphertext FROM secrets s
             JOIN model_connection_credentials c ON c.secret_id=s.id
            WHERE c.model_connection_id=$1""",
        connection,
    )
    assert b"private-provider-token" not in ciphertext
    client = await load_signed_in_provider(
        app_pool, vault, DEFAULT, space, user, connection, "model-test"
    )
    await client.aclose()
    # A worker's clients borrow its connections. Those of a sign-in are its person's alone.
    connections = OutboundConnections()
    conversation = connections.of(
        space, uuid4(), connection, person=other, bot=uuid4(), use="reply"
    )
    client = await load_signed_in_provider(
        app_pool, vault, DEFAULT, space, user, connection, "model-test", connections=conversation
    )
    assert isinstance(client, OpenAICompatibleChatClient)
    own, shared = conversation.signed_in(user).borrow(False), conversation.borrow(False)
    assert client._transport._session.connector is own.connector is not shared.connector
    await client.aclose()
    await connections.aclose()
    with pytest.raises(ProviderError):
        await load_signed_in_provider(
            app_pool, vault, DEFAULT, space, other, connection, "model-test"
        )

    assert await service.sign_out(space, user, connection)
    assert (
        await database.fetchval(
            "SELECT count(*) FROM model_connection_credentials WHERE model_connection_id=$1",
            connection,
        )
        == 0
    )


@asynccontextmanager
async def _refresh_server() -> AsyncIterator[tuple[str, list[dict[str, str]]]]:
    calls: list[dict[str, str]] = []

    async def refresh(request: web.Request) -> web.Response:
        form = await request.post()
        calls.append({key: cast("str", value) for key, value in form.items()})
        await asyncio.sleep(0.02)
        return web.json_response(
            {"access_token": "renewed", "refresh_token": "rotated", "expires_in": 3600}
        )

    app = web.Application()
    app.router.add_post("/oauth2/token", refresh)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    server = cast("Any", site._server)
    assert server is not None
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", calls
    finally:
        await runner.cleanup()


async def test_expired_refresh_is_serialized_across_workers(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = uuid4()
    space = uuid4()
    email = f"{user}@example.test"
    await database.execute(
        """INSERT INTO users
           (id,email,normalized_email,user_name,normalized_user_name,password_hash,
            security_stamp,email_confirmed,phone_number_confirmed,two_factor_enabled,
            lockout_enabled,access_failed_count)
           VALUES($1,$2,$3,$2,$3,$4,$5,false,false,false,true,0)""",
        user,
        email,
        email.upper(),
        hash_password(secrets.token_urlsafe(20)),
        secrets.token_hex(16),
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'personal','Refresh',$2)",
        space,
        f"refresh-{space.hex}",
    )
    vault = Vault([secrets.token_bytes(32)])
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        space,
        user,
    )
    service = ModelSignIns(app_pool, vault, DEFAULT)
    attempt = _Attempt(
        attempt_id=uuid4(),
        space_id=space,
        user_id=user,
        kind="xai_signin",
        address="https://x.ai/activate",
        redirect_uri=None,
        wait="poll",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
        state="state",
        nonce="nonce",
        verifier="verifier",
    )
    connection = await service._store(
        attempt,
        OAuthTokens(
            "expired",
            "refresh",
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        ),
    )

    async with _refresh_server() as (origin, calls):
        monkeypatch.setattr(
            protocols,
            "ORIGINS",
            ProtocolOrigins(xai_auth=origin, allow_private_network=True),
        )
        first, second = await asyncio.gather(
            load_signed_in_provider(app_pool, vault, DEFAULT, space, user, connection, "grok-test"),
            load_signed_in_provider(app_pool, vault, DEFAULT, space, user, connection, "grok-test"),
        )
        await first.aclose()
        await second.aclose()

    assert len(calls) == 1
    assert calls[0]["refresh_token"] == "refresh"  # noqa: S105


async def test_model_sign_in_http_state_and_revocation(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from urllib.parse import parse_qs, urlsplit

    from cryptography.fernet import Fernet
    from test_files_postgres import _client, _seed

    from drover.accounts.credentials import Tickets
    from drover.app import create_app
    from drover.providers.transport import JsonResponse
    from drover.signins import service

    calls = []

    async def exchange(origin: str, path: str, body: object) -> JsonResponse:
        assert path == "/api/v1/auth/keys"
        calls.append(path)
        return JsonResponse(200, {"key": secrets.token_urlsafe(24)})

    monkeypatch.setattr(protocols, "_json", exchange)
    monkeypatch.setenv("DROVER_PUBLIC_URL", "https://app.example.test")
    owner, member, space, _ = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([secrets.token_bytes(32)]))
    root = f"/api/spaces/{space}/model-connections"
    start = root + "/sign-in"
    async with (
        await _client(app, tickets, owner) as client,
        await _client(app, tickets, member) as other,
    ):

        async def begin() -> tuple[str, str, str]:
            result = await client.post(start, json={"kind": "openrouter_signin"})
            assert result.status_code == 200
            fields = parse_qs(urlsplit(result.json()["address"]).query)
            attempt = result.json()["attemptId"]
            return (
                f"{start}/{attempt}",
                urlsplit(fields["callback_url"][0]).path,
                "code=test&state=" + fields["state"][0],
            )

        attempt, callback, answer = await begin()
        assert (await other.get(attempt)).status_code == 404
        assert (await other.get(callback + "?" + answer)).status_code == 404
        assert (await client.get(attempt)).json()["status"] == "waiting"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://app.example.test",
        ) as anonymous:
            assert (await anonymous.get(callback + "?" + answer)).status_code == 401
        assert (await client.get(attempt)).json()["status"] == "waiting"
        result = await client.get(callback + "?" + answer)
        assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
        assert (await client.get(callback + "?" + answer)).status_code == 404
        assert len(calls) == 1
        status = (await client.get(attempt)).json()
        assert status["status"] == "done"
        logout = f"{root}/{status['connection']['id']}/sign-in"
        assert (await other.delete(logout)).status_code == 404
        assert (await client.delete(logout)).status_code == 204
        attempt, _, answer = await begin()
        assert (await client.post(attempt + "/finish", json={"query": answer})).status_code == 200
        attempt, callback, answer = await begin()
        await database.execute(
            "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", space, owner.user_id
        )
        assert (await client.get(callback + "?" + answer)).status_code == 400

        assert len(calls) == 2

        async def poll(attempt: protocols.ProtocolAttempt) -> protocols.ProtocolStep:
            return protocols.ProtocolStep("https://example.test", "poll", code="sample")

        monkeypatch.setattr(service, "begin_protocol", poll)
        device = await other.post(start, json={"kind": "copilot_signin"})
        assert device.status_code == 200
        cancel = f"{start}/{device.json()['attemptId']}"
        assert (await other.delete(cancel)).status_code == 204
        assert (await other.get(cancel)).status_code == 404


# Ports of ModelCredentialsTests.A_refresh_the_provider_says_is_over_marks_the_sign_in_and_a_new_
# sign_in_restores_it_on_the_same_connection and the two answers of ModelSignInCancellationTests.
# A_run_that_loses_its_sign_in_partway_stops_with_the_reason (ended and server error).


@asynccontextmanager
async def _answering_refresh(
    status: int, body: dict[str, object]
) -> AsyncIterator[tuple[str, list[dict[str, str]]]]:
    calls: list[dict[str, str]] = []

    async def refresh(request: web.Request) -> web.Response:
        form = await request.post()
        calls.append({key: cast("str", value) for key, value in form.items()})
        return web.json_response(body, status=status)

    app = web.Application()
    app.router.add_post("/oauth2/token", refresh)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    server = cast("Any", site._server)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", calls
    finally:
        await runner.cleanup()


async def _expiring_xai_sign_in(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    vault: Vault,
    *,
    kind: str = "xai_signin",
    tokens: OAuthTokens | None = None,
) -> tuple[ModelSignIns, _Attempt, Any]:
    user = uuid4()
    space = uuid4()
    email = f"{user}@example.test"
    await database.execute(
        """INSERT INTO users
           (id,email,normalized_email,user_name,normalized_user_name,password_hash,
            security_stamp,email_confirmed,phone_number_confirmed,two_factor_enabled,
            lockout_enabled,access_failed_count)
           VALUES($1,$2,$3,$2,$3,$4,$5,false,false,false,true,0)""",
        user,
        email,
        email.upper(),
        hash_password(secrets.token_urlsafe(20)),
        secrets.token_hex(16),
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'personal','Ended',$2)",
        space,
        f"ended-{space.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        space,
        user,
    )
    service = ModelSignIns(app_pool, vault, DEFAULT)
    attempt = _Attempt(
        attempt_id=uuid4(),
        space_id=space,
        user_id=user,
        kind=cast("Any", kind),
        address="https://x.ai/activate",
        redirect_uri=None,
        wait="poll",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
        state="state",
        nonce="nonce",
        verifier="verifier",
    )
    connection = await service._store(
        attempt,
        tokens
        or OAuthTokens(
            "expired-" + secrets.token_hex(8),
            "refresh-" + secrets.token_hex(8),
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
            account_label="Person",
        ),
    )
    return service, attempt, connection


async def test_a_refresh_the_provider_says_is_over_marks_the_sign_in_and_a_new_sign_in_restores_it(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    service, attempt, connection = await _expiring_xai_sign_in(database, app_pool, vault)
    space, user = attempt.space_id, attempt.user_id

    async with _answering_refresh(400, {"error": "invalid_grant"}) as (origin, calls):
        monkeypatch.setattr(
            protocols, "ORIGINS", ProtocolOrigins(xai_auth=origin, allow_private_network=True)
        )
        with pytest.raises(SignInEndedError):
            await load_signed_in_provider(app_pool, vault, DEFAULT, space, user, connection, "m")
        # The row is kept and says so, with nothing sent again.
        with pytest.raises(SignInEndedError):
            await load_signed_in_provider(app_pool, vault, DEFAULT, space, user, connection, "m")
    assert len(calls) == 1
    row = await database.fetchrow(
        "SELECT status,account_label FROM model_connection_credentials "
        "WHERE model_connection_id=$1",
        connection,
    )
    assert row is not None
    assert (row["status"], row["account_label"]) == ("needs_sign_in", "Person")

    await service._store(attempt, OAuthTokens("fresh", "again", account_label="Person"))
    client = await load_signed_in_provider(app_pool, vault, DEFAULT, space, user, connection, "m")
    await client.aclose()
    assert (
        await database.fetchval(
            "SELECT status FROM model_connection_credentials WHERE model_connection_id=$1",
            connection,
        )
        == "active"
    )


async def test_a_provider_that_fails_on_its_side_leaves_the_sign_in_active(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    _, attempt, connection = await _expiring_xai_sign_in(database, app_pool, vault)

    async with _answering_refresh(500, {"error": "server_error"}) as (origin, _):
        monkeypatch.setattr(
            protocols, "ORIGINS", ProtocolOrigins(xai_auth=origin, allow_private_network=True)
        )
        with pytest.raises(SignInUnreachableError):
            await load_signed_in_provider(
                app_pool, vault, DEFAULT, attempt.space_id, attempt.user_id, connection, "m"
            )
    assert (
        await database.fetchval(
            "SELECT status FROM model_connection_credentials WHERE model_connection_id=$1",
            connection,
        )
        == "active"
    )


@dataclass
class _Model:
    """A provider that records the key of each call and answers with the next status."""

    statuses: list[int] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    bodies: list[dict[str, Any]] = field(default_factory=list)

    def _answer(self, request: web.Request) -> int:
        self.keys.append(request.headers.get("Authorization", "").removeprefix("Bearer "))
        return self.statuses.pop(0) if self.statuses else 200

    async def responses(self, request: web.Request) -> web.StreamResponse:
        status = self._answer(request)
        if status != 200:
            return web.json_response({"error": {"message": "no"}}, status=status)
        self.bodies.append(await request.json())
        if self.bodies[-1].get("stream"):
            reply = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await reply.prepare(request)
            for event in (
                {"type": "response.output_text.delta", "delta": "Hi."},
                {"type": "response.completed", "response": {}},
            ):
                await reply.write(f"data: {json.dumps(event)}\n\n".encode())
            await reply.write_eof()
            return reply
        return web.json_response(
            {
                "status": "completed",
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "Hi."}]}
                ],
            }
        )

    async def completions(self, request: web.Request) -> web.Response:
        status = self._answer(request)
        if status != 200:
            return web.json_response({"error": {"message": "no"}}, status=status)
        return web.json_response(
            {"choices": [{"message": {"content": "Hi."}, "finish_reason": "stop"}]}
        )


@asynccontextmanager
async def _serving(model: _Model) -> AsyncIterator[str]:
    app = web.Application()
    app.router.add_post("/responses", model.responses)
    app.router.add_post("/codex/responses", model.responses)
    app.router.add_post("/chat/completions", model.completions)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    server = cast("Any", site._server)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    finally:
        await runner.cleanup()


async def _aim(client: Any, origin: str) -> None:
    """Points the client at the local model, closing the transport it was made with."""
    name = "_transport" if hasattr(client, "_transport") else "transport"
    await getattr(client, name).aclose()
    setattr(client, name, SecureTransport(origin, allow_private_network=True))


_HELLO = [Message(role="user", contents=[Content.from_text("Hello?")])]


async def _status(database: asyncpg.Connection[asyncpg.Record], connection: Any) -> str:
    return cast(
        "str",
        await database.fetchval(
            "SELECT status FROM model_connection_credentials WHERE model_connection_id=$1",
            connection,
        ),
    )


async def test_a_token_that_runs_out_while_a_run_goes_on_is_renewed_and_the_later_call_carries_the_new_one(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    first = "first-" + secrets.token_hex(8)
    _, attempt, connection = await _expiring_xai_sign_in(
        database,
        app_pool,
        vault,
        tokens=OAuthTokens(
            first,
            "refresh-" + secrets.token_hex(8),
            expires_at=datetime.now(UTC) + timedelta(minutes=5, seconds=2),
            account_label="Person",
        ),
    )
    renewed = "renewed-" + secrets.token_hex(8)
    model = _Model()
    async with (
        _answering_refresh(
            200, {"access_token": renewed, "refresh_token": "rotated", "expires_in": 3600}
        ) as (origin, refreshes),
        _serving(model) as api,
    ):
        monkeypatch.setattr(
            protocols, "ORIGINS", ProtocolOrigins(xai_auth=origin, allow_private_network=True)
        )
        client = await load_signed_in_provider(
            app_pool, vault, DEFAULT, attempt.space_id, attempt.user_id, connection, "grok"
        )
        await _aim(client, api)
        async with client:
            await client.get_response(_HELLO)
            # The first call took long enough that the token is within the lead after it.
            await asyncio.sleep(2.5)
            await client.get_response(_HELLO)
            await client.get_response(_HELLO)

    assert model.keys == [first, renewed, renewed]
    assert len(refreshes) == 1


@pytest.mark.parametrize("rejected", [False, True])
async def test_the_run_is_told_every_token_it_is_handed_so_it_redacts_them(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    rejected: bool,
) -> None:
    """RunExecutor.ChatClient: RenewingChatClient hands each token to redactor.Remember.

    The first token is told at load, a renewed one before any call carries it: renewed because it
    runs out soon, or after the provider refused it (Recover)."""
    vault = Vault([secrets.token_bytes(32)])
    first = "first-" + secrets.token_hex(8)
    ends = timedelta(hours=1) if rejected else timedelta(minutes=5, seconds=2)
    _, attempt, connection = await _expiring_xai_sign_in(
        database,
        app_pool,
        vault,
        tokens=OAuthTokens(
            first,
            "refresh-" + secrets.token_hex(8),
            expires_at=datetime.now(UTC) + ends,
            account_label="Person",
        ),
    )
    renewed = "renewed-" + secrets.token_hex(8)
    model = _Model([401] if rejected else [])
    told: list[str] = []
    keys_when_told: list[int] = []

    def revealed(value: str) -> None:
        told.append(value)
        keys_when_told.append(len(model.keys))

    async with (
        _answering_refresh(
            200, {"access_token": renewed, "refresh_token": "rotated", "expires_in": 3600}
        ) as (origin, _),
        _serving(model) as api,
    ):
        monkeypatch.setattr(
            protocols, "ORIGINS", ProtocolOrigins(xai_auth=origin, allow_private_network=True)
        )
        client = await load_signed_in_provider(
            app_pool,
            vault,
            DEFAULT,
            attempt.space_id,
            attempt.user_id,
            connection,
            "grok",
            revealed=revealed,
        )
        assert told == [first]
        await _aim(client, api)
        async with client:
            await client.get_response(_HELLO)
            if not rejected:
                await asyncio.sleep(2.5)
                await client.get_response(_HELLO)

    assert told == [first, renewed]
    # Told before the call that carries it was sent.
    assert model.keys[keys_when_told[1]] == renewed
    assert first not in repr(client) and renewed not in repr(client)


@pytest.mark.parametrize(
    ("status", "reject_again", "refreshes", "completed"),
    [(401, False, 1, True), (401, True, 1, False), (400, False, 0, False), (403, False, 0, False)],
)
@pytest.mark.parametrize("stream", [False, True])
async def test_an_unexpired_token_is_renewed_once_only_after_an_authentication_rejection(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    reject_again: bool,
    refreshes: int,
    completed: bool,
    stream: bool,
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    _, attempt, connection = await _expiring_xai_sign_in(
        database,
        app_pool,
        vault,
        tokens=OAuthTokens(
            "unexpired-" + secrets.token_hex(8),
            "refresh-" + secrets.token_hex(8),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            account_label="Person",
        ),
    )
    model = _Model([status, status] if reject_again else [status])
    async with (
        _answering_refresh(
            200,
            {
                "access_token": "renewed-" + secrets.token_hex(8),
                "refresh_token": "r",
                "expires_in": 3600,
            },
        ) as (origin, refreshed),
        _serving(model) as api,
    ):
        monkeypatch.setattr(
            protocols, "ORIGINS", ProtocolOrigins(xai_auth=origin, allow_private_network=True)
        )
        client = await load_signed_in_provider(
            app_pool, vault, DEFAULT, attempt.space_id, attempt.user_id, connection, "grok"
        )
        await _aim(client, api)
        async with client:
            try:
                if stream:
                    text = "".join(
                        [u.text or "" async for u in client.get_response(_HELLO, stream=True)]
                    )
                else:
                    text = (await client.get_response(_HELLO)).text
                answered = text == "Hi."
            except ProviderError:
                answered = False

    assert answered is completed
    assert len(model.keys) == 1 + refreshes
    assert len(refreshed) == refreshes
    assert await _status(database, connection) == "active"


async def test_a_key_the_provider_refuses_ends_the_sign_in_and_the_next_run_is_told_with_no_call(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    _, attempt, connection = await _expiring_xai_sign_in(
        database,
        app_pool,
        vault,
        kind="openrouter_signin",
        tokens=OAuthTokens("key-" + secrets.token_hex(8), account_label="Person"),
    )
    model = _Model([401])
    async with _serving(model) as api:
        client = await load_signed_in_provider(
            app_pool, vault, DEFAULT, attempt.space_id, attempt.user_id, connection, "m"
        )
        await _aim(client, api)
        async with client:
            with pytest.raises(SignInEndedError):
                await client.get_response(_HELLO)
        calls = len(model.keys)
        with pytest.raises(SignInEndedError):
            await load_signed_in_provider(
                app_pool, vault, DEFAULT, attempt.space_id, attempt.user_id, connection, "m"
            )

    assert calls == 1
    assert len(model.keys) == calls, "no model call is made once the sign-in has ended"
    assert await _status(database, connection) == "needs_sign_in"


async def test_a_403_does_not_end_the_sign_in_because_the_provider_also_answers_it_for_a_blocked_request(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    _, attempt, connection = await _expiring_xai_sign_in(
        database,
        app_pool,
        vault,
        kind="openrouter_signin",
        tokens=OAuthTokens("key-" + secrets.token_hex(8), account_label="Person"),
    )
    async with _serving(_Model([403])) as api:
        client = await load_signed_in_provider(
            app_pool, vault, DEFAULT, attempt.space_id, attempt.user_id, connection, "m"
        )
        await _aim(client, api)
        async with client:
            with pytest.raises(ProviderError) as raised:
                await client.get_response(_HELLO)

    assert not isinstance(raised.value, SignInEndedError)
    assert await _status(database, connection) == "active"


def test_only_a_401_refused_key_is_an_authentication_rejection() -> None:
    assert authentication_rejection(from_status(401))
    assert not authentication_rejection(from_status(403))
    assert not authentication_rejection(from_status(400))
    assert not authentication_rejection(ProviderError("Provider request failed with HTTP 401."))


async def test_a_sign_in_that_ends_partway_is_the_runs_error() -> None:
    async def events() -> AsyncIterator[str]:
        yield "first"
        raise SignInEndedError

    seen: list[str] = []
    with pytest.raises(Refused) as refused:
        async for event in signed_in_events(events(), "Grok"):
            seen.append(event)

    assert seen == ["first"]
    assert (str(refused.value), refused.value.message) == (
        "sign_in_ended",
        "Your Grok sign-in has ended. Sign in again.",
    )


@pytest.mark.parametrize("legacy", [False, True])
async def test_dotnet_device_session_can_chat_and_refresh_the_catalog(
    legacy: bool,
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cryptography.fernet import Fernet
    from test_files_postgres import _client, _seed

    from drover.accounts.credentials import Tickets
    from drover.app import create_app
    from drover.signins import service
    from drover.worker.execute import Runner
    from drover.worker.runtime import Runtime

    owner, member, space, bot = await _seed(database, app_pool)
    vault = Vault([secrets.token_bytes(32)])
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=vault)
    attempt = _Attempt(
        attempt_id=uuid4(),
        space_id=space,
        user_id=owner.user_id,
        kind="openai_signin",
        address="https://auth.openai.com/codex/device",
        redirect_uri=None,
        wait="poll",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
        state="state",
        nonce="nonce",
        verifier="verifier",
    )
    connection = await ModelSignIns(app_pool, vault, DEFAULT)._store(
        attempt, OAuthTokens(secrets.token_urlsafe())
    )
    if legacy:
        # ModelSignIns created the plan with ModelConnection's default API-key metadata.
        await database.execute(
            "UPDATE model_connections SET auth_kind='api_key',credential_scope='space' WHERE id=$1",
            connection,
        )
    async with await _client(app, tickets, owner) as http:
        listed = await http.get(f"/api/spaces/{space}/model-connections")
        plan = next(item for item in listed.json() if item["id"] == str(connection))
        assert plan["signIn"]["status"] == "active"
    secret = await database.fetchval(
        "SELECT secret_id FROM model_connection_credentials WHERE model_connection_id=$1",
        connection,
    )
    access = secrets.token_urlsafe()
    old = json.dumps(
        {
            "accessToken": access,
            "refreshToken": secrets.token_urlsafe(),
            "expiresAt": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            "accountLabel": "Person",
            "details": {"flow": "code", "account_id": "account-1"},
        }
    )
    await database.execute(
        "UPDATE secrets SET ciphertext=$1 WHERE id=$2",
        vault.seal(space, secret, owner.user_id, "oauth_tokens", old),
        secret,
    )
    model = _Model()
    async with _serving(model) as origin:
        client = await load_signed_in_provider(
            app_pool, vault, DEFAULT, space, owner.user_id, connection, "gpt-6.2-sol"
        )
        await _aim(client, origin)
        async with client:
            reply = await client.get_response(_HELLO)
            assert reply.text == "Hi."
        assert model.keys == [access]
        assert model.bodies[-1]["reasoning"]["effort"] == "low"

    async def catalog(request: web.Request) -> web.Response:
        assert request.headers["chatgpt-account-id"] == "account-1"
        assert request.headers["Authorization"] == f"Bearer {access}"
        # ChatGPT leaves out every model whose minimal_client_version is newer than the caller's.
        version = tuple(int(part) for part in request.query["client_version"].split("."))
        if version < (90, 0, 0):
            return web.json_response({"models": []})
        return web.json_response(
            {
                "models": [
                    {
                        "slug": "example",
                        "visibility": "list",
                        "minimal_client_version": "90.0.0",
                        "default_reasoning_level": "low",
                        "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}],
                    }
                ]
            }
        )

    server = web.Application()
    server.router.add_get("/codex/models", catalog)
    server.router.add_post("/codex/responses", model.responses)
    runner = web.AppRunner(server)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        origin = f"http://127.0.0.1:{runner.addresses[0][1]}"
        monkeypatch.setattr(
            service,
            "SecureTransport",
            lambda *args, **kwargs: SecureTransport(origin, allow_private_network=True),
        )
        async with await _client(app, tickets, owner) as http:
            result = await http.post(
                f"/api/spaces/{space}/model-connections/{connection}/models/refresh"
            )
            assert result.status_code == 200
            assert result.json()["succeeded"]
            assert result.json()["models"][0]["model"] == "example"
            await database.execute(
                "UPDATE bots SET model_connection_id=$1,model='example' WHERE id=$2",
                connection,
                bot,
            )
            prefix = f"/api/spaces/{space}"
            thread = (await http.put(f"{prefix}/bots/{bot}/main-thread")).json()["id"]
            assert result.json()["models"][0]["capabilities"]["reasoningEfforts"] == ["low", "high"]
            async with await load_signed_in_provider(
                app_pool, vault, DEFAULT, space, owner.user_id, connection, "example"
            ) as refreshed:
                assert (await refreshed.get_response(_HELLO)).text == "Hi."
            assert model.bodies[-1]["reasoning"]["effort"] == "low"
            chosen = await http.put(
                f"{prefix}/threads/{thread}/model", json={"reasoningEffort": "HIGH"}
            )
            assert chosen.status_code == 200
            sent = await http.post(f"{prefix}/threads/{thread}/messages", json={"text": "Hello?"})
            assert sent.status_code == 202
            assert await Runner(app_pool, Runtime(app_pool, vault).execute).run_one()
            run = sent.headers["location"].rsplit("/", 1)[1]
            assert (
                await database.fetchval("SELECT status FROM runs WHERE id=$1::uuid", run)
                == "completed"
            )
            assert model.keys == [access, access, access]
            assert model.bodies[-1]["reasoning"] == {"summary": "auto", "effort": "high"}
    finally:
        await runner.cleanup()
    with pytest.raises(ProviderError):
        await load_signed_in_provider(
            app_pool, vault, DEFAULT, space, member.user_id, connection, "example"
        )
