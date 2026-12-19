"""Whole avatar sessions: each provider's signaling, real media on loopback, and how they end."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

import pytest
from media_provider import ProviderPeer
from test_avatar_signaling import RestFactory, SyntheticRest

from drover.voice.avatar_signaling import (
    AvatarFrame,
    AvatarSession,
    AvatarSignalingError,
    IceServer,
    SignalingSocket,
    SimliSignalingProvider,
    SocketMessage,
    TalkingAvatarSignalingProvider,
)
from drover.voice.media_peer import MediaPeer
from drover.voice.video import Face, Video

RED = base64.b64decode(
    "AAAAAWdCwArZCWwEQAAAAwBAAAAHo8SJkgAAAAFoy4PLIAAAAWWIhAS8RigACovHAAEo2OAAL60nXXg="
)


class LoopbackPeer(MediaPeer):
    """The real peer, bound to loopback. Providers always ask for public addresses only."""

    def __init__(self) -> None:
        super().__init__(local_address="127.0.0.1")
        self.asked: list[tuple[tuple[IceServer, ...], bool]] = []

    async def gather_ice(
        self,
        servers: tuple[IceServer, ...],
        *,
        allow_private_network: bool,
        total_timeout_seconds: float,
        post_success_grace_seconds: float,
    ) -> None:
        self.asked.append((servers, allow_private_network))
        await super().gather_ice(
            (),
            allow_private_network=True,
            total_timeout_seconds=total_timeout_seconds,
            post_success_grace_seconds=post_success_grace_seconds,
        )


class ProviderSocket:
    """The provider's signaling service, with a sending media peer behind it."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.media = ProviderPeer()
        self.incoming: asyncio.Queue[SocketMessage | None] = asyncio.Queue()
        self.heard: asyncio.Queue[str | bytes] = asyncio.Queue()
        self.closed = False
        self._work: list[asyncio.Task[None]] = []
        self._sending: asyncio.Task[None] | None = None

    def say(self, value: str | dict[str, object]) -> None:
        text = value if isinstance(value, str) else json.dumps(value)
        self.incoming.put_nowait(SocketMessage("text", text))

    async def send_text(self, value: str) -> None:
        self.heard.put_nowait(value)
        if self.kind == "simli":
            if value.startswith("{") and json.loads(value).get("type") == "offer":
                self.say(
                    {"type": "answer", "sdp": await self.media.answer(json.loads(value)["sdp"])}
                )
                self._work.append(asyncio.create_task(self._connect("START")))
            return
        message = json.loads(value)
        if message["type"] == "start":
            self.say({"type": "ready"})
        elif message["type"] == "view":
            self.say(
                {
                    "type": "view_offer",
                    "id": message["id"],
                    "viewId": "view-1",
                    "sdp": await self.media.offer(),
                }
            )
        elif message["type"] == "view_answer":
            await self.media.accept(message["sdp"])
            self.say({"type": "view_ready", "id": message["id"]})
            self._work.append(asyncio.create_task(self._connect(None)))

    async def _connect(self, then: str | None) -> None:
        await self.media.connect()
        if then:
            self.say(then)
        self._sending = asyncio.create_task(self._send())

    async def _send(self) -> None:
        timestamp = 0
        while True:
            timestamp += 3000
            await self.media.send_access_unit(RED, timestamp)
            await asyncio.sleep(0.02)

    async def send_bytes(self, value: bytes) -> None:
        self.heard.put_nowait(value)

    async def receive(self) -> SocketMessage | None:
        return await self.incoming.get()

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.incoming.put_nowait(None)

    async def stop(self) -> None:
        for task in (*self._work, self._sending):
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        await self.media.close()


@pytest.fixture(autouse=True)
async def deadline() -> AsyncIterator[None]:
    async with asyncio.timeout(30):
        yield


def _children() -> set[int]:
    with suppress(OSError), open(f"/proc/self/task/{os.getpid()}/children") as listing:
        return {int(item) for item in listing.read().split()}
    return set()


class Opened:
    def __init__(self, kind: str) -> None:
        self.socket = ProviderSocket(kind)
        self.peer = LoopbackPeer()
        self.allowed = True
        self.session: AvatarSession | None = None

    async def access(self) -> bool:
        return self.allowed

    async def open(self) -> AvatarSession:
        async def socket(address: str) -> SignalingSocket:
            return self.socket

        if self.socket.kind == "simli":
            self.session = await SimliSignalingProvider(
                rest_factory=RestFactory(SyntheticRest()),
                socket_factory=socket,
                revocation_interval_seconds=0.05,
            ).open("key-value", "face-id", self.peer, self.access)
        else:
            self.session = await TalkingAvatarSignalingProvider(
                socket_factory=socket, revocation_interval_seconds=0.05
            ).open("key-value", "face-id", self.peer, self.access)
        return self.session


@asynccontextmanager
async def opened(kind: str) -> AsyncIterator[Opened]:
    before = _children()
    found = Opened(kind)
    try:
        yield found
    finally:
        if found.session:
            await found.session.close()
        await found.peer.close()
        await found.socket.stop()
    assert _children() == before


