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
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    vault: Vault,
    *,
    shared: bool = False,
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
        UUID(int=0) if shared else owner.user_id,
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


async def test_a_sign_in_the_whole_space_shares_is_renewed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = Vault([b"s" * 32])
    _, space, connection, _ = await _seed(database, app_pool, vault, shared=True)
    await database.execute(
        "UPDATE tool_connection_credentials SET renewed_at=now()-interval '1 hour'"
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
    assert await SignInRenewal(app_pool, vault, DEFAULT).renew_tools() == 1
    row = await database.fetchrow(
        """SELECT c.secret_id,c.status,s.audience_user_id,s.ciphertext
             FROM tool_connection_credentials c JOIN secrets s ON s.id=c.secret_id
            WHERE c.tool_connection_id=$1""",
        connection,
    )
    assert row is not None and row["status"] == "active"
    assert row["audience_user_id"] == UUID(int=0)
    tokens = json.loads(
        vault.open(space, row["secret_id"], UUID(int=0), "oauth_tokens", row["ciphertext"])
    )
    assert tokens["access_token"] == "new-access"  # noqa: S105


async def test_two_servers_that_list_the_same_sign_in_renew_it_once(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = Vault([b"o" * 32])
    _, _, connection, _ = await _seed(database, app_pool, vault, shared=True)
    row = await database.fetchrow(
        """UPDATE tool_connection_credentials SET renewed_at=now()-interval '1 hour'
            WHERE tool_connection_id=$1
        RETURNING space_id,audience_user_id,tool_connection_id,id AS credential_id""",
        connection,
    )
    assert row is not None
    listed, since = dict(row), datetime.now(UTC) - timedelta(minutes=1)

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
    first, second = (SignInRenewal(app_pool, vault, DEFAULT) for _ in range(2))
    taken = await first._prepare_tool(listed, since, since)
    assert taken is not None
    assert await second._prepare_tool(listed, since, since) is None
    assert await first._refresh_tool(taken)
    assert await second._prepare_tool(listed, since, since) is None


async def test_a_sign_in_of_someone_who_left_does_not_end_the_pass(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = Vault([b"l" * 32])
    user, space, _, _ = await _seed(database, app_pool, vault)
    await database.execute(
        "UPDATE tool_connection_credentials SET renewed_at=now()-interval '1 hour'"
    )
    await database.execute(
        "UPDATE memberships SET user_id=$3 WHERE space_id=$1 AND user_id=$2",
        space,
        user,
        (
            await Accounts(app_pool).register(
                f"{uuid4()}@renewal.test", "Renewal Heir", "correct horse battery staple", None
            )
        ).user_id,
    )

    async def unasked(*_: object, **__: object) -> None:
        raise AssertionError("Nobody is asked about a sign-in whose person left.")

    monkeypatch.setattr("drover.worker.renewal.discover_oauth", unasked)
    assert await SignInRenewal(app_pool, vault, DEFAULT).renew_tools() == 0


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


async def test_a_look_for_sign_ins_to_renew_leaves_its_audit_row(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    renewal = SignInRenewal(app_pool, Vault([b"a" * 32]), DEFAULT)

    await renewal.renew_due()

    rows = await database.fetch("SELECT function_name,row_count FROM sys.audit ORDER BY id")
    assert [tuple(row) for row in rows] == [
        ("model_sign_ins_due", 0),
        ("tool_sign_ins_running_out", 0),
    ]
