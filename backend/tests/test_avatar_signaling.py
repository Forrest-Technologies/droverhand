from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from struct import unpack
from typing import Self, cast

import pytest

from drover.providers.transport import JsonResponse
from drover.voice import avatar_signaling
from drover.voice.avatar_signaling import (
    AvatarAccessRevoked,
    AvatarFrame,
    AvatarSignalingError,
    IceServer,
    JsonTransport,
    Peer,
    SignalingSocket,
    SimliSignalingProvider,
    SocketMessage,
    TalkingAvatarSignalingProvider,
)


class SyntheticSocket:
    def __init__(self, messages: tuple[SocketMessage | None, ...]) -> None:
        self.incoming: asyncio.Queue[SocketMessage | None] = asyncio.Queue()
        for message in messages:
            self.incoming.put_nowait(message)
        self.sent_text: list[str] = []
        self.sent_bytes: list[bytes] = []
        self.closed = False
        self.sent = asyncio.Event()

    async def send_text(self, value: str) -> None:
        self.sent_text.append(value)
        self.sent.set()

    async def send_bytes(self, value: bytes) -> None:
        self.sent_bytes.append(value)

    async def receive(self) -> SocketMessage | None:
        return await self.incoming.get()

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.incoming.put_nowait(None)


class SyntheticPeer:
    def __init__(self) -> None:
        self.ice: list[tuple[tuple[IceServer, ...], bool, float, float]] = []
        self.accepted: list[str] = []
        self.answered: list[str] = []
        self.connected = False
        self.closed = False
        self.closed_event = asyncio.Event()
        self.frames: asyncio.Queue[AvatarFrame | None] = asyncio.Queue()

    async def gather_ice(
        self,
        servers: tuple[IceServer, ...],
        *,
        allow_private_network: bool,
        total_timeout_seconds: float,
        post_success_grace_seconds: float,
    ) -> None:
        self.ice.append(
            (
                servers,
                allow_private_network,
                total_timeout_seconds,
                post_success_grace_seconds,
            )
        )

    async def create_offer(self) -> str:
        return "v=0\r\ns=local-offer"

    async def accept_answer(self, sdp: str) -> None:
        self.accepted.append(sdp)

    async def create_answer(self, sdp: str) -> str:
        self.answered.append(sdp)
        return "v=0\r\ns=local-answer"

    async def connect(self) -> None:
        self.connected = True

    async def video(
        self, speaking: Callable[[], bool | None] | None = None
    ) -> AsyncGenerator[AvatarFrame]:
        del speaking
        while (frame := await self.frames.get()) is not None:
            yield frame

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.closed_event.set()
            self.frames.put_nowait(None)


