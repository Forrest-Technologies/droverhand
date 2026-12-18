"""Credential renewal rotation and failure-state proofs."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import pytest

from drover.accounts.service import Accounts
from drover.data import DatabasePool
from drover.mcp.oauth import OAuthMetadata, OAuthRefreshError
from drover.mcp.service import ConnectionBody, McpConnections
from drover.policy import DEFAULT
from drover.vault import Vault
from drover.worker.renewal import SignInRenewal


async def _seed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, vault: Vault
) -> tuple[UUID, UUID, UUID, McpConnections]:
    owner = await Accounts(app_pool).create_first(
        f"{uuid4()}@renewal.test", "Renewal Owner", "correct horse battery staple"
    )
    space = cast(
        UUID,
        await database.fetchval("SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id),
    )
    service = McpConnections(app_pool, vault, DEFAULT)
    created = await service.create(
        space,
        owner.user_id,
        ConnectionBody(
            name="Renewing tools",
            url="https://tools.example.test/mcp",
            authKind="oauth",
            clientId="renewal-client",
            issuer="https://login.example.test",
        ),
    )
    connection = cast(UUID, created.connection["id"])
    await service.store_oauth_tokens(
        space,
        owner.user_id,
        connection,
        owner.user_id,
        {
            "access_token": "old-access",
            "refresh_token": "old-refresh",
            "expires_at": (datetime.now(UTC) + timedelta(minutes=2)).isoformat(),
        },
    )
    return owner.user_id, space, connection, service


async def test_due_tool_sign_in_rotates_and_marks_invalid_grant(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = Vault([b"r" * 32])
    user, space, connection, _ = await _seed(database, app_pool, vault)
    await database.execute(
        """UPDATE tool_connection_credentials SET renewed_at=now()-interval '1 hour'
            WHERE tool_connection_id=$1""",
        connection,
    )

    async def discover(issuer: str, *, allow_private_network: bool) -> OAuthMetadata:
        del allow_private_network
        return OAuthMetadata(issuer, f"{issuer}/authorize", f"{issuer}/token")

    async def refresh(*_: object, **__: object) -> dict[str, object]:
        return {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }

    monkeypatch.setattr("drover.worker.renewal.discover_oauth", discover)
    monkeypatch.setattr("drover.worker.renewal.refresh_tokens", refresh)
    renewal = SignInRenewal(app_pool, vault, DEFAULT)
    assert renewal.tool_interval_seconds > 0
    assert await renewal.renew_tools() == 1
    row = await database.fetchrow(
        """SELECT c.id,c.secret_id,c.status,c.renew_attempted_at,s.ciphertext
             FROM tool_connection_credentials c JOIN secrets s ON s.id=c.secret_id
            WHERE c.tool_connection_id=$1""",
        connection,
    )
    assert row is not None and row["status"] == "active"
    assert row["renew_attempted_at"] is None
    tokens = json.loads(
        vault.open(space, row["secret_id"], user, "oauth_tokens", row["ciphertext"])
    )
    assert tokens["access_token"] == "new-access"  # noqa: S105

    await database.execute(
        """UPDATE tool_connection_credentials
              SET expires_at=now()+interval '1 minute',renewed_at=now()-interval '1 hour'
            WHERE id=$1""",
        row["id"],
    )

    async def refused(*_: object, **__: object) -> dict[str, object]:
        raise OAuthRefreshError("synthetic refusal", sign_in_required=True)

    monkeypatch.setattr("drover.worker.renewal.refresh_tokens", refused)
    assert await renewal.renew_tools() == 0
    assert (
        await database.fetchval(
            "SELECT status FROM tool_connection_credentials WHERE id=$1", row["id"]
        )
        == "needs_reconnect"
    )


async def test_stale_tool_rotation_cannot_overwrite_newer_secret(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    vault = Vault([b"c" * 32])
    user, space, connection, service = await _seed(database, app_pool, vault)
    row = await database.fetchrow(
        "SELECT id,secret_id FROM tool_connection_credentials WHERE tool_connection_id=$1",
        connection,
    )
    assert row is not None
    rotated: dict[str, object] = {
        "access_token": "second",
        "refresh_token": "rotated",
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    }
    assert await service.rotate_oauth_tokens(
        space, user, connection, row["id"], row["secret_id"], user, rotated
    )
    assert not await service.rotate_oauth_tokens(
        space, user, connection, row["id"], row["secret_id"], user, rotated
    )
