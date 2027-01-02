"""HTTP invariants shared by the backend routes."""

import asyncio
import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import partial
from http import HTTPStatus
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Request
from starlette.datastructures import Headers, MutableHeaders, QueryParams
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from drover.data import DatabasePool
from drover.proxies import TrustedProxies
from drover.throttle import (
    FixedWindows,
    Limit,
    RateLimits,
    RateLimitUnavailable,
    SharedWindows,
)

_CSP = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'none'"
)
_ACCOUNT_PATHS = frozenset(
    {
        "/api/push/device/test",
        "/api/push/expo",
        "/api/setup",
        "/api/sign-in",
        "/api/register",
        "/api/register/start",
        "/api/account/password",
        "/api/account/appearance",
        "/api/account/style",
        "/api/password-reset",
        "/api/password-reset/request",
        "/api/native/session",
        "/api/native/refresh",
        "/api/connector/pair",
        "/api/connector/refresh",
    }
)
# Native refresh has a separate address allowance. The push test is limited by person.
_SIGN_IN_PATHS = _ACCOUNT_PATHS - {
    "/api/native/refresh",
    "/api/push/device/test",
    "/api/push/expo",
    "/api/account/appearance",
    "/api/account/style",
}
# These two need a session. Their attempts are counted by their routes once the session is
# known to be good, so a caller without one is answered 401 and spends nothing.
_SIGNED_IN_ATTEMPTS = frozenset({"/api/account/password", "/api/native/session"})
_SIGN_IN_RETURN = "/api/model-sign-in/return/"
_ASK_EVERY_TIME = "no-cache, no-store"
_BODY_TIMEOUT_SECONDS = 15.0
_UPLOAD_TIMEOUT_SECONDS = 30.0
_LOG = logging.getLogger(__name__)


@dataclass
class Problem(Exception):
    status: int
    title: str = ""
    code: str = ""


class Stopping:
    """Whether this server has been told to stop.

    The server waits for every open request to end, so whatever waits inside one for something
    to happen reads ``asked`` before it waits, asks to be woken, and ends.
    """

    def __init__(self) -> None:
        self.asked = False
        self._wakes: set[Callable[[], None]] = set()

    def ask(self) -> None:
        self.asked = True
        for wake in tuple(self._wakes):
            wake()

    @contextmanager
    def waking(self, wake: Callable[[], None]) -> Iterator[None]:
        """Call ``wake`` if the server is told to stop before the block is left."""
        self._wakes.add(wake)
        try:
            yield
        finally:
            self._wakes.discard(wake)

    async def pause(self, seconds: float) -> None:
        """Wait ``seconds``, or not at all once the server is told to stop."""
        woken = asyncio.Event()
        with self.waking(woken.set):
            if not self.asked:
                with suppress(TimeoutError):
                    await asyncio.wait_for(woken.wait(), seconds)


def import_too_long(characters: int) -> Problem:
    """What a text brought in as notes is refused with, whoever finds it too long."""
    return Problem(
        413,
        f"This text is too long. This server takes at most {characters:,} characters at once.",
    )


BAD_REQUEST_TYPE = "https://tools.ietf.org/html/rfc9110#section-15.5.1"

_PROBLEM_TYPES = {
    400: BAD_REQUEST_TYPE,
    404: "https://tools.ietf.org/html/rfc9110#section-15.5.5",
    409: "https://tools.ietf.org/html/rfc9110#section-15.5.10",
}


def problem_reply(request: Request, error: Exception) -> Response:
    if not isinstance(error, Problem):
        raise error
    if error.status == 404 and not error.title:
        return Response(status_code=404)
    return JSONResponse(
        {
            "status": error.status,
            "title": error.title or HTTPStatus(error.status).phrase,
            **({"type": _PROBLEM_TYPES[error.status]} if error.status in _PROBLEM_TYPES else {}),
            **({"code": error.code} if error.code else {}),
        },
        status_code=error.status,
        media_type="application/problem+json",
    )


