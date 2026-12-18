"""Optional avatar frames share the voice socket, never its microphone input."""

from __future__ import annotations

import asyncio
import base64
import struct
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Protocol

from drover.voice.frames import AvatarPcm

_MAGIC = b"DRVF\0\x01\xfa\xce"
_MAX_JPEG = 4 << 20


@dataclass(frozen=True, slots=True)
class Picture:
    jpeg: bytes = field(repr=False)
    answer: int | None = None
    audio_ms: int | None = None

    def encode(self, binary: bool) -> bytes | dict[str, object]:
        if not self.jpeg.startswith(b"\xff\xd8\xff") or len(self.jpeg) > _MAX_JPEG:
            raise ValueError("Invalid avatar frame")
        if binary:
            flags = int(self.answer is not None) + 2 * int(self.audio_ms is not None)
            return b"".join(
                (
                    _MAGIC,
                    struct.pack("<BI", flags, len(self.jpeg)),
                    struct.pack("<q", self.answer) if self.answer is not None else b"",
                    struct.pack("<i", self.audio_ms) if self.audio_ms is not None else b"",
                    self.jpeg,
                )
            )
        frame: dict[str, object] = {
            "type": "avatar_frame",
            "jpeg": base64.b64encode(self.jpeg).decode("ascii"),
        }
        if self.answer is not None:
            frame["avatarAnswer"] = self.answer
        if self.audio_ms is not None:
            frame["avatarAudioMs"] = self.audio_ms
        return frame


class Face(Protocol):
    async def speak(self, pcm: bytes) -> None: ...
    async def clear(self) -> None: ...
    def video(self) -> AsyncIterator[bytes]: ...


type OpenFace = Callable[[], AbstractAsyncContextManager[Face]]
type Send = Callable[[bytes | dict[str, object]], Awaitable[None]]


class Video:
    def __init__(self, factory: OpenFace | None, send: Send, *, binary: bool, acks: bool) -> None:
        self.factory = factory
        self.send = send
        self.binary = binary
        self.acks = acks
        self._sent = self._shown = 0
        self._answer = self._number = self._bytes = 0
        self._interrupted = False
        self._session: asyncio.Task[None] | None = None
        self._pending: Picture | None = None
        self._wake = asyncio.Event()
        self._audio: asyncio.Queue[tuple[int, int, bytes] | None] = asyncio.Queue(16)
        self._position: tuple[int, int] | None = None

    def start(self) -> None:
        if self._session and not self._session.done():
            return
        self._discard()
        self._session = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._session:
            self._session.cancel()
            await asyncio.gather(self._session, return_exceptions=True)
            self._session = None
        self._discard()

    def _discard(self) -> None:
        self._pending = None
        self._position = None
        self._wake.clear()
        while not self._audio.empty():
            self._audio.get_nowait()

    async def command(self, frame: dict[str, object]) -> bool:
        kind = frame.get("type")
        if kind == "video_on":
            self.start()
        elif kind == "video_off":
            await self.stop()
        elif kind == "avatar_ack":
            count = frame.get("frames")
            if type(count) is int and count > self._shown:
                self._shown = min(count, self._sent)
                self._wake.set()
        else:
            if kind == "interrupt":
                self._interrupt()
            return False
        return True

    def _interrupt(self) -> None:
        self._interrupted = True
        self._discard()
        self._audio.put_nowait(None)

    def observe(self, frame: bytes | dict[str, object]) -> None:
        if isinstance(frame, dict):
            if frame.get("type") == "person_started":
                self._interrupt()
            elif frame.get("type") in {"bot_said", "person_said"}:
                self._interrupted = False
                self._bytes = 0
            return
        self._number += 1
        if not self._bytes:
            self._answer = self._number
        start = self._bytes
        self._bytes += len(frame)
        if self._interrupted or not self._session or self._session.done():
            return
        for i in range(0, len(frame), 9000):
            if self._audio.full():
                # Clear late speech instead of replaying it over a subsequent answer.
                self._interrupt()
                return
            self._audio.put_nowait((self._answer, (start + i) // 48, frame[i : i + 9000]))

    async def _run(self) -> None:
        try:
            if self.factory is None:
                raise ValueError("Avatar unavailable")
            async with self.factory() as face, asyncio.TaskGroup() as tasks:
                tasks.create_task(self._speak(face))
                tasks.create_task(self._show())
                await self._watch(face)
        except Exception:  # noqa: BLE001 - an optional video provider cannot take down audio
            # Video failure must not end a voice call or expose a provider exception.
            try:
                async with asyncio.timeout(2):
                    await self.send({"type": "avatar_unavailable"})
            except (TimeoutError, OSError, RuntimeError):
                pass
        finally:
            self._discard()

    async def _speak(self, face: Face) -> None:
        converter = AvatarPcm()
        async with asyncio.timeout(5):
            await face.speak(bytes(3200))
        while True:
            item = await self._audio.get()
            async with asyncio.timeout(5):
                if item is None:
                    converter.reset()
                    self._position = None
                    await face.clear()
                else:
                    answer, ms, chunk = item
                    data = converter.from_call(chunk)
                    if data:
                        self._position = (answer, ms)
                        await face.speak(data)

    async def _watch(self, face: Face) -> None:
        frames = face.video()
        async with asyncio.timeout(15):
            frame = await anext(frames)
        while True:
            self._pending = Picture(frame, *(self._position or (None, None)))
            self._wake.set()
            pending = asyncio.create_task(_next(frames))
            try:
                done, _ = await asyncio.wait({pending}, timeout=4)
                if not done:
                    await self.send({"type": "avatar_stalled"})
                frame = await pending
            finally:
                if not pending.done():
                    pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)

    async def _show(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            if not self._pending or (self.acks and self._sent - self._shown >= 3):
                continue
            frame, self._pending = self._pending, None
            await self.send(frame.encode(self.binary))
            self._sent += 1


async def _next(frames: AsyncIterator[bytes]) -> bytes:
    return await anext(frames)
