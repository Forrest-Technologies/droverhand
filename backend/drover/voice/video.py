"""Optional avatar frames share the voice socket, never its microphone input."""

from __future__ import annotations

import asyncio
import base64
import logging
import struct
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Protocol

from drover.voice.avatar_signaling import AvatarFrame
from drover.voice.avatar_speech import AvatarSpeech
from drover.voice.frames import AvatarPcm

_MAGIC = b"DRVF\0\x01\xfa\xce"
_MAX_JPEG = 4 << 20
# How many pictures may be on their way to a client that says which ones it has shown.
MAX_FRAMES_IN_FLIGHT = 3
# A picture that waited this long for the socket is older than the one behind it.
_FRAME_LIFETIME = 0.25
_FIRST_PICTURE_SECONDS = 15
_STALL_SECONDS = 4
# A face that has shown nothing for this long after it stalled is closed, and the call goes on with its voice.
_GONE_SECONDS = 20
# While the call's sound waits for the socket, pictures go out at most this often, and take at most
# one part in this many of the socket's time: a link too slow for five pictures a second gets fewer.
_BACKLOG_INTERVAL = 0.2
_BACKLOG_SHARE = 4

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Picture:
    jpeg: bytes = field(repr=False)
    answer: int | None = None
    audio_ms: int | None = None

    def encode(self, binary: bool) -> bytes | dict[str, object]:
        # Not a Rust candidate: measured with a 40 kB picture, placing, framing and handing one to
        # the socket takes 22 us in binary and 72 us as JSON, under 0.2% of a core at 25 a second.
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
    def video(self) -> AsyncIterator[AvatarFrame]: ...


type OpenFace = Callable[[], AbstractAsyncContextManager[Face]]
type Send = Callable[[bytes | dict[str, object]], Awaitable[None]]


