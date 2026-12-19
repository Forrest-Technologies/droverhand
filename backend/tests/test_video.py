"""Synthetic avatar session and exact VoiceCallBinary fixtures."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
import pytest

from drover.data import DatabasePool
from drover.voice.avatar_signaling import AvatarFrame
from drover.voice.video import Picture, Video

_JPEG = b"\xff\xd8\xff\xd9"


def _frame(jpeg: bytes = _JPEG) -> AvatarFrame:
    return AvatarFrame(jpeg, 9000)


def test_voice_frame_encoding() -> None:
    header = bytes.fromhex("44 52 56 46 00 01 fa ce")
    assert Picture(_JPEG).encode(True) == header + bytes.fromhex("00 04 00 00 00") + _JPEG
    picture = Picture(_JPEG, 513, 234)
    assert (
        picture.encode(True)
        == header + bytes.fromhex("03 04 00 00 00 01 02 00 00 00 00 00 00 ea 00 00 00") + _JPEG
    )
    assert picture.encode(False) == {
        "type": "avatar_frame",
        "jpeg": base64.b64encode(_JPEG).decode(),
        "avatarAudioMs": 234,
        "avatarAnswer": 513,
    }
    assert "avatarAnswer" not in Picture(_JPEG).encode(False)
    with pytest.raises(ValueError):
        Picture(b"x").encode(True)


class SyntheticFace:
    def __init__(self) -> None:
        self.audio: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.images: asyncio.Queue[AvatarFrame] = asyncio.Queue()
        self.closed = False

    @asynccontextmanager
    async def open(self) -> AsyncIterator[SyntheticFace]:
        try:
            yield self
        finally:
            self.closed = True

    async def speak(self, pcm: bytes) -> None:
        self.audio.put_nowait(pcm)

    async def clear(self) -> None:
        self.audio.put_nowait(None)

    async def video(self) -> AsyncIterator[AvatarFrame]:
        while True:
            yield await self.images.get()
            self.images.task_done()


async def test_avatar_backpressure_interrupt_and_stop() -> None:
    face = SyntheticFace()
    sent: asyncio.Queue[bytes | dict[str, object]] = asyncio.Queue()
    video = Video(face.open, sent.put, binary=True, acks=True)
    async with asyncio.timeout(3):
        assert await video.command({"type": "video_on"})
        try:
            assert await face.audio.get() == bytes(3200)
            video.observe(bytes(4800))
            assert await face.audio.get() == bytes(3200)
            for _ in range(3):
                face.images.put_nowait(_frame())
                assert await sent.get() == Picture(_JPEG, 1, 0).encode(True)
            face.images.put_nowait(_frame(_JPEG + b"a"))
            face.images.put_nowait(_frame(_JPEG + b"b"))
            await face.images.join()
            assert sent.empty()
            await video.command({"type": "avatar_ack", "frames": 1})
            assert await sent.get() == Picture(_JPEG + b"b", 1, 0).encode(True)
            assert not await video.command({"type": "interrupt"})
            assert await face.audio.get() is None
            video.observe(bytes(4800))
            assert face.audio.empty()
            video.observe({"type": "person_said", "text": "resume"})
            video.observe(bytes(6))
            assert await face.audio.get() == bytes(4)
            await video.command({"type": "avatar_ack", "frames": 2})
            face.images.put_nowait(_frame())
            assert await sent.get() == Picture(_JPEG, 3, 0).encode(True)
        finally:
            await video.command({"type": "video_off"})
        assert face.closed and sent.empty()


async def test_unavailable_video_keeps_voice_commands() -> None:
    sent: asyncio.Queue[bytes | dict[str, object]] = asyncio.Queue()
    video = Video(None, sent.put, binary=False, acks=False)
    video.start()
    assert await asyncio.wait_for(sent.get(), 1) == {"type": "avatar_unavailable"}
    assert not await video.command({"type": "hangup"})
    await video.stop()


async def test_key_rotation_ends_original_face_grant(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import secrets
    from unittest.mock import AsyncMock
    from uuid import uuid4

    from test_avatar_signaling import SyntheticPeer
    from test_connectors_postgres import _seed

    from drover.policy import DEFAULT
    from drover.vault import Vault
    from drover.voice.avatar_signaling import SimliSignalingProvider
    from drover.voice.avatars import AvatarConnections
    from drover.voice.call_faces import CallFaces

    seed = await _seed(database)
    face = str(uuid4())
    await database.execute(
        """UPDATE bots SET avatar=jsonb_build_object('simli_face_id',$2::text) WHERE id=$1""",
        seed.bot,
        face,
    )
    vault = Vault([secrets.token_bytes(32)])
    connections = AvatarConnections(app_pool, vault, DEFAULT)
    await connections.save(seed.space, seed.owner, "simli_key", secrets.token_hex(16), "simli")
    provider = AsyncMock()
    monkeypatch.setattr(SimliSignalingProvider, "open", provider)
    faces = CallFaces(app_pool, vault, DEFAULT, lambda _limits: SyntheticPeer())
    factory = faces.for_call(seed.space, seed.owner, seed.thread, seed.bot)
    async with factory():
        assert provider.await_args is not None
        assert provider.await_args.args[1] == face
        allowed = provider.await_args.args[-1]
        assert await allowed()
        with pytest.raises(ValueError):
            async with factory():
                raise AssertionError
        await connections.save(seed.space, seed.owner, "simli_key", secrets.token_hex(16), "simli")
        await asyncio.sleep(1.02)
        assert not await allowed()
    await database.execute("UPDATE threads SET archived_at=now() WHERE id=$1", seed.thread)
    with pytest.raises(ValueError):
        async with factory():
            raise AssertionError
    provider.assert_awaited_once()
