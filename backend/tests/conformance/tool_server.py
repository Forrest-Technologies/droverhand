"""A tool server a conformance run talks to over real HTTP on the loopback address, as
tests/Shared/SdkToolServer.cs (IToolServer.cs) stands one up for the .NET suite.

It offers ``echo`` (says it only reads; returns "echo: " and its ``text`` argument), ``record``
(says it is destructive; returns the structured content ``{"recorded": true}``), ``fail`` (runs
and reports an error), ``slow`` (never answers) and ``flood`` (answers with 300,000 characters). A
call to ``vanish`` is taken, counted, and answered as if the server had lost the caller's session.

Generations (ServerGeneration): ``STATELESS`` keeps no session and issues no session id;
``SESSION_BASED`` opens one per handshake, refuses a request without one (400) and answers one it
forgot with 404, over an event stream as the .NET SDK's stateful transport does; ``BOTH`` opens a
session for a client that shakes hands and serves one that does not. The oldest generation
(``LegacySse``) is not stood up: no Python tool source speaks it (see tool_source_suite.py).

With a header named, a request without that exact header gets 401. With a sign-in, a request
without an access token the server issued gets 401 and a pointer to its sign-in; the server is its
own sign-in service (SignInDesk): it requires the proof key, returns the issuer with the code, and
a refresh token works once.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Self
from urllib.parse import parse_qs, urlsplit

from aiohttp import web

_PROTOCOL = "2025-11-25"


class ServerGeneration(StrEnum):
    STATELESS = "stateless"
    SESSION_BASED = "session_based"
    BOTH = "both"


@dataclass(frozen=True, slots=True)
class ToolServerSignIn:
    registers_clients: bool = True
    """Whether a client it has never seen may register itself."""
    token_lifetime: float = 3600
    """How long an access token is good for, in seconds."""
    named_issuer: str | None = None
    """When set, the server's sign-in metadata names this issuer instead of its own origin, as a
    tool server whose documents point somewhere the connection was not set up for."""


@dataclass(frozen=True, slots=True)
class ToolServerSpec:
    generation: ServerGeneration
    header_name: str | None = None
    header_value: str | None = field(default=None, repr=False)
    sign_in: ToolServerSignIn | None = None


@dataclass(frozen=True, slots=True)
class SignInAnswer:
    """What a person's browser brought back from the approval page."""

    code: str = field(repr=False)
    state: str | None = field(repr=False)
    issuer: str | None


def _token() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")


