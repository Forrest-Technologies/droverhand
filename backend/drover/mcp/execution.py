"""Fail-closed MCP execution for an already-recorded worker tool call."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import cast
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantWork
from drover.mcp.client import McpClient, McpEndpoint, McpError, McpFailure, ToolSignIn
from drover.mcp.service import KeptToolTokens, McpConnections, protocol_mode_of, transport_of
from drover.mcp.source import tool_sessions
from drover.policy import Policy
from drover.threads.handoff import dotnet_json
from drover.vault import Vault

_MAX_ARGUMENT_BYTES = 64 * 1024
MAX_TOOL_RESULT_CHARACTERS = 100_000
"""RunOptions.MaxToolResultCharacters: the most of a tool server's result a model is sent."""
_REDACTED = "[redacted]"
_SHARED = UUID(int=0)


class McpAuthorizationError(RuntimeError):
    """The current worker call is no longer authorized to reach an MCP server."""


@dataclass(frozen=True, slots=True)
class McpRunContext:
    run_id: UUID
    bot_id: UUID
    thread_id: UUID
    space_id: UUID
    user_id: UUID
    lease_owner: str
    attempt: int


@dataclass(frozen=True, slots=True)
class McpCallStamp:
    tool_call_id: UUID
    tool_id: UUID
    tool_name: str
    definition_hash: str
    arguments: dict[str, object] = field(repr=False)
    approved: bool = False


@dataclass(frozen=True, slots=True)
class PreparedMcpInvocation:
    tool_call_id: UUID
    tool_name: str
    endpoint: McpEndpoint = field(repr=False)
    arguments: dict[str, object] = field(repr=False)
    secrets: tuple[str, ...] = field(repr=False)
    taints_run: bool
    tokens: KeptToolTokens | None = field(default=None, repr=False)
    """The sign-in's tokens when the call may renew them, and every token they handed out."""
    openapi: bool = False
    method: str = "GET"
    path: str = "/"


@dataclass(frozen=True, slots=True)
class McpInvocationResult:
    result: object
    """What the model, the call's row and its event are given (McpToolSource.ToJson, scrubbed and
    cut as RunGovernor does): the structured content, else the text blocks joined."""
    is_error: bool
    taints_run: bool