async def _picture(session: AvatarSession, speaking: bool | None = None) -> AvatarFrame:
    frames = session.video()
    try:
        async for frame in frames:
            if speaking is None or frame.speaking is speaking:
                return frame
    finally:
        await frames.aclose()
    raise AssertionError("The pictures ended")


async def test_simli_opens_after_it_is_ready_and_pictures_say_whether_the_face_is_talking() -> None:
    async with opened("simli") as call:
        session = await call.open()
        # Simli is asked through the servers it named, and never over a private network.
        assert call.peer.asked == [
            (
                (
                    IceServer("turn:relay.example.test:3478?transport=udp", "user", "credential"),
                    IceServer("stun:stun.example.test:3478"),
                ),
                False,
            )
        ]
        first = await _picture(session)
        assert first.jpeg[:3] == b"\xff\xd8\xff" and first.rtp_timestamp is not None
        assert first.rtp_timestamp % 3000 == 0 and first.speaking is False
        call.socket.say("SPEAK")
        assert (await _picture(session, True)).speaking is True
        call.socket.say("SILENT")
        assert (await _picture(session, False)).speaking is False

        await session.speak(bytes(3200))
        await session.interrupt()
        heard = [await call.socket.heard.get() for _ in range(3)]
        assert heard[1:] == [bytes(3200), "SKIP"]


async def test_talking_avatar_answers_the_offered_view_and_shows_its_pictures() -> None:
    async with opened("talking") as call:
        session = await call.open()
        assert call.peer.asked[0][1] is False
        first = await _picture(session)
        assert first.jpeg[:3] == b"\xff\xd8\xff" and first.speaking is False
        call.socket.say({"type": "speech_started"})
        assert (await _picture(session, True)).speaking is True
        call.socket.say({"type": "speech_ended"})
        assert (await _picture(session, False)).speaking is False
        start = json.loads(str(await call.socket.heard.get()))
        assert start["type"] == "start" and start["output"] == "direct"


@pytest.mark.parametrize("kind", ["simli", "talking"])
async def test_access_taken_away_mid_stream_ends_the_pictures_and_the_media(kind: str) -> None:
    async with opened(kind) as call:
        before = _children()
        session = await call.open()
        await _picture(session)
        assert len(_children() - before) == 1

        frames = session.video()
        await anext(frames)
        call.allowed = False
        with pytest.raises((StopAsyncIteration, AvatarSignalingError)):
            while True:
                await anext(frames)
        await frames.aclose()
        # The next picture or the periodic check notices, whichever comes first.
        with pytest.raises(AvatarSignalingError):
            await session.speak(bytes(320))
        async with asyncio.timeout(2):
            await session._revocation
        assert session.ended and call.peer.counters.pictures > 0
        # Ending waited for the decoder process and the media sockets to go.
        assert _children() == before
        assert call.socket.closed


@pytest.mark.parametrize(
    ("kind", "failure"),
    [("simli", "ERROR"), ("simli", None), ("talking", {"type": "error"}), ("talking", None)],
)
async def test_a_provider_failure_mid_stream_tells_the_call_the_avatar_is_unavailable(
    kind: str, failure: str | dict[str, object] | None
) -> None:
    sent: asyncio.Queue[bytes | dict[str, object]] = asyncio.Queue()
    async with opened(kind) as call:

        @asynccontextmanager
        async def face() -> AsyncIterator[Face]:
            async with await call.open() as session:
                yield _SessionFace(session)

        video = Video(face, sent.put, binary=True, acks=False)
        video.start()
        try:
            picture = await sent.get()
            assert isinstance(picture, bytes) and b"\xff\xd8\xff" in picture
            if failure is None:
                await call.socket.close()
            else:
                call.socket.say(failure)
            while (frame := await sent.get()) != {"type": "avatar_unavailable"}:
                assert isinstance(frame, bytes)
            assert call.session is not None and call.session.ended
            # The call's voice carries on.
            video.observe(bytes(4800))
            assert not await video.command({"type": "hangup"})
        finally:
            await video.stop()


async def test_a_provider_that_never_connects_its_media_fails_setup_and_leaves_nothing() -> None:
    async with opened("simli") as call:

        async def never(then: str | None) -> None:
            await asyncio.sleep(3600)

        call.socket._connect = never  # type: ignore[method-assign]
        opening = asyncio.create_task(call.open())
        await asyncio.sleep(0.5)
        opening.cancel()
        with pytest.raises(asyncio.CancelledError):
            await opening
        assert call.socket.closed


class _SessionFace:
    def __init__(self, session: AvatarSession) -> None:
        self._session = session

    async def speak(self, pcm: bytes) -> None:
        await self._session.speak(pcm)

    async def clear(self) -> None:
        await self._session.interrupt()

    def video(self) -> AsyncIterator[AvatarFrame]:
        return self._session.video()