class SignInDesk:
    """The server's own sign-in service (SdkToolServer's SignInDesk)."""

    PATHS = frozenset(
        {
            "/.well-known/oauth-authorization-server",
            "/.well-known/oauth-protected-resource",
            "/register",
            "/authorize",
            "/token",
        }
    )

    def __init__(self, spec: ToolServerSignIn) -> None:
        self.spec = spec
        self.origin = ""
        self.approvals = 0
        self.refreshes = 0
        self.registrations = 0
        self.token_requests = 0
        self.clients_seen: list[str] = []
        self._clients: set[str] = set()
        self._codes: dict[str, tuple[str, str, str]] = {}
        self._access: dict[str, float] = {}
        self._refresh: set[str] = set()
        self._failing: int | None = None

    def admits(self, request: web.Request) -> bool:
        written = request.headers.get("Authorization", "")
        if not written.startswith("Bearer "):
            return False
        expires = self._access.get(written.removeprefix("Bearer "))
        return expires is not None and expires > time.monotonic()

    def challenge(self) -> web.Response:
        return web.Response(
            status=401,
            headers={
                "WWW-Authenticate": (
                    f'Bearer resource_metadata="{self.origin}/.well-known/oauth-protected-resource"'
                )
            },
        )

    def approve(self, authorization_url: str) -> SignInAnswer:
        """Plays the person: opens the approval address, approves, and returns what the browser
        would carry back."""
        query = {
            name: values[0] for name, values in parse_qs(urlsplit(authorization_url).query).items()
        }
        client = query["client_id"]
        if client not in self._clients:
            raise AssertionError("The approval page was opened for a client the server never saw.")
        if query.get("code_challenge_method") != "S256" or not query.get("code_challenge"):
            raise AssertionError("The server requires the proof key.")
        self.clients_seen.append(client)
        self.approvals += 1
        code = _token()
        self._codes[code] = (client, query["code_challenge"], query["redirect_uri"])
        return SignInAnswer(code, query.get("state"), self.origin)

    def fail_renewals(self, status: int | None) -> None:
        self._failing = status

    def expire_access_tokens(self) -> None:
        self._access.clear()

    def withdraw_consent(self) -> None:
        self._access.clear()
        self._refresh.clear()

    def _tokens(self) -> dict[str, object]:
        access, refresh = _token() + _token(), _token() + _token()
        self._access[access] = time.monotonic() + self.spec.token_lifetime
        self._refresh.add(refresh)
        return {
            "access_token": access,
            "refresh_token": refresh,
            "token_type": "Bearer",
            "expires_in": int(self.spec.token_lifetime),
        }

    async def answer(self, request: web.Request) -> web.Response:
        path = request.path
        if path == "/.well-known/oauth-authorization-server":
            metadata: dict[str, object] = {
                "issuer": self.spec.named_issuer or self.origin,
                "authorization_endpoint": f"{self.origin}/authorize",
                "token_endpoint": f"{self.origin}/token",
                "code_challenge_methods_supported": ["S256"],
            }
            if self.spec.registers_clients:
                metadata["registration_endpoint"] = f"{self.origin}/register"
            return web.json_response(metadata)
        if path == "/.well-known/oauth-protected-resource":
            return web.json_response(
                {"resource": f"{self.origin}/", "authorization_servers": [self.origin]}
            )
        if path == "/register" and self.spec.registers_clients:
            self.registrations += 1
            client = f"client-{secrets.token_hex(8)}"
            self._clients.add(client)
            return web.json_response({"client_id": client}, status=201)
        if path == "/token":
            return self._exchange(dict(await request.post()))
        return web.Response(status=404)

    def _exchange(self, form: dict[str, Any]) -> web.Response:
        self.token_requests += 1
        grant = form.get("grant_type")
        if grant == "refresh_token":
            if self._failing is not None:
                return web.Response(status=self._failing)
            refresh = form.get("refresh_token")
            if refresh not in self._refresh:
                return web.json_response({"error": "invalid_grant"}, status=400)
            self._refresh.discard(refresh)
            self.refreshes += 1
            return web.json_response(self._tokens())
        if grant == "authorization_code":
            found = self._codes.pop(str(form.get("code")), None)
            if found is None:
                return web.json_response({"error": "invalid_grant"}, status=400)
            client, challenge, redirect = found
            verifier = str(form.get("code_verifier", ""))
            computed = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                .decode()
                .rstrip("=")
            )
            if form.get("client_id") != client or form.get("redirect_uri") != redirect:
                return web.json_response({"error": "invalid_grant"}, status=400)
            if computed != challenge:
                return web.json_response({"error": "invalid_grant"}, status=400)
            return web.json_response(self._tokens())
        return web.json_response({"error": "unsupported_grant_type"}, status=400)