class Video:
    """The call's side of one live face: what the call says goes in, timed pictures come out.

    `connect` opens the face's session ahead of the call, so a call that starts with its face waits for
    the slower of the face and the voice and not for one after the other. `start` shows it. `ready` is
    set once the face has a first picture or will show none. `stop` closes a face whether or not the call
    ever showed it.
    """

    def __init__(
        self,
        factory: OpenFace | None,
        send: Send,
        *,
        binary: bool,
        acks: bool,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.factory = factory
        self.send = send
        self.binary = binary
        self.acks = acks
        self._clock = clock
        self._sent = self._shown = 0
        self._answer = self._number = self._bytes = 0
        self._person_started = False
        # Whether the whole of the newest answer was sent to the client, and of the one that the
        # person last talked over. An interruption is about the second.
        self._answer_said = False
        self._talked_over_said = False
        # Whether the person talked over an answer and no sound of the next one was sent yet.
        self._talked_over = False
        # Whether sound of the answer after that one was sent. The word of an interruption crosses
        # the network. When it comes later than that sound, the face has gone on already.
        self._went_on = False
        self._session: asyncio.Task[None] | None = None
        self.speech: AvatarSpeech | None = None
        self._pending: tuple[Picture, float] | None = None
        self._stalled = False
        self._wake = asyncio.Event()
        self._sound = asyncio.Event()
        self._showing = asyncio.Event()
        self._last_picture = clock()
        self._picture_seconds = 0.0
        # Set once the face has a picture to show or will show none.
        self.ready = asyncio.Event()
        # How many of the call's sound frames are waiting for the socket. The call counts them.
        self.sound_waiting = 0

    def connect(self) -> None:
        """Opens the face's session now. Its pictures are sent from `start` on."""
        if self._session and not self._session.done():
            return
        self._pending = None
        self._showing = asyncio.Event()
        self.ready = asyncio.Event()
        self._session = asyncio.create_task(self._run(self._showing, self.ready))

    def start(self) -> None:
        self.connect()
        self._showing.set()

    async def stop(self) -> None:
        if self._session:
            self._session.cancel()
            await asyncio.gather(self._session, return_exceptions=True)
            self._session = None
        self._pending = None

    async def command(self, frame: dict[str, object]) -> bool:
        kind = frame.get("type")
        if kind == "video_on":
            self.start()
        elif kind == "video_off":
            await self.stop()
        elif kind == "avatar_ack":
            count = frame.get("frames")
            if type(count) is int and (shown := min(count, self._sent)) > self._shown:
                self._shown = shown
                self._wake.set()
        else:
            if kind == "interrupt" and self.speech and not self._went_on:
                self.speech.interrupt(more=not self._talked_over_said)
            return False
        return True

    def observe(self, frame: bytes | dict[str, object]) -> None:
        """Called with each frame after the client was sent it, so the face says what was heard."""
        if isinstance(frame, dict):
            kind = frame.get("type")
            if kind == "bot_saying":
                self._answer_said = False
            elif kind == "bot_said":
                self._answer_said = self._talked_over_said = True
            if kind in {"bot_said", "person_said"}:
                interrupted = self.speech.resume() if self.speech else False
                if interrupted or self._person_started or kind == "bot_said":
                    self._bytes = 0
                if kind == "person_said":
                    self._person_started = False
            elif kind == "person_started":
                self._bytes = 0
                self._person_started = True
                self._talked_over_said = self._answer_said
                self._talked_over = True
                self._went_on = False
            return
        self._number += 1
        self._answer_said = False
        if self._talked_over and self._talked_over_said:
            self._talked_over = False
            self._went_on = True
            if self.speech and self.speech.unheard:
                self.speech.interrupt(more=False)
        if not self._bytes:
            self._answer = self._number
        if self.speech:
            self.speech.speak(frame, self._answer, self._bytes)
        self._bytes += len(frame)

    async def _run(self, showing: asyncio.Event, ready: asyncio.Event) -> None:
        speech = AvatarSpeech(self._clock, self._sound.set)
        began = time.monotonic()
        try:
            if self.factory is None:
                raise ValueError("Avatar unavailable")
            async with self.factory() as face:
                _log.info("The live avatar connected in %d ms", (time.monotonic() - began) * 1000)
                # Speech is taken from here on, and said in order behind the opening silence.
                speech.streaming = True
                self.speech = speech
                async with asyncio.timeout(5):
                    # A short silence lets the service show a face before the first answer.
                    await face.speak(bytes(3200))
                # The provider's session waits here for the call to show it.
                await showing.wait()
                async with asyncio.TaskGroup() as tasks:
                    tasks.create_task(self._speak(face, speech))
                    tasks.create_task(self._show())
                    await self._watch(face, speech, ready, began)
        except Exception as problem:  # noqa: BLE001 - an optional video provider cannot take down audio
            # Video failure must not end a voice call or expose a provider exception. A provider's
            # exception can carry a credential or a response body, so only its type is logged.
            cause: BaseException = problem
            while isinstance(cause, BaseExceptionGroup):
                cause = cause.exceptions[0]
            _log.warning("The live avatar stopped (%s)", type(cause).__name__)
            ready.set()
            # A face that failed ahead of its call says so once the call can be told.
            await showing.wait()
            try:
                async with asyncio.timeout(2):
                    await self.send({"type": "avatar_unavailable"})
            except (TimeoutError, OSError, RuntimeError):
                pass
        finally:
            ready.set()
            speech.streaming = False
            if self.speech is speech:
                self.speech = None
            self._pending = None
            self._stalled = False

    async def _speak(self, face: Face, speech: AvatarSpeech) -> None:
        converter = AvatarPcm()
        while True:
            while (item := speech.take()) is None:
                if speech.closed:
                    raise ValueError("The avatar fell behind the call")
                self._sound.clear()
                await self._sound.wait()
            async with asyncio.timeout(5):
                if not item:
                    converter.reset()
                    await face.clear()
                    speech.cleared()
                elif data := converter.from_call(item):
                    speech.sending()
                    await face.speak(data)

    async def _watch(
        self, face: Face, speech: AvatarSpeech, ready: asyncio.Event, began: float
    ) -> None:
        frames = face.video()
        async with asyncio.timeout(_FIRST_PICTURE_SECONDS):
            frame = await anext(frames)
        _log.info(
            "The live avatar gave its first picture %d ms after it began connecting",
            (time.monotonic() - began) * 1000,
        )
        while True:
            self._stalled = False
            shown, position = speech.place(frame.rtp_timestamp, frame.speaking)
            # A client shows no empty picture and so never says it has, which would use up its place.
            if shown and frame.jpeg:
                picture = (
                    Picture(frame.jpeg, position.answer, position.milliseconds)
                    if position
                    else Picture(frame.jpeg)
                )
                self._pending = (picture, self._clock())
                self._wake.set()
            # Told after the picture is on its way, so a call that waited for it begins with it.
            ready.set()
            pending = asyncio.create_task(_next(frames))
            try:
                done, _ = await asyncio.wait({pending}, timeout=_STALL_SECONDS)
                if not done:
                    self._stalled = True
                    self._pending = None
                    await self.send({"type": "avatar_stalled"})
                    # A picture that comes back is shown again. A face that stays gone is closed,
                    # which the call says with avatar_unavailable.
                    async with asyncio.timeout(_GONE_SECONDS):
                        frame = await asyncio.shield(pending)
                    continue
                frame = await pending
            finally:
                if not pending.done():
                    pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)

    async def _show(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            # The picture stays where it is, to be replaced by a newer one or sent on an ack.
            if not self._pending or (
                self.acks and self._sent - self._shown >= MAX_FRAMES_IN_FLIGHT
            ):
                continue
            (picture, queued), self._pending = self._pending, None
            now = self._clock()
            # The voice goes first: while sound waits for the socket, only an overdue picture is sent.
            rest = max(_BACKLOG_INTERVAL, _BACKLOG_SHARE * self._picture_seconds)
            behind = self.sound_waiting > 0 and now - self._last_picture < rest
            if self._stalled or behind or now - queued >= _FRAME_LIFETIME:
                continue
            await self.send(picture.encode(self.binary))
            self._sent += 1
            self._last_picture = self._clock()
            self._picture_seconds = self._last_picture - now


async def _next(frames: AsyncIterator[AvatarFrame]) -> AvatarFrame:
    return await anext(frames)
