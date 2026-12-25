"""Authenticated live-call WebSocket bridge with bounded frames and same-origin browser access."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect

from drover.accounts.credentials import Identity
from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import DEFAULT, Policy
from drover.spaces import require_space
from drover.voice.media_worker import DEFAULT_LIMITS, NARROW_LIMITS, VideoLimits
from drover.voice.protocols import LiveCallInput, LiveCallProvider
from drover.voice.providers import VoiceProviderError
from drover.voice.realtime import RealtimeCallProvider
from drover.voice.video import OpenFace, Video

_CHECK_SECONDS = 15.0
_MAX_AUDIO_FRAME = 1024 * 1024
_MAX_COMMAND = 64 * 1024
_MAX_TRANSCRIPT = 200_000

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _CallAccess:
    identity: Identity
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
    auth: Authentication,
    pool: DatabasePool,
    provider: LiveCallProvider | None,
    face_for: Callable[[UUID, UUID, UUID, UUID, VideoLimits], OpenFace] | None = None,
    *,
    policy: Policy = DEFAULT,
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/threads/{thread_id:uuid}")

    @router.get("/call/capabilities")
    async def capabilities(request: Request, space_id: UUID, thread_id: UUID) -> dict[str, bool]:
        identity, _ = await auth.require_member(request, space_id)
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT t.id,
                          b.id AS bot_id,
                          b.avatar->>'talking_avatar_id' AS talking,
                          b.avatar->>'simli_face_id' AS simli,
                          EXISTS (
                              SELECT 1
                                FROM secrets s
                               WHERE s.space_id = b.space_id
                                 AND s.audience_user_id = $2
                                 AND s.kind = CASE
                                     WHEN b.avatar->>'talking_avatar_id' IS NOT NULL
                                         THEN 'talking_avatar_key'
                                     ELSE 'simli_key'
                                 END
                          ) AS key_present
                     FROM threads t
                     LEFT JOIN bots b ON b.id = t.bot_id
                    WHERE t.id = $1 AND t.bot_id<>t.space_id""",
                thread_id,
                UUID(int=0),
            )
        if row is None:
            raise Problem(404)
        video_available = (
            policy.enabled("AllowLiveAvatars")
            and row["bot_id"] is not None
            and bool(row["talking"] or row["simli"])
            and bool(row["key_present"])
        )
        return {"videoAvailable": video_available}

    @router.get("/call")
    async def readiness(request: Request, space_id: UUID, thread_id: UUID) -> Response:
        access = await _access(auth, pool, request, space_id, thread_id)
        _origin(request.headers.get("origin"), request.url.scheme, request.url.netloc)
        if provider is None:
            raise Problem(409, "No live voice provider is configured.")
        if isinstance(provider, RealtimeCallProvider):
            try:
                await provider.check_call(space_id, access.identity.user_id, thread_id)
            except VoiceProviderError as error:
                raise Problem(error.status, str(error)) from error
        raise Problem(426, "Open a live call as a WebSocket.")

    async def call(websocket: WebSocket, space_id: UUID, thread_id: UUID) -> None:
        try:
            access = await _access(auth, pool, websocket, space_id, thread_id)  # type: ignore[arg-type]
            if any(
                len(websocket.headers.getlist(key)) > 1
                for key in ("origin", "host", "authorization", "cookie")
            ):
                raise Problem(403)
            _origin(websocket.headers.get("origin"), websocket.url.scheme, websocket.url.netloc)
        except Problem:
            await websocket.close(code=1008)
            return
        if provider is None:
            await websocket.close(code=1013)
            return

        transcript = _CallTranscript()
        model: str | None = None

        accepted = asyncio.Event()
        writes = asyncio.Lock()

        async def send_frame(value: bytes | dict[str, object]) -> None:
            async with writes, asyncio.timeout(5):
                if isinstance(value, bytes):
                    await websocket.send_bytes(value)
                else:
                    await websocket.send_text(json.dumps(value, separators=(",", ":")))

        video = Video(
            face_for(
                space_id,
                access.identity.user_id,
                thread_id,
                access.bot,
                # Only a client that says it is narrow gets the smaller, slower pictures.
                NARROW_LIMITS
                if websocket.query_params.getlist("video") == ["narrow"]
                else DEFAULT_LIMITS,
            )
            if face_for
            else None,
            send_frame,
            binary=websocket.query_params.getlist("vf") == ["bin"],
            acks=websocket.query_params.getlist("va") == ["1"],
        )

        # A call that starts with its face holds its voice until the face has a picture or will show
        # none, so the two begin together.
        video_at_start = websocket.query_params.getlist("avatar") == ["1"]

        async def incoming() -> AsyncIterator[LiveCallInput]:
            await accepted.wait()
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                binary = message.get("bytes")
                if binary is not None:
                    if len(binary) > _MAX_AUDIO_FRAME:
                        raise ValueError("audio frame")
                    # What the person says before the call has begun for them is not heard.
                    if not video_at_start or video.ready.is_set():
                        yield binary
                    continue
                text = message.get("text")
                if not isinstance(text, str) or len(text.encode()) > _MAX_COMMAND:
                    raise ValueError("command frame")
                value = json.loads(text)
                if not isinstance(value, dict):
                    raise TypeError("command frame")
                if not await video.command(value):
                    yield value

        async def stream(source: LiveCallProvider) -> None:
            nonlocal model
            started = False
            began = time.monotonic()
            if video_at_start:
                # The face starts connecting while the model does. One the call never comes to show
                # is closed below.
                video.connect()
            events = source.connect(space_id, access.identity.user_id, thread_id, incoming())
            try:
                async for frame in events:
                    if not started:
                        if isinstance(frame, dict) and frame.get("type") == "failed":
                            await websocket.close(code=1013)
                            return
                        _log.info(
                            "The live model of a call opened in %d ms",
                            (time.monotonic() - began) * 1000,
                        )
                        await websocket.accept()
                        accepted.set()
                        started = True
                        if video_at_start:
                            video.start()
                            await video.ready.wait()
                            _log.info(
                                "A call that starts with its face began %d ms after it was asked for",
                                (time.monotonic() - began) * 1000,
                            )
                    if isinstance(frame, bytes):
                        if len(frame) > _MAX_AUDIO_FRAME:
                            raise ValueError("provider audio frame")
                        # Pictures give way to sound that is waiting for the socket.
                        video.sound_waiting += 1
                        try:
                            await send_frame(frame)
                        finally:
                            video.sound_waiting -= 1
                        video.observe(frame)
                        continue
                    model_value = frame.get("model")
                    if frame.get("type") == "ready" and isinstance(model_value, str):
                        model = model_value
                    # A call that hands work over or shows cards has its words written by its
                    # provider, which keeps them in order with the work and the cards.
                    exchange = (
                        None
                        if isinstance(source, RealtimeCallProvider)
                        and source.records_words(space_id, access.identity.user_id, thread_id)
                        else transcript.add(frame)
                    )
                    if exchange is not None:
                        await _persist_exchange(
                            pool,
                            source,
                            space_id,
                            thread_id,
                            access,
                            model,
                            *exchange,
                        )
                    encoded = json.dumps(frame, separators=(",", ":"), ensure_ascii=True)
                    if len(encoded) > _MAX_COMMAND:
                        raise ValueError("provider command frame")
                    async with writes, asyncio.timeout(5):
                        await websocket.send_text(encoded)
                    video.observe(frame)
                await video.stop()
                await websocket.close(code=1000 if started else 1013)
            finally:
                await video.stop()
                if hasattr(events, "aclose"):
                    await events.aclose()

        task = asyncio.create_task(stream(provider))
        try:
            while not task.done():
                done, _ = await asyncio.wait({task}, timeout=_CHECK_SECONDS)
                if not done:
                    async with asyncio.timeout(5):
                        if not await auth.accounts.current(access.identity):
                            raise Problem(401)
                        current = await _visible(pool, access.identity, space_id, thread_id)
                        if isinstance(
                            provider, RealtimeCallProvider
                        ) and not await provider.authorize_call(
                            space_id, access.identity.user_id, thread_id
                        ):
                            raise Problem(403)
                    if current != access:
                        raise Problem(403)
            await task
        except (Problem, TimeoutError, ValueError, TypeError):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await websocket.close(code=1008)
        except WebSocketDisconnect:
            return
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    router.add_api_websocket_route("/call", call)
    return router


