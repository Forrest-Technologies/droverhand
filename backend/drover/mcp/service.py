"""Tenant-fenced MCP connection storage, catalog refresh, and invocation."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, cast
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from drover import audit
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.mcp.client import (
    ListedTool,
    McpClient,
    McpEndpoint,
    McpError,
    McpFailure,
    ProtocolMode,
    ToolSignIn,
    ToolTransport,
)
from drover.mcp.names import names as model_names
from drover.mcp.oauth import MAX_TOKEN_LIFETIME_SECONDS
from drover.mcp.source import announce_change, forget_connection, tool_sessions
from drover.policy import Policy
from drover.providers.transport import outbound_host
from drover.tool_reviews import accepted_definition
from drover.vault import Vault

_SHARED = UUID(int=0)
AuthKind = Literal["none", "header", "oauth"]
Trust = Literal["trusted", "untrusted"]


_NEEDS_CREDENTIAL = "This connection needs a working credential."


class McpCredentialError(McpError):
    pass


class ConnectionBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: str | None = None
    url: str | None = None
    authKind: str | None = None
    headerName: str | None = None
    headerValue: str | None = Field(default=None, repr=False)
    trust: str | None = None
    protocolMode: str | None = None
    clientId: str | None = None
    clientSecret: str | None = Field(default=None, repr=False)
    signInScope: str | None = None
    issuer: str | None = None


@dataclass(frozen=True, slots=True)
class McpRefresh:
    connection: dict[str, object]
    tools: tuple[dict[str, object], ...]
    problem: str | None
    added: int = 0
    changed: int = 0
    missing: int = 0
    grants_for_review: int = 0


@dataclass(frozen=True, slots=True)
class OAuthAttempt:
    config: dict[str, object]
    audience: UUID
    generation: str
    configuration_hash: str


class McpConnections:
    def __init__(self, pool: DatabasePool, vault: Vault, policy: Policy) -> None:
        self._pool = pool
        self._vault = vault
        self._policy = policy

    async def create(
        self,
        space: UUID,
        user: UUID,
        body: ConnectionBody,
        *,
        install_id: UUID | None = None,
        settings: dict[str, str] | None = None,
        catalog_entry_id: str | None = None,
    ) -> McpRefresh:
        name, url, auth_kind, trust, protocol_mode, credential_scope = _validate(body, self._policy)
        identifier = uuid4()
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            slug = await _free_slug(work.connection, name)
            oauth = (
                {
                    "clientId": body.clientId.strip(),
                    "issuer": body.issuer.strip(),
                }
                if auth_kind == "oauth" and body.clientId and body.issuer
                else None
            )
            if oauth is not None and body.clientSecret:
                oauth["clientSecretId"] = str(
                    await self._vault.store(
                        work, space, user, "oauth_client_secret", body.clientSecret
                    )
                )
            await work.connection.execute(
                """INSERT INTO tool_connections
                   (id,space_id,name,slug,url,transport,auth_kind,credential_scope,oauth,
                    trust,status,protocol_mode,catalog_entry_id)
                   VALUES($1,$2,$3,$4,$5,'streamable_http',$6,$7,$8::jsonb,$9,'pending',$10,$11)""",
                identifier,
                space,
                name,
                slug,
                url,
                auth_kind,
                credential_scope if auth_kind in {"oauth", "header"} else "space",
                json.dumps(oauth) if oauth is not None else None,
                trust,
                protocol_mode,
                catalog_entry_id,
            )
            if auth_kind == "header":
                audience = user if credential_scope == "per_user" else _SHARED
                secret = await self._vault.store(
                    work,
                    space,
                    user,
                    "tool_header",
                    json.dumps({"name": body.headerName, "value": body.headerValue}),
                    private=audience != _SHARED,
                )
                await work.connection.execute(
                    """INSERT INTO tool_connection_credentials
                       (id,space_id,audience_user_id,tool_connection_id,secret_id,status)
                       VALUES($1,$2,$3,$4,$5,'active')""",
                    uuid4(),
                    space,
                    audience,
                    identifier,
                    secret,
                )
            if install_id is not None:
                linked = await work.connection.fetchval(
                    """UPDATE extension_installs
                          SET tool_connection_id=$2,settings=$3::jsonb
                        WHERE id=$1 AND tool_connection_id IS NULL RETURNING id""",
                    install_id,
                    identifier,
                    json.dumps(settings or {}),
                )
                if linked is None:
                    raise ValueError("The extension is missing or already connected.")
                await audit.record(
                    work.connection,
                    space,
                    user,
                    "extension.connected",
                    "extension",
                    install_id,
                    {"tool_connection_id": None},
                    {"tool_connection_id": str(identifier)},
                )
            await work.commit()
        if auth_kind == "oauth":
            return McpRefresh(
                await self.get(space, user, identifier),
                (),
                "Sign in to this connection to list its tools.",
            )
        return await self.refresh(space, user, identifier)

    async def get(self, space: UUID, user: UUID, connection_id: UUID) -> dict[str, object]:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await work.connection.fetchrow(
                "SELECT * FROM tool_connections WHERE id=$1 AND status<>'disabled'", connection_id
            )
            if row is None:
                raise LookupError("Tool connection not found.")
            statuses = await _sign_in_statuses(work, [row], user)
            return _connection_view(row, statuses.get(connection_id))

    async def list_connections(self, space: UUID, user: UUID) -> list[dict[str, object]]:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            rows = await work.connection.fetch(
                "SELECT * FROM tool_connections WHERE status<>'disabled' ORDER BY name,id"
            )
            statuses = await _sign_in_statuses(work, rows, user)
            return [_connection_view(row, statuses.get(row["id"])) for row in rows]

    async def list_tools(
        self, space: UUID, user: UUID, connection_id: UUID
    ) -> list[dict[str, object]]:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            slug = await work.connection.fetchval(
                "SELECT slug FROM tool_connections WHERE id=$1 AND status<>'disabled'",
                connection_id,
            )
            if not slug:
                raise LookupError("Tool connection not found.")
            rows = await work.connection.fetch(
                'SELECT * FROM tools WHERE tool_connection_id=$1 ORDER BY first_seen_at,name COLLATE "C"',
                connection_id,
            )
            labels = model_names((r["id"], slug, r["name"]) for r in rows)
            return [
                _tool_view(row, connection_id, labels[row["id"]])
                for row in sorted(rows, key=lambda r: r["name"])
            ]

    async def refresh(self, space: UUID, user: UUID, connection_id: UUID) -> McpRefresh:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            kind = await work.connection.fetchval(
                "SELECT kind FROM tool_connections WHERE id=$1 AND status<>'disabled'",
                connection_id,
            )
        if kind == "openapi":
            from drover.openapi_tools.service import OpenApiConnections

            return await OpenApiConnections(self._pool, self._vault, self._policy).refresh(
                space, user, connection_id
            )
        endpoint: McpEndpoint | None = None
        try:
            endpoint = await self.resolve(space, user, connection_id)
            tool_sessions().follow(self._pool.raw_pool)
            client = McpClient(endpoint)
            listed = await client.list_tools()
            protocol = f"{'stateless' if client.stateless else 'session-based'} {client.protocol}"
        except LookupError:
            raise
        except McpCredentialError as failure:
            return McpRefresh(
                await self.get(space, user, connection_id),
                tuple(await self.list_tools(space, user, connection_id)),
                str(failure),
            )
        except McpError as failure:
            ended = failure.failure is McpFailure.SIGN_IN_REQUIRED
            if ended:
                await self._needs_reconnect(endpoint)
            else:
                await self._record_failure(space, user, connection_id)
            return McpRefresh(
                await self.get(space, user, connection_id),
                tuple(await self.list_tools(space, user, connection_id)),
                _NEEDS_CREDENTIAL if ended else "The tool server could not list its tools safely.",
            )
        except ValueError:
            await self._record_failure(space, user, connection_id)
            connection = await self.get(space, user, connection_id)
            return McpRefresh(
                connection,
                tuple(await self.list_tools(space, user, connection_id)),
                "The tool server could not list its tools safely.",
            )
        added, changed, missing, reviews = await self._record_listing(
            space, user, connection_id, listed, protocol
        )
        return McpRefresh(
            await self.get(space, user, connection_id),
            tuple(await self.list_tools(space, user, connection_id)),
            None,
            added,
            changed,
            missing,
            reviews,
        )

    async def resolve(self, space: UUID, user: UUID, connection_id: UUID) -> McpEndpoint:
        if not self._policy.enabled("AllowToolConnections"):
            raise McpError("Tool connections are turned off on this server.")
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await work.connection.fetchrow(
                "SELECT * FROM tool_connections WHERE id=$1 AND status<>'disabled'", connection_id
            )
            if row is None:
                raise LookupError("Tool connection not found.")
            headers: dict[str, str] = {}
            sign_in: ToolSignIn | None = None
            credential_key: UUID | None = None
            auth_kind = cast(str, row["auth_kind"])
            if auth_kind != "none":
                audience = _SHARED if row["credential_scope"] == "space" else user
                credential = await work.connection.fetchrow(
                    """SELECT id,secret_id FROM tool_connection_credentials
                        WHERE tool_connection_id=$1 AND audience_user_id=$2 AND status='active'""",
                    connection_id,
                    audience,
                )
                if credential is None:
                    raise McpCredentialError(_NEEDS_CREDENTIAL)
                credential_key = cast(UUID, credential["id"])
                kind = "tool_header" if auth_kind == "header" else "oauth_tokens"
                secret = await self._vault.reveal(
                    work, space, credential["secret_id"], kind, audience=audience
                )
                value = json.loads(secret)
                if auth_kind == "header":
                    headers[cast(str, value["name"])] = cast(str, value["value"])
                else:
                    kept = await self.kept_tokens(
                        work, space, user, connection_id, row["oauth"], credential, audience, secret
                    )
                    if kept is None:
                        headers["authorization"] = f"Bearer {value['access_token']}"
                    else:
                        sign_in = kept.sign_in
            return McpEndpoint(
                connection_id,
                cast(str, row["url"]),
                headers,
                await self._private(work, space, user),
                _policy_int(self._policy, "MaxToolResponseBytes"),
                _policy_int(self._policy, "MaxToolsPerConnection"),
                credential_key=credential_key,
                protocol_mode=protocol_mode_of(row),
                transport=transport_of(row),
                sign_in=sign_in,
            )

    async def kept_tokens(
        self,
        work: TenantWork,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        oauth: object,
        credential: asyncpg.Record,
        audience: UUID,
        text: str,
    ) -> KeptToolTokens | None:
        """The sign-in a use of an OAuth connection carries (ToolConnectionService.SignInFor), so
        an access token that ran out is renewed inside the use. None when the connection names no
        sign-in service or client id: the renewal worker keeps such tokens working instead."""
        if isinstance(oauth, str):
            oauth = json.loads(oauth)
        if not isinstance(oauth, dict):
            return None
        issuer, client_id = oauth.get("issuer"), oauth.get("clientId")
        if not (isinstance(issuer, str) and issuer and isinstance(client_id, str) and client_id):
            return None
        secret_id = oauth.get("clientSecretId")
        client_secret = (
            await self._vault.reveal(
                work, space, UUID(secret_id), "oauth_client_secret", audience=_SHARED
            )
            if isinstance(secret_id, str)
            else None
        )
        return KeptToolTokens(
            self,
            space,
            user,
            connection_id,
            cast(UUID, credential["id"]),
            cast(UUID, credential["secret_id"]),
            audience,
            text,
            issuer=issuer,
            client_id=client_id,
            client_secret=client_secret,
        )

    async def _needs_reconnect(self, endpoint: McpEndpoint | None) -> None:
        """A refresh token the sign-in service refused: the person must sign in again
        (RunGovernor marks the credential needs_reconnect)."""
        sign_in = endpoint.sign_in if endpoint is not None else None
        kept = getattr(sign_in.read_tokens, "__self__", None) if sign_in is not None else None
        if isinstance(kept, KeptToolTokens):
            await kept.needs_reconnect()

    async def private_allowed(self, space: UUID, user: UUID) -> bool:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            return await self._private(work, space, user)

    async def _private(self, work: TenantWork, space: UUID, user: UUID) -> bool:
        allowed = await work.connection.fetchval(
            """SELECT (settings->'allow_private_addresses') IS DISTINCT FROM 'false'::jsonb
            FROM spaces s JOIN memberships m ON m.space_id=s.id WHERE s.id=$1 AND m.user_id=$2""",
            space,
            user,
        )
        if allowed is None:
            raise McpError("This membership is no longer available.")
        return self._policy.enabled("AllowPrivateAddresses") and bool(allowed)

    async def update(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        *,
        trust: Trust | None,
        protocol_mode: ProtocolMode | None,
    ) -> dict[str, object]:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await work.connection.fetchrow(
                """UPDATE tool_connections SET trust=COALESCE($2,trust),
                       negotiated_protocol=CASE
                         WHEN $3::text IS NOT NULL AND protocol_mode<>$3 THEN NULL
                         ELSE negotiated_protocol END,
                       protocol_mode=COALESCE($3,protocol_mode)
                     WHERE id=$1 AND status<>'disabled' RETURNING *""",
                connection_id,
                trust,
                protocol_mode,
            )
            if row is None:
                raise LookupError("Tool connection not found.")
            if protocol_mode is not None:
                await announce_change(work, connection_id)
            await work.commit()
        if protocol_mode is not None:
            await forget_connection(connection_id)
        return await self.get(space, user, connection_id)

    async def replace_header(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        name: str | None,
        value: str | None,
    ) -> dict[str, object]:
        if (
            not _valid_header(name)
            or not value
            or len(value) > 4096
            or any(_is_control(character) for character in value)
        ):
            raise ValueError("Give the connection a safe header name and value.")
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            role = await work.connection.fetchval(
                "SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2 FOR SHARE",
                space,
                user,
            )
            if role is None:
                raise PermissionError("This membership is no longer available.")
            row = await work.connection.fetchrow(
                """SELECT * FROM tool_connections
                    WHERE id=$1 AND auth_kind='header' AND status<>'disabled' FOR UPDATE""",
                connection_id,
            )
            if row is None:
                raise LookupError("Header connection not found.")
            if row["credential_scope"] == "space" and role not in {"owner", "admin"}:
                raise PermissionError("Only a space administrator can change shared credentials.")
            audience = user if row["credential_scope"] == "per_user" else _SHARED
            old = await work.connection.fetchrow(
                """SELECT id,secret_id FROM tool_connection_credentials
                    WHERE tool_connection_id=$1 AND audience_user_id=$2 FOR UPDATE""",
                connection_id,
                audience,
            )
            secret = await self._vault.store(
                work,
                space,
                user,
                "tool_header",
                json.dumps({"name": name, "value": value}),
                private=audience != _SHARED,
            )
            if old is None:
                await work.connection.execute(
                    """INSERT INTO tool_connection_credentials
                       (id,space_id,audience_user_id,tool_connection_id,secret_id,status)
                       VALUES($1,$2,$3,$4,$5,'active')""",
                    uuid4(),
                    space,
                    audience,
                    connection_id,
                    secret,
                )
            else:
                await work.connection.execute(
                    """UPDATE tool_connection_credentials SET secret_id=$2,status='active'
                        WHERE id=$1""",
                    old["id"],
                    secret,
                )
                await work.connection.execute("DELETE FROM secrets WHERE id=$1", old["secret_id"])
            await announce_change(work, connection_id)
            await work.commit()
        await forget_connection(connection_id)
        return await self.get(space, user, connection_id)

    async def confirm_reviews(
        self, space: UUID, user: UUID, connection_id: UUID, versions: dict[UUID, str]
    ) -> None:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            rows = await work.connection.fetch(
                """SELECT id,definition_hash FROM tools
                   WHERE tool_connection_id=$1 AND id=ANY($2::uuid[]) AND state='available'
                     AND reviewed_definition IS NOT NULL ORDER BY id FOR UPDATE""",
                connection_id,
                list(versions),
            )
            if not versions or {row["id"]: row["definition_hash"] for row in rows} != versions:
                raise FileExistsError("The tools changed again.")
            await _clear_reviews(work, list(versions))
            await work.commit()

    async def confirm_review(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        tool_id: UUID,
        definition_hash: str,
    ) -> dict[str, object]:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT * FROM tools WHERE id=$1 AND tool_connection_id=$2 FOR UPDATE""",
                tool_id,
                connection_id,
            )
            if row is None:
                raise LookupError("Tool not found.")
            if row["definition_hash"] != definition_hash:
                raise FileExistsError("The tool changed again.")
            await _clear_reviews(work, [tool_id])
            await work.commit()
        return next(
            item
            for item in await self.list_tools(space, user, connection_id)
            if item["id"] == tool_id
        )

    async def remove(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        *,
        install_id: UUID | None = None,
    ) -> bool:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            connection = await work.connection.fetchrow(
                "SELECT oauth FROM tool_connections WHERE id=$1 AND status<>'disabled'",
                connection_id,
            )
            if connection is None:
                return False
            if install_id is None and await work.connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM extension_installs WHERE tool_connection_id=$1)",
                connection_id,
            ):
                raise ValueError("Remove the extension that owns this tool connection.")
            if install_id is not None:
                removed_install = await work.connection.fetchrow(
                    """DELETE FROM extension_installs
                        WHERE id=$1 AND tool_connection_id=$2
                        RETURNING package_id,name,content_hash""",
                    install_id,
                    connection_id,
                )
                if removed_install is None:
                    raise ValueError("The extension does not own this tool connection.")
                await audit.record(
                    work.connection,
                    space,
                    user,
                    "extension.removed",
                    "extension",
                    install_id,
                    dict(removed_install),
                    None,
                )
            oauth = connection["oauth"]
            if isinstance(oauth, str):
                oauth = json.loads(oauth)
            client_secret_id = (
                UUID(oauth["clientSecretId"])
                if isinstance(oauth, dict) and isinstance(oauth.get("clientSecretId"), str)
                else None
            )
            tool_ids = await work.connection.fetch(
                "SELECT id FROM tools WHERE tool_connection_id=$1", connection_id
            )
            await work.connection.execute(
                "DELETE FROM tool_grants WHERE tool_id=ANY($1::uuid[])",
                [row["id"] for row in tool_ids],
            )
            await work.connection.execute(
                "UPDATE tools SET state='missing' WHERE tool_connection_id=$1", connection_id
            )
            await work.connection.fetchval("SELECT sys.forget_tool_credentials($1)", connection_id)
            await work.connection.execute(
                "DELETE FROM oauth_flows WHERE tool_connection_id=$1", connection_id
            )
            await work.connection.execute(
                """UPDATE tool_connections
                      SET status='disabled',
                          oauth=CASE
                            WHEN oauth IS NULL THEN NULL
                            ELSE oauth - 'clientSecretId'
                          END
                    WHERE id=$1""",
                connection_id,
            )
            if client_secret_id is not None:
                await work.connection.execute("DELETE FROM secrets WHERE id=$1", client_secret_id)
            await announce_change(work, connection_id)
            await work.commit()
        await forget_connection(connection_id)
        return True

    async def sign_out(self, space: UUID, user: UUID, connection_id: UUID) -> bool:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            try:
                row = await _oauth_context(work, space, user, connection_id, lock=True)
            except LookupError:
                return False
            audience = _oauth_audience(row, user)
            if audience == _SHARED:
                await work.connection.execute(
                    "UPDATE tool_connections SET oauth=oauth WHERE id=$1", connection_id
                )
            await work.connection.execute(
                "DELETE FROM oauth_flows WHERE tool_connection_id=$1 AND audience_user_id=$2",
                connection_id,
                user,
            )
            credential = await work.connection.fetchrow(
                """DELETE FROM tool_connection_credentials
                    WHERE tool_connection_id=$1 AND audience_user_id=$2 RETURNING secret_id""",
                connection_id,
                audience,
            )
            if credential is not None:
                await work.connection.execute(
                    "DELETE FROM secrets WHERE id=$1", credential["secret_id"]
                )
            await announce_change(work, connection_id)
            await work.commit()
        await forget_connection(connection_id)
        return True

    async def sign_in_status(
        self, space: UUID, user: UUID, connection_id: UUID
    ) -> tuple[str, str] | None:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT * FROM tool_connections
                    WHERE id=$1 AND auth_kind='oauth' AND status<>'disabled'""",
                connection_id,
            )
            if row is None:
                return None
            statuses = await _sign_in_statuses(work, [row], user)
            return cast(str, row["credential_scope"]), statuses.get(
                connection_id
            ) or "needs_sign_in"

    async def oauth_configuration(
        self, space: UUID, user: UUID, connection_id: UUID
    ) -> OAuthAttempt:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await _oauth_context(work, space, user, connection_id, lock=False)
            return _oauth_attempt(row, user)

    async def validate_oauth_attempt(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        state_hash: str,
        attempt: OAuthAttempt,
    ) -> bool:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            try:
                row = await _oauth_context(work, space, user, connection_id, lock=False)
            except (LookupError, PermissionError):
                return False
            if not _oauth_attempt_matches(row, user, attempt):
                return False
            return bool(
                await work.connection.fetchval(
                    """SELECT true FROM oauth_flows
                        WHERE state_hash=$1 AND tool_connection_id=$2 AND audience_user_id=$3
                          AND expires_at>now()""",
                    state_hash,
                    connection_id,
                    user,
                )
            )

    async def store_oauth_client(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        config: dict[str, object],
        client_secret: str | None,
        attempt: OAuthAttempt,
        state_hash: str,
    ) -> OAuthAttempt:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await _oauth_context(work, space, user, connection_id, lock=True)
            if not _oauth_attempt_matches(row, user, attempt) or not await _oauth_flow_active(
                work, user, connection_id, state_hash, lock=True
            ):
                raise PermissionError("The OAuth connection changed during sign-in.")
            if client_secret is not None:
                config["clientSecretId"] = str(
                    await self._vault.store(work, space, user, "oauth_client_secret", client_secret)
                )
            changed = await work.connection.execute(
                "UPDATE tool_connections SET oauth=$2::jsonb WHERE id=$1 AND auth_kind='oauth'",
                connection_id,
                json.dumps(config),
            )
            if changed == "UPDATE 0":
                raise LookupError("OAuth connection not found.")
            updated = await _oauth_context(work, space, user, connection_id, lock=False)
            await work.commit()
            return _oauth_attempt(updated, user)

    async def reveal_oauth_sign_in_client_secret(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        secret_id: UUID,
        attempt: OAuthAttempt,
        state_hash: str,
    ) -> str:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await _oauth_context(work, space, user, connection_id, lock=False)
            if (
                attempt.config.get("clientSecretId") != str(secret_id)
                or not _oauth_attempt_matches(row, user, attempt)
                or not await _oauth_flow_active(work, user, connection_id, state_hash, lock=False)
            ):
                raise PermissionError("The OAuth connection changed during sign-in.")
            return await self._vault.reveal(
                work, space, secret_id, "oauth_client_secret", audience=_SHARED
            )

    async def store_oauth_tokens(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        audience: UUID,
        tokens: dict[str, object],
        *,
        state_hash: str | None = None,
        attempt: OAuthAttempt | None = None,
    ) -> bool:
        expires_at = _token_expiry(tokens)
        if expires_at is not None and "expires_at" not in tokens:
            # The tool source renews by when tokens run out (SignIn.RunsOutAt), so the first tokens
            # say it as renewed ones do; a lifetime alone would never be renewed ahead of time.
            tokens = {**tokens, "expires_at": expires_at.isoformat()}
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            if attempt is not None:
                try:
                    row = await _oauth_context(work, space, user, connection_id, lock=True)
                except (LookupError, PermissionError):
                    return False
                if (
                    state_hash is None
                    or audience != attempt.audience
                    or not _oauth_attempt_matches(row, user, attempt)
                    or not await work.connection.fetchval(
                        """DELETE FROM oauth_flows
                            WHERE state_hash=$1 AND tool_connection_id=$2 AND audience_user_id=$3
                              AND expires_at>now() RETURNING true""",
                        state_hash,
                        connection_id,
                        user,
                    )
                ):
                    return False
            old = await work.connection.fetchrow(
                """SELECT id,secret_id FROM tool_connection_credentials
                    WHERE tool_connection_id=$1 AND audience_user_id=$2 FOR UPDATE""",
                connection_id,
                audience,
            )
            secret = await self._vault.store(
                work,
                space,
                user,
                "oauth_tokens",
                json.dumps(tokens, separators=(",", ":")),
                private=audience != _SHARED,
            )
            if old is None:
                await work.connection.execute(
                    """INSERT INTO tool_connection_credentials
                       (id,space_id,audience_user_id,tool_connection_id,secret_id,status,
                        expires_at,renewed_at)
                       VALUES($1,$2,$3,$4,$5,'active',$6,now())""",
                    uuid4(),
                    space,
                    audience,
                    connection_id,
                    secret,
                    expires_at,
                )
            else:
                await work.connection.execute(
                    """UPDATE tool_connection_credentials SET secret_id=$2,status='active',
                              expires_at=$3,renewed_at=now(),renew_attempted_at=NULL
                        WHERE id=$1""",
                    old["id"],
                    secret,
                    expires_at,
                )
                await work.connection.execute("DELETE FROM secrets WHERE id=$1", old["secret_id"])
            await work.commit()
            return True

    async def rotate_oauth_tokens(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        credential_id: UUID,
        old_secret_id: UUID,
        audience: UUID,
        tokens: dict[str, object],
    ) -> bool:
        """Store rotated tokens only while the exact credential still names the old secret."""
        return (
            await self._rotate(
                space, user, connection_id, credential_id, old_secret_id, audience, tokens
            )
            is not None
        )

    async def _rotate(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        credential_id: UUID,
        old_secret_id: UUID,
        audience: UUID,
        tokens: dict[str, object],
    ) -> UUID | None:
        """Rotates the tokens and returns the new secret's id, or None when the credential no
        longer names the old secret."""
        expires_at = _token_expiry(tokens)
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            secret = await self._vault.store(
                work,
                space,
                user,
                "oauth_tokens",
                json.dumps(tokens, separators=(",", ":")),
                private=audience != _SHARED,
            )
            changed = await work.connection.execute(
                """UPDATE tool_connection_credentials
                      SET secret_id=$5,status='active',expires_at=$6,renewed_at=now(),
                          renew_attempted_at=NULL
                    WHERE id=$1 AND tool_connection_id=$2 AND audience_user_id=$3
                      AND secret_id=$4 AND status='active'
                      AND EXISTS (
                          SELECT 1 FROM tool_connections t
                           WHERE t.id=$2 AND t.auth_kind='oauth' AND t.status<>'disabled')""",
                credential_id,
                connection_id,
                audience,
                old_secret_id,
                secret,
                expires_at,
            )
            if changed != "UPDATE 1":
                await work.connection.execute("DELETE FROM secrets WHERE id=$1", secret)
                await work.commit()
                return None
            await work.connection.execute(
                "DELETE FROM secrets WHERE id=$1 AND kind='oauth_tokens'", old_secret_id
            )
            await work.commit()
            return secret

    async def mark_oauth_needs_reconnect(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        credential_id: UUID,
        old_secret_id: UUID,
        audience: UUID,
    ) -> bool:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            changed = await work.connection.execute(
                """UPDATE tool_connection_credentials SET status='needs_reconnect'
                    WHERE id=$1 AND tool_connection_id=$2 AND audience_user_id=$3
                      AND secret_id=$4 AND status='active'""",
                credential_id,
                connection_id,
                audience,
                old_secret_id,
            )
            await work.commit()
            return changed == "UPDATE 1"

    async def reveal_oauth_client_secret(self, space: UUID, user: UUID, secret_id: UUID) -> str:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            return await self._vault.reveal(
                work, space, secret_id, "oauth_client_secret", audience=_SHARED
            )

    async def put_oauth_flow(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        state_hash: str,
        attempt: OAuthAttempt | None = None,
    ) -> OAuthAttempt:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await _oauth_context(work, space, user, connection_id, lock=True)
            if attempt is not None and not _oauth_attempt_matches(row, user, attempt):
                raise PermissionError("The OAuth connection changed during sign-in.")
            await work.connection.execute(
                "DELETE FROM oauth_flows WHERE tool_connection_id=$1 AND audience_user_id=$2",
                connection_id,
                user,
            )
            if _oauth_audience(row, user) == _SHARED:
                await work.connection.execute(
                    "UPDATE tool_connections SET oauth=oauth WHERE id=$1", connection_id
                )
            await work.connection.execute(
                """INSERT INTO oauth_flows
                   (state_hash,space_id,audience_user_id,tool_connection_id,expires_at)
                   VALUES($1,$2,$3,$4,now()+interval '10 minutes')""",
                state_hash,
                space,
                user,
                connection_id,
            )
            updated = await _oauth_context(work, space, user, connection_id, lock=False)
            await work.commit()
            return _oauth_attempt(updated, user)

    async def replace_oauth_flow(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        old_state_hash: str,
        state_hash: str,
        attempt: OAuthAttempt,
    ) -> OAuthAttempt:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await _oauth_context(work, space, user, connection_id, lock=True)
            if not _oauth_attempt_matches(row, user, attempt) or not await work.connection.fetchval(
                """DELETE FROM oauth_flows
                    WHERE state_hash=$1 AND tool_connection_id=$2 AND audience_user_id=$3
                      AND expires_at>now() RETURNING true""",
                old_state_hash,
                connection_id,
                user,
            ):
                raise PermissionError("The OAuth sign-in attempt is no longer active.")
            await work.connection.execute(
                """INSERT INTO oauth_flows
                   (state_hash,space_id,audience_user_id,tool_connection_id,expires_at)
                   VALUES($1,$2,$3,$4,now()+interval '10 minutes')""",
                state_hash,
                space,
                user,
                connection_id,
            )
            updated = await _oauth_context(work, space, user, connection_id, lock=False)
            await work.commit()
            return _oauth_attempt(updated, user)

    async def take_oauth_flow(
        self, space: UUID, user: UUID, connection_id: UUID, state_hash: str
    ) -> bool:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            found = await work.connection.fetchval(
                """DELETE FROM oauth_flows
                    WHERE state_hash=$1 AND tool_connection_id=$2 AND audience_user_id=$3
                      AND expires_at>now() RETURNING true""",
                state_hash,
                connection_id,
                user,
            )
            await work.commit()
            return bool(found)

    async def resolve_oauth_flow(
        self, user: UUID, state_hash: str
    ) -> tuple[UUID, UUID, UUID] | None:
        async with TenantScope(self._pool.raw_pool, TenantContext(user_id=user)).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT space_id,user_id,tool_connection_id
                     FROM sys.resolve_oauth_state($1)""",
                state_hash,
            )
            await work.commit()
            if row is None:
                return None
            return row["space_id"], row["user_id"], row["tool_connection_id"]

    async def discard_oauth_flow(
        self, space: UUID, user: UUID, connection_id: UUID, state_hash: str
    ) -> None:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            await work.connection.execute(
                """DELETE FROM oauth_flows
                    WHERE state_hash=$1 AND tool_connection_id=$2 AND audience_user_id=$3""",
                state_hash,
                connection_id,
                user,
            )
            await work.commit()

    async def _record_failure(self, space: UUID, user: UUID, connection_id: UUID) -> None:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            await work.connection.execute(
                """UPDATE tool_connections SET status='failed',
                       last_error='The tool server could not list its tools safely.' WHERE id=$1""",
                connection_id,
            )
            await work.commit()

    async def _record_listing(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        listed: list[ListedTool],
        protocol: str,
        *,
        source_kind: str = "mcp",
    ) -> tuple[int, int, int, int]:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            connection = await work.connection.fetchrow(
                "SELECT credential_scope FROM tool_connections WHERE id=$1 FOR UPDATE",
                connection_id,
            )
            if connection is None:
                raise LookupError("Tool connection not found.")
            rows = await work.connection.fetch(
                "SELECT * FROM tools WHERE tool_connection_id=$1 ORDER BY id FOR UPDATE",
                connection_id,
            )
            existing = {cast(str, row["name"]): row for row in rows}
            seen: set[str] = set()
            added = changed = reviews = 0
            for tool in listed:
                if tool.name in seen:
                    continue
                seen.add(tool.name)
                definition = _definition(tool)
                digest = hashlib.sha256(definition.encode()).hexdigest().upper()
                row = existing.get(tool.name)
                if row is None:
                    added += 1
                    await work.connection.execute(
                        """INSERT INTO tools
                           (id,space_id,source_kind,tool_connection_id,name,title,description,
                            input_schema,annotations,definition_hash,sensitivity,state,first_seen_at,last_seen_at)
                           VALUES($1,$2,$10,$3,$4,$5,$6,$7::jsonb,$8::jsonb,$9,'write','available',now(),now())""",
                        uuid4(),
                        space,
                        connection_id,
                        tool.name,
                        tool.title,
                        tool.description,
                        json.dumps(tool.input_schema),
                        json.dumps(tool.annotations) if tool.annotations is not None else None,
                        digest,
                        source_kind,
                    )
                else:
                    if row["definition_hash"] != digest:
                        changed += 1
                        previous = accepted_definition(row["reviewed_definition"])
                        if previous is not None:
                            # Always compare with the accepted version, even after several refreshes.
                            if _equivalent(previous, tool):
                                await _clear_reviews(work, [row["id"]])
                        else:
                            snapshot = {
                                "title": row["title"],
                                "description": row["description"],
                                "inputSchema": _json_text(row["input_schema"]),
                                "serverHint": _server_hint(json.loads(row["annotations"] or "{}")),
                            }
                            if not _equivalent(snapshot, tool):
                                reviews += await work.connection.fetchval(
                                    """WITH grants AS (
                                         UPDATE tool_grants SET review_state='needs_review'
                                         WHERE tool_id=$1 RETURNING 1
                                       ), saved AS (
                                         UPDATE tools SET reviewed_definition=$2::jsonb
                                         WHERE id=$1 AND EXISTS(SELECT FROM grants)
                                       )
                                       SELECT count(*) FROM grants""",
                                    row["id"],
                                    json.dumps(snapshot),
                                )
                    await work.connection.execute(
                        """UPDATE tools SET title=$2,description=$3,input_schema=$4::jsonb,
                               annotations=$5::jsonb,definition_hash=$6,state='available',last_seen_at=now()
                             WHERE id=$1""",
                        row["id"],
                        tool.title,
                        tool.description,
                        json.dumps(tool.input_schema),
                        json.dumps(tool.annotations) if tool.annotations is not None else None,
                        digest,
                    )
            missing = 0
            if connection["credential_scope"] == "space":
                missing = int(
                    await work.connection.fetchval(
                        """WITH changed AS (
                               UPDATE tools SET state='missing'
                                WHERE tool_connection_id=$1 AND state='available' AND NOT(name=ANY($2::text[]))
                                RETURNING 1)
                           SELECT count(*) FROM changed""",
                        connection_id,
                        list(seen),
                    )
                )
            await work.connection.execute(
                """UPDATE tool_connections SET status='ready',negotiated_protocol=$2,
                       last_listed_at=now(),last_error=NULL WHERE id=$1""",
                connection_id,
                protocol[:64],
            )
            await work.commit()
            return added, changed, missing, reviews


