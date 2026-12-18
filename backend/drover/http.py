"""HTTP invariants shared by the backend routes."""

from collections import OrderedDict
from dataclasses import dataclass
from http import HTTPStatus
from time import monotonic

from fastapi import Request
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_CSP = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'none'; frame-src 'none'"
)
_ACCOUNT_PATHS = frozenset(
    {
        "/api/setup",
        "/api/sign-in",
        "/api/register",
        "/api/account/password",
        "/api/account/appearance",
        "/api/account/style",
        "/api/password-reset",
        "/api/native/session",
        "/api/native/refresh",
    }
)


@dataclass
class Problem(Exception):
    status: int
    title: str = ""


def problem_reply(request: Request, error: Exception) -> Response:
    if not isinstance(error, Problem):
        raise error
    return JSONResponse(
        {"status": error.status, "title": error.title or HTTPStatus(error.status).phrase},
        status_code=error.status,
        media_type="application/problem+json",
    )


class Boundary:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._windows: OrderedDict[str, tuple[float, int]] = OrderedDict()

    def _permitted(self, address: str) -> bool:
        now = monotonic()
        while self._windows and next(iter(self._windows.values()))[0] <= now:
            self._windows.popitem(last=False)
        if address not in self._windows and len(self._windows) >= 65536:
            return False
        deadline, count = self._windows.get(address, (now + 60, 0))
        if count >= 10:
            return False
        self._windows[address] = deadline, count + 1
        return True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        api = path.lstrip("/").lower().split("/", 1)[0] == "api"

        async def respond(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("content-security-policy", _CSP)
                headers["x-content-type-options"] = "nosniff"
                headers["referrer-policy"] = "no-referrer"
                headers["x-frame-options"] = "DENY"
                if api:
                    headers.setdefault("cache-control", "no-store")
                if scope.get("scheme") == "https":
                    headers["strict-transport-security"] = "max-age=15552000"
            await send(message)

        if api and "//" in path:
            await Response(status_code=404)(scope, receive, respond)
            return
        if api and path.endswith("/"):
            scope = dict(scope, path=path[:-1])
        if scope["method"] == "POST" and scope["path"] in _ACCOUNT_PATHS:
            peer = scope.get("client")
            if not self._permitted(peer[0] if peer else "unknown"):
                await Response(status_code=429)(scope, receive, respond)
                return
        limit = 65536 if scope["path"] in _ACCOUNT_PATHS else 1048576
        if scope["method"] in {"POST", "PUT", "PATCH", "DELETE"}:
            body = bytearray()
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                part = message.get("body", b"")
                if len(body) + len(part) > limit:
                    await Response(status_code=413)(scope, receive, respond)
                    return
                body.extend(part)
                if not message.get("more_body"):
                    break
            delivered = False

            async def bounded() -> Message:
                nonlocal delivered
                if delivered:
                    return await receive()
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            await self.app(scope, bounded, respond)
        else:
            await self.app(scope, receive, respond)
