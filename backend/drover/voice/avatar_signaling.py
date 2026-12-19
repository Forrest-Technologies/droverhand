"""Bounded Simli and Talking Avatar signaling around an injected media peer."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, suppress
from dataclasses import dataclass, field
from struct import Struct
from typing import Protocol, Self
from urllib.parse import parse_qs, quote, urlsplit

import aiohttp

from drover.providers.transport import JsonResponse, SecureTransport, guarded_connector

_SIMLI_API = "https://api.simli.ai/"
_SIMLI_SOCKET = "wss://api.simli.ai/compose/webrtc/p2p"
_TALKING_SOCKET = "wss://api.talking-avatar.dev"
_TALKING_STUN = "stun:stun.l.google.com:19302"
_MAX_CONTROL_BYTES = 128 * 1024
_MAX_SDP_BYTES = 96 * 1024
_MAX_PCM_BYTES = 320_000
_MAX_JPEG_BYTES = 8 * 1024 * 1024
_MAX_SECRET_BYTES = 4_096
_MAX_FACE_BYTES = 512
_HANDSHAKE_SECONDS = 30.0
_SEND_SECONDS = 10.0
_ACCESS_SECONDS = 5.0
_CLOSE_SECONDS = 1.0
_TALKING_AUDIO_HEADER = Struct("<dI")


class AvatarSignalingError(RuntimeError):
    pass


class AvatarAccessRevoked(AvatarSignalingError):
    pass


@dataclass(frozen=True, slots=True)
class IceServer:
    url: str
    username: str | None = None
    credential: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class AvatarFrame:
    jpeg: bytes = field(repr=False)
    rtp_timestamp: int | None = None
    speaking: bool | None = None


class Peer(Protocol):
    """The WebRTC boundary. `drover.voice.media_peer.MediaPeer` is the real one."""

    async def gather_ice(
        self,
        servers: tuple[IceServer, ...],
        *,
        allow_private_network: bool,
        total_timeout_seconds: float,
        post_success_grace_seconds: float,
    ) -> None: ...

    async def create_offer(self) -> str: ...

    async def accept_answer(self, sdp: str) -> None: ...

    async def create_answer(self, sdp: str) -> str: ...

    async def connect(self) -> None: ...

    def video(
        self, speaking: Callable[[], bool | None] | None = None
    ) -> AsyncGenerator[AvatarFrame]: ...

    async def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class SocketMessage:
    kind: str
    data: str | bytes = field(repr=False)


class SignalingSocket(Protocol):
    async def send_text(self, value: str) -> None: ...

    async def send_bytes(self, value: bytes) -> None: ...

    async def receive(self) -> SocketMessage | None: ...

    async def close(self) -> None: ...


class JsonTransport(Protocol):
    async def request_json(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: object | None = None,
    ) -> JsonResponse: ...


class RestFactory(Protocol):
    def __call__(
        self,
        base_url: str,
        *,
        allow_private_network: bool,
        timeout_seconds: float,
        max_json_bytes: int,
    ) -> AbstractAsyncContextManager[JsonTransport]: ...


type SocketFactory = Callable[[str], Awaitable[SignalingSocket]]
type AccessCheck = Callable[[], Awaitable[bool]]


class SimliSignalingProvider:
    def __init__(
        self,
        *,
        rest_factory: RestFactory = SecureTransport,
        socket_factory: SocketFactory | None = None,
        revocation_interval_seconds: float = 5.0,
    ) -> None:
        self._rest_factory = rest_factory
        self._socket_factory = socket_factory or open_signaling_socket
        self._revocation_interval = _interval(revocation_interval_seconds)

    async def open(
        self,
        key: str,
        face: str,
        peer: Peer,
        access: AccessCheck,
    ) -> AvatarSession:
        secret = _secret(key)
        face_id = _face(face)
        socket: SignalingSocket | None = None
        try:
            await _require_access(access)
            async with self._rest_factory(
                _SIMLI_API,
                allow_private_network=False,
                timeout_seconds=15,
                max_json_bytes=_MAX_CONTROL_BYTES,
            ) as rest:
                token_reply, ice_reply = await asyncio.gather(
                    rest.request_json(
                        "POST",
                        "/compose/token",
                        headers={"x-simli-api-key": secret},
                        body={
                            "faceId": face_id,
                            "handleSilence": True,
                            "audioInputFormat": "pcm16",
                        },
                    ),
                    rest.request_json("GET", "/compose/ice", headers={"x-simli-api-key": secret}),
                )
            token = _simli_token(token_reply)
            ice = _simli_ice(ice_reply)
            await _require_access(access)
            async with asyncio.timeout(4.25):
                await peer.gather_ice(
                    ice,
                    allow_private_network=False,
                    total_timeout_seconds=4.0,
                    post_success_grace_seconds=0.15,
                )
            socket = await self._socket_factory(
                f"{_SIMLI_SOCKET}?session_token={quote(token, safe='')}&enableSFU=true"
            )
            offer = _sdp(await peer.create_offer())
            await _send_json(socket, {"type": "offer", "sdp": offer})
            speaking = await _simli_handshake(socket, peer, access)
            return AvatarSession(
                "simli",
                socket,
                peer,
                access,
                revocation_interval_seconds=self._revocation_interval,
                speaking=speaking,
            )
        except BaseException:
            if socket is not None:
                await _quiet_close(socket)
            await _quiet_peer_close(peer)
            raise


class TalkingAvatarSignalingProvider:
    def __init__(
        self,
        *,
        socket_factory: SocketFactory | None = None,
        revocation_interval_seconds: float = 5.0,
    ) -> None:
        self._socket_factory = socket_factory or open_signaling_socket
        self._revocation_interval = _interval(revocation_interval_seconds)

    async def open(
        self,
        key: str,
        face: str,
        peer: Peer,
        access: AccessCheck,
    ) -> AvatarSession:
        secret = _secret(key)
        face_id = _face(face)
        socket: SignalingSocket | None = None
        try:
            await _require_access(access)
            socket = await self._socket_factory(_TALKING_SOCKET)
            gathering = asyncio.create_task(_gather_talking_ice(peer))
            try:
                await _send_json(
                    socket,
                    {
                        "type": "start",
                        "apiKey": secret,
                        "avatar": face_id,
                        "output": "direct",
                        "sampleRate": 16_000,
                    },
                )
                await _expect_talking(socket, "ready", access=access)
                await _send_json(socket, {"type": "view", "id": "offer"})
                offer = await _expect_talking(socket, "view_offer", "offer", access=access)
                await gathering
            except BaseException:
                gathering.cancel()
                with suppress(BaseException):
                    await gathering
                raise
            view_id = _text(offer, "viewId")
            remote_sdp = _text(offer, "sdp")
            if view_id is None or remote_sdp is None:
                raise AvatarSignalingError("Talking Avatar did not offer a video stream.")
            answer = _sdp(await peer.create_answer(_sdp(remote_sdp)))
            await _send_json(
                socket,
                {"type": "view_answer", "id": "answer", "viewId": view_id, "sdp": answer},
            )
            await _expect_talking(socket, "view_ready", "answer", access=access)
            async with asyncio.timeout(_SEND_SECONDS):
                await peer.connect()
            return AvatarSession(
                "talking_avatar",
                socket,
                peer,
                access,
                revocation_interval_seconds=self._revocation_interval,
            )
        except BaseException:
            if socket is not None:
                await _quiet_close(socket)
            await _quiet_peer_close(peer)
            raise


class AvatarSession:
    def __init__(
        self,
        provider: str,
        socket: SignalingSocket,
        peer: Peer,
        access: AccessCheck,
        *,
        revocation_interval_seconds: float,
        speaking: bool = False,
    ) -> None:
        self._provider = provider
        self._socket = socket
        self._peer = peer
        self._access = access
        self._revocation_interval = revocation_interval_seconds
        self._speaking = speaking
        self._ended = asyncio.Event()
        self._close_lock = asyncio.Lock()
        self._send_lock = asyncio.Lock()
        self._closed = False
        self._listener = asyncio.create_task(self._listen())
        self._revocation = asyncio.create_task(self._watch_access())

    @property
    def ended(self) -> bool:
        return self._ended.is_set()

    async def speak(self, pcm: bytes) -> None:
        await self._require_open()
        audio = _pcm(pcm)
        if self._provider == "simli":
            await self._send_bytes(audio)
        else:
            await self._send_bytes(_TALKING_AUDIO_HEADER.pack(0.0, 16_000) + audio)

    async def interrupt(self) -> None:
        await self._require_open()
        if self._provider == "simli":
            await self._send_text("SKIP")
        else:
            await self._send_json({"type": "clear"})

    async def video(self) -> AsyncGenerator[AvatarFrame]:
        # The peer reads this as each packet arrives: encoding takes time, and the face may
        # have stopped talking by the time a picture is ready.
        stream = self._peer.video(lambda: self._speaking)
        try:
            async for frame in stream:
                if self._ended.is_set():
                    return
                await self._require_open()
                if not _valid_jpeg(frame.jpeg):
                    raise AvatarSignalingError("The avatar peer returned an invalid video frame.")
                yield AvatarFrame(
                    frame.jpeg,
                    frame.rtp_timestamp,
                    self._speaking if frame.speaking is None else frame.speaking,
                )
        finally:
            await stream.aclose()

    async def close(self) -> None:
        await self._terminate()
        current = asyncio.current_task()
        tasks = [
            task
            for task in (self._listener, self._revocation)
            if task is not current and not task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def _send_text(self, value: str) -> None:
        async with self._send_lock, asyncio.timeout(_SEND_SECONDS):
            await self._socket.send_text(value)

    async def _send_json(self, value: Mapping[str, object]) -> None:
        await self._send_text(_encoded(value))

    async def _send_bytes(self, value: bytes) -> None:
        async with self._send_lock, asyncio.timeout(_SEND_SECONDS):
            await self._socket.send_bytes(value)

    async def _require_open(self) -> None:
        if self._ended.is_set():
            raise AvatarSignalingError("The avatar session has ended.")
        await _require_access(self._access)

    async def _listen(self) -> None:
        try:
            while not self._ended.is_set():
                message = await self._socket.receive()
                if message is None:
                    return
                text = _socket_text(message)
                if self._provider == "simli":
                    event, _ = _simli_event(text)
                    if event == "speak":
                        self._speaking = True
                    elif event == "silent":
                        self._speaking = False
                    elif event in {"stop", "error", "rate", "closing"} or text.upper().startswith(
                        "STOP "
                    ):
                        return
                else:
                    value = _object(text)
                    kind = _text(value, "type")
                    if kind == "speech_started":
                        self._speaking = True
                    elif kind in {"speech_ended", "cleared"}:
                        self._speaking = False
                    elif kind in {"error", "republished"}:
                        return
        except (AvatarSignalingError, OSError, ValueError, aiohttp.ClientError):
            pass
        finally:
            await self._terminate()

    async def _watch_access(self) -> None:
        try:
            while not self._ended.is_set():
                try:
                    await asyncio.wait_for(self._ended.wait(), timeout=self._revocation_interval)
                except TimeoutError:
                    if not await self._access():
                        return
        except (OSError, RuntimeError):
            return
        finally:
            if not self._ended.is_set():
                await self._terminate()

    async def _terminate(self) -> None:
        async with self._close_lock:
            if self._closed:
                return
            self._closed = True
            self._ended.set()
            await _quiet_close(self._socket)
            await _quiet_peer_close(self._peer)


class _AiohttpSocket:
    def __init__(
        self, session: aiohttp.ClientSession, socket: aiohttp.ClientWebSocketResponse
    ) -> None:
        self._session = session
        self._socket = socket

    @classmethod
    async def open(cls, address: str) -> _AiohttpSocket:
        _socket_address(address)
        redirects = aiohttp.TraceConfig()

        async def refuse_redirect(
            session: aiohttp.ClientSession,
            context: object,
            params: aiohttp.TraceRequestRedirectParams,
        ) -> None:
            del session, context, params
            raise AvatarSignalingError("Avatar signaling redirects are not allowed.")

        redirects.on_request_redirect.append(refuse_redirect)
        session = aiohttp.ClientSession(
            connector=guarded_connector(False, limit=4, limit_per_host=4),
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=None, connect=15, sock_connect=15),
            trust_env=False,
            trace_configs=[redirects],
        )
        try:
            socket = await session.ws_connect(
                address,
                autoping=True,
                heartbeat=20,
                compress=0,
                max_msg_size=_MAX_CONTROL_BYTES,
            )
            return cls(session, socket)
        except BaseException:
            await session.close()
            raise

    async def send_text(self, value: str) -> None:
        if len(value.encode()) > _MAX_CONTROL_BYTES:
            raise AvatarSignalingError("Avatar control message is too large.")
        await self._socket.send_str(value)

    async def send_bytes(self, value: bytes) -> None:
        if len(value) > _MAX_PCM_BYTES + _TALKING_AUDIO_HEADER.size:
            raise AvatarSignalingError("Avatar audio packet is too large.")
        await self._socket.send_bytes(value)

    async def receive(self) -> SocketMessage | None:
        message = await self._socket.receive()
        if message.type is aiohttp.WSMsgType.TEXT:
            text = str(message.data)
            if len(text.encode()) > _MAX_CONTROL_BYTES:
                raise AvatarSignalingError("Avatar control message is too large.")
            return SocketMessage("text", text)
        if message.type is aiohttp.WSMsgType.BINARY:
            return SocketMessage("binary", bytes(message.data))
        if message.type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED}:
            return None
        if message.type is aiohttp.WSMsgType.ERROR:
            raise OSError("Avatar signaling failed.") from self._socket.exception()
        return SocketMessage("other", b"")

    async def close(self) -> None:
        with suppress(TimeoutError, aiohttp.ClientError):
            async with asyncio.timeout(_CLOSE_SECONDS):
                await self._socket.close()
        await self._session.close()


async def open_signaling_socket(address: str) -> SignalingSocket:
    return await _AiohttpSocket.open(address)


async def _simli_handshake(socket: SignalingSocket, peer: Peer, access: AccessCheck) -> bool:
    speaking = False
    connected = False
    async with asyncio.timeout(_HANDSHAKE_SECONDS):
        while True:
            await _require_access(access)
            message = await socket.receive()
            if message is None:
                raise AvatarSignalingError("Simli ended the video setup.")
            event, value = _simli_event(_socket_text(message))
            if event == "answer" and not connected:
                answer = _text(value, "sdp") if value is not None else None
                if answer is None:
                    raise AvatarSignalingError("Simli returned an invalid SDP answer.")
                await peer.accept_answer(_sdp(answer))
                await peer.connect()
                connected = True
            elif event == "start" and connected:
                return speaking
            elif event == "speak":
                speaking = True
            elif event == "silent":
                speaking = False
            elif event in {"stop", "error", "rate", "closing"}:
                raise AvatarSignalingError("Simli ended the video setup.")


async def _expect_talking(
    socket: SignalingSocket,
    kind: str,
    identifier: str | None = None,
    *,
    access: AccessCheck,
) -> Mapping[str, object]:
    async with asyncio.timeout(_HANDSHAKE_SECONDS):
        while True:
            await _require_access(access)
            message = await socket.receive()
            if message is None:
                break
            value = _object(_socket_text(message))
            found = _text(value, "type")
            if found == kind and (identifier is None or _text(value, "id") == identifier):
                return value
            if found in {"error", "republished"}:
                break
    raise AvatarSignalingError("Talking Avatar ended the video setup.")


async def _send_json(socket: SignalingSocket, value: Mapping[str, object]) -> None:
    async with asyncio.timeout(_SEND_SECONDS):
        await socket.send_text(_encoded(value))


def _encoded(value: Mapping[str, object]) -> str:
    encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    if len(encoded.encode()) > _MAX_CONTROL_BYTES:
        raise AvatarSignalingError("Avatar control message is too large.")
    return encoded


def _object(value: str) -> Mapping[str, object]:
    if len(value.encode()) > _MAX_CONTROL_BYTES:
        raise AvatarSignalingError("Avatar control message is too large.")
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as error:
        raise AvatarSignalingError("Avatar provider returned invalid signaling.") from error
    if not isinstance(decoded, dict):
        raise AvatarSignalingError("Avatar provider returned invalid signaling.")
    return decoded


def _simli_event(text: str) -> tuple[str, Mapping[str, object] | None]:
    if len(text.encode()) > _MAX_CONTROL_BYTES:
        raise AvatarSignalingError("Avatar control message is too large.")
    if text.lstrip().startswith("{"):
        value = _object(text)
        if _text(value, "type") == "answer":
            return "answer", value
        return "unknown", value
    normalized = text.strip().casefold()
    if normalized in {"start", "ack", "stop", "speak", "silent"}:
        return normalized, None
    for prefix in ("error", "rate", "closing"):
        if normalized.startswith(prefix):
            return prefix, None
    return "unknown", None


def _socket_text(message: SocketMessage) -> str:
    if message.kind != "text" or not isinstance(message.data, str):
        raise AvatarSignalingError("Avatar provider returned invalid signaling.")
    if len(message.data.encode()) > _MAX_CONTROL_BYTES:
        raise AvatarSignalingError("Avatar control message is too large.")
    return message.data


def _simli_token(reply: JsonResponse) -> str:
    if reply.status >= 400 or not isinstance(reply.body, dict):
        raise AvatarSignalingError("Simli refused to start an avatar session.")
    token = reply.body.get("session_token")
    if not isinstance(token, str):
        token = reply.body.get("sessionToken")
    return _bounded_text(token, "Simli did not issue a session token.", _MAX_SECRET_BYTES)


def _simli_ice(reply: JsonResponse) -> tuple[IceServer, ...]:
    if reply.status >= 400 or not isinstance(reply.body, list):
        return ()
    servers: list[IceServer] = []
    for item in reply.body[:7]:
        if not isinstance(item, dict):
            continue
        raw_url = item.get("urls")
        urls = raw_url if isinstance(raw_url, list) else [raw_url]
        for raw in urls[:4]:
            if not isinstance(raw, str) or not _ice_url(raw):
                continue
            username = item.get("username")
            credential = item.get("credential")
            servers.append(
                IceServer(
                    raw,
                    username if isinstance(username, str) and len(username) <= 1_024 else None,
                    credential
                    if isinstance(credential, str) and len(credential) <= _MAX_SECRET_BYTES
                    else None,
                )
            )
            if len(servers) == 7:
                return tuple(servers)
    return tuple(servers)


def _ice_url(value: str) -> bool:
    if len(value) > 2_048 or any(ord(character) < 32 for character in value):
        return False
    scheme = value.partition(":")[0].casefold()
    return scheme in {"stun", "stuns", "turn", "turns"} and ":" in value


def _secret(value: str) -> str:
    return _bounded_text(value, "Name a valid avatar provider key.", _MAX_SECRET_BYTES)


def _face(value: str) -> str:
    return _bounded_text(value, "Name a valid avatar face.", _MAX_FACE_BYTES)


def _bounded_text(value: object, message: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise AvatarSignalingError(message)
    result = value.strip()
    if (
        not result
        or len(result.encode()) > maximum
        or any(ord(character) < 32 or ord(character) == 127 for character in result)
    ):
        raise AvatarSignalingError(message)
    return result


def _sdp(value: str) -> str:
    if not value or len(value.encode()) > _MAX_SDP_BYTES or "\x00" in value:
        raise AvatarSignalingError("The avatar provider returned invalid SDP.")
    return value


def _pcm(value: bytes) -> bytes:
    if not value or len(value) > _MAX_PCM_BYTES or len(value) % 2:
        raise AvatarSignalingError("Avatar audio must be bounded PCM16 samples.")
    return value


def _valid_jpeg(value: bytes) -> bool:
    return (
        4 <= len(value) <= _MAX_JPEG_BYTES
        and value.startswith(b"\xff\xd8")
        and value.endswith(b"\xff\xd9")
    )


def _text(value: Mapping[str, object], name: str) -> str | None:
    found = value.get(name)
    return found if isinstance(found, str) and len(found.encode()) <= _MAX_SDP_BYTES else None


def _socket_address(value: str) -> None:
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError as error:
        raise AvatarSignalingError("Avatar signaling address is not allowed.") from error
    if (
        parsed.scheme != "wss"
        or parsed.hostname not in {"api.simli.ai", "api.talking-avatar.dev"}
        or port not in {None, 443}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise AvatarSignalingError("Avatar signaling address is not allowed.")
    if parsed.hostname == "api.simli.ai":
        try:
            query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
        except ValueError as error:
            raise AvatarSignalingError("Avatar signaling address is not allowed.") from error
        token = query.get("session_token")
        enabled = query.get("enableSFU")
        if (
            parsed.path != "/compose/webrtc/p2p"
            or set(query) != {"session_token", "enableSFU"}
            or token is None
            or len(token) != 1
            or not token[0]
            or len(token[0].encode()) > _MAX_SECRET_BYTES
            or enabled != ["true"]
        ):
            raise AvatarSignalingError("Avatar signaling address is not allowed.")
    elif parsed.path not in {"", "/"} or parsed.query:
        raise AvatarSignalingError("Avatar signaling address is not allowed.")


def _interval(value: float) -> float:
    if not 0.01 <= value <= 60:
        raise ValueError("Revocation interval must be between 0.01 and 60 seconds.")
    return value


async def _require_access(access: AccessCheck) -> None:
    async with asyncio.timeout(_ACCESS_SECONDS):
        allowed = await access()
    if not allowed:
        raise AvatarAccessRevoked("Live avatar access was revoked.")


async def _quiet_close(socket: SignalingSocket) -> None:
    with suppress(TimeoutError, OSError, RuntimeError, ValueError, aiohttp.ClientError):
        async with asyncio.timeout(_CLOSE_SECONDS):
            await socket.close()


async def _quiet_peer_close(peer: Peer) -> None:
    with suppress(TimeoutError, OSError, RuntimeError, ValueError):
        async with asyncio.timeout(_CLOSE_SECONDS):
            await peer.close()


async def _gather_talking_ice(peer: Peer) -> None:
    async with asyncio.timeout(2.25):
        await peer.gather_ice(
            (IceServer(_TALKING_STUN),),
            allow_private_network=False,
            total_timeout_seconds=2.0,
            post_success_grace_seconds=0.0,
        )