class SyntheticRest(JsonTransport):
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict[str, str] | None, object | None]] = []
        self.closed = False

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: object | None = None,
    ) -> JsonResponse:
        self.requests.append((method, path, headers, body))
        if path == "/compose/token":
            return JsonResponse(200, {"session_token": "token with punctuation/+"})
        return JsonResponse(
            200,
            [
                {
                    "urls": "turn:relay.example.test:3478?transport=udp",
                    "username": "user",
                    "credential": "credential",
                },
                {"urls": ["stun:stun.example.test:3478", "http://refused.test"]},
            ],
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        self.closed = True


class RestFactory:
    def __init__(self, rest: SyntheticRest) -> None:
        self.rest = rest
        self.settings: list[tuple[str, bool, float, int]] = []

    def __call__(
        self,
        base_url: str,
        *,
        allow_private_network: bool,
        timeout_seconds: float,
        max_json_bytes: int,
    ) -> AbstractAsyncContextManager[JsonTransport]:
        self.settings.append((base_url, allow_private_network, timeout_seconds, max_json_bytes))
        return self.rest


def _text(value: dict[str, object] | str) -> SocketMessage:
    encoded = value if isinstance(value, str) else json.dumps(value)
    return SocketMessage("text", encoded)


async def _allowed() -> bool:
    return True


def _socket_factory(
    socket: SyntheticSocket, addresses: list[str]
) -> Callable[[str], Awaitable[SignalingSocket]]:
    async def open_socket(address: str) -> SignalingSocket:
        addresses.append(address)
        return socket

    return open_socket


async def test_simli_contract_fetches_token_and_ice_then_controls_media() -> None:
    rest = SyntheticRest()
    socket = SyntheticSocket(
        (
            _text({"type": "answer", "sdp": "v=0\r\ns=remote-answer"}),
            _text("SPEAK"),
            _text("START"),
        )
    )
    peer = SyntheticPeer()
    addresses: list[str] = []
    provider = SimliSignalingProvider(
        rest_factory=RestFactory(rest),
        socket_factory=_socket_factory(socket, addresses),
    )

    session = await provider.open("key-value", "face-id", cast(Peer, peer), _allowed)
    await session.speak(b"\x01\x00\x02\x00")
    await session.interrupt()
    peer.frames.put_nowait(AvatarFrame(b"\xff\xd8picture\xff\xd9", 42))
    frame = await anext(session.video())

    assert rest.closed
    assert {request[1] for request in rest.requests} == {"/compose/token", "/compose/ice"}
    token_request = next(request for request in rest.requests if request[1] == "/compose/token")
    assert token_request[2] == {"x-simli-api-key": "key-value"}
    assert token_request[3] == {
        "faceId": "face-id",
        "handleSilence": True,
        "audioInputFormat": "pcm16",
    }
    assert addresses == [
        (
            "wss://api.simli.ai/compose/webrtc/p2p?"
            "session_token=token%20with%20punctuation%2F%2B&enableSFU=true"
        )
    ]
    assert peer.ice == [
        (
            (
                IceServer("turn:relay.example.test:3478?transport=udp", "user", "credential"),
                IceServer("stun:stun.example.test:3478"),
            ),
            False,
            4.0,
            0.15,
        )
    ]
    assert peer.accepted == ["v=0\r\ns=remote-answer"]
    assert peer.connected
    assert json.loads(socket.sent_text[0]) == {
        "type": "offer",
        "sdp": "v=0\r\ns=local-offer",
    }
    assert socket.sent_text[-1] == "SKIP"
    assert socket.sent_bytes == [b"\x01\x00\x02\x00"]
    assert frame == AvatarFrame(b"\xff\xd8picture\xff\xd9", 42, True)
    await session.close()
    assert socket.closed and peer.closed


async def test_talking_avatar_contract_answers_view_and_frames_audio() -> None:
    socket = SyntheticSocket(
        (
            _text({"type": "ready"}),
            _text(
                {
                    "type": "view_offer",
                    "id": "offer",
                    "viewId": "view-1",
                    "sdp": "v=0\r\ns=remote-offer",
                }
            ),
            _text({"type": "view_ready", "id": "answer"}),
            _text({"type": "speech_started"}),
        )
    )
    peer = SyntheticPeer()
    addresses: list[str] = []
    provider = TalkingAvatarSignalingProvider(socket_factory=_socket_factory(socket, addresses))

    session = await provider.open("key-value", "avatar-id", cast(Peer, peer), _allowed)
    await session.speak(b"\x01\x00\x02\x00")
    await session.interrupt()
    await asyncio.sleep(0)
    peer.frames.put_nowait(AvatarFrame(b"\xff\xd8picture\xff\xd9", 9))
    frame = await anext(session.video())

    messages = [json.loads(value) for value in socket.sent_text]
    assert addresses == ["wss://api.talking-avatar.dev"]
    assert messages[0] == {
        "type": "start",
        "apiKey": "key-value",
        "avatar": "avatar-id",
        "output": "direct",
        "sampleRate": 16_000,
    }
    assert messages[1] == {"type": "view", "id": "offer"}
    assert messages[2] == {
        "type": "view_answer",
        "id": "answer",
        "viewId": "view-1",
        "sdp": "v=0\r\ns=local-answer",
    }
    assert messages[3] == {"type": "clear"}
    assert peer.ice == [((IceServer("stun:stun.l.google.com:19302"),), False, 2.0, 0.0)]
    assert peer.answered == ["v=0\r\ns=remote-offer"]
    assert peer.connected
    assert unpack("<dI", socket.sent_bytes[0][:12]) == (0.0, 16_000)
    assert socket.sent_bytes[0][12:] == b"\x01\x00\x02\x00"
    assert frame.speaking is True
    await session.close()


async def test_audio_and_video_bounds_fail_closed() -> None:
    socket = SyntheticSocket(
        (
            _text({"type": "answer", "sdp": "answer"}),
            _text("START"),
        )
    )
    peer = SyntheticPeer()
    provider = SimliSignalingProvider(
        rest_factory=RestFactory(SyntheticRest()),
        socket_factory=_socket_factory(socket, []),
    )
    session = await provider.open("key", "face", cast(Peer, peer), _allowed)

    with pytest.raises(AvatarSignalingError, match="PCM16"):
        await session.speak(b"odd")
    with pytest.raises(AvatarSignalingError, match="PCM16"):
        await session.speak(b"\0" * 320_002)
    peer.frames.put_nowait(AvatarFrame(b"not-jpeg"))
    with pytest.raises(AvatarSignalingError, match="video frame"):
        await anext(session.video())
    await session.close()


async def test_revocation_stops_long_lived_session_and_future_audio() -> None:
    allowed = True

    async def access() -> bool:
        return allowed

    socket = SyntheticSocket(
        (
            _text({"type": "answer", "sdp": "answer"}),
            _text("START"),
        )
    )
    peer = SyntheticPeer()
    session = await SimliSignalingProvider(
        rest_factory=RestFactory(SyntheticRest()),
        socket_factory=_socket_factory(socket, []),
        revocation_interval_seconds=0.01,
    ).open("key", "face", cast(Peer, peer), access)

    allowed = False
    await asyncio.wait_for(peer.closed_event.wait(), timeout=1)

    assert socket.closed and peer.closed
    with pytest.raises(AvatarSignalingError, match="ended"):
        await session.speak(b"\0\0")
    await session.close()


async def test_access_is_required_before_network_and_handshake_cancellation_cleans_up() -> None:
    opened: list[str] = []

    async def refused() -> bool:
        return False

    peer = SyntheticPeer()
    provider = SimliSignalingProvider(
        rest_factory=RestFactory(SyntheticRest()),
        socket_factory=_socket_factory(SyntheticSocket(()), opened),
    )
    with pytest.raises(AvatarAccessRevoked):
        await provider.open("key", "face", cast(Peer, peer), refused)
    assert opened == [] and peer.closed

    socket = SyntheticSocket(())
    peer = SyntheticPeer()
    opening = asyncio.create_task(
        SimliSignalingProvider(
            rest_factory=RestFactory(SyntheticRest()),
            socket_factory=_socket_factory(socket, opened),
        ).open("key", "face", cast(Peer, peer), _allowed)
    )
    await asyncio.wait_for(socket.sent.wait(), timeout=1)
    opening.cancel()
    with pytest.raises(asyncio.CancelledError):
        await opening
    assert socket.closed and peer.closed


async def test_oversized_or_non_text_provider_control_is_rejected() -> None:
    for message in (
        SocketMessage("text", "x" * (128 * 1024 + 1)),
        SocketMessage("binary", b"answer"),
    ):
        socket = SyntheticSocket((message,))
        peer = SyntheticPeer()
        with pytest.raises(AvatarSignalingError, match="control message|invalid signaling"):
            await SimliSignalingProvider(
                rest_factory=RestFactory(SyntheticRest()),
                socket_factory=_socket_factory(socket, []),
            ).open("key", "face", cast(Peer, peer), _allowed)
        assert socket.closed and peer.closed


def test_provider_input_and_fixed_socket_origins_are_validated() -> None:
    with pytest.raises(AvatarSignalingError, match="provider key"):
        avatar_signaling._secret("bad\nkey")
    with pytest.raises(AvatarSignalingError, match="face"):
        avatar_signaling._face(" ")
    for address in (
        "wss://127.0.0.1/avatar",
        "wss://api.simli.ai/other?session_token=x&enableSFU=true",
        "wss://api.talking-avatar.dev:99999",
    ):
        with pytest.raises(AvatarSignalingError, match="address"):
            avatar_signaling._socket_address(address)
