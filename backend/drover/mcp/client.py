"""MCP over HTTP: the wire side of one link to a tool server, and the client a caller holds for one use.

A link speaks one of three shapes, chosen when it opens (src/Drover.Adapters.Mcp/McpToolSource.cs):

- stateless, protocol revision 2026-07-28: no handshake and no session. Every request carries its
  revision in ``_meta`` and in the ``MCP-Protocol-Version`` header. Probed with ``server/discover``.
- session-based Streamable HTTP, revision 2025-11-25: the ``initialize`` handshake and usually an
  ``Mcp-Session-Id``.
- the older HTTP with server-sent events (2024-11-05): a GET stream that names where to post, and the
  answers come back on that stream.

The link offers no sampling and no elicitation capability, so a server cannot ask this server's model
or its people anything. Which link a use gets, how long it is kept, and how a sign-in is renewed are
the tool source's (drover/mcp/source.py). A message of an ``McpError`` is this server's own words: it
never repeats what a server or the library said, nor a credential.
"""

from __future__ import annotations

import asyncio
import errno
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Literal, Protocol, Self, TypeVar
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import aiohttp

from drover.providers.transport import OutboundBlockedError, SecureTransport

if TYPE_CHECKING:
    from drover.mcp.source import McpToolSource

_LOG = logging.getLogger(__name__)

STATELESS_REVISION = "2026-07-28"
"""The first protocol revision with no handshake and no session."""
SESSION_REVISION = "2025-11-25"
"""The last revision that still uses the handshake. Asking for it forces the session-based generation."""
SSE_REVISION = "2024-11-05"
"""The revision of the older transport with a GET event stream."""

_PROTOCOL = SESSION_REVISION
MAX_PAGES = 100
_PROTOCOL_MISMATCH = frozenset({-32601, -32602, -32022})
"""Method not found, invalid parameters and unsupported version: what a server answers an initialize
it cannot speak with (the SDK's MethodNotFound and UnsupportedProtocolVersion)."""
_MODERN_ERRORS = frozenset({-32022, -32021})
"""UnsupportedProtocolVersionError and MissingRequiredClientCapabilityError: only a server of the
stateless generation answers with these, so the probe does not fall back on them."""
_LINK_TIMEOUT = 24 * 3600.0
"""Each use bounds itself with its own timeout; a kept link must outlive any one use."""
_CLOSE_TIMEOUT = 5.0
_ERROR_BODY = 64 * 1024
_CLIENT_INFO = {"name": "DroverHand", "version": "0"}
_STATELESS_ONLY = (
    "This server does not speak the stateless protocol, and the connection is set to stateless "
    "only. Set it to automatic to use the server's older protocol."
)

ProtocolMode = Literal["automatic", "stateless_only", "session_only"]
ToolTransport = Literal["streamable_http", "sse"]
LinkKind = Literal["stateless", "session", "sse"]

_T = TypeVar("_T")


class McpFailure(StrEnum):
    """Why a tool server could not be used (src/Drover.Domain/Tools/IToolSource.cs
    ToolSourceFailure)."""

    UNREACHABLE = "unreachable"
    TIMED_OUT = "timed_out"
    UNAUTHORIZED = "unauthorized"
    PROTOCOL_NOT_SUPPORTED = "protocol_not_supported"
    BLOCKED = "blocked"
    SERVER_ERROR = "server_error"
    TOO_LARGE = "too_large"
    SIGN_IN_REQUIRED = "sign_in_required"
    """The server wants a sign-in, and there are no tokens that work and nobody to ask."""


class McpError(RuntimeError):
    """A tool server could not be used. The message is plain words for a person and never repeats
    what the server or the library said, nor a credential."""

    def __init__(
        self,
        message: str,
        failure: McpFailure = McpFailure.SERVER_ERROR,
        *,
        ends_session: bool = False,
    ) -> None:
        super().__init__(message)
        self.failure = failure
        self.ends_session = ends_session
        """The session kept for the credential cannot serve another use (a refused credential, a
        cut stream, a sign-in that ended or a renewal that was not answered)."""


