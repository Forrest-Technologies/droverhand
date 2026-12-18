"""PostgreSQL proof for private model sign-in credentials."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import asyncpg
import pytest

from drover.accounts.credentials import hash_password
from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.providers import ProviderError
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
        uuid4(),
        space,
        user,
        "openrouter_signin",
        "http://localhost:1455/auth/callback",
        "return",
        datetime.now(UTC) + timedelta(minutes=10),
        "state",
        "verifier",
    )

    connection = await service._store(
        attempt,
        "private-provider-token",
        {},
        "Person",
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