class ToolServer:
    """IToolServer: a stand-in tool server and the counters the suite reads."""

    def __init__(self, spec: ToolServerSpec) -> None:
        self.spec = spec
        self.desk = SignInDesk(spec.sign_in) if spec.sign_in else None
        self.handshakes = 0
        self.vanished_calls = 0
        self.requests = 0
        self._header = spec.header_value
        self._forbidden = False
        self._sessions: set[str] = set()
        self._port = 0
        self._runner: web.AppRunner | None = None
        self._pending: set[asyncio.Future[None]] = set()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._port}/"

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self._port}"

    @property
    def approvals(self) -> int:
        return self.desk.approvals if self.desk else 0

    @property
    def refreshes(self) -> int:
        return self.desk.refreshes if self.desk else 0

    @property
    def registrations(self) -> int:
        return self.desk.registrations if self.desk else 0

    @property
    def token_requests(self) -> int:
        return self.desk.token_requests if self.desk else 0

    def approve(self, authorization_url: str) -> SignInAnswer:
        if self.desk is None:
            raise AssertionError("This server signs nobody in.")
        return self.desk.approve(authorization_url)

    def expect_header(self, value: str) -> None:
        """From now on the server wants this value in its header, and refuses the one before."""
        self._header = value

    def forbid_calls(self, forbidden: bool) -> None:
        self._forbidden = forbidden

    def fail_renewals(self, status: int | None) -> None:
        if self.desk:
            self.desk.fail_renewals(status)

    def expire_access_tokens(self) -> None:
        if self.desk:
            self.desk.expire_access_tokens()

    def withdraw_consent(self) -> None:
        if self.desk:
            self.desk.withdraw_consent()

    async def start(self) -> ToolServer:
        application = web.Application()
        application.router.add_route("*", "/{tail:.*}", self._serve)
        self._runner = web.AppRunner(application, handle_signals=False)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", self._port, reuse_address=True)
        await site.start()
        if not self._port:
            server = site._server
            assert server is not None and isinstance(server, asyncio.Server)
            self._port = server.sockets[0].getsockname()[1]
        if self.desk:
            self.desk.origin = self.origin
        return self

    async def restart(self) -> None:
        """Stops the server and starts it again on the same address, every session forgotten."""
        await self.shut_down()
        self._sessions.clear()
        await self.start()

    async def shut_down(self) -> None:
        """Stops the server. Its address then refuses connections."""
        for pending in self._pending:
            pending.cancel()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.shut_down()

    async def _serve(self, request: web.Request) -> web.StreamResponse:
        self.requests += 1
        if self.desk is not None and request.path in SignInDesk.PATHS:
            return await self.desk.answer(request)
        if self.desk is not None and not self.desk.admits(request):
            return self.desk.challenge()
        name = self.spec.header_name
        if name is not None and request.headers.get(name) != self._header:
            return web.Response(status=401)
        if request.method == "DELETE":
            self._sessions.discard(request.headers.get("Mcp-Session-Id", ""))
            return web.Response(status=200)
        if request.method != "POST":
            return web.Response(status=405)
        message = json.loads(await request.read())
        method = message.get("method")
        if method == "initialize":
            self.handshakes += 1
        if method == "tools/call":
            tool = message.get("params", {}).get("name")
            if self._forbidden:
                return web.Response(
                    status=403,
                    headers={
                        "WWW-Authenticate": 'Bearer error="insufficient_scope", scope="tools admin"'
                    },
                )
            if tool == "vanish":
                # The call arrived and counts as done; the answer says the session is unknown.
                self.vanished_calls += 1
                return web.Response(status=404)
        session = request.headers.get("Mcp-Session-Id")
        headers: dict[str, str] = {}
        stateful = self.spec.generation is ServerGeneration.SESSION_BASED or (
            self.spec.generation is ServerGeneration.BOTH and (method == "initialize" or session)
        )
        if method == "initialize" and stateful:
            session = secrets.token_hex(16)
            self._sessions.add(session)
            headers["Mcp-Session-Id"] = session
        elif stateful:
            if session is None:
                return web.json_response(
                    {"jsonrpc": "2.0", "error": {"code": -32000, "message": "No session."}},
                    status=400,
                )
            if session not in self._sessions:
                return web.Response(status=404)
        if "id" not in message:
            return web.Response(status=202, headers=headers)
        result = await self._result(message)
        body = {"jsonrpc": "2.0", "id": message["id"], **result}
        if self.spec.generation is ServerGeneration.SESSION_BASED:
            text = f"event: message\ndata: {json.dumps(body)}\n\n"
            return web.Response(text=text, content_type="text/event-stream", headers=headers)
        return web.json_response(body, headers=headers)

    async def _result(self, message: dict[str, Any]) -> dict[str, object]:
        method = message.get("method")
        if method == "initialize":
            return {
                "result": {
                    "protocolVersion": _PROTOCOL,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "conformance", "version": "1"},
                }
            }
        if method == "tools/list":
            return {"result": {"tools": _TOOLS}}
        if method == "tools/call":
            parameters = message.get("params", {})
            return await self._call(parameters.get("name"), parameters.get("arguments") or {})
        return {"error": {"code": -32601, "message": "Method not found"}}

    async def _call(self, name: object, arguments: dict[str, Any]) -> dict[str, object]:
        if name == "echo":
            return _text(f"echo: {arguments.get('text')}")
        if name == "record":
            return {
                "result": {
                    "content": [{"type": "text", "text": '{"recorded":true}'}],
                    "structuredContent": {"recorded": True},
                }
            }
        if name == "fail":
            return {
                "result": {
                    "content": [{"type": "text", "text": "The tool could not do it."}],
                    "isError": True,
                }
            }
        if name == "slow":
            never: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            self._pending.add(never)
            try:
                await never
            finally:
                self._pending.discard(never)
            return _text("never")
        if name == "flood":
            return _text("x" * 300_000)
        return {"error": {"code": -32602, "message": f"Unknown tool: '{name}'"}}


def _text(value: str) -> dict[str, object]:
    return {"result": {"content": [{"type": "text", "text": value}]}}


_TOOLS: list[dict[str, object]] = [
    {
        "name": "echo",
        "description": "Repeats the text it is given.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "record",
        "description": "Records something for good.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": False, "destructiveHint": True},
    },
    {
        "name": "fail",
        "description": "Always reports an error.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "slow",
        "description": "Never answers.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "flood",
        "description": "Answers with 300,000 characters.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]
