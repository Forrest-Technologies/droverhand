"""HTTP contracts for server-side MCP tool connections and OAuth callbacks."""

from __future__ import annotations

import hashlib
import ipaddress
import secrets
import time
from dataclasses import dataclass
from typing import Literal, cast
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import RedirectResponse

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.mcp.oauth import (
    OAuthMetadata,
    RedirectRefusedError,
    begin_oauth,
    discover_tool_sign_in,
    exchange_code,
    register_client,
)
from drover.mcp.service import ConnectionBody, McpConnections, McpRefresh, OAuthAttempt
from drover.mcp.tool_catalog import ToolServerCatalog, entry_by_id
from drover.openapi_tools.parser import DocumentProblem
from drover.policy import Policy
from drover.vault import Vault

# Some sign-in services register only approved web addresses and the loopback address of RFC 8252.
# Nothing of DroverHand's listens here: the browser stops at this address with the code in it, and
# the person pastes that address back. The proof key stays on this server, so a local listener that
# reads the code cannot exchange it.
_LOOPBACK_REDIRECT = "http://127.0.0.1:41765/oauth/mcp/callback"


class UpdateConnection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    trust: str | None = None
    protocolMode: str | None = None


class ReplaceHeader(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    headerName: str | None = None
    headerValue: str | None = None


class ReviewTool(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    definitionHash: str


class ReviewVersion(ReviewTool):
    toolId: str


class ReviewTools(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    tools: list[ReviewVersion] = Field(min_length=1)


class ConnectCatalog(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    headerValue: str | None = Field(default=None, repr=False)


class PreviewApiDocument(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    url: str | None = None
    document: str | None = None


class CreateApiDocument(PreviewApiDocument):
    name: str
    baseUrl: str
    operations: list[dict[str, object]]
    headerName: str | None = None
    headerValue: str | None = Field(default=None, repr=False)


class UpdateApiOperations(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    operations: list[dict[str, object]]


class BeginSignIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    returnTo: str | None = None


class FinishSignIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    ticket: str | None = Field(default=None, repr=False)
    address: str | None = Field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class _Pending:
    space: UUID
    user: UUID
    connection: UUID
    audience: UUID
    attempt: OAuthAttempt
    metadata: OAuthMetadata
    client_id: str
    client_secret: str | None
    verifier: str
    expires: float
    app_return: str | None
    web_path: str
    resource: str
    scope: str
    redirect_uri: str


def mcp_routes(
    auth: Authentication,
    pool: DatabasePool,
    vault: Vault,
    policy: Policy,
    *,
    public_base_url: str | None = None,
) -> APIRouter:
    root, router = APIRouter(), APIRouter(prefix="/api/spaces/{space_id}/tool-connections")
    from drover.openapi_tools.service import OpenApiConnections

    service = McpConnections(pool, vault, policy)
    catalog = ToolServerCatalog(pool, service, policy)
    openapi = OpenApiConnections(pool, vault, policy)
    catalog_router = APIRouter(prefix="/api/spaces/{space_id}/tool-catalog")
    public_origin = _public_origin(public_base_url)
    pending: dict[str, _Pending] = {}
    tickets: dict[str, tuple[_Pending, str, str | None, str | None, str | None]] = {}
    by_account: dict[tuple[UUID, UUID], str] = {}

    async def purge_expired() -> None:
        now = time.monotonic()
        expired = [state for state, flow in pending.items() if flow.expires < now]
        for state in expired:
            flow = pending.pop(state)
            by_account.pop((flow.user, flow.connection), None)
            await service.discard_oauth_flow(flow.space, flow.user, flow.connection, state)
        for ticket, arrived in list(tickets.items()):
            if arrived[0].expires < now:
                tickets.pop(ticket, None)
                flow, state_hash = arrived[0], arrived[1]
                await service.discard_oauth_flow(flow.space, flow.user, flow.connection, state_hash)

    async def member(request: Request, space_id: UUID) -> tuple[UUID, str]:
        identity, role = await auth.require_member(request, space_id)
        return identity.user_id, role

    async def access(request: Request, space_id: UUID, *, admin: bool = False) -> UUID:
        user, role = await member(request, space_id)
        if admin and role not in ("owner", "admin"):
            raise Problem(403)
        return user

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
        user = await access(request, space_id, admin=True)
        try:
            if (body.authKind or "none").strip().lower() == "oauth" and public_origin is None:
                raise ValueError(
                    "Signing in to a tool server needs this server's public address. "
                    "Set DROVER_PUBLIC_URL to the address people open DroverHand at."
                )
            result = await service.create(space_id, user, body)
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
        user = await access(request, space_id, admin=True)
        try:
            trust = _choice(body.trust, {"trusted", "untrusted"})
            protocol_mode = _choice(
                body.protocolMode, {"automatic", "stateless_only", "session_only"}
            )
            return await service.update(
                space_id,
                user,
                connection_id,
                trust=cast("Literal['trusted', 'untrusted'] | None", trust),
                protocol_mode=cast(
                    "Literal['automatic', 'stateless_only', 'session_only'] | None",
                    protocol_mode,
                ),
            )
        except LookupError as failure:
            raise Problem(404) from failure
        except ValueError as failure:
            raise Problem(400, str(failure)) from failure

    @router.put("/{connection_id}/header")
    async def replace_header(
        request: Request, space_id: UUID, connection_id: UUID, body: ReplaceHeader
    ) -> dict[str, object]:
        try:
            return await service.replace_header(
                space_id,
                await access(request, space_id),
                connection_id,
                body.headerName,
                body.headerValue,
            )
        except LookupError as failure:
            raise Problem(404) from failure
        except PermissionError as failure:
            raise Problem(403, str(failure)) from failure
        except ValueError as failure:
            raise Problem(400, str(failure)) from failure

    @router.post("/{connection_id}/tools/review", status_code=204)
    async def confirm_reviews(
        request: Request, space_id: UUID, connection_id: UUID, body: ReviewTools
    ) -> None:
        user = await access(request, space_id, admin=True)
        try:
            versions = {UUID(item.toolId): item.definitionHash for item in body.tools}
        except ValueError as failure:
            raise Problem(400, "Invalid tool identifier.") from failure
        if len(versions) != len(body.tools):
            raise Problem(400, "Each tool must appear once.")
        try:
            await service.confirm_reviews(space_id, user, connection_id, versions)
        except FileExistsError as failure:
            raise Problem(409, "The tools changed. Review the latest versions.") from failure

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
        try:
            user, role = await member(request, space_id)
            status = await service.sign_in_status(space_id, user, connection_id)
            if status is None:
                raise Problem(404)
            if status[0] == "space" and role not in ("owner", "admin"):
                raise Problem(403)
            if not await service.sign_out(space_id, user, connection_id):
                raise Problem(404)
        except PermissionError as failure:
            raise Problem(403) from failure

    @router.post("/{connection_id}/sign-in")
    async def begin_sign_in(
        request: Request,
        space_id: UUID,
        connection_id: UUID,
        body: BeginSignIn | None = None,
    ) -> dict[str, object]:
        await purge_expired()
        user, role = await member(request, space_id)
        try:
            attempt_context = await service.oauth_configuration(space_id, user, connection_id)
            config, audience = attempt_context.config, attempt_context.audience
            if audience.int == 0 and role not in ("owner", "admin"):
                raise Problem(403)
            if public_origin is None:
                return _sign_in_failure("A public server URL is required.")
            destination = _read_return(None if body is None else body.returnTo)
            if destination is None:
                return _sign_in_failure(
                    "This server does not know where the sign-in should return to."
                )
            status = await service.sign_in_status(space_id, user, connection_id)
            if status is not None and status[1] == "signed_in":
                return {"step": "connected", "authorizationUrl": None, "problem": None}
            marker_hash = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
            attempt_context = await service.put_oauth_flow(
                space_id, user, connection_id, marker_hash, attempt_context
            )
            account = (user, connection_id)
            if (earlier := by_account.pop(account, None)) is not None:
                pending.pop(earlier, None)
            pinned = config.get("issuer")
            found = await discover_tool_sign_in(
                str(config["resource"]),
                pinned_issuer=pinned if isinstance(pinned, str) and pinned else None,
                allow_private_network=await service.private_allowed(space_id, user),
            )
            metadata = found.metadata
            redirect_uri = f"{public_origin}/oauth/mcp/callback"
            client_id, client_secret = config.get("clientId"), None
            if config.get("redirectUri") == _LOOPBACK_REDIRECT:
                redirect_uri = _LOOPBACK_REDIRECT
            if not isinstance(client_id, str) or not client_id:
                private = await service.private_allowed(space_id, user)
                try:
                    client_id, client_secret = await _name_client(
                        metadata,
                        public_origin=public_origin,
                        redirect_uri=redirect_uri,
                        allow_private_network=private,
                    )
                except RedirectRefusedError:
                    redirect_uri = _LOOPBACK_REDIRECT
                    registered = await register_client(
                        metadata, redirect_uri=redirect_uri, allow_private_network=private
                    )
                    client_id, client_secret = registered.client_id, registered.client_secret
                    config["redirectUri"] = redirect_uri
                config.update(
                    {
                        "clientId": client_id,
                        "issuer": metadata.issuer,
                        "resourceIndicator": found.resource,
                        "scope": found.scope,
                    }
                )
                attempt_context = await service.store_oauth_client(
                    space_id,
                    user,
                    connection_id,
                    config,
                    client_secret,
                    attempt_context,
                    marker_hash,
                )
            else:
                if isinstance(config.get("clientSecretId"), str):
                    client_secret = await service.reveal_oauth_sign_in_client_secret(
                        space_id,
                        user,
                        connection_id,
                        UUID(str(config["clientSecretId"])),
                        attempt_context,
                        marker_hash,
                    )
                if (
                    config.get("resourceIndicator") != found.resource
                    or config.get("scope") != found.scope
                ):
                    config.update({"resourceIndicator": found.resource, "scope": found.scope})
                    attempt_context = await service.store_oauth_client(
                        space_id,
                        user,
                        connection_id,
                        config,
                        None,
                        attempt_context,
                        marker_hash,
                    )
            if not isinstance(client_id, str) or not client_id:
                raise ValueError("The sign-in service did not name this server.")
            attempt = begin_oauth(
                metadata,
                client_id=client_id,
                redirect_uri=redirect_uri,
                scope=found.scope,
                resource=found.resource,
            )
            state_hash = hashlib.sha256(attempt.state.encode()).hexdigest()
            attempt_context = await service.replace_oauth_flow(
                space_id,
                user,
                connection_id,
                marker_hash,
                state_hash,
                attempt_context,
            )
            by_account[account] = state_hash
            pending[state_hash] = _Pending(
                space_id,
                user,
                connection_id,
                audience,
                attempt_context,
                metadata,
                client_id,
                client_secret,
                attempt.verifier,
                time.monotonic() + 600,
                destination[0],
                destination[1],
                found.resource,
                found.scope,
                redirect_uri,
            )
            return {
                "step": "paste" if redirect_uri == _LOOPBACK_REDIRECT else "redirect",
                "authorizationUrl": attempt.authorization_url,
                "problem": None,
            }
        except LookupError as failure:
            raise Problem(404) from failure
        except PermissionError as failure:
            raise Problem(403) from failure
        except Problem:
            raise
        except RedirectRefusedError:
            return _sign_in_failure(
                "The sign-in service has not approved this server's return address. "
                "Ask the service to approve it, or use a registered client."
            )
        except (ValueError, TypeError, OSError):
            return _sign_in_failure("The sign-in could not be started safely.")

    @root.get("/oauth/mcp/callback")
    async def oauth_callback(
        request: Request,
        state: str = "",
        code: str | None = None,
        iss: str | None = None,
        error: str | None = None,
    ) -> Response:
        await purge_expired()
        issuer = iss
        state_hash = hashlib.sha256(state.encode()).hexdigest()
        flow = pending.get(state_hash)
        if flow is not None and flow.app_return is not None and flow.expires >= time.monotonic():
            pending.pop(state_hash, None)
            by_account.pop((flow.user, flow.connection), None)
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
        if flow is None:
            found = await service.resolve_oauth_flow(identity.user_id, state_hash)
            if found is None or found[1] != identity.user_id:
                return RedirectResponse("/?tool-sign-in=failed", status_code=302)
            space_id, user_id, connection_id = found
            await service.discard_oauth_flow(space_id, user_id, connection_id, state_hash)
            return RedirectResponse(
                f"/?tool-sign-in=failed&space={space_id}&connection={connection_id}",
                status_code=302,
            )
        if flow.user != identity.user_id:
            return RedirectResponse("/?tool-sign-in=failed", status_code=302)
        pending.pop(state_hash, None)
        by_account.pop((flow.user, flow.connection), None)
        connected = await complete(flow, state_hash, code, issuer, error)
        return RedirectResponse(
            f"{flow.web_path}?tool-sign-in={'connected' if connected else 'failed'}"
            f"&space={flow.space}&connection={flow.connection}",
            status_code=302,
        )

    @root.post("/api/tool-sign-ins/finish")
    async def finish_sign_in(request: Request, body: FinishSignIn) -> dict[str, object]:
        await purge_expired()
        identity = await auth.require(request)
        if (body.ticket is None) == (body.address is None):
            raise Problem(400, "Send a ticket or the address the browser ended on.")
        if body.address is not None:
            arrived = pasted(body.address, identity.user_id)
        else:
            ticket = body.ticket or ""
            arrived = (
                tickets.pop(hashlib.sha256(ticket.encode()).hexdigest(), None)
                if ticket.isascii() and len(ticket) <= 4096
                else None
            )
        if arrived is None:
            return {"connected": False, "spaceId": None, "connectionId": None}
        flow, state_hash, code, issuer, error = arrived
        by_account.pop((flow.user, flow.connection), None)
        if flow.user != identity.user_id:
            await service.take_oauth_flow(flow.space, flow.user, flow.connection, state_hash)
            return {"connected": False, "spaceId": None, "connectionId": None}
        connected = await complete(flow, state_hash, code, issuer, error)
        return {"connected": connected, "spaceId": flow.space, "connectionId": flow.connection}

    def pasted(
        address: str, user: UUID
    ) -> tuple[_Pending, str, str | None, str | None, str | None] | None:
        returned = _read_pasted(address)
        if returned is None:
            return None
        state_hash = hashlib.sha256(returned["state"].encode()).hexdigest()
        flow = pending.get(state_hash)
        if flow is None or flow.user != user or flow.redirect_uri != _LOOPBACK_REDIRECT:
            return None
        del pending[state_hash]
        return flow, state_hash, returned.get("code"), returned.get("iss"), returned.get("error")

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
            or not await service.validate_oauth_attempt(
                flow.space,
                flow.user,
                flow.connection,
                state_hash,
                flow.attempt,
            )
        ):
            return False
        try:
            tokens = await exchange_code(
                flow.metadata,
                client_id=flow.client_id,
                client_secret=flow.client_secret,
                redirect_uri=flow.redirect_uri,
                code=code,
                verifier=flow.verifier,
                allow_private_network=await service.private_allowed(flow.space, flow.user),
                resource=flow.resource,
            )
            stored = await service.store_oauth_tokens(
                flow.space,
                flow.user,
                flow.connection,
                flow.audience,
                tokens,
                state_hash=state_hash,
                attempt=flow.attempt,
            )
            if not stored:
                return False
            await service.refresh(flow.space, flow.user, flow.connection)
            return True
        except (ValueError, TypeError, OSError):
            return False

    @root.get("/oauth/client.json")
    async def oauth_client_document() -> dict[str, object]:
        if public_origin is None or not _public_client_document_allowed(public_origin):
            raise Problem(404)
        return {
            "client_id": f"{public_origin}/oauth/client.json",
            "client_name": "DroverHand",
            "redirect_uris": [f"{public_origin}/oauth/mcp/callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }

    @catalog_router.get("")
    async def list_catalog(
        request: Request, space_id: UUID, q: str | None = None
    ) -> list[dict[str, object]]:
        try:
            return await catalog.list_entries(space_id, await access(request, space_id), q)
        except ValueError as failure:
            raise Problem(400, str(failure)) from failure

    @catalog_router.post("/{entry_id}/connect", status_code=201)
    async def connect_catalog(
        request: Request,
        response: Response,
        space_id: UUID,
        entry_id: str,
        body: ConnectCatalog | None = None,
    ) -> dict[str, object]:
        user = await access(request, space_id, admin=True)
        try:
            entry = entry_by_id(policy, entry_id)
            if entry is not None and entry.auth == "oauth" and public_origin is None:
                raise ValueError(
                    "Signing in to a tool server needs this server's public address. "
                    "Set DROVER_PUBLIC_URL to the address people open DroverHand at."
                )
            result = await catalog.connect(
                space_id,
                user,
                entry_id,
                header_value=None if body is None else body.headerValue,
            )
        except LookupError as failure:
            raise Problem(404, str(failure)) from failure
        except ValueError as failure:
            raise Problem(400, str(failure)) from failure
        response.headers["location"] = (
            f"/api/spaces/{space_id}/tool-connections/{result.connection['id']}/tools"
        )
        return _refresh_view(result)

    @router.post("/api-documents/preview")
    async def preview_api_document(
        request: Request, space_id: UUID, body: PreviewApiDocument
    ) -> dict[str, object]:
        user = await access(request, space_id, admin=True)
        try:
            return await openapi.preview(space_id, user, url=body.url, document=body.document)
        except DocumentProblem as failure:
            raise Problem(400, str(failure)) from failure

    @router.post("/api-documents", status_code=201)
    async def create_api_document(
        request: Request, response: Response, space_id: UUID, body: CreateApiDocument
    ) -> dict[str, object]:
        user = await access(request, space_id, admin=True)
        try:
            result = await openapi.create(
                space_id,
                user,
                name=body.name,
                base_url=body.baseUrl,
                url=body.url,
                document=body.document,
                operations=body.operations,
                header_name=body.headerName,
                header_value=body.headerValue,
            )
        except (DocumentProblem, ValueError) as failure:
            raise Problem(400, str(failure)) from failure
        response.headers["location"] = (
            f"/api/spaces/{space_id}/tool-connections/{result.connection['id']}/tools"
        )
        return _refresh_view(result)

    @router.get("/{connection_id}/operations")
    async def list_api_operations(
        request: Request, space_id: UUID, connection_id: UUID
    ) -> dict[str, object]:
        try:
            return await openapi.operations(
                space_id, await access(request, space_id), connection_id
            )
        except LookupError as failure:
            raise Problem(404) from failure
        except DocumentProblem as failure:
            raise Problem(400, str(failure)) from failure

    @router.put("/{connection_id}/operations")
    async def update_api_operations(
        request: Request, space_id: UUID, connection_id: UUID, body: UpdateApiOperations
    ) -> dict[str, object]:
        user = await access(request, space_id, admin=True)
        try:
            return _refresh_view(
                await openapi.update_operations(space_id, user, connection_id, body.operations)
            )
        except LookupError as failure:
            raise Problem(404) from failure
        except (DocumentProblem, ValueError) as failure:
            raise Problem(400, str(failure)) from failure

    root.include_router(router)
    root.include_router(catalog_router)
    return root


async def _name_client(
    metadata: OAuthMetadata,
    *,
    public_origin: str,
    redirect_uri: str,
    allow_private_network: bool,
) -> tuple[str, str | None]:
    document = f"{public_origin}/oauth/client.json"
    if metadata.client_documents and _public_client_document_allowed(public_origin):
        return document, None
    registered = await register_client(
        metadata,
        redirect_uri=redirect_uri,
        allow_private_network=allow_private_network,
    )
    return registered.client_id, registered.client_secret


def _sign_in_failure(problem: str) -> dict[str, object]:
    return {"step": "failed", "authorizationUrl": None, "problem": problem}


def _choice(value: str | None, choices: set[str]) -> str | None:
    if value is None or not value.strip():
        return None
    selected = value.strip().lower()
    if selected not in choices:
        raise ValueError("One of the connection's settings has a value this server does not know.")
    return selected


def _public_origin(value: str | None) -> str | None:
    if value is None:
        return None
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def _public_client_document_allowed(origin: str) -> bool:
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or parsed.hostname is None or parsed.hostname == "localhost":
        return False
    try:
        return not ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        return True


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


def _read_pasted(address: str) -> dict[str, str] | None:
    """What a sign-in service put in the loopback address, or None for any other address."""
    base, _, query = address.strip().partition("?")
    if len(address) > 16 * 1024 or base != _LOOPBACK_REDIRECT:
        return None
    try:
        fields = parse_qs(query.partition("#")[0], max_num_fields=20)
    except ValueError:
        return None
    if any(len(values) != 1 for values in fields.values()) or "state" not in fields:
        return None
    return {name: values[0] for name, values in fields.items()}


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