class GovernedMcp:
    """Resolve authority in a tenant transaction, then invoke outside that transaction."""

    def __init__(self, vault: Vault, policy: Policy, pool: DatabasePool | None = None) -> None:
        self._vault = vault
        self._policy = policy
        self._pool = pool
        self._connections = McpConnections(pool, vault, policy) if pool is not None else None

    async def prepare(
        self,
        work: TenantWork,
        context: McpRunContext,
        stamp: McpCallStamp,
    ) -> PreparedMcpInvocation:
        if not self._policy.enabled("AllowToolConnections"):
            raise McpAuthorizationError("This tool call is no longer authorized.")
        arguments = _encode_arguments(stamp.arguments)
        bound_arguments = cast(dict[str, object], json.loads(arguments))
        row = await work.connection.fetchrow(
            """SELECT t.name,t.definition_hash,t.state,t.reviewed_definition,
                      c.id AS connection_id,c.url,c.auth_kind,c.credential_scope,
                      c.status,c.trust,c.protocol_mode,c.transport,c.oauth,c.kind,
                      g.effect,r.requires_call_approval,tc.status AS call_status,
                      tc.approval_request_id,tc.decided_at,tc.decided_by_user_id,s.settings,
                      NOT EXISTS (
                        SELECT 1 FROM tool_grants review
                        JOIN bot_ancestors ancestor ON ancestor.ancestor_bot_id=review.bot_id
                         AND ancestor.space_id=review.space_id
                        WHERE ancestor.descendant_bot_id=$2 AND review.tool_id=t.id
                          AND review.review_state<>'current') AS reviewed
                 FROM tool_calls tc
                 JOIN runs r ON r.id=tc.run_id AND r.space_id=tc.space_id
                 JOIN runs root ON root.id=r.root_run_id AND root.space_id=r.space_id
                  AND root.cancel_requested_at IS NULL AND root.status IN ('running','waiting')
                 JOIN threads h ON h.id=r.thread_id AND h.bot_id=r.bot_id
                 JOIN bots b ON b.id=r.bot_id AND b.space_id=r.space_id AND b.status='active'
                 JOIN memberships m ON m.space_id=r.space_id AND m.user_id=r.principal_user_id
                 JOIN spaces s ON s.id=r.space_id
                 JOIN tools t ON t.id=tc.tool_id AND t.space_id=tc.space_id
                 JOIN tool_connections c ON c.id=t.tool_connection_id AND c.space_id=t.space_id
                 JOIN effective_grants($2) g ON g.tool_id=t.id
                WHERE tc.id=$1 AND tc.run_id=$3 AND tc.thread_id=$4
                  AND tc.tool_id=$5 AND t.name=$6 AND tc.tool_definition_hash=$7
                  AND tc.arguments=$8::jsonb AND tc.audience_user_id=h.audience_user_id
                  AND t.source_kind IN ('mcp', 'openapi')
                  AND r.bot_id=$2 AND r.space_id=$9 AND r.principal_user_id=$10
                  AND r.status='running' AND r.lease_owner=$11 AND r.attempt=$12
                  AND r.lease_expires_at>clock_timestamp() AND r.cancel_requested_at IS NULL
                -- The governor's transaction holds the root and the run already, locked in
                -- that order before the call (Governor.grants: Claim.lock), as a decision
                -- and a cancel take them: this waits on no lock in another order.
                FOR UPDATE OF root,r,tc""",
            stamp.tool_call_id,
            context.bot_id,
            context.run_id,
            context.thread_id,
            stamp.tool_id,
            stamp.tool_name,
            stamp.definition_hash,
            arguments,
            context.space_id,
            context.user_id,
            context.lease_owner,
            context.attempt,
        )
        if row is None or not _authorized(row, stamp):
            raise McpAuthorizationError("This tool call is no longer authorized.")
        endpoint, secrets, tokens = await self._resolve(work, context, row)
        method, path = "GET", "/"
        if row.get("kind") == "openapi":
            method, path = await _openapi_route(
                work, cast(UUID, row["connection_id"]), stamp.tool_name
            )
        return PreparedMcpInvocation(
            stamp.tool_call_id,
            cast(str, row["name"]),
            endpoint,
            bound_arguments,
            secrets,
            row["trust"] == "untrusted",
            tokens,
            row.get("kind") == "openapi",
            method,
            path,
        )

    async def invoke(self, prepared: PreparedMcpInvocation) -> McpInvocationResult:
        tokens = prepared.tokens
        if self._pool is not None:
            # A link this call leaves kept must hear a change made in another process.
            tool_sessions().follow(self._pool.raw_pool)
        if prepared.openapi:
            from drover.openapi_tools.service import call_operation

            try:
                text, failed = await call_operation(
                    base_url=prepared.endpoint.url,
                    method=prepared.method,
                    path=prepared.path,
                    arguments=prepared.arguments,
                    headers=prepared.endpoint.headers,
                    private=prepared.endpoint.allow_private_network,
                    limit=prepared.endpoint.max_response_bytes,
                )
            except (ValueError, OSError) as failure:
                raise McpError(str(failure)) from failure
            secrets = prepared.secrets
            shown = model_result(_scrub(text, secrets))
            return McpInvocationResult(shown, failed, prepared.taints_run)
        try:
            value = await McpClient(prepared.endpoint).call_tool(
                prepared.tool_name, prepared.arguments
            )
        except McpError as failure:
            if tokens is not None and failure.failure is McpFailure.SIGN_IN_REQUIRED:
                # The refresh token was refused: the person signs in again (RunGovernor).
                await tokens.needs_reconnect()
            raise
        if not isinstance(value, dict):
            raise TypeError("The tool server returned an invalid result.")
        secrets = prepared.secrets if tokens is None else (*prepared.secrets, *tokens.seen)
        return McpInvocationResult(
            # Up to 8 MB is walked and written out again, which took 0.3 s of the event loop.
            await asyncio.to_thread(_shown, value, secrets),
            value.get("isError") is True,
            prepared.taints_run,
        )

    async def _resolve_endpoint(
        self,
        work: TenantWork,
        context: McpRunContext,
        row: asyncpg.Record,
    ) -> tuple[McpEndpoint, tuple[str, ...]]:
        endpoint, secrets, _ = await self._resolve(work, context, row)
        return endpoint, secrets

    async def _resolve(
        self,
        work: TenantWork,
        context: McpRunContext,
        row: asyncpg.Record,
    ) -> tuple[McpEndpoint, tuple[str, ...], KeptToolTokens | None]:
        """The endpoint a call uses: the connection's credential, kept per credential so no
        session is shared between two, and for a sign-in the tokens the call may renew."""
        item = cast(dict[str, object], row)
        headers: dict[str, str] = {}
        secrets: list[str] = []
        tokens: KeptToolTokens | None = None
        sign_in: ToolSignIn | None = None
        credential_key: UUID | None = None
        auth_kind = cast(str, item["auth_kind"])
        if auth_kind != "none":
            audience = _SHARED if item["credential_scope"] == "space" else context.user_id
            credential = await work.connection.fetchrow(
                """SELECT id,secret_id FROM tool_connection_credentials
                    WHERE tool_connection_id=$1 AND audience_user_id=$2 AND status='active'""",
                item["connection_id"],
                audience,
            )
            if credential is None:
                raise McpAuthorizationError("This tool call is no longer authorized.")
            credential_key = cast(UUID, credential["id"])
            kind = "tool_header" if auth_kind == "header" else "oauth_tokens"
            try:
                secret = await self._vault.reveal(
                    work,
                    context.space_id,
                    credential["secret_id"],
                    kind,
                    audience=audience,
                )
                value = json.loads(secret)
                if not isinstance(value, dict):
                    raise TypeError
                if auth_kind == "header":
                    name, token = value.get("name"), value.get("value")
                    if not _valid_secret_header(name, token):
                        raise ValueError
                    headers[cast(str, name)] = cast(str, token)
                    secrets.append(cast(str, token))
                else:
                    token = value.get("access_token")
                    if (
                        not isinstance(token, str)
                        or not token
                        or len(token) > 32_768
                        or "\r" in token
                        or "\n" in token
                    ):
                        raise ValueError
                    secrets.append(token)
                    if self._connections is not None:
                        tokens = await self._connections.kept_tokens(
                            work,
                            context.space_id,
                            context.user_id,
                            cast(UUID, item["connection_id"]),
                            row.get("oauth"),
                            credential,
                            audience,
                            secret,
                        )
                    if tokens is None:
                        headers["authorization"] = f"Bearer {token}"
                    else:
                        sign_in = tokens.sign_in
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as failure:
                raise McpAuthorizationError("This tool call is no longer authorized.") from failure
        settings = _object(item["settings"])
        allow_private = self._policy.enabled("AllowPrivateAddresses") and (
            settings.get("allow_private_addresses") is not False
        )
        return (
            McpEndpoint(
                cast(UUID, item["connection_id"]),
                cast(str, item["url"]),
                headers,
                allow_private,
                _policy_int(self._policy, "MaxToolResponseBytes"),
                _policy_int(self._policy, "MaxToolsPerConnection"),
                credential_key=credential_key,
                protocol_mode=protocol_mode_of(row),
                transport=transport_of(row),
                sign_in=sign_in,
            ),
            tuple(secrets),
            tokens,
        )