async def _access(
    auth: Authentication,
    pool: DatabasePool,
    request: Request,
    space: UUID,
    thread: UUID,
) -> _CallAccess:
    return await _visible(pool, await auth.require(request), space, thread)


async def _visible(
    pool: DatabasePool, identity: Identity, space: UUID, thread: UUID
) -> _CallAccess:
    await require_space(pool, identity, space)
    async with TenantScope(pool.raw_pool, TenantContext(space, identity.user_id)).begin() as work:
        found = await work.connection.fetchrow(
            "SELECT audience_user_id,bot_id FROM threads WHERE id=$1 AND bot_id<>space_id AND archived_at IS NULL",
            thread,
        )
        if found is None:
            raise Problem(404, "This conversation is not here.")
    return _CallAccess(identity, found["audience_user_id"], found["bot_id"])


async def _persist_exchange(
    pool: DatabasePool,
    provider: LiveCallProvider,
    space: UUID,
    thread: UUID,
    access: _CallAccess,
    model: str | None,
    person: str,
    bot: str,
) -> None:
    if not person or not bot or len(person) > _MAX_TRANSCRIPT or len(bot) > _MAX_TRANSCRIPT:
        return
    async with TenantScope(
        pool.raw_pool, TenantContext(space, access.identity.user_id)
    ).begin() as work:
        locked = await work.connection.fetchrow(
            """SELECT id FROM threads WHERE id=$1 AND audience_user_id=$2 AND bot_id=$3
                 AND archived_at IS NULL
                 AND EXISTS(SELECT 1 FROM memberships WHERE space_id=$4 AND user_id=$5)
                 FOR UPDATE""",
            thread,
            access.audience,
            access.bot,
            space,
            access.identity.user_id,
        )
        if locked is None:
            return
        if isinstance(provider, RealtimeCallProvider) and not await provider.authorize_call(
            space, access.identity.user_id, thread, work
        ):
            raise Problem(403)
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
            access.identity.user_id,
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
    expected = "https" if scheme in {"https", "wss"} else "http"

    def address(value: str) -> tuple[str, str | None, int]:
        parsed = urlsplit(value)
        if (
            parsed.username is not None
            or parsed.scheme not in {"http", "https"}
            or not parsed.hostname
        ):
            raise ValueError
        return (
            parsed.scheme,
            parsed.hostname,
            parsed.port or (443 if parsed.scheme == "https" else 80),
        )

    try:
        actual = address(origin)
        public = os.getenv("DROVER_PUBLIC_URL", "")
        if actual == address(f"{expected}://{authority}") or public and actual == address(public):
            return
    except ValueError:
        pass
    raise Problem(403, "A live call can only be opened from DroverHand itself.")