async def _oauth_context(
    work: TenantWork,
    space: UUID,
    user: UUID,
    connection_id: UUID,
    *,
    lock: bool,
) -> asyncpg.Record:
    role = await work.connection.fetchval(
        "SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2 FOR SHARE", space, user
    )
    if role is None:
        raise PermissionError("This membership is no longer available.")
    query = (
        """SELECT xmin::text generation,oauth,credential_scope,url
             FROM tool_connections
            WHERE id=$1 AND auth_kind='oauth' AND status<>'disabled'
            FOR UPDATE"""
        if lock
        else """SELECT xmin::text generation,oauth,credential_scope,url
                  FROM tool_connections
                 WHERE id=$1 AND auth_kind='oauth' AND status<>'disabled'"""
    )
    row = await work.connection.fetchrow(query, connection_id)
    if row is None:
        raise LookupError("OAuth connection not found.")
    if row["credential_scope"] == "space" and role not in {"owner", "admin"}:
        raise PermissionError("Only a space administrator can change shared credentials.")
    return row


def _oauth_audience(row: asyncpg.Record, user: UUID) -> UUID:
    return _SHARED if row["credential_scope"] == "space" else user


def _oauth_configuration_hash(row: asyncpg.Record) -> str:
    oauth = row["oauth"]
    if isinstance(oauth, str):
        oauth = json.loads(oauth)
    canonical = json.dumps(
        {
            "credentialScope": row["credential_scope"],
            "oauth": oauth if isinstance(oauth, dict) else {},
            "resource": row["url"],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _oauth_attempt(row: asyncpg.Record, user: UUID) -> OAuthAttempt:
    oauth = row["oauth"]
    if isinstance(oauth, str):
        oauth = json.loads(oauth)
    config = dict(oauth) if isinstance(oauth, dict) else {}
    config["resource"] = row["url"]
    return OAuthAttempt(
        config,
        _oauth_audience(row, user),
        str(row["generation"]),
        _oauth_configuration_hash(row),
    )


def _oauth_attempt_matches(row: asyncpg.Record, user: UUID, attempt: OAuthAttempt) -> bool:
    audience = _oauth_audience(row, user)
    return (
        audience == attempt.audience
        and _oauth_configuration_hash(row) == attempt.configuration_hash
        and (audience != _SHARED or str(row["generation"]) == attempt.generation)
    )


async def _oauth_flow_active(
    work: TenantWork,
    user: UUID,
    connection_id: UUID,
    state_hash: str,
    *,
    lock: bool,
) -> bool:
    query = (
        """SELECT true FROM oauth_flows
            WHERE state_hash=$1 AND tool_connection_id=$2 AND audience_user_id=$3
              AND expires_at>now()
            FOR UPDATE"""
        if lock
        else """SELECT true FROM oauth_flows
                  WHERE state_hash=$1 AND tool_connection_id=$2 AND audience_user_id=$3
                    AND expires_at>now()"""
    )
    return bool(await work.connection.fetchval(query, state_hash, connection_id, user))


def _validate(
    body: ConnectionBody,
    policy: Policy,
) -> tuple[str, str, AuthKind, Trust, ProtocolMode, Literal["space", "per_user"]]:
    if not policy.enabled("AllowToolConnections"):
        raise ValueError("Tool connections are turned off on this server.")
    name = (body.name or "").strip()
    url = (body.url or "").strip()
    parsed = urlsplit(url)
    if not name or len(name) > 200:
        raise ValueError("Give the tool connection a name of up to 200 characters.")
    if len(url) > 2048 or parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Give the tool connection an http or https address.")
    try:
        outbound_host(url, allow_private_network=True)
    except ValueError:
        raise ValueError("Give the tool connection an http or https address.") from None
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError(
            "The tool connection address cannot contain credentials, query, or fragment."
        )
    auth_kind = _choice(body.authKind, "none", {"none", "header", "oauth"})
    trust = _choice(body.trust, "untrusted", {"trusted", "untrusted"})
    protocol_mode = _choice(
        body.protocolMode,
        "automatic",
        {"automatic", "stateless_only", "session_only"},
    )
    credential_scope = _choice(body.signInScope, "per_user", {"space", "per_user"})
    if auth_kind == "header" and (
        not _valid_header(body.headerName)
        or not body.headerValue
        or len(body.headerValue) > 4096
        or any(_is_control(character) for character in body.headerValue)
    ):
        raise ValueError("Give the connection a safe header name and value.")
    if auth_kind == "oauth":
        _validate_oauth_client(body, parsed.scheme)
    if (
        auth_kind != "none"
        and parsed.scheme != "https"
        and not policy.enabled("AllowPrivateAddresses")
    ):
        raise ValueError("A credentialed connection must use https.")
    return (
        name,
        url,
        cast(AuthKind, auth_kind),
        cast(Trust, trust),
        cast(ProtocolMode, protocol_mode),
        cast("Literal['space', 'per_user']", credential_scope),
    )


def _choice(value: str | None, default: str, choices: set[str]) -> str:
    selected = default if value is None or not value.strip() else value.strip().lower()
    if selected not in choices:
        raise ValueError("One of the connection's settings has a value this server does not know.")
    return selected


def _validate_oauth_client(body: ConnectionBody, connection_scheme: str) -> None:
    client_id = body.clientId
    issuer = body.issuer
    has_client = bool(client_id and client_id.strip())
    has_issuer = bool(issuer and issuer.strip())
    if has_client != has_issuer:
        raise ValueError("A fixed OAuth client needs both a client id and issuer.")
    if client_id is not None and (
        len(client_id) > 2048 or any(_is_control(character) for character in client_id)
    ):
        raise ValueError(
            "Enter a client id of up to 2048 characters, on one line, or leave it empty."
        )
    if body.clientSecret and not has_client:
        raise ValueError("A client secret needs the client id it belongs to.")
    if body.clientSecret is not None and (
        len(body.clientSecret) > 4096
        or any(_is_control(character) for character in body.clientSecret)
    ):
        raise ValueError("Enter a client secret of up to 4096 characters, on one line.")
    if not has_issuer:
        return
    issuer_value = cast(str, issuer)
    parsed = urlsplit(issuer_value.strip())
    if (
        len(issuer_value) > 2048
        or parsed.scheme not in ({"http", "https"} if connection_scheme == "http" else {"https"})
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "Enter the sign-in service's web address, starting with https://, with nothing after the path."
        )


def _is_control(value: str) -> bool:
    return unicodedata.category(value) == "Cc"


async def _sign_in_statuses(
    work: TenantWork,
    connections: list[asyncpg.Record],
    user: UUID,
) -> dict[UUID, str]:
    audiences = {
        row["id"]: _SHARED if row["credential_scope"] == "space" else user
        for row in connections
        if row["auth_kind"] in {"oauth", "header"}
    }
    if not audiences:
        return {}
    rows = await work.connection.fetch(
        """SELECT tool_connection_id,audience_user_id,status
             FROM tool_connection_credentials
            WHERE tool_connection_id=ANY($1::uuid[])""",
        list(audiences),
    )
    statuses: dict[UUID, str] = {}
    for row in rows:
        connection_id = cast(UUID, row["tool_connection_id"])
        if audiences.get(connection_id) != row["audience_user_id"]:
            continue
        statuses[connection_id] = "signed_in" if row["status"] == "active" else "needs_reconnect"
    return statuses


def _valid_header(value: str | None) -> bool:
    reserved = {
        "accept",
        "connection",
        "content-length",
        "content-type",
        "cookie",
        "expect",
        "forwarded",
        "host",
        "last-event-id",
        "mcp-protocol-version",
        "mcp-session-id",
        "origin",
        "proxy-authorization",
        "te",
        "transfer-encoding",
        "true-client-ip",
        "upgrade",
        "user-agent",
        "via",
        "x-real-ip",
    }
    return bool(
        value
        and len(value) <= 100
        and re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", value)
        and value.lower() not in reserved
        and not value.lower().startswith("x-forwarded-")
    )


async def _free_slug(
    connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record], name: str
) -> str:
    db = connection
    root = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:24] or "tools"
    for index in range(1000):
        slug = root if index == 0 else f"{root[: 23 - len(str(index))]}_{index}"
        if not await db.fetchval(
            "SELECT EXISTS(SELECT 1 FROM tool_connections WHERE slug=$1)", slug
        ):
            return slug
    raise ValueError("No free tool connection name is available.")