def tool_result(result: dict[str, object]) -> object:
    """A tool server's answer as DroverHand hands it on (McpToolSource.ToJson): its structured
    content when it sent some, otherwise its text blocks joined by a line break, each block of
    another kind named and not shown. The ``isError`` flag travels beside it, never in it."""
    structured = result.get("structuredContent")
    if structured is not None:
        return structured
    blocks = result.get("content")
    if not isinstance(blocks, list):
        return ""
    return "\n".join(
        (text if isinstance(text := block.get("text"), str) else "")
        if block.get("type") == "text"
        else f"[{block.get('type')} content is not shown]"
        for block in blocks
        if isinstance(block, dict)
    )


def _shown(value: dict[str, object], secrets: tuple[str, ...]) -> object:
    return model_result(_scrub(tool_result(value), secrets))


def model_result(result: object) -> object:
    """A result too long for a model, cut to the limit and saying so (RunGovernor.Cut). A text is
    measured as itself, anything else as the JSON text .NET writes for it, in UTF-16 units."""
    limit = MAX_TOOL_RESULT_CHARACTERS
    if isinstance(result, str):
        text = result
    else:
        # The JSON .NET writes is never shorter than Python's ASCII-escaped spelling, and at most
        # six times it (one escaped unit per character): most results are decided without it.
        rough = len(json.dumps(result, separators=(",", ":")))
        if 6 * rough <= limit:
            return result
        text = dotnet_json(result)
    narrow = text.isascii()
    length = len(text) if narrow else len(text.encode("utf-16-le", "surrogatepass")) >> 1
    if length <= limit:
        return result
    if narrow:
        shown = text[:limit]
    else:
        # A pair cut in half is written as the replacement character, as .NET's encoder does.
        units = text.encode("utf-16-le", "surrogatepass")[: 2 * limit]
        shown = units.decode("utf-16-le", "replace")
    return f"{shown}\n[The result was {length} characters long. Only the first {limit} are shown.]"


