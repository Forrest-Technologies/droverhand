"""Authenticated live-call WebSocket bridge with bounded frames and same-origin browser access."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.ids import uuid7
from drover.spaces import require_space
from drover.voice.protocols import LiveCallInput, LiveCallProvider

_MAX_AUDIO_FRAME = 1024 * 1024
_MAX_COMMAND = 64 * 1024
_MAX_TRANSCRIPT = 200_000


@dataclass(frozen=True, slots=True)
class _CallAccess:
    user: UUID
    audience: UUID
    bot: UUID


@dataclass(slots=True)
class _CallTranscript:
    person: list[str] = field(default_factory=list)

    def add(self, frame: dict[str, object]) -> tuple[str, str] | None:
        kind = frame.get("type")
        text = frame.get("text")
        if not isinstance(text, str) or not text.strip():
            return None
        if kind == "person_said":
            if sum(map(len, self.person)) + len(text) <= _MAX_TRANSCRIPT:
                self.person.append(text)
            return None
        if kind != "bot_said" or not self.person:
            return None
        person = "".join(self.person).strip()
        self.person.clear()
        return (person, text.strip()) if person else None


def call_routes(
    auth: Authentication, pool: DatabasePool, provider: LiveCallProvider | None
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/threads/{thread_id:uuid}")

    @router.get("/call")
    async def readiness(request: Request, space_id: UUID, thread_id: UUID) -> Response:
        await _access(auth, pool, request, space_id, thread_id)
        _origin(request.headers.get("origin"), request.url.scheme, request.url.netloc)
        if provider is None:
            raise Problem(409, "No live voice provider is configured.")
        return Response(status_code=426, headers={"Upgrade": "websocket"})

    async def call(websocket: WebSocket, space_id: UUID, thread_id: UUID) -> None:
        try:
            access = await _access(auth, pool, websocket, space_id, thread_id)  # type: ignore[arg-type]
            _origin(websocket.headers.get("origin"), websocket.url.scheme, websocket.url.netloc)
        except Problem:
            await websocket.close(code=1008)
            return
        if provider is None:
            await websocket.close(code=1013)
            return
        await websocket.accept()
        transcript = _CallTranscript()
        model: str | None = None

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
            async for frame in provider.connect(space_id, access.user, thread_id, incoming()):
                if isinstance(frame, bytes):
                    if len(frame) > _MAX_AUDIO_FRAME:
                        raise ValueError("provider audio frame")
                    await websocket.send_bytes(frame)
                else:
                    model_value = frame.get("model")
                    if frame.get("type") == "ready" and isinstance(model_value, str):
                        model = model_value
                    exchange = transcript.add(frame)
                    if exchange is not None:
                        await _persist_exchange(pool, space_id, thread_id, access, model, *exchange)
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
) -> _CallAccess:
    identity = await auth.require(request)
    await require_space(pool, identity, space)
    async with TenantScope(pool.raw_pool, TenantContext(space, identity.user_id)).begin() as work:
        found = await work.connection.fetchrow(
            "SELECT audience_user_id,bot_id FROM threads WHERE id=$1 AND archived_at IS NULL",
            thread,
        )
        if found is None:
            raise Problem(404, "This conversation is not here.")
    return _CallAccess(identity.user_id, found["audience_user_id"], found["bot_id"])


async def _persist_exchange(
    pool: DatabasePool,
    space: UUID,
    thread: UUID,
    access: _CallAccess,
    model: str | None,
    person: str,
    bot: str,
) -> None:
    if not person or not bot or len(person) > _MAX_TRANSCRIPT or len(bot) > _MAX_TRANSCRIPT:
        return
    async with TenantScope(pool.raw_pool, TenantContext(space, access.user)).begin() as work:
        locked = await work.connection.fetchrow(
            """SELECT id FROM threads WHERE id=$1 AND audience_user_id=$2 AND bot_id=$3
                 AND archived_at IS NULL FOR UPDATE""",
            thread,
            access.audience,
            access.bot,
        )
        if locked is None:
            return
        last = await work.connection.fetchrow(
            """SELECT id,position FROM messages WHERE thread_id=$1 AND position IS NOT NULL
                 AND shelved_at IS NULL ORDER BY position DESC LIMIT 1""",
            thread,
        )
        position = int(last["position"]) + 1 if last is not None else 1
        parent = last["id"] if last is not None else None
        person_id = uuid7()
        await work.connection.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                 author_user_id,parts,parent_id)
               VALUES($1,$2,$3,$4,$5,'user',$6,$7,$8)""",
            person_id,
            space,
            access.audience,
            thread,
            position,
            access.user,
            json.dumps([{"type": "text", "text": person}]),
            parent,
        )
        await work.connection.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                 author_bot_id,parts,parent_id,model)
               VALUES($1,$2,$3,$4,$5,'assistant',$6,$7,$8,$9)""",
            uuid7(),
            space,
            access.audience,
            thread,
            position + 1,
            access.bot,
            json.dumps([{"type": "text", "text": bot}]),
            person_id,
            model,
        )
        await work.connection.execute(
            "UPDATE threads SET last_activity_at=clock_timestamp() WHERE id=$1", thread
        )
        await work.commit()


def _origin(origin: str | None, scheme: str, authority: str) -> None:
    if not origin:
        return
    parsed = urlsplit(origin)
    expected = "https" if scheme in {"https", "wss"} else "http"
    if parsed.scheme != expected or parsed.netloc.casefold() != authority.casefold():
        raise Problem(403, "A live call can only be opened from DroverHand itself.")