async def _clear_reviews(work: TenantWork, ids: list[UUID]) -> None:
    await work.connection.execute(
        """WITH cleared AS (
             UPDATE tools SET reviewed_definition=NULL WHERE id=ANY($1::uuid[])
           )
           UPDATE tool_grants SET review_state='current' WHERE tool_id=ANY($1::uuid[])""",
        ids,
    )


def _server_hint(annotations: dict[str, object] | None) -> str:
    # Only these hints affect how a trusted tool is treated. Never expose arbitrary metadata.
    if annotations and annotations.get("destructiveHint") is True:
        return "destructive"
    if annotations and annotations.get("readOnlyHint") is True:
        return "read_only"
    return "unspecified"


def _equivalent(snapshot: dict[str, object], tool: ListedTool) -> bool:
    schema = snapshot.get("inputSchema")
    title = snapshot.get("title") or ""
    # Older pending reviews lack the accepted hints. Never infer them from the new listing.
    return (
        snapshot.get("serverHint") == _server_hint(tool.annotations)
        and isinstance(title, str)
        and title.strip() == (tool.title or "").strip()
        and snapshot.get("description") == tool.description
        and isinstance(schema, str)
        and json.dumps(json.loads(schema), sort_keys=True)
        == json.dumps(tool.input_schema, sort_keys=True)
    )