def _authorized(row: object, stamp: McpCallStamp) -> bool:
    item = cast(dict[str, object], row)
    approved = (
        stamp.approved
        and item["call_status"] == "approved"
        and item["approval_request_id"] is not None
        and item["decided_at"] is not None
        and item["decided_by_user_id"] is not None
    )
    approval_needed = item["effect"] == "ask" or item["requires_call_approval"] is True
    return bool(
        item["name"] == stamp.tool_name
        and item["definition_hash"] == stamp.definition_hash
        and item["state"] == "available"
        and item["status"] == "ready"
        and item["effect"] in {"ask", "allow"}
        and item["reviewed"] is True
        and item["reviewed_definition"] is None
        and (approved if approval_needed or stamp.approved else item["call_status"] == "running")
    )


def _sensitivity(item: dict[str, object]) -> object:
    annotations = _object(item["annotations"])
    if (
        item["trust"] == "trusted"
        and item["reviewed_definition"] is None
        and annotations.get("readOnlyHint") is True
        and annotations.get("destructiveHint") is not True
    ):
        return "read"
    return item["sensitivity"]


def _encode_arguments(arguments: dict[str, object]) -> str:
    try:
        encoded = json.dumps(arguments, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as failure:
        raise McpAuthorizationError("This tool call has invalid arguments.") from failure
    if len(encoded.encode("utf-8")) > _MAX_ARGUMENT_BYTES:
        raise McpAuthorizationError("This tool call has invalid arguments.")
    return encoded


def _valid_secret_header(name: object, value: object) -> bool:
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
    if not isinstance(name, str) or not isinstance(value, str):
        return False
    lowered = name.lower()
    return bool(
        0 < len(name) <= 100
        and re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name)
        and lowered not in reserved
        and not lowered.startswith("x-forwarded-")
        and 0 < len(value) <= 4096
        and "\r" not in value
        and "\n" not in value
    )


def _object(value: object) -> dict[str, object]:
    if isinstance(value, str):
        parsed = json.loads(value)
        return cast(dict[str, object], parsed) if isinstance(parsed, dict) else {}
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _scrub(value: object, secrets: tuple[str, ...]) -> object:
    if isinstance(value, str):
        found = value
        for secret in secrets:
            if secret:
                found = found.replace(secret, _REDACTED)
        return found
    if isinstance(value, list):
        return [_scrub(item, secrets) for item in value]
    if isinstance(value, dict):
        return {
            cast(str, _scrub(str(key), secrets)): _scrub(item, secrets)
            for key, item in value.items()
        }
    return value


def _policy_int(policy: Policy, name: str) -> int:
    value = policy.values[name]
    return 2_147_483_647 if value == "No limit" else int(value)


async def _openapi_route(work: TenantWork, connection_id: UUID, tool_name: str) -> tuple[str, str]:
    from drover.openapi_tools.parser import parse_document

    row = await work.connection.fetchrow(
        "SELECT document,operations FROM tool_connection_documents WHERE tool_connection_id=$1",
        connection_id,
    )
    if row is None:
        raise McpAuthorizationError("This tool call is no longer authorized.")
    parsed = parse_document(row["document"], limit=16 * 1024 * 1024)
    saved = (
        json.loads(row["operations"]) if isinstance(row["operations"], str) else row["operations"]
    )
    keys = {entry.get("key") for entry in saved if isinstance(entry, dict)}
    for item in parsed.operations:
        if item.name == tool_name and item.key in keys:
            return item.method, item.path
    raise McpAuthorizationError("This tool call is no longer authorized.")
