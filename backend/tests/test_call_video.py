"""A call that starts with its face: the two connect side by side and begin together."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

import asyncpg
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from starlette.types import Message, Scope
from test_files_postgres import _client, _seed
from test_voice_postgres import SyntheticRealtime

from drover.accounts.credentials import Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.http import Problem, problem_reply
from drover.voice import calls
from drover.voice.avatar_signaling import AvatarFrame
from drover.voice.media_worker import DEFAULT_LIMITS, NARROW_LIMITS, VideoLimits
from drover.voice.protocols import LiveCallInput, LiveCallOutput

_JPEG = b"\xff\xd8\xff\x01"


class Face:
    def __init__(self) -> None:
        self.opened = asyncio.Event()
        self.closed = asyncio.Event()
        self.pictures: asyncio.Queue[AvatarFrame] = asyncio.Queue()
        self.limits: VideoLimits | None = None

    def for_call(self, *_: UUID, limits: VideoLimits) -> object:
        self.limits = limits

        @asynccontextmanager
        async def open_face() -> AsyncIterator[Face]:
            self.opened.set()
            try:
                yield self
            finally:
                self.closed.set()

        return open_face

    async def speak(self, pcm: bytes) -> None:
        del pcm

    async def clear(self) -> None:
        return

    async def video(self) -> AsyncIterator[AvatarFrame]:
        while True:
            yield await self.pictures.get()


class Model(SyntheticRealtime):
    """A live model that opens only once it has seen the face connecting beside it."""

    def __init__(self, face: Face, *, refuses: bool = False) -> None:
        super().__init__()
        self.face = face
        self.refuses = refuses
        self.heard: list[bytes] = []
        self.closed = asyncio.Event()

    async def connect(
        self, space_id: UUID, user_id: UUID, thread_id: UUID, incoming: AsyncIterator[LiveCallInput]
    ) -> AsyncIterator[LiveCallOutput]:
        try:
            async with asyncio.timeout(5):
                await self.face.opened.wait()
            if self.refuses:
                yield {"type": "failed", "message": "refused"}
                return
            # As the real provider does, the person's side is read beside the model's from the start.
            heard: asyncio.Queue[bool] = asyncio.Queue()

            async def listen() -> None:
                async for item in incoming:
                    if isinstance(item, bytes):
                        self.heard.append(item)
                        heard.put_nowait(True)
                heard.put_nowait(False)

            listening = asyncio.create_task(listen())
            try:
                yield {"type": "ready", "model": "synthetic"}
                yield b"\x00\x00" * 240
                while await heard.get():
                    yield {"type": "person_started"}
            finally:
                listening.cancel()
                await asyncio.gather(listening, return_exceptions=True)
        finally:
            self.closed.set()


async def _call(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool, model: Model, face: Face
) -> tuple[FastAPI, Scope]:
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    async with await _client(create_app(app_pool, tickets), tickets, owner) as client:
        thread = (await client.put(f"/api/spaces/{space}/bots/{bot}/main-thread")).json()["id"]
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        calls.call_routes(
            Authentication(Accounts(app_pool), tickets),
            app_pool,
            model,
            lambda *ids: face.for_call(*ids[:4], limits=ids[4]),  # type: ignore[arg-type]
        )
    )
    path = f"/api/spaces/{space}/threads/{thread}/call"
    scope: Scope = {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"avatar=1&va=1&video=narrow",
        "scheme": "wss",
        "headers": [
            (b"host", b"app.example.test"),
            (b"cookie", b"__Host-Drover.Session=" + tickets.issue("session", owner).encode()),
            (b"origin", b"https://app.example.test"),
        ],
        "subprotocols": [],
    }
    return app, scope


def _kinds(sent: list[Message]) -> list[str]:
    kinds = []
    for message in sent:
        if "text" in message and message["text"] is not None:
            kinds.append(json.loads(message["text"])["type"])
        elif message.get("bytes") is not None:
            kinds.append("sound")
        else:
            kinds.append(message["type"])
    return kinds


async def test_a_call_that_starts_with_its_face_connects_both_at_once_and_begins_with_a_picture(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    face = Face()
    model = Model(face)
    app, scope = await _call(database, app_pool, model, face)
    sent: list[Message] = []
    changed = asyncio.Event()

    async def send(message: Message) -> None:
        sent.append(message)
        changed.set()

    async def until(kind: str) -> None:
        while kind not in _kinds(sent):
            changed.clear()
            await changed.wait()

    inputs: asyncio.Queue[Message] = asyncio.Queue()
    inputs.put_nowait({"type": "websocket.connect"})
    async with asyncio.timeout(10):
        running = asyncio.create_task(app(scope, inputs.get, send))
        # The model only opens because the face was already connecting: the two waits do not add up.
        await until("websocket.accept")
        assert face.limits == NARROW_LIMITS != DEFAULT_LIMITS
        # The voice is held, and what the person says meanwhile is not heard.
        inputs.put_nowait({"type": "websocket.receive", "bytes": b"early"})
        await asyncio.sleep(0.05)
        assert _kinds(sent) == ["websocket.accept"]
        face.pictures.put_nowait(AvatarFrame(_JPEG, 0))
        await until("sound")
        inputs.put_nowait({"type": "websocket.receive", "bytes": b"later"})
        await until("person_started")
        assert model.heard == [b"later"]
        kinds = _kinds(sent)
        assert kinds.index("avatar_frame") < kinds.index("ready") < kinds.index("sound")
        inputs.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await running
        await face.closed.wait()
        await model.closed.wait()


async def test_a_face_connected_for_a_call_the_model_refuses_is_closed(
    database: asyncpg.Connection[asyncpg.Record], app_pool: DatabasePool
) -> None:
    face = Face()
    model = Model(face, refuses=True)
    app, scope = await _call(database, app_pool, model, face)
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    inputs: asyncio.Queue[Message] = asyncio.Queue()
    inputs.put_nowait({"type": "websocket.connect"})
    async with asyncio.timeout(10):
        await app(scope, inputs.get, send)
        await face.closed.wait()
    assert [message["type"] for message in sent] == ["websocket.close"]
    assert sent[0]["code"] == 1013


async def test_a_call_whose_face_shows_no_picture_still_begins(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from drover.voice import video

    monkeypatch.setattr(video, "_FIRST_PICTURE_SECONDS", 0.05)
    face = Face()
    model = Model(face)
    app, scope = await _call(database, app_pool, model, face)
    sent: list[Message] = []
    began = asyncio.Event()

    async def send(message: Message) -> None:
        sent.append(message)
        if message.get("bytes") is not None:
            began.set()

    inputs: asyncio.Queue[Message] = asyncio.Queue()
    inputs.put_nowait({"type": "websocket.connect"})
    async with asyncio.timeout(10):
        running = asyncio.create_task(app(scope, inputs.get, send))
        await began.wait()
        kinds = _kinds(sent)
        assert "avatar_unavailable" in kinds and "avatar_frame" not in kinds
        assert kinds.index("ready") < kinds.index("sound")
        inputs.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await running
        await face.closed.wait()