def _definition(tool: ListedTool) -> str:
    return json.dumps(
        [tool.name, tool.title, tool.description, tool.input_schema, tool.annotations],
        sort_keys=True,
        separators=(",", ":"),
    )


def _connection_view(row: asyncpg.Record, sign_in: str | None = None) -> dict[str, object]:
    item = dict(row)
    oauth = item["oauth"]
    if isinstance(oauth, str):
        oauth = json.loads(oauth)
    return {
        "id": item["id"],
        "name": item["name"],
        "slug": item["slug"],
        "url": item["url"],
        "authKind": item["auth_kind"],
        "trust": item["trust"],
        "protocolMode": item["protocol_mode"],
        "status": item["status"],
        "negotiatedProtocol": item["negotiated_protocol"],
        "lastListedAt": item["last_listed_at"],
        "lastError": item["last_error"],
        "signInScope": item["credential_scope"],
        "catalogEntryId": item.get("catalog_entry_id"),
        "kind": item.get("kind") or "mcp",
        "signIn": (
            None if item["auth_kind"] not in {"oauth", "header"} else sign_in or "needs_sign_in"
        ),
        "issuer": oauth.get("issuer") if isinstance(oauth, dict) else None,
    }


def _tool_view(row: asyncpg.Record, connection_id: UUID, label: str) -> dict[str, object]:
    item = dict(row)
    return {
        "id": item["id"],
        "connectionId": connection_id,
        "name": item["name"],
        "modelName": label,
        "title": item["title"],
        "description": item["description"],
        "sensitivity": item["sensitivity"],
        "state": item["state"],
        "lastSeenAt": item["last_seen_at"],
        "inputSchema": item["input_schema"],
        "definitionHash": item["definition_hash"],
        "serverHint": _server_hint(json.loads(item["annotations"] or "{}")),
        "needsReview": item["reviewed_definition"] is not None,
        "reviewed": accepted_definition(item["reviewed_definition"]),
    }


