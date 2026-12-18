"""Authenticated live-call WebSocket bridge with bounded frames and same-origin browser access."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.spaces import require_space
from drover.voice.protocols import LiveCallInput, LiveCallProvider

_MAX_AUDIO_FRAME = 1024 * 1024
_MAX_COMMAND = 64 * 1024


def call_routes(
    auth: Authentication, pool: DatabasePool, provider: LiveCallProvider | None
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/threads/{thread_id:uuid}")

    @router.get("/call")
    async def readiness(request: Request, space_id: UUID, thread_id: UUID) -> Response:
        user = await _access(auth, pool, request, space_id, thread_id)
        del user
        _origin(request.headers.get("origin"), request.url.scheme, request.url.netloc)
        if provider is None:
            raise Problem(409, "No live voice provider is configured.")
        return Response(status_code=426, headers={"Upgrade": "websocket"})

    async def call(websocket: WebSocket, space_id: UUID, thread_id: UUID) -> None:
        try:
            user = await _access(auth, pool, websocket, space_id, thread_id)  # type: ignore[arg-type]
            _origin(websocket.headers.get("origin"), websocket.url.scheme, websocket.url.netloc)
        except Problem:
            await websocket.close(code=1008)
            return
        if provider is None:
            await websocket.close(code=1013)
            return
        await websocket.accept()

        async def incoming() -> AsyncIterator[LiveCallInput]:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                binary = message.get("bytes")
                if binary is not None:
                    if len(binary) > _MAX_AUDIO_FRAME:
                        raise ValueError("audio frame")
                    yield binary
                    continue
                text = message.get("text")
                if not isinstance(text, str) or len(text.encode()) > _MAX_COMMAND:
                    raise ValueError("command frame")
                value = json.loads(text)
                if not isinstance(value, dict):
                    raise TypeError("command frame")
                yield value

        try:
            async for frame in provider.connect(space_id, user, thread_id, incoming()):
                if isinstance(frame, bytes):
                    if len(frame) > _MAX_AUDIO_FRAME:
                        raise ValueError("provider audio frame")
                    await websocket.send_bytes(frame)
                else:
                    encoded = json.dumps(frame, separators=(",", ":"), ensure_ascii=True)
                    if len(encoded) > _MAX_COMMAND:
                        raise ValueError("provider command frame")
                    await websocket.send_text(encoded)
        except (ValueError, TypeError, json.JSONDecodeError, WebSocketDisconnect):
            await websocket.close(code=1008)

    router.add_api_websocket_route("/call", call)
    return router


async def _access(
    auth: Authentication,
    pool: DatabasePool,
    request: Request,
    space: UUID,
    thread: UUID,
) -> UUID:
    identity = await auth.require(request)
    await require_space(pool, identity, space)
    async with TenantScope(pool.raw_pool, TenantContext(space, identity.user_id)).begin() as work:
        if not await work.connection.fetchval(
            "SELECT true FROM threads WHERE id=$1 AND archived_at IS NULL", thread
        ):
            raise Problem(404, "This conversation is not here.")
    return identity.user_id


def _origin(origin: str | None, scheme: str, authority: str) -> None:
    if not origin:
        return
    parsed = urlsplit(origin)
    expected = "https" if scheme in {"https", "wss"} else "http"
    if parsed.scheme != expected or parsed.netloc.casefold() != authority.casefold():
        raise Problem(403, "A live call can only be opened from DroverHand itself.")