class SessionGone(McpError):
    """The server forgot the session, or closed the connection under it. A kept link is closed;
    a request that only reads is made again on a new one, a tool call never is."""


@dataclass(frozen=True, slots=True)
class SignInPrompt:
    """Where a person must go to approve a sign-in. The address comes from the tool server's side:
    show it, never trust it."""

    authorization_url: str


@dataclass(frozen=True, slots=True)
class SignInAnswer:
    """What a person's browser brought back from the approval page."""

    code: str = field(repr=False)
    state: str | None = field(repr=False)
    issuer: str | None


@dataclass(frozen=True, slots=True, repr=False)
class ToolSignIn:
    """What a source needs to act for somebody who signed in to a tool server (ToolSignIn).

    The tokens are one credential's: the caller reads and writes them through ``read_tokens`` and
    ``write_tokens`` as text only the source understands. ``read_tokens`` is called once when a use
    starts and again whenever the source must see what another use stored. A source sends an access
    token to the tool server's own origin and nowhere else, asks for a sign-in only through
    ``ask_person``, and when that is absent and the tokens no longer work fails with
    ``SIGN_IN_REQUIRED``. ``write_tokens`` is told when the access token runs out, if the server said.
    """

    read_tokens: Callable[[], Awaitable[str | None]]
    write_tokens: Callable[[str, datetime | None], Awaitable[None]]
    redirect_url: str | None = None
    client_name: str = "DroverHand"
    client_id: str | None = None
    """A client id an admin entered. It is used before any other way of naming this server."""
    client_secret: str | None = None
    issuer: str | None = None
    """The sign-in service this connection was set up for: when set, nothing is sent to another."""
    client_document_url: str | None = None
    ask_person: Callable[[SignInPrompt], Awaitable[SignInAnswer]] | None = None
    """Sends a person to approve and waits for their answer. Absent when nobody can be asked."""
    renew_before: datetime | None = None
    """An access token that runs out before this moment is renewed now, although it still works."""

    def __repr__(self) -> str:
        return "ToolSignIn"


@dataclass(frozen=True, slots=True)
class McpEndpoint:
    connection_id: UUID
    url: str
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    allow_private_network: bool = False
    max_response_bytes: int = 8 * 1024 * 1024
    max_tools: int = 500
    timeout_seconds: float = 120
    """How long one use may take (RunOptions.ToolCallTimeout, two minutes)."""
    credential_key: UUID | None = None
    """Names the credential without revealing it: a kept session is per credential, never shared."""
    protocol_mode: ProtocolMode = "automatic"
    transport: ToolTransport = "streamable_http"
    sign_in: ToolSignIn | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class ListedTool:
    name: str
    title: str | None
    description: str
    input_schema: dict[str, object]
    annotations: dict[str, object] | None


@dataclass(frozen=True, slots=True)
class ToolListing:
    """A server's tools and what was negotiated to get them (ToolListing)."""

    tools: list[ListedTool]
    protocol_version: str
    is_stateless: bool
    time_to_live: float | None = None
    """How long, in seconds, the server says the list may be reused, if it says."""


class Authorize(Protocol):
    """Runs one exchange with the Authorization header the use has now, and recovers from a refusal
    (renewing or signing in) before running it again. Supplied by the tool source."""

    async def __call__(self, exchange: Callable[[str | None], Awaitable[_T]]) -> _T: ...


class Answered(Exception):
    """A server answered with a status outside 2xx. Carries only the status, the sign-in challenge
    and a JSON-RPC error code: never the body's text."""

    def __init__(self, status: int, challenge: str | None, code: object) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status
        self.challenge = challenge
        self.code = code