def _declared_length(headers: Headers) -> int:
    """How long a request says its body is, or 0 when it does not say."""
    declared = headers.get("content-length", "")
    number = declared.isascii() and declared.isdecimal() and len(declared) < 20
    return int(declared) if number else 0


class Boundary:
    def __init__(
        self,
        app: ASGIApp,
        *,
        max_voice_bytes: int = 25 * 1024 * 1024,
        max_file_bytes: int = 25 * 1024 * 1024,
        max_call_bytes: int = 1024 * 1024,
        max_import_characters: int = 200_000,
        preview_origin: str | None = None,
        proxies: TrustedProxies | None = None,
        limits: RateLimits | None = None,
        rate_limit_pool: DatabasePool | None = None,
        max_native_refreshes: int = 120,
        forge_events: bool = False,
    ) -> None:
        self._max_voice_bytes = max_voice_bytes
        self._max_file_bytes = max_file_bytes
        self._max_call_bytes = min(max_call_bytes, 16 * 1024 * 1024)
        self._max_import_characters = max_import_characters
        self._preview = urlsplit(preview_origin) if preview_origin else None
        # The client frames previews from their own site, and nothing else, as the previous server.
        frames = f"{self._preview.scheme}://{self._preview.netloc}" if self._preview else "'none'"
        self._policy = f"{_CSP}; frame-src {frames}"
        self.app = app
        # With no proxy named the forwarded headers are never looked at.
        self._proxies = proxies or None
        limits = limits or RateLimits()
        self._sign_ins = (
            SharedWindows(rate_limit_pool, "sign-in", limits.sign_in)
            if rate_limit_pool is not None
            else limits.sign_in.windows()
        )
        native_refresh = Limit(max_native_refreshes)
        self._native_refreshes = (
            SharedWindows(rate_limit_pool, "native-refresh", native_refresh)
            if rate_limit_pool is not None
            else native_refresh.windows()
        )
        self._calls = limits.routine_call.windows()
        self._forge = limits.routine_call.windows() if forge_events else None

    @staticmethod
    async def _permit(
        windows: FixedWindows | SharedWindows, address: str, *, fail_closed: bool = False
    ) -> bool:
        if isinstance(windows, FixedWindows):
            return windows.permit(address)
        try:
            return await windows.permit(address)
        except RateLimitUnavailable:
            if fail_closed:
                _LOG.warning("Shared rate limit store is unavailable. Refusing credential setup.")
                return False
            _LOG.warning("Shared rate limit store is unavailable. Using the local limit.")
            return windows.fallback(address)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # The client address and the scheme are settled here, once, for everything behind this
        # boundary: the limits below, the preview origin, HSTS, and every route and socket that
        # reads the request's address, scheme or URL.
        if self._proxies is not None and scope["type"] in {"http", "websocket"}:
            self._proxies.apply(scope)
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        headers_in = Headers(scope=scope)
        if any(
            len(headers_in.getlist(h)) > 1
            for h in ("host", "authorization", "content-length", "x-xsrf-token")
        ):
            await Response(status_code=400)(scope, receive, send)
            return
        if self._preview:
            try:
                host = urlsplit("//" + headers_in.get("host", "")).hostname
            except ValueError:
                await Response(status_code=400)(scope, receive, send)
                return
            if host and host.rstrip(".") == self._preview.hostname:
                if (
                    path != "/preview/file"
                    or scope["method"] != "GET"
                    or scope.get("scheme") != self._preview.scheme
                    or headers_in.get("host") != self._preview.netloc
                    or "cookie" in headers_in
                    or len(QueryParams(scope.get("query_string", b"")).getlist("grant")) != 1
                ):
                    await Response(status_code=404)(scope, receive, send)
                    return
                await self.app(scope, receive, send)
                return
        if path == "/preview" or path.startswith("/preview/"):
            await Response(status_code=404)(scope, receive, send)
            return
        first = path.lstrip("/").lower().split("/", 1)[0]
        api = first == "api"
        health = first == "health"

        async def respond(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("content-security-policy", self._policy)
                headers["x-content-type-options"] = "nosniff"
                headers["referrer-policy"] = "no-referrer"
                headers["x-frame-options"] = "DENY"
                if not api:
                    # The previous server said this of everything that was not the API, a health
                    # check, or a client file that chose a policy of its own.
                    if not health:
                        headers.setdefault("cache-control", _ASK_EVERY_TIME)
                else:
                    headers.setdefault("cache-control", "no-store")
                    # An explicit sign-out, stamp change or antiforgery rotation takes priority.
                    if message["status"] < 400 and "set-cookie" not in headers:
                        for cookie in scope.get("state", {}).get("session_renewal", ()):
                            headers.append("set-cookie", cookie)
                if scope.get("scheme") == "https":
                    headers["strict-transport-security"] = "max-age=15552000"
            await send(message)

        # The schema reserves the space UUID for its chat host. Refuse every bot
        # endpoint before body parsing, including uploads and routes added later.
        if api and "/bots/" in path:
            target = re.match(r"/api/spaces/([^/]+)/(?:usage/)?bots/([^/]+)(?:/|$)", path)
            if target:
                with suppress(ValueError):
                    if UUID(target[1]) == UUID(target[2]):
                        await Response(status_code=404)(scope, receive, respond)
                        return
        if api and "//" in path:
            await Response(status_code=404)(scope, receive, respond)
            return
        if api and path.endswith("/"):
            scope = dict(scope, path=path[:-1])
        peer = scope.get("client")
        address = peer[0] if peer else "unknown"
        if scope["method"] == "POST" and scope["path"] == "/api/native/refresh":
            if not await self._permit(self._native_refreshes, address):
                await Response(status_code=429)(scope, receive, respond)
                return
        elif (
            scope["path"] in _SIGN_IN_PATHS
            if scope["method"] == "POST"
            else scope["method"] == "GET"
            and scope["path"].startswith(_SIGN_IN_RETURN)
            and "/" not in scope["path"][len(_SIGN_IN_RETURN) :]
        ):
            if scope["path"] in _SIGNED_IN_ATTEMPTS:
                scope.setdefault("state", {})["sign_in_attempt"] = partial(
                    self._permit, self._sign_ins, address
                )
            elif not await self._permit(
                self._sign_ins,
                address,
                fail_closed=scope["path"] in {"/api/setup", "/api/connector/pair"},
            ):
                await Response(status_code=429)(scope, receive, respond)
                return
        if scope["method"] == "POST" and re.fullmatch(
            r"/api/spaces/[a-fA-F0-9-]{32,36}/(?:(?:threads|projects)/[a-fA-F0-9-]{32,36}/files|bots/[a-fA-F0-9-]{32,36}/look/picture|(?:skills|knowledge/[a-fA-F0-9-]{32,36})/import-file(?:/review)?)",
            scope["path"],
        ):
            length = headers_in.get("content-length")
            if length is not None:
                if not length.isascii() or not length.isdecimal() or len(length) > 19:
                    await Response(status_code=400)(scope, receive, respond)
                    return
                if int(length) > self._max_file_bytes:
                    await Response(status_code=413)(scope, receive, respond)
                    return
            total = 0
            upload_deadline = asyncio.get_running_loop().time() + _UPLOAD_TIMEOUT_SECONDS

            async def upload() -> Message:
                nonlocal total
                try:
                    async with asyncio.timeout_at(upload_deadline):
                        chunk = await receive()
                except TimeoutError as exc:
                    raise Problem(408) from exc
                total += len(chunk.get("body", b""))
                if total > self._max_file_bytes:
                    raise Problem(413)
                return chunk

            await self.app(scope, upload, respond)
            return
        if (
            scope["method"] == "POST"
            and scope["path"].startswith("/api/forge/")
            and (self._forge is None or not self._forge.permit(address))
        ):
            await Response(status_code=404)(scope, receive, respond)
            return
        public_call = (
            scope["method"] == "POST"
            and re.fullmatch(r"/api/calls/[^/]+", scope["path"]) is not None
        )
        limit = 65536 if scope["path"] in _ACCOUNT_PATHS else 1048576
        private_input = re.match(
            r"/api/spaces/[^/]+/threads/[^/]+/private-inputs(?:/|$)", scope["path"]
        )
        if private_input:
            if scope.get("scheme") != "https":
                await Response(status_code=400)(scope, receive, respond)
                return
            limit = 8192
        if public_call:
            # One address's calls are counted across every routine. A call past the limit is
            # answered as every other refused call is.
            if not self._calls.permit(address):
                await Response(status_code=404)(scope, receive, respond)
                return
            limit = self._max_call_bytes
            declared = headers_in.get("content-length", "0")
            if (
                not limit
                or len(declared) > 19
                or not declared.isascii()
                or not declared.isdecimal()
                or int(declared) > limit
            ):
                await Response(status_code=404)(scope, receive, respond)
                return
        if re.fullmatch(r"/api/connector/jobs/[^/]+/output", scope["path"]):
            limit = 256 * 1024
        elif re.fullmatch(r"/api/connector/jobs/[^/]+/result", scope["path"]):
            limit = 2 * 1024 * 1024 + (((4 * 1024 * 1024 + 2) // 3) * 4) + 1024
        elif re.fullmatch(r"/api/spaces/[^/]+/git/accounts/[^/]+/access", scope["path"]):
            limit = 4 * 1024 * 1024
        elif re.fullmatch(
            r"/api/spaces/[^/]+/(?:git/(?:sign-in|token|accounts)|searches/recent)", scope["path"]
        ):
            limit = 4 * 1024
        elif scope["method"] == "POST" and re.fullmatch(
            r"/api/spaces/[^/]+/tool-connections/api-documents(?:/preview)?", scope["path"]
        ):
            # JSON can double a document's quotes. The parser still applies MaxApiDocumentBytes.
            limit = 2 * 16_777_216 + 65_536
        if re.fullmatch(
            r"/api/spaces/[^/]+/sandbox-secrets(?:/[^/]+/(?:scope|binding|description|value))?",
            scope["path"],
        ):
            limit = (
                128 * 1024 if scope["path"].endswith(("/sandbox-secrets", "/value")) else 16 * 1024
            )
        if scope["method"] == "POST" and re.fullmatch(
            r"/api/spaces/[^/]+/bots/[^/]+/sandbox/.*", scope["path"]
        ):
            limit = 65536
        if re.fullmatch(r"/api/spaces/[^/]+/voice/transcribe", scope["path"]):
            limit = self._max_voice_bytes
        elif re.fullmatch(
            r"/api/spaces/[^/]+/(?:decision-model|voice|phone-connections)(?:/.*)?", scope["path"]
        ):
            limit = 65536
        too_large = Response(status_code=404 if public_call else 413)
        if re.fullmatch(r"/api/spaces/[^/]+/me/memory/import/propose", scope["path"]):
            # A character is at most three bytes for each unit it is counted as.
            limit = 3 * self._max_import_characters
            too_large = problem_reply(Request(scope), import_too_long(self._max_import_characters))
            if _declared_length(headers_in) > limit:
                await too_large(scope, receive, respond)
                return
        elif re.fullmatch(r"/api/spaces/[^/]+/me/memory/import/save", scope["path"]):
            limit = max(limit, 6 * self._max_import_characters)
        if scope["method"] in {"POST", "PUT", "PATCH", "DELETE"}:
            body = bytearray()
            try:
                async with asyncio.timeout(_BODY_TIMEOUT_SECONDS):
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        part = message.get("body", b"")
                        if len(body) + len(part) > limit:
                            await too_large(scope, receive, respond)
                            return
                        body.extend(part)
                        if not message.get("more_body"):
                            break
            except TimeoutError:
                await Response(status_code=404 if public_call else 408)(scope, receive, respond)
                return
            delivered = False

            async def bounded() -> Message:
                nonlocal delivered
                if delivered:
                    return await receive()
                delivered = True
                payload = bytes(body)
                if private_input:
                    body[:] = bytes(len(body))
                return {"type": "http.request", "body": payload, "more_body": False}

            await self.app(scope, bounded, respond)
        else:
            await self.app(scope, receive, respond)
