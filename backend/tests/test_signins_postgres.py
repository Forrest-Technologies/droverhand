"""PostgreSQL proof for private model sign-in credentials."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import asyncpg
import pytest
from aiohttp import web

from drover.accounts.credentials import hash_password
from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.providers import ProviderError
from drover.signins import protocols
from drover.signins.protocols import OAuthTokens, ProtocolOrigins
from drover.signins.service import ModelSignIns, _Attempt, load_signed_in_provider
from drover.vault import Vault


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