def _json_text(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))


def _policy_int(policy: Policy, name: str) -> int:
    value = policy.values[name]
    return 2_147_483_647 if value == "No limit" else int(value)


def _token_expiry(tokens: dict[str, object]) -> datetime | None:
    value = tokens.get("expires_at")
    if value is None:
        seconds = tokens.get("expires_in")
        if seconds is None:
            return None
        if (
            not isinstance(seconds, (int, float))
            or isinstance(seconds, bool)
            or seconds <= 0
            or seconds > MAX_TOKEN_LIFETIME_SECONDS
        ):
            raise ValueError("The sign-in tokens have an invalid lifetime.")
        return datetime.now(UTC) + timedelta(seconds=float(seconds))
    if not isinstance(value, str):
        raise TypeError("The sign-in tokens have an invalid expiration.")
    try:
        expires_at = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("The sign-in tokens have an invalid expiration.") from None
    if expires_at.tzinfo is None:
        raise ValueError("The sign-in tokens have an invalid expiration.")
    return expires_at


_PROTOCOL_MODES = frozenset({"automatic", "stateless_only", "session_only"})


def protocol_mode_of(row: asyncpg.Record) -> ProtocolMode:
    """The connection's protocol setting; a row that does not carry it is automatic."""
    value = row.get("protocol_mode")
    return cast(ProtocolMode, value) if value in _PROTOCOL_MODES else "automatic"


