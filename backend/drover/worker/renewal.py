"""Bounded background renewal of idle model and expiring MCP credentials."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.mcp.client import McpError
from drover.mcp.oauth import OAuthMetadata, OAuthRefreshError, discover_oauth, refresh_tokens
from drover.mcp.service import McpConnections
from drover.policy import Policy
from drover.providers import ProviderError
from drover.signins.protocols import SignInKind
from drover.signins.service import renew_model_credential
from drover.vault import Vault

_SHARED = UUID(int=0)
_MODEL_IDLE = timedelta(days=7)
_MODEL_RETRY = timedelta(days=1)
_MODEL_LIMIT = 50


@dataclass(frozen=True, slots=True)
class RenewalResult:
    models: int
    tools: int


@dataclass(frozen=True, slots=True)
class _ToolRenewal:
    space: UUID
    audience: UUID
    connection: UUID
    credential: UUID
    secret: UUID
    actor: UUID
    issuer: str
    client_id: str
    client_secret_id: UUID | None
    tokens: dict[str, object]
    resource: str


class SignInRenewal:
    def __init__(self, pool: DatabasePool, vault: Vault, policy: Policy) -> None:
        self._pool = pool
        self._vault = vault
        self._policy = policy
        self._mcp = McpConnections(pool, vault, policy)

    @property
    def tool_interval_seconds(self) -> float:
        passes = max(1, _policy_int(self._policy, "MaxToolSignInRenewalPassesPerHour"))
        # "No limit" removes the policy ceiling but must not spin on an idle queue.
        return max(1.0, timedelta(hours=1).total_seconds() / passes)

    async def renew_due(self) -> RenewalResult:
        """Run one bounded model pass and one policy-sized MCP pass."""
        return RenewalResult(await self.renew_models(), await self.renew_tools())

    async def renew_models(self) -> int:
        now = datetime.now(UTC)
        cutoff = now - _MODEL_IDLE
        async with TenantScope(self._pool.raw_pool, TenantContext()).begin() as work:
            rows = await work.connection.fetch(
                "SELECT * FROM sys.model_sign_ins_due($1,$2,$3)",
                cutoff,
                now - _MODEL_RETRY,
                _MODEL_LIMIT,
            )
            # The function writes its own audit row, which a rollback would take with it.
            await work.commit()
        renewed = 0
        for row in rows:
            try:
                if await self._renew_model(row, cutoff):
                    renewed += 1
            except (asyncpg.PostgresError, OSError, ProviderError, TypeError, ValueError):
                continue
        return renewed

    async def _renew_model(self, row: asyncpg.Record, cutoff: datetime) -> bool:
        item = dict(row)
        space = cast("UUID", item["space_id"])
        user = cast("UUID", item["audience_user_id"])
        credential = cast("UUID", item["credential_id"])
        connection = cast("UUID", item["model_connection_id"])
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            found = await work.connection.fetchrow(
                """SELECT c.status,c.renewed_at,m.kind
                     FROM model_connection_credentials c
                     JOIN model_connections m ON m.id=c.model_connection_id
                      AND m.space_id=c.space_id
                    WHERE c.id=$1 AND c.model_connection_id=$2
                      AND c.audience_user_id=$3 FOR UPDATE""",
                credential,
                connection,
                user,
            )
            if found is None or found["status"] != "active":
                return False
            await work.connection.execute(
                "UPDATE model_connection_credentials SET renew_attempted_at=now() WHERE id=$1",
                credential,
            )
            await work.commit()
        kind = str(found["kind"])
        supported = (
            "openai_signin",
            "openrouter_signin",
            "poe_signin",
            "xai_signin",
            "copilot_signin",
        )
        if kind not in supported or not self._policy.offers(kind):
            return False
        if (
            kind in ("openai_signin", "xai_signin", "copilot_signin")
            and self._policy.values["SubscriptionSignIn"] != "Available"
        ):
            return False
        return await renew_model_credential(
            self._pool,
            self._vault,
            space,
            user,
            credential,
            cast("SignInKind", kind),
            cutoff,
        )

    async def renew_tools(self) -> int:
        if not self._policy.enabled("AllowToolConnections"):
            return 0
        now = datetime.now(UTC)
        lead = timedelta(
            minutes=max(1, _policy_int(self._policy, "MaxToolSignInRenewalLeadMinutes"))
        )
        limit = _policy_int(self._policy, "MaxToolSignInRenewalsPerPass")
        not_tried_since, not_renewed_since = now - lead / 3, now - lead
        async with TenantScope(self._pool.raw_pool, TenantContext()).begin() as work:
            rows = await work.connection.fetch(
                "SELECT * FROM sys.tool_sign_ins_running_out($1,$2,$3,$4)",
                now + lead,
                not_tried_since,
                not_renewed_since,
                limit,
            )
            await work.commit()
        unanswering: set[UUID] = set()
        renewed = 0
        for row in rows:
            item = dict(row)
            connection = cast("UUID", item["tool_connection_id"])
            prepared: _ToolRenewal | None = None
            try:
                prepared = await self._prepare_tool(item, not_tried_since, not_renewed_since)
                if prepared is None or connection in unanswering:
                    continue
                if await self._refresh_tool(prepared):
                    renewed += 1
            except OAuthRefreshError as failure:
                if failure.sign_in_required:
                    if prepared is not None:
                        try:
                            await self._mcp.mark_oauth_needs_reconnect(
                                prepared.space,
                                prepared.actor,
                                prepared.connection,
                                prepared.credential,
                                prepared.secret,
                                prepared.audience,
                            )
                        except asyncpg.PostgresError:
                            continue
                else:
                    unanswering.add(connection)
            except McpError:
                # Whoever stored this sign-in left the space. Others of the connection may work.
                continue
            except (asyncpg.PostgresError, OSError, TypeError, ValueError):
                unanswering.add(connection)
        return renewed

    async def _prepare_tool(
        self, item: dict[str, object], not_tried_since: datetime, not_renewed_since: datetime
    ) -> _ToolRenewal | None:
        space = cast("UUID", item["space_id"])
        audience = cast("UUID", item["audience_user_id"])
        connection = cast("UUID", item["tool_connection_id"])
        credential = cast("UUID", item["credential_id"])
        # A shared sign-in belongs to nobody, and is read as the space alone.
        person = None if audience == _SHARED else audience
        async with TenantScope(self._pool.raw_pool, TenantContext(space, person)).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT c.secret_id,c.status,s.ciphertext,s.created_by_user_id,t.oauth,t.url,
                          t.status AS connection_status
                     FROM tool_connection_credentials c
                     JOIN tool_connections t ON t.id=c.tool_connection_id AND t.space_id=c.space_id
                     JOIN secrets s ON s.id=c.secret_id AND s.space_id=c.space_id
                      AND s.audience_user_id=c.audience_user_id
                    WHERE c.id=$1 AND c.tool_connection_id=$2 AND c.audience_user_id=$3
                      AND t.auth_kind='oauth'
                      -- Another server may have taken or renewed it since it was listed.
                      AND (c.renew_attempted_at IS NULL OR c.renew_attempted_at<$4)
                      AND (c.renewed_at IS NULL OR c.renewed_at<$5)
                      FOR UPDATE""",
                credential,
                connection,
                audience,
                not_tried_since,
                not_renewed_since,
            )
            if row is None or row["status"] != "active" or row["connection_status"] == "disabled":
                return None
            await work.connection.execute(
                "UPDATE tool_connection_credentials SET renew_attempted_at=now() WHERE id=$1",
                credential,
            )
            await work.commit()
        oauth = row["oauth"]
        if isinstance(oauth, str):
            oauth = json.loads(oauth)
        if not isinstance(oauth, dict):
            return None
        issuer, client_id = oauth.get("issuer"), oauth.get("clientId")
        if (
            not isinstance(issuer, str)
            or not issuer
            or not isinstance(client_id, str)
            or not client_id
        ):
            return None
        secret = cast("UUID", row["secret_id"])
        try:
            tokens = json.loads(
                self._vault.open(
                    space,
                    secret,
                    audience,
                    "oauth_tokens",
                    cast("bytes", row["ciphertext"]),
                )
            )
        except (json.JSONDecodeError, ValueError):
            return None
        if not isinstance(tokens, dict):
            return None
        client_secret_id = oauth.get("clientSecretId")
        resource = oauth.get("resourceIndicator")
        if not isinstance(resource, str) or not resource:
            resource = row["url"] if isinstance(row["url"], str) else ""
        return _ToolRenewal(
            space,
            audience,
            connection,
            credential,
            secret,
            cast("UUID", row["created_by_user_id"]),
            issuer,
            client_id,
            UUID(client_secret_id) if isinstance(client_secret_id, str) else None,
            tokens,
            resource,
        )

    async def _refresh_tool(self, renewal: _ToolRenewal) -> bool:
        private = await self._mcp.private_allowed(renewal.space, renewal.actor)
        metadata = await discover_oauth(renewal.issuer, allow_private_network=private)
        client_secret = (
            await self._mcp.reveal_oauth_client_secret(
                renewal.space, renewal.actor, renewal.client_secret_id
            )
            if renewal.client_secret_id is not None
            else None
        )
        tokens = await refresh_tokens(
            OAuthMetadata(
                metadata.issuer,
                metadata.authorization_endpoint,
                metadata.token_endpoint,
                metadata.registration_endpoint,
            ),
            client_id=renewal.client_id,
            client_secret=client_secret,
            current=renewal.tokens,
            allow_private_network=private,
            resource=renewal.resource,
        )
        return await self._mcp.rotate_oauth_tokens(
            renewal.space,
            renewal.actor,
            renewal.connection,
            renewal.credential,
            renewal.secret,
            renewal.audience,
            tokens,
        )


def _policy_int(policy: Policy, name: str) -> int:
    value = policy.values[name]
    return 2_147_483_647 if value == "No limit" else int(value)