class McpClient:
    """One use of a tool server, as a caller holds it: list or call, then let go. The link behind it
    is kept by the tool source of the running event loop, per connection and credential."""

    def __init__(self, endpoint: McpEndpoint, source: McpToolSource | None = None) -> None:
        self._endpoint = endpoint
        self._source = source
        self.protocol = _PROTOCOL
        self.stateless = False
        self.time_to_live: float | None = None

    async def list_tools(self) -> list[ListedTool]:
        listing = await self._tools().list_tools(self._endpoint)
        self.protocol = listing.protocol_version
        self.stateless = listing.is_stateless
        self.time_to_live = listing.time_to_live
        return listing.tools

    async def call_tool(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
        return await self._tools().call_tool(self._endpoint, name, arguments)

    def _tools(self) -> McpToolSource:
        if self._source is None:
            from drover.mcp.source import tool_sessions

            self._source = tool_sessions()
        return self._source

    async def aclose(self) -> None:
        return None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


class McpLink:
    """One open link to a tool server, made for one endpoint: its address, address rule, protocol
    setting and headers are the ones it was opened with, for as long as it lives."""

    def __init__(self, endpoint: McpEndpoint) -> None:
        parsed = urlsplit(endpoint.url)
        self.endpoint = endpoint
        self._origin = parsed._replace(path="", query="", fragment="").geturl()
        self._path = parsed.path or "/"
        self._transport = SecureTransport(
            self._origin,
            allow_private_network=endpoint.allow_private_network,
            max_json_bytes=min(max(endpoint.max_response_bytes, 1024), 8 * 1024 * 1024),
            timeout_seconds=_LINK_TIMEOUT,
        )
        self.kind: LinkKind = "session"
        self.protocol = _PROTOCOL
        self.session_id: str | None = None
        self.uses = 0
        self.last_used = time.monotonic()
        self.broken = False
        self._next_id = 0
        self._authorization: str | None = None
        self._events: aiohttp.client._RequestContextManager | None = None
        self._post_path: str | None = None
        self._reader: asyncio.Task[None] | None = None
        self._waiting: dict[int, asyncio.Future[tuple[dict[str, Any], int]]] = {}

    def fits(self, endpoint: McpEndpoint) -> bool:
        """Whether a use for this endpoint may be served here. A changed address, address rule or
        protocol setting needs a link of its own; the headers stay those it was opened with."""
        return (
            not self.broken
            and endpoint.url == self.endpoint.url
            and endpoint.allow_private_network == self.endpoint.allow_private_network
            and endpoint.protocol_mode == self.endpoint.protocol_mode
            and endpoint.transport == self.endpoint.transport
        )

    # region Opening

    async def open(self, authorize: Authorize, limit: int, *, legacy: bool = False) -> None:
        """Chooses the generation (McpToolSource.Connect): stateless first unless the setting or an
        earlier probe says otherwise, then the handshake, then the oldest transport."""
        endpoint = self.endpoint
        if endpoint.transport == "sse":
            if not await self._open_events(authorize, limit):
                raise McpError("The tool server does not offer an event stream at this address.")
            return
        absent = False
        if endpoint.protocol_mode != "session_only" and not legacy:
            era = await self._discover(authorize, limit)
            if era == "stateless":
                self.kind = "stateless"
                self.protocol = STATELESS_REVISION
                return
            if endpoint.protocol_mode == "stateless_only":
                raise McpError(_STATELESS_ONLY, McpFailure.PROTOCOL_NOT_SUPPORTED)
            absent = era == "absent"
        if absent and await self._open_events(authorize, limit):
            return
        try:
            await self._initialize(authorize, limit)
        except Answered as answer:
            if (
                answer.status in (404, 405)
                and not absent
                and await self._open_events(authorize, limit)
            ):
                return
            raise _status_failure(answer.status) from None

    async def _discover(
        self, authorize: Authorize, limit: int
    ) -> Literal["stateless", "legacy", "absent"]:
        """The probe of the stateless generation. A recognized modern answer is that generation;
        anything else is an older server (the spec's backward compatibility rules)."""
        body = self._message("server/discover", {}, modern=True)
        try:
            payload = await authorize(
                lambda authorization: self._post(body, authorization, limit, modern=True)
            )
        except Answered as answer:
            if answer.code in _MODERN_ERRORS:
                raise McpError(
                    "The tool server does not speak a protocol version this connection allows.",
                    McpFailure.PROTOCOL_NOT_SUPPORTED,
                ) from None
            return "absent" if answer.status in (404, 405) else "legacy"
        if "error" in payload:
            if _code(payload["error"]) in _MODERN_ERRORS:
                raise McpError(
                    "The tool server does not speak a protocol version this connection allows.",
                    McpFailure.PROTOCOL_NOT_SUPPORTED,
                )
            return "legacy"
        result = payload.get("result")
        versions = result.get("supportedVersions") if isinstance(result, dict) else None
        if not isinstance(versions, list):
            return "legacy"
        if STATELESS_REVISION in versions:
            return "stateless"
        raise McpError(
            "The tool server does not speak a protocol version this connection allows.",
            McpFailure.PROTOCOL_NOT_SUPPORTED,
        )

    async def _initialize(self, authorize: Authorize, limit: int) -> None:
        body = self._message(
            "initialize",
            {
                "protocolVersion": self.protocol,
                "capabilities": {},
                "clientInfo": _CLIENT_INFO,
            },
        )
        if self.kind == "sse":
            payload = await authorize(
                lambda authorization: self._post_event(body, authorization, limit)
            )
        else:
            payload = await authorize(
                lambda authorization: self._post(body, authorization, limit, handshake=True)
            )
        if "error" in payload:
            if _code(payload["error"]) in _PROTOCOL_MISMATCH:
                raise McpError(
                    "The tool server does not speak a protocol version this connection allows.",
                    McpFailure.PROTOCOL_NOT_SUPPORTED,
                )
            raise McpError("The tool server reported an error for this request.")
        result = payload.get("result")
        if not isinstance(result, dict):
            raise McpError("The tool server returned an invalid response.")
        negotiated = result.get("protocolVersion")
        if isinstance(negotiated, str) and 0 < len(negotiated) <= 64:
            self.protocol = negotiated
        await self.notify("notifications/initialized", {}, authorize, limit)

    async def _open_events(self, authorize: Authorize, limit: int) -> bool:
        """Opens the older transport's event stream and shakes hands over it. False when the address
        does not serve such a stream."""

        async def connect(authorization: str | None) -> aiohttp.ClientResponse | None:
            headers = {"accept": "text/event-stream", **self.endpoint.headers}
            if authorization is not None:
                headers["authorization"] = authorization
            self._authorization = authorization
            request = self._transport.stream("GET", self._path, headers=headers)
            response = await _guarded(request.__aenter__())
            content_type = response.headers.get("content-type", "")
            if (
                response.status < 200
                or response.status >= 300
                or not _is_event_stream(content_type)
            ):
                status, challenge = response.status, response.headers.get("www-authenticate")
                await request.__aexit__(None, None, None)
                if status in (401, 403):
                    raise Answered(status, challenge, None)
                return None
            self._events = request
            return response

        response = await authorize(connect)
        if response is None:
            return False
        try:
            reader = _EventReader(response.content, max(limit, 1024))
            target = None
            while target is None:
                event = await _guarded(reader.next())
                if event is None:
                    raise SessionGone(
                        "The tool server closed its event stream.", McpFailure.UNREACHABLE
                    )
                name, data = event
                if name == "endpoint":
                    target = data.strip()
            self._post_path = self._same_origin_path(target)
            self.kind = "sse"
            self.protocol = SSE_REVISION
            self._reader = asyncio.get_running_loop().create_task(self._read_events(reader))
        except BaseException:
            await self._close_events()
            raise
        await self._initialize(authorize, limit)
        return True

    def _same_origin_path(self, target: str) -> str:
        """Where the event stream says to post, held to the tool server's own origin: a request
        carries this connection's credential, and it goes nowhere else."""
        resolved = urlsplit(urljoin(f"{self._origin}{self._path}", target))
        origin = urlsplit(self._origin)
        if (
            resolved.scheme != origin.scheme
            or resolved.netloc.lower() != origin.netloc.lower()
            or resolved.username
            or resolved.password
        ):
            raise McpError(
                "The tool server pointed this server's credentials at an address they must not go "
                "to. Nothing was sent.",
                McpFailure.BLOCKED,
            )
        path = resolved.path or "/"
        return f"{path}?{resolved.query}" if resolved.query else path

    # endregion

    # region Requests

    async def request(
        self,
        method: str,
        parameters: dict[str, object],
        authorize: Authorize,
        limit: int,
    ) -> dict[str, object]:
        """One request on the open link. A JSON-RPC error is a server error; a session the server
        forgot is ``SessionGone``."""
        body = self._message(method, parameters, modern=self.kind == "stateless")
        if self.kind == "sse":
            payload = await authorize(
                lambda authorization: self._post_event(body, authorization, limit)
            )
        else:
            payload = await authorize(
                lambda authorization: self._answered(self._post(body, authorization, limit))
            )
        if payload.get("id") != body["id"]:
            raise McpError("The tool server returned a mismatched response.")
        if "error" in payload:
            raise McpError("The tool server reported an error for this request.")
        result = payload.get("result")
        if not isinstance(result, dict):
            raise McpError("The tool server returned an invalid response.")
        return result

    async def notify(
        self, method: str, parameters: dict[str, object], authorize: Authorize, limit: int
    ) -> None:
        body: dict[str, object] = {"jsonrpc": "2.0", "method": method, "params": parameters}
        if self.kind == "sse":
            await authorize(lambda authorization: self._post_event(body, authorization, limit))
        else:
            await authorize(
                lambda authorization: self._answered(
                    self._post(body, authorization, limit, notification=True)
                )
            )

    async def _answered(self, exchange: Awaitable[dict[str, Any]]) -> dict[str, Any]:
        """Turns a status the caller does not recover from into what it means for an open link."""
        try:
            return await exchange
        except Answered as answer:
            if answer.status in (401, 403):
                raise
            if answer.status == 404:
                raise SessionGone(
                    "The tool server answered with an error (HTTP 404).", McpFailure.SERVER_ERROR
                ) from None
            raise _status_failure(answer.status) from None

    def _message(
        self, method: str, parameters: dict[str, object], *, modern: bool = False
    ) -> dict[str, object]:
        self._next_id += 1
        if modern:
            parameters = {
                **parameters,
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": STATELESS_REVISION,
                    "io.modelcontextprotocol/clientInfo": _CLIENT_INFO,
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            }
        return {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": parameters}

    async def _post(
        self,
        body: dict[str, object],
        authorization: str | None,
        limit: int,
        *,
        modern: bool = False,
        handshake: bool = False,
        notification: bool = False,
    ) -> dict[str, Any]:
        headers = {
            "accept": "application/json, text/event-stream",
            "content-type": "application/json",
            "mcp-protocol-version": STATELESS_REVISION
            if modern or self.kind == "stateless"
            else self.protocol,
            **self.endpoint.headers,
        }
        if authorization is not None:
            headers["authorization"] = authorization
        if self.session_id is not None and self.kind == "session":
            headers["mcp-session-id"] = self.session_id
        self._authorization = authorization
        try:
            async with self._transport.stream(
                "POST", self._path, headers=headers, body=body
            ) as response:
                if response.status == 202 and notification:
                    return {}
                if response.status < 200 or response.status >= 300:
                    raise Answered(
                        response.status,
                        response.headers.get("www-authenticate"),
                        await _error_code(response),
                    )
                if handshake:
                    session = response.headers.get("mcp-session-id")
                    if session is not None:
                        if not session.isascii() or not 0 < len(session) <= 1024:
                            raise McpError("The tool server returned an invalid session id.")
                        self.session_id = session
                raw = await _read_bounded(response.content, limit)
                if notification and not raw:
                    return {}
                return _decode_response(
                    raw, response.headers.get("content-type", ""), body.get("id")
                )
        except (McpError, Answered):
            raise
        except Exception as failure:
            raise _link_failure(failure) from failure

    async def _post_event(
        self, body: dict[str, object], authorization: str | None, limit: int
    ) -> dict[str, Any]:
        """A message on the older transport: posted, and answered on the event stream."""
        if self.broken or self._post_path is None:
            raise SessionGone("The tool server closed its event stream.", McpFailure.UNREACHABLE)
        identifier = body.get("id")
        waiting: asyncio.Future[tuple[dict[str, Any], int]] | None = None
        if isinstance(identifier, int):
            waiting = asyncio.get_running_loop().create_future()
            self._waiting[identifier] = waiting
        headers = {"content-type": "application/json", **self.endpoint.headers}
        if authorization is not None:
            headers["authorization"] = authorization
        self._authorization = authorization
        try:
            try:
                async with self._transport.stream(
                    "POST", self._post_path, headers=headers, body=body
                ) as response:
                    if response.status < 200 or response.status >= 300:
                        status, challenge = (
                            response.status,
                            response.headers.get("www-authenticate"),
                        )
                        if status in (401, 403):
                            raise Answered(status, challenge, None)
                        if status == 404:
                            raise SessionGone(
                                "The tool server answered with an error (HTTP 404).",
                                McpFailure.SERVER_ERROR,
                            )
                        raise _status_failure(status)
            except (McpError, Answered):
                raise
            except Exception as failure:
                raise _link_failure(failure) from failure
            if waiting is None:
                return {}
            payload, size = await waiting
            if size > limit:
                raise McpError(
                    "The tool server's answer was larger than this server accepts.",
                    McpFailure.TOO_LARGE,
                    ends_session=True,
                )
            return payload
        finally:
            if isinstance(identifier, int):
                self._waiting.pop(identifier, None)

    async def _read_events(self, reader: _EventReader) -> None:
        """Hands each answer on the event stream to the request waiting for it. When the stream
        ends, the link is broken and every waiting request learns so."""
        failure: McpError = SessionGone(
            "The tool server closed its event stream.", McpFailure.UNREACHABLE
        )
        try:
            while True:
                event = await reader.next()
                if event is None:
                    break
                name, data = event
                if name not in ("message", ""):
                    continue
                try:
                    payload = json.loads(data)
                except (json.JSONDecodeError, ValueError):
                    continue
                if not isinstance(payload, dict):
                    continue
                identifier = payload.get("id")
                waiting = self._waiting.get(identifier) if isinstance(identifier, int) else None
                if waiting is not None and not waiting.done():
                    waiting.set_result((payload, len(data)))
        except McpError as found:
            failure = found
        except (aiohttp.ClientError, OSError, ValueError) as found:
            failure = _link_failure(found)
        finally:
            self.broken = True
            for waiting in list(self._waiting.values()):
                if not waiting.done():
                    waiting.set_exception(failure)

    # endregion

    # region Closing

    async def close(self, *, goodbye: bool = True) -> None:
        """Closes the link. With ``goodbye`` a session the server keeps is ended there too, as the
        endpoint the link was opened for and with the credential it last sent."""
        try:
            if goodbye and self.kind == "session" and self.session_id is not None:
                await self._goodbye()
        finally:
            await self._close_events()
            await self._transport.aclose()

    async def _goodbye(self) -> None:
        headers = {
            "mcp-protocol-version": self.protocol,
            "mcp-session-id": _session_header(self.session_id),
            **self.endpoint.headers,
        }
        if self._authorization is not None:
            headers["authorization"] = self._authorization
        try:
            async with asyncio.timeout(_CLOSE_TIMEOUT):
                async with self._transport.stream("DELETE", self._path, headers=headers):
                    pass
        except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as failure:
            # Only the kind of failure: its text is the library's and may hold what the server sent.
            _LOG.debug("Ending a tool server session failed: %s", type(failure).__name__)

    async def _close_events(self) -> None:
        reader, self._reader = self._reader, None
        if reader is not None and not reader.done():
            reader.cancel()
            try:
                await reader
            except asyncio.CancelledError:
                if not reader.cancelled():
                    raise
            except (McpError, aiohttp.ClientError, OSError, ValueError) as failure:
                _LOG.debug("The event stream reader ended: %s", type(failure).__name__)
        events, self._events = self._events, None
        if events is not None:
            try:
                await events.__aexit__(None, None, None)
            except (aiohttp.ClientError, OSError, ValueError) as failure:
                _LOG.debug("Closing an event stream failed: %s", type(failure).__name__)

    # endregion


class _EventReader:
    """Reads server-sent events from a stream, each bounded in size."""

    def __init__(self, content: aiohttp.StreamReader, limit: int) -> None:
        self._content = content
        self._limit = limit
        self._buffer = bytearray()
        self._done = False

    async def next(self) -> tuple[str, str] | None:
        name = ""
        data: list[str] = []
        size = 0
        while True:
            line = await self._line()
            if line is None:
                return None
            if not line:
                if data or name:
                    return name, "\n".join(data)
                continue
            if line.startswith(":"):
                continue
            field_name, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if field_name == "event":
                name = value
            elif field_name == "data":
                size += len(value)
                if size > self._limit:
                    raise McpError(
                        "The tool server's answer was larger than this server accepts.",
                        McpFailure.TOO_LARGE,
                        ends_session=True,
                    )
                data.append(value)

    async def _line(self) -> str | None:
        while True:
            end = self._buffer.find(b"\n")
            if end >= 0:
                line = bytes(self._buffer[:end])
                del self._buffer[: end + 1]
                return line.rstrip(b"\r").decode("utf-8", errors="replace")
            if self._done:
                return None
            if len(self._buffer) > self._limit + 1024:
                raise McpError(
                    "The tool server's answer was larger than this server accepts.",
                    McpFailure.TOO_LARGE,
                    ends_session=True,
                )
            chunk = await self._content.readany()
            if not chunk:
                self._done = True
                if self._buffer:
                    self._buffer.extend(b"\n")
            else:
                self._buffer.extend(chunk)


async def _guarded[T](awaitable: Awaitable[T]) -> T:
    try:
        return await awaitable
    except (McpError, Answered):
        raise
    except Exception as failure:
        raise _link_failure(failure) from failure


async def _read_bounded(content: aiohttp.StreamReader, limit: int) -> bytes:
    raw = bytearray()
    async for chunk in content.iter_chunked(64 * 1024):
        raw.extend(chunk)
        if len(raw) > limit:
            raise McpError(
                "The tool server's answer was larger than this server accepts.",
                McpFailure.TOO_LARGE,
                ends_session=True,
            )
    return bytes(raw)


async def _error_code(response: aiohttp.ClientResponse) -> object:
    """The JSON-RPC error code of a refusal, if its body has one. Nothing else of it is kept."""
    try:
        raw = bytearray()
        async for chunk in response.content.iter_chunked(16 * 1024):
            raw.extend(chunk)
            if len(raw) > _ERROR_BODY:
                return None
        payload = _decode_response(bytes(raw), response.headers.get("content-type", ""))
    except (McpError, aiohttp.ClientError, OSError, ValueError):
        return None
    return _code(payload.get("error"))


def _is_event_stream(content_type: str) -> bool:
    return content_type.split(";", 1)[0].strip().lower() == "text/event-stream"


def _code(error: object) -> object:
    return error.get("code") if isinstance(error, dict) else None


def _session_header(value: str | None) -> str:
    if value is None:
        raise McpError("The tool server returned an invalid session id.")
    return value


def _status_failure(status: int) -> McpError:
    """Failures.Translate for an answer's status. Never repeats the server's text."""
    if status in (401, 403):
        return McpError(
            "The tool server refused the credential. Check the connection's sign-in or header.",
            McpFailure.UNAUTHORIZED,
            ends_session=True,
        )
    return McpError(
        f"The tool server answered with an error (HTTP {status}).", McpFailure.SERVER_ERROR
    )


def _link_failure(failure: BaseException) -> McpError:
    """A request that got no answer. A connection the server closed or no longer listens on is a
    session that is gone (Failures.IsConnectionResetOrRefused); the request never reached it."""
    found = _chain(failure)
    if not any(isinstance(item, OutboundBlockedError) for item in found) and (
        any(isinstance(item, aiohttp.ServerDisconnectedError) for item in found)
        or any(
            isinstance(item, (ConnectionResetError, ConnectionRefusedError))
            or (isinstance(item, OSError) and item.errno in (errno.ECONNRESET, errno.ECONNREFUSED))
            for item in found
        )
    ):
        return SessionGone("The tool server could not be reached.", McpFailure.UNREACHABLE)
    return _transport_failure(failure)


def _chain(failure: BaseException) -> list[BaseException]:
    found: list[BaseException] = []
    current: BaseException | None = failure
    while current is not None and len(found) < 8:
        found.append(current)
        current = getattr(current, "os_error", None) or current.__cause__ or current.__context__
    return found


def _transport_failure(failure: BaseException) -> McpError:
    """Failures.Translate for a request that got no answer. The message is this server's own."""
    found = _chain(failure)
    blocked = next((item for item in found if isinstance(item, OutboundBlockedError)), None)
    if blocked is not None:
        # The transport's own sentence about this server's address policy.
        return McpError(str(blocked), McpFailure.BLOCKED)
    if any(isinstance(item, TimeoutError) for item in found):
        return McpError("The tool server did not answer in time.", McpFailure.TIMED_OUT)
    if any(isinstance(item, (aiohttp.ClientConnectionError, OSError)) for item in found):
        return McpError("The tool server could not be reached.", McpFailure.UNREACHABLE)
    if any(isinstance(item, aiohttp.ClientPayloadError) for item in found):
        return McpError("The tool server returned malformed data.", McpFailure.SERVER_ERROR)
    return McpError("The tool server could not be used.", McpFailure.UNREACHABLE)


def _decode_response(raw: bytes, content_type: str, expected: object = None) -> dict[str, Any]:
    """The JSON-RPC message of an answer: the body, or on an event stream the message that answers
    ``expected`` (or the first one, when nothing is expected)."""
    try:
        if _is_event_stream(content_type):
            found: dict[str, Any] | None = None
            for block in raw.decode("utf-8").replace("\r\n", "\n").split("\n\n"):
                data = [
                    line[5:].removeprefix(" ")
                    for line in block.split("\n")
                    if line.startswith("data:")
                ]
                if not data:
                    continue
                message = json.loads("\n".join(data))
                if isinstance(message, dict) and (
                    expected is None or message.get("id") == expected
                ):
                    found = message
                    break
            if found is None:
                raise ValueError
            value: object = found
        else:
            value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as failure:
        raise McpError("The tool server returned malformed data.") from failure
    if not isinstance(value, dict):
        raise McpError("The tool server returned malformed data.")
    return value


def read_tool(value: object) -> ListedTool | None:
    if not isinstance(value, dict):
        return None
    name = value.get("name")
    schema = value.get("inputSchema")
    if not isinstance(name, str) or not 0 < len(name) <= 200 or not isinstance(schema, dict):
        return None
    encoded = json.dumps(schema, separators=(",", ":"))
    if len(encoded) > 64 * 1024:
        return None
    title = value.get("title")
    description = value.get("description")
    annotations = value.get("annotations")
    return ListedTool(
        name,
        title[:200] if isinstance(title, str) else None,
        description[:10_000] if isinstance(description, str) else "",
        schema,
        annotations if isinstance(annotations, dict) else None,
    )