def transport_of(row: asyncpg.Record) -> ToolTransport:
    return "sse" if row.get("transport") == "sse" else "streamable_http"


class KeptToolTokens:
    """One OAuth credential's tokens as a use of a tool connection keeps them.

    The first read is the copy revealed when the use was authorized, so a use whose tokens work
    costs nothing more. A later read (another use may have renewed them while this one waited) and
    a write each run in a tenant scope of their own and hold none across the network. A write
    stores only while the credential still names the secret this use read, as the renewal worker
    does, so a sign-out or a newer sign-in is never overwritten. Every token handed out is
    remembered, so the caller can scrub it from what the tool server answered."""

    def __init__(
        self,
        connections: McpConnections,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        credential_id: UUID,
        secret_id: UUID,
        audience: UUID,
        text: str,
        *,
        issuer: str,
        client_id: str,
        client_secret: str | None,
    ) -> None:
        self._connections = connections
        self._space = space
        self._user = user
        self._connection_id = connection_id
        self._credential_id = credential_id
        self._secret_id: UUID | None = secret_id
        self._audience = audience
        self._first: str | None = text
        self.seen: list[str] = []
        self._remember(text)
        if client_secret:
            self.seen.append(client_secret)
        self.sign_in = ToolSignIn(
            self.read,
            self.write,
            issuer=issuer,
            client_id=client_id,
            client_secret=client_secret,
        )

    def __repr__(self) -> str:
        return "KeptToolTokens"

    async def read(self) -> str | None:
        if self._first is not None:
            text, self._first = self._first, None
            return text
        connections = self._connections
        context = TenantContext(self._space, self._user)
        async with TenantScope(connections._pool.raw_pool, context).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT secret_id FROM tool_connection_credentials
                    WHERE id=$1 AND tool_connection_id=$2 AND audience_user_id=$3
                      AND status='active'""",
                self._credential_id,
                self._connection_id,
                self._audience,
            )
            if row is None:
                self._secret_id = None
                return None
            text = await connections._vault.reveal(
                work, self._space, row["secret_id"], "oauth_tokens", audience=self._audience
            )
        self._secret_id = cast(UUID, row["secret_id"])
        self._remember(text)
        return text

    async def write(self, text: str, runs_out_at: datetime | None) -> None:
        self._remember(text)
        tokens = json.loads(text)
        if self._secret_id is None or not isinstance(tokens, dict):
            return
        self._secret_id = await self._connections._rotate(
            self._space,
            self._user,
            self._connection_id,
            self._credential_id,
            self._secret_id,
            self._audience,
            tokens,
        )

    async def needs_reconnect(self) -> None:
        """The sign-in service refused the refresh token: the person must sign in again."""
        if self._secret_id is not None:
            await self._connections.mark_oauth_needs_reconnect(
                self._space,
                self._user,
                self._connection_id,
                self._credential_id,
                self._secret_id,
                self._audience,
            )

    def _remember(self, text: str) -> None:
        try:
            tokens = json.loads(text)
        except json.JSONDecodeError:
            return
        if isinstance(tokens, dict):
            self.seen.extend(
                value
                for name, value in tokens.items()
                if "token" in name and isinstance(value, str) and value
            )
