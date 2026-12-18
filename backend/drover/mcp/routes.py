"""HTTP contracts for server-side MCP tool connections and OAuth callbacks."""

from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Literal, cast
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict
from starlette.responses import RedirectResponse

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.mcp.oauth import (
    OAuthMetadata,
    begin_oauth,
    discover_oauth,
    exchange_code,
    register_client,
)
from drover.mcp.service import ConnectionBody, McpConnections, McpRefresh
from drover.policy import Policy
from drover.spaces import require_space
from drover.vault import Vault


class UpdateConnection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    trust: Literal["trusted", "untrusted"] | None = None
    protocolMode: Literal["automatic", "stateless_only", "session_only"] | None = None


class ReplaceHeader(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    headerName: str | None
    headerValue: str | None


class ReviewTool(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    definitionHash: str


class BeginSignIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    returnTo: str | None = None


class FinishSignIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    ticket: str


@dataclass(frozen=True, slots=True)
class _Pending:
    space: UUID
    user: UUID
    connection: UUID
    audience: UUID
    metadata: OAuthMetadata
    client_id: str
    client_secret: str | None
    verifier: str
    expires: float
    app_return: str | None
    web_path: str


def mcp_routes(
    auth: Authentication,
    pool: DatabasePool,
    vault: Vault,
    policy: Policy,
    *,
    public_base_url: str | None = None,
) -> APIRouter:
    root, router = APIRouter(), APIRouter(prefix="/api/spaces/{space_id}/tool-connections")
    service = McpConnections(pool, vault, policy)
    pending: dict[str, _Pending] = {}
    tickets: dict[str, tuple[_Pending, str, str | None, str | None, str | None]] = {}

    async def access(request: Request, space_id: UUID, *, admin: bool = False) -> UUID:
        identity = await auth.require(request)
        role = await require_space(pool, identity, space_id)
        if admin and role not in ("owner", "admin"):
            raise Problem(403)
        return identity.user_id

    @router.get("")
    async def list_connections(request: Request, space_id: UUID) -> list[dict[str, object]]:
        return await service.list_connections(space_id, await access(request, space_id))

    @router.get("/{connection_id}/tools")
    async def list_tools(
        request: Request, space_id: UUID, connection_id: UUID
    ) -> list[dict[str, object]]:
        try:
            return await service.list_tools(
                space_id, await access(request, space_id), connection_id
            )
        except LookupError as failure:
            raise Problem(404) from failure

    @router.post("", status_code=201)
    async def create_connection(
        request: Request, response: Response, space_id: UUID, body: ConnectionBody
    ) -> dict[str, object]:
        try:
            result = await service.create(
                space_id, await access(request, space_id, admin=True), body
            )
        except ValueError as failure:
            raise Problem(400, str(failure)) from failure
        response.headers["location"] = (
            f"/api/spaces/{space_id}/tool-connections/{result.connection['id']}/tools"
        )
        return _refresh_view(result)

    @router.post("/{connection_id}/refresh")
    async def refresh_connection(
        request: Request, space_id: UUID, connection_id: UUID
    ) -> dict[str, object]:
        try:
            return _refresh_view(
                await service.refresh(
                    space_id, await access(request, space_id, admin=True), connection_id
                )
            )
        except LookupError as failure:
            raise Problem(404) from failure

    @router.put("/{connection_id}")
    async def update_connection(
        request: Request, space_id: UUID, connection_id: UUID, body: UpdateConnection
    ) -> dict[str, object]:
        try:
            return await service.update(
                space_id,
                await access(request, space_id, admin=True),
                connection_id,
                trust=body.trust,
                protocol_mode=body.protocolMode,
            )
        except LookupError as failure:
            raise Problem(404) from failure

    @router.put("/{connection_id}/header")
    async def replace_header(
        request: Request, space_id: UUID, connection_id: UUID, body: ReplaceHeader
    ) -> dict[str, object]:
        try:
            return await service.replace_header(
                space_id,
                await access(request, space_id, admin=True),
                connection_id,
                body.headerName,
                body.headerValue,
            )
        except LookupError as failure:
            raise Problem(404) from failure
        except ValueError as failure:
            raise Problem(400, str(failure)) from failure

    @router.post("/{connection_id}/tools/{tool_id}/review")
    async def confirm_review(
        request: Request, space_id: UUID, connection_id: UUID, tool_id: UUID, body: ReviewTool
    ) -> dict[str, object]:
        try:
            return await service.confirm_review(
                space_id,
                await access(request, space_id, admin=True),
                connection_id,
                tool_id,
                body.definitionHash,
            )
        except LookupError as failure:
            raise Problem(404) from failure
        except FileExistsError as failure:
            raise Problem(409, "This tool changed again while you were reading it.") from failure

    @router.delete("/{connection_id}", status_code=204)
    async def remove_connection(request: Request, space_id: UUID, connection_id: UUID) -> None:
        try:
            if not await service.remove(
                space_id, await access(request, space_id, admin=True), connection_id
            ):
                raise Problem(404)
        except ValueError as failure:
            raise Problem(409, str(failure)) from failure

    @router.delete("/{connection_id}/sign-in", status_code=204)
    async def sign_out(request: Request, space_id: UUID, connection_id: UUID) -> None:
        if not await service.sign_out(space_id, await access(request, space_id), connection_id):
            raise Problem(404)

    @router.post("/{connection_id}/sign-in")
    async def begin_sign_in(
        request: Request,
        space_id: UUID,
        connection_id: UUID,
        body: BeginSignIn | None = None,
    ) -> dict[str, object]:
        user = await access(request, space_id)
        if public_base_url is None:
            return _sign_in_failure("A public server URL is required.")
        destination = _read_return(None if body is None else body.returnTo)
        if destination is None:
            return _sign_in_failure("This server does not know where the sign-in should return to.")
        try:
            config, audience = await service.oauth_configuration(space_id, user, connection_id)
            metadata = await discover_oauth(
                str(config.get("issuer") or config["resource"]),
                allow_private_network=await service.private_allowed(space_id, user),
            )
            redirect_uri = f"{public_base_url.rstrip('/')}/oauth/mcp/callback"
            client_id, client_secret = config.get("clientId"), None
            if not isinstance(client_id, str) or not client_id:
                registered = await register_client(
                    metadata,
                    redirect_uri=redirect_uri,
                    allow_private_network=await service.private_allowed(space_id, user),
                )
                client_id, client_secret = registered.client_id, registered.client_secret
                config.update({"clientId": client_id, "issuer": metadata.issuer})
                await service.store_oauth_client(
                    space_id, user, connection_id, config, client_secret
                )
            elif isinstance(config.get("clientSecretId"), str):
                client_secret = await service.reveal_oauth_client_secret(
                    space_id, user, UUID(str(config["clientSecretId"]))
                )
            attempt = begin_oauth(metadata, client_id=client_id, redirect_uri=redirect_uri)
            state_hash = hashlib.sha256(attempt.state.encode()).hexdigest()
            await service.put_oauth_flow(space_id, user, connection_id, state_hash)
            pending[state_hash] = _Pending(
                space_id,
                user,
                connection_id,
                audience,
                metadata,
                client_id,
                client_secret,
                attempt.verifier,
                time.monotonic() + 600,
                destination[0],
                destination[1],
            )
            return {
                "step": "redirect",
                "authorizationUrl": attempt.authorization_url,
                "problem": None,
            }
        except LookupError as failure:
            raise Problem(404) from failure
        except (ValueError, TypeError, OSError):
            return _sign_in_failure("The sign-in could not be started safely.")

    @root.get("/oauth/mcp/callback")
    async def oauth_callback(request: Request) -> Response:
        state, code = request.query_params.get("state") or "", request.query_params.get("code")
        state_hash = hashlib.sha256(state.encode()).hexdigest()
        flow = pending.pop(state_hash, None)
        issuer, error = request.query_params.get("iss"), request.query_params.get("error")
        if flow is not None and flow.app_return is not None and flow.expires >= time.monotonic():
            ticket = secrets.token_urlsafe(32)
            tickets[hashlib.sha256(ticket.encode()).hexdigest()] = (
                flow,
                state_hash,
                code,
                issuer,
                error,
            )
            return RedirectResponse(f"{flow.app_return}?ticket={ticket}", status_code=302)
        identity = await auth.require(request)
        connected = (
            flow is not None
            and flow.user == identity.user_id
            and await complete(flow, state_hash, code, issuer, error)
        )
        web_path = "/" if flow is None else flow.web_path
        return RedirectResponse(
            f"{web_path}?tool-sign-in={'connected' if connected else 'failed'}", status_code=302
        )

    @root.post("/api/tool-sign-ins/finish")
    async def finish_sign_in(request: Request, body: FinishSignIn) -> dict[str, object]:
        identity = await auth.require(request)
        arrived = (
            tickets.pop(hashlib.sha256(body.ticket.encode()).hexdigest(), None)
            if body.ticket.isascii() and len(body.ticket) <= 4096
            else None
        )
        if arrived is None:
            return {"connected": False, "spaceId": None, "connectionId": None}
        flow, state_hash, code, issuer, error = arrived
        if flow.user != identity.user_id:
            await service.take_oauth_flow(flow.space, flow.user, flow.connection, state_hash)
            return {"connected": False, "spaceId": None, "connectionId": None}
        connected = await complete(flow, state_hash, code, issuer, error)
        return {"connected": connected, "spaceId": flow.space, "connectionId": flow.connection}

    async def complete(
        flow: _Pending,
        state_hash: str,
        code: str | None,
        issuer: str | None,
        error: str | None,
    ) -> bool:
        if (
            flow.expires < time.monotonic()
            or error is not None
            or not code
            or issuer not in (None, flow.metadata.issuer)
            or not await service.take_oauth_flow(flow.space, flow.user, flow.connection, state_hash)
        ):
            return False
        try:
            tokens = await exchange_code(
                flow.metadata,
                client_id=flow.client_id,
                client_secret=flow.client_secret,
                redirect_uri=f"{cast(str, public_base_url).rstrip('/')}/oauth/mcp/callback",
                code=code,
                verifier=flow.verifier,
                allow_private_network=await service.private_allowed(flow.space, flow.user),
            )
            await service.store_oauth_tokens(
                flow.space, flow.user, flow.connection, flow.audience, tokens
            )
            await service.refresh(flow.space, flow.user, flow.connection)
            return True
        except (ValueError, TypeError, OSError):
            return False

    @root.get("/oauth/client.json")
    async def oauth_client_document() -> dict[str, object]:
        if public_base_url is None:
            raise Problem(404)
        return {
            "client_id": f"{public_base_url.rstrip('/')}/oauth/client.json",
            "client_name": "DroverHand",
            "redirect_uris": [f"{public_base_url.rstrip('/')}/oauth/mcp/callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }

    root.include_router(router)
    return root


def _sign_in_failure(problem: str) -> dict[str, object]:
    return {"step": "failed", "authorizationUrl": None, "problem": problem}


def _read_return(value: str | None) -> tuple[str | None, str] | None:
    if value is None or value in ("/", "/native/"):
        return (None, value or "/")
    schemes = {
        "com.forresttechnologies.drover.preview",
        "com.forresttechnologies.drover.client",
    }
    if value in schemes:
        return (f"{value}://tool-sign-in", "/")
    parsed = urlsplit(value)
    if (
        parsed.scheme == "http"
        and parsed.hostname == "127.0.0.1"
        and parsed.port is not None
        and parsed.path == ""
        and not parsed.query
        and not parsed.fragment
        and value == f"http://127.0.0.1:{parsed.port}"
    ):
        return (f"{value}/tool-sign-in", "/")
    return None


def _refresh_view(result: McpRefresh) -> dict[str, object]:
    return {
        "connection": result.connection,
        "tools": list(result.tools),
        "problem": result.problem,
        "added": result.added,
        "changed": result.changed,
        "missing": result.missing,
        "grantsForReview": result.grants_for_review,
    }
