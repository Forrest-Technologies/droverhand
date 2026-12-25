"""Bounded no-redirect adapters for operator speech, avatars and Bland phone service."""

from __future__ import annotations

import json
import os
import unicodedata
from collections.abc import AsyncGenerator, Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal, TypeGuard
from urllib.parse import urlsplit
from uuid import UUID

import aiohttp

from drover.providers import ProviderConfig
from drover.providers.failures import Kind, from_status, parse_json
from drover.providers.transport import OutboundBlockedError, guarded_connector, outbound_host
from drover.voice.call_faces import PeerFactory
from drover.voice.protocols import (
    LiveCallProvider,
    PhoneCallDetails,
    PhoneCallRequest,
    PhoneCallTurn,
    PhoneTest,
    PlacedPhoneCall,
    SpeechRequest,
    VoiceOption,
)

_MAX_JSON = 4 * 1024 * 1024
_MAX_AUDIO = 64 * 1024 * 1024
_IDLE_CLIENTS = 32
# Self-hosted speech servers commonly close a socket that has been idle for five seconds. A POST
# sent on it as they do fails, and aiohttp does not send a POST again, so ours goes first.
_KEPT_SOCKET_SECONDS = 4.0
_HOSTED_SPEECH = (
    "alloy",
    "ash",
    "ballad",
    "coral",
    "echo",
    "fable",
    "nova",
    "onyx",
    "sage",
    "shimmer",
    "verse",
    "marin",
    "cedar",
)
_LEGACY_SPEECH = ("alloy", "ash", "coral", "echo", "fable", "onyx", "nova", "sage", "shimmer")
_KOKORO = (
    "af_heart",
    "af_bella",
    "af_nicole",
    "af_aoede",
    "af_kore",
    "af_sarah",
    "af_nova",
    "af_sky",
    "af_alloy",
    "af_jessica",
    "af_river",
    "am_michael",
    "am_fenrir",
    "am_puck",
    "am_echo",
    "am_eric",
    "am_liam",
    "am_onyx",
    "am_adam",
    "bf_emma",
    "bf_isabella",
    "bf_alice",
    "bf_lily",
    "bm_george",
    "bm_fable",
    "bm_lewis",
    "bm_daniel",
)
_ORPHEUS = ("autumn", "diana", "hannah", "austin", "daniel", "troy")
_GROK = ("eve", "ara", "leo", "rex", "sal")


class VoiceProviderError(RuntimeError):
    """A speech or voice provider call failed. ``failure`` is ModelProviderException.Failure: why,
    in Drover's own terms; the message never repeats the provider's text."""

    def __init__(self, message: str, *, status: int = 502, failure: Kind = "rejected") -> None:
        super().__init__(message)
        self.status = status
        self.failure: Kind = failure


class _Http:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 120,
        allow_private: bool = False,
        limit: int = 32,
        limit_per_host: int = 16,
        keepalive_seconds: float = 15,
    ) -> None:
        self._base = _address(base_url, allow_private=allow_private)
        self._limit, self._limit_per_host = limit, limit_per_host
        self._keepalive_seconds = keepalive_seconds
        self._timeout = timeout
        self._allow_private = allow_private
        self._session: aiohttp.ClientSession | None = None

    @property
    def base(self) -> str:
        return self._base

    def open(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str] | None = None,
        json_body: object | None = None,
        data: aiohttp.FormData | None = None,
    ) -> aiohttp.client._RequestContextManager:
        if path.startswith("/") or "://" in path:
            raise ValueError("Provider paths must stay on their configured origin.")
        return self._client().request(
            method,
            path,
            headers=headers,
            json=json_body,
            data=data,
            allow_redirects=False,
        )

    async def json(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str] | None = None,
        json_body: object | None = None,
        data: aiohttp.FormData | None = None,
    ) -> tuple[int, object]:
        try:
            async with self.open(
                method, path, headers=headers, json_body=json_body, data=data
            ) as response:
                body = await _bounded(response, _MAX_JSON)
                status = response.status
        except (aiohttp.ClientError, OSError, TimeoutError) as error:
            raise VoiceProviderError(
                "The voice provider could not be reached.", failure="unreachable"
            ) from error
        try:
            return status, json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise VoiceProviderError("The voice provider returned an invalid answer.") from error

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()

    def _client(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                base_url=self._base,
                connector=guarded_connector(
                    self._allow_private,
                    limit=self._limit,
                    limit_per_host=self._limit_per_host,
                    keepalive_timeout=self._keepalive_seconds,
                ),
                cookie_jar=aiohttp.DummyCookieJar(),
                timeout=aiohttp.ClientTimeout(total=self._timeout),
                trust_env=False,
            )
        return self._session


class SpeechConnections:
    """One client, and so one pool of sockets, for each speech address one person's calls in one
    space reach.

    No two spaces share one, and no two people of a space. A socket is used again without a look
    at what the server may still send on it, so a late or second answer to one call would be read
    as the answer to the next, and what a person dictates in a private conversation is not for
    the space's other members. A client holds no key, cookie or header of anyone's: each request
    carries its own key, and the server's cookies are not kept. An address reached under the rule that allows
    private networks has a client apart from the same address under the strict one. Clients in
    use are kept, and at most ``_IDLE_CLIENTS`` of the others, over all spaces.
    """

    def __init__(self) -> None:
        # By space, person, address and rule, least recently taken first: the client and its
        # holders.
        self._clients: dict[tuple[UUID, UUID, str, bool], tuple[_Http, int]] = {}
        self._closed = False

    @property
    def in_use(self) -> int:
        return sum(holders for _, holders in self._clients.values())

    def take(self, space: UUID, person: UUID, address: str, *, allow_private: bool) -> _Http:
        # No connection limit: a call must not wait for the person's other calls to end.
        client = _Http(
            address,
            allow_private=allow_private,
            limit=0,
            limit_per_host=0,
            keepalive_seconds=_KEPT_SOCKET_SECONDS,
        )
        key = (space, person, client.base, allow_private)
        client, holders = self._clients.pop(key, (client, 0))
        self._clients[key] = (client, holders + 1)
        return client

    async def give_back(self, client: _Http) -> None:
        for key, (held, holders) in self._clients.items():
            if held is client:
                self._clients[key] = (client, holders - 1)
                break
        idle = [key for key, (_, holders) in self._clients.items() if not holders]
        spare = idle if self._closed else idle[: max(0, len(idle) - _IDLE_CLIENTS)]
        for unused in [self._clients.pop(key)[0] for key in spare]:
            await unused.close()

    async def close(self) -> None:
        self._closed = True
        clients = [client for client, _ in self._clients.values()]
        self._clients.clear()
        for client in clients:
            await client.close()


class OperatorSpeechProvider:
    def __init__(
        self,
        speech_address: str | None,
        speech_model: str,
        speech_voice: str,
        transcription_address: str | None,
        transcription_model: str | None,
    ) -> None:
        self.speech_model = _name(speech_model, "speech model")
        self.speech_voice = _name(speech_voice, "speech voice")
        self.speech_address = speech_address
        self.transcription_model = (
            _name(transcription_model, "transcription model") if transcription_model else None
        )
        self.transcription_address = transcription_address
        if transcription_address and not self.transcription_model:
            raise ValueError("A transcription model is required with its address.")
        self._speech = _Http(speech_address, allow_private=True) if speech_address else None
        self._transcription = (
            _Http(transcription_address, allow_private=True) if transcription_address else None
        )

    @property
    def can_speak(self) -> bool:
        return self._speech is not None

    @property
    def can_transcribe(self) -> bool:
        return self._transcription is not None

    async def voices(self, model: str) -> tuple[VoiceOption, ...]:
        # OperatorSpeech.ListVoices: the server's own speech service lists its voices, or the
        # voices known for the model where it has no list.
        if self._speech is None or self.speech_address is None or model != self.speech_model:
            return ()
        return await _list_voices(self._speech, None, self.speech_address, model)

    async def transcribe(self, audio: bytes, media_type: str, model: str) -> str:
        if self._transcription is None or model != self.transcription_model:
            raise VoiceProviderError("No transcription service is configured.", status=409)
        form = aiohttp.FormData()
        form.add_field("model", model)
        form.add_field("file", audio, filename="recording", content_type=media_type)
        status, value = await self._transcription.json("POST", "audio/transcriptions", data=form)
        if status >= 400:
            raise _provider_status(status, value)
        text = value.get("text") if isinstance(value, dict) else None
        if not isinstance(text, str) or len(text) > 1_000_000:
            raise VoiceProviderError("The transcription provider returned an invalid answer.")
        return text

    async def speak(self, request: SpeechRequest) -> AsyncGenerator[bytes]:
        if self._speech is None or request.model != self.speech_model:
            raise VoiceProviderError("No speech service is configured.", status=409)
        body = {
            "model": request.model,
            "voice": request.voice or self.speech_voice,
            "input": request.text,
            "response_format": request.format,
        }
        total = 0
        try:
            async with self._speech.open("POST", "audio/speech", json_body=body) as response:
                if response.status >= 400:
                    raise _provider_status(response.status, await _bounded(response, _MAX_JSON))
                async for chunk in response.content.iter_chunked(64 * 1024):
                    total += len(chunk)
                    if total > _MAX_AUDIO:
                        raise VoiceProviderError("The speech provider returned too much audio.")
                    yield chunk
        except VoiceProviderError:
            raise
        except (aiohttp.ClientError, OSError, TimeoutError) as error:
            raise VoiceProviderError(
                "The speech provider could not be reached.", failure="unreachable"
            ) from error

    async def live_sample(self, model: str, voice: str | None) -> bytes:
        del model, voice
        raise VoiceProviderError("No live voice provider is configured.", status=409)

    async def close(self) -> None:
        for client in (self._speech, self._transcription):
            if client is not None:
                await client.close()


class ConnectionSpeechProvider:
    def __init__(
        self, config: ProviderConfig, kept: tuple[SpeechConnections, UUID, UUID] | None = None
    ) -> None:
        """``kept`` is the process's clients, the space whose connection this is, and the person
        the call is for."""
        if config.kind not in {"openai", "openai_compatible"}:
            raise VoiceProviderError(
                "This server has no speech adapter for that connection.", status=409
            )
        address = "https://api.openai.com/v1/" if config.kind == "openai" else config.base_url
        if address is None:
            raise VoiceProviderError("The speech connection has no address.", status=409)
        # The client is borrowed where the process keeps them, and this provider's own if not.
        self._connections: SpeechConnections | None = None
        if kept is None:
            self._http = _Http(address, allow_private=config.allow_private_network)
        else:
            self._connections, space, person = kept
            self._http = self._connections.take(
                space, person, address, allow_private=config.allow_private_network
            )
        self._closed = False
        self._key = config.api_key
        self._address = address

    async def voices(self, model: str) -> tuple[VoiceOption, ...]:
        return await _list_voices(self._http, self._key, self._address, model)

    async def transcribe(self, audio: bytes, media_type: str, model: str) -> str:
        form = aiohttp.FormData()
        form.add_field("model", model)
        form.add_field("response_format", "json")
        form.add_field("file", audio, filename=_audio_name(media_type), content_type=media_type)
        status, value = await self._http.json(
            "POST",
            "audio/transcriptions",
            headers=_provider_headers(self._key),
            data=form,
        )
        if status >= 400:
            raise _provider_status(status, value)
        text = value.get("text") if isinstance(value, dict) else None
        if not isinstance(text, str) or len(text) > 1_000_000:
            raise VoiceProviderError("The transcription provider returned an invalid answer.")
        return text.strip()

    async def speak(self, request: SpeechRequest) -> AsyncGenerator[bytes]:
        total = 0
        try:
            async with self._http.open(
                "POST",
                "audio/speech",
                headers=_provider_headers(self._key),
                json_body={
                    "model": request.model,
                    "voice": request.voice,
                    "input": request.text,
                    "response_format": request.format,
                },
            ) as response:
                if response.status >= 400:
                    raise _provider_status(response.status, await _bounded(response, _MAX_JSON))
                async for chunk in response.content.iter_chunked(64 * 1024):
                    total += len(chunk)
                    if total > _MAX_AUDIO:
                        raise VoiceProviderError("The speech provider returned too much audio.")
                    yield chunk
        except VoiceProviderError:
            raise
        except (aiohttp.ClientError, OSError, TimeoutError) as error:
            raise VoiceProviderError(
                "The speech provider could not be reached.", failure="unreachable"
            ) from error

    async def live_sample(self, model: str, voice: str | None) -> bytes:
        del model, voice
        raise VoiceProviderError("No live voice provider is configured.", status=409)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._connections is None:
            await self._http.close()
        else:
            await self._connections.give_back(self._http)


class SimliHttpProvider:
    def __init__(self) -> None:
        self._http = _Http("https://api.simli.ai/", timeout=10)

    async def check_key(self, key: str) -> str | None:
        try:
            await self.faces(key)
        except VoiceProviderError as error:
            return str(error)
        return None

    async def faces(self, key: str) -> tuple[tuple[UUID, str], ...]:
        status, value = await self._http.json("GET", "faces", headers={"x-simli-api-key": key})
        if status in {401, 403}:
            raise VoiceProviderError(
                "Simli rejected the API key. Check it in your Simli account.", status=400
            )
        if status >= 400 or not isinstance(value, list):
            raise VoiceProviderError("Simli could not list your faces. Try again.", status=400)
        faces: list[tuple[UUID, str]] = []
        for item in value[:100]:
            if not isinstance(item, dict) or item.get("is_deleted") is True:
                continue
            try:
                identifier = UUID(str(item.get("id")))
            except ValueError:
                continue
            name = item.get("name")
            faces.append(
                (
                    identifier,
                    name.strip() if isinstance(name, str) and name.strip() else str(identifier),
                )
            )
        return tuple(faces)

    async def close(self) -> None:
        await self._http.close()


class TalkingAvatarHttpProvider:
    def __init__(self) -> None:
        self._http = _Http("https://backend.talking-avatar.dev/", timeout=10)

    async def check_key(self, key: str) -> str | None:
        try:
            async with self._http.open(
                "GET",
                "api/talking-avatar/account",
                headers={"Authorization": f"Bearer {key}", "API-Version": "1"},
            ) as response:
                if response.status in {401, 403}:
                    return "Talking Avatar rejected the API key. Check it in your account."
                if response.status >= 400:
                    return "Talking Avatar could not verify the key. Try again."
                await _bounded(response, _MAX_JSON)
                return None
        except (aiohttp.ClientError, OSError, TimeoutError):
            return "Talking Avatar could not verify the key. Try again."

    async def close(self) -> None:
        await self._http.close()


type PhoneFailure = Literal[
    "invalid_key",
    "invalid_number",
    "not_found",
    "rate_limited",
    "provider_error",
    "network_error",
    "refused",
]


class PhoneCallerError(VoiceProviderError):
    """PhoneCallerException: ``reason`` is PhoneCallerFailure, why a phone call failed."""

    def __init__(self, message: str, reason: PhoneFailure, *, status: int = 502) -> None:
        super().__init__(message, status=status)
        self.reason: PhoneFailure = reason


_EMERGENCY_NUMBERS = frozenset({"000", "110", "112", "911", "999"})
_PREMIUM_RATE = (
    ("1", ("900", "976")),
    ("31", ("900",)),
    ("33", ("89",)),
    ("34", ("806", "807", "905")),
    ("39", ("899",)),
    ("41", ("900", "901", "906")),
    ("43", ("900", "901", "930", "939")),
    ("44", ("9",)),
    ("45", ("900",)),
    ("46", ("900", "939", "944")),
    ("49", ("900",)),
    ("61", ("190",)),
    ("64", ("900",)),
    ("81", ("990",)),
    ("82", ("60",)),
    ("353", ("1550", "1553", "1590")),
)
_NATIONAL_PREMIUM = tuple(
    dict.fromkeys(p for _, prefixes in _PREMIUM_RATE for p in prefixes if len(p) >= 3)
)


def phone_number_refusal(number: str | None) -> PhoneFailure | None:
    """PhoneNumberRules.Refusal: ``refused`` for an emergency or premium-rate number (with or
    without a country code, formatting ignored), ``invalid_number`` for one that is not E.164,
    None when it may be dialed."""
    text = "".join(c for c in number or "" if c not in " -().")
    international = text.startswith("+")
    digits = text[1:] if international else text
    if international and digits.startswith("00"):
        digits = digits[2:]
    if (
        number
        and number.strip()
        and digits.isascii()
        and digits.isdigit()
        and (
            digits in _EMERGENCY_NUMBERS
            or any(digits[n:] in _EMERGENCY_NUMBERS for n in range(1, min(4, len(digits))))
            # In North America, 976 can be the exchange right after the area code.
            or (len(digits) == 11 and digits[0] == "1" and digits[4:7] == "976")
            or any(
                digits.startswith(country) and digits[len(country) :].startswith(prefixes)
                for country, prefixes in _PREMIUM_RATE
            )
            or (
                not international
                and (
                    (national := digits[1:] if digits[0] == "0" and len(digits) > 1 else digits)
                    in _EMERGENCY_NUMBERS
                    or national.startswith(_NATIONAL_PREMIUM)
                )
            )
        )
    ):
        return "refused"
    valid = (
        number is not None
        and 8 <= len(number) <= 16
        and number[0] == "+"
        and number[1:].isascii()
        and number[1:].isdigit()
        and number[1] != "0"
    )
    return None if valid else "invalid_number"


class BlandPhoneProvider:
    kind = "bland"
    display_name = "Bland"
    key_hint = "Made in your Bland account, under API keys."
    capabilities: tuple[str, ...] = ("calls",)
    tools: tuple[str, ...] = (
        "Place a phone call",
        "Check a phone call",
        "Read a call transcript",
    )

    def __init__(self) -> None:
        self._http = _Http("https://api.bland.ai/v1/", timeout=30)

    async def test(self, key: str) -> PhoneTest:
        try:
            async with self._http.open("GET", "voices", headers={"authorization": key}) as response:
                status = response.status
                await _bounded(response, _MAX_JSON)
        except (aiohttp.ClientError, OSError, TimeoutError):
            return PhoneTest(False, "unreachable", "Bland could not be reached.")
        if status == 200:
            return PhoneTest(True, None, "Connected to Bland.")
        if status in {401, 403}:
            return PhoneTest(False, "invalid_key", "Bland refused that key.")
        if status == 429:
            return PhoneTest(False, "retry_later", "Bland is limiting requests.")
        return PhoneTest(False, "unreachable", f"Bland answered with status {status}.")

    async def place_call(self, key: str, request: PhoneCallRequest) -> PlacedPhoneCall:
        # PhoneNumberRules.EnsureCallable: the adapter itself never dials such a number.
        if refusal := phone_number_refusal(request.phone_number):
            raise PhoneCallerError(
                "That number is an emergency or premium-rate number, and DroverHand does not dial it."
                if refusal == "refused"
                else "That is not a phone number DroverHand can dial. Numbers are E.164.",
                refusal,
                status=400,
            )
        body: dict[str, object] = {
            "phone_number": request.phone_number,
            "task": request.task,
            "max_duration": request.max_duration_minutes,
        }
        if request.voice:
            body["voice"] = request.voice
        if request.first_sentence:
            body["first_sentence"] = request.first_sentence
        status, value = await self._http.json(
            "POST", "calls", headers={"authorization": key}, json_body=body
        )
        _bland_status(status)
        if not isinstance(value, dict) or value.get("status") == "error":
            raise PhoneCallerError("Bland refused to place the call.", "provider_error")
        call_id = _call_id(value.get("call_id"))
        if call_id is None:
            raise PhoneCallerError(
                "Bland's answer did not name the call it placed.", "provider_error"
            )
        return PlacedPhoneCall(call_id, "queued")

    async def get_call(self, key: str, call_id: str) -> PhoneCallDetails:
        if not call_id or len(call_id) > 200:
            raise PhoneCallerError("No call with that id exists.", "not_found", status=404)
        status, value = await self._http.json(
            "GET", f"calls/{_path(call_id)}", headers={"authorization": key}
        )
        _bland_status(status)
        if not isinstance(value, dict):
            raise PhoneCallerError("Bland's answer could not be read.", "provider_error")
        found = _call_id(value.get("call_id"))
        if found is None:
            raise PhoneCallerError("Bland's answer did not name the call.", "provider_error")
        turns: list[PhoneCallTurn] = []
        raw_turns = value.get("transcripts")
        if isinstance(raw_turns, list):
            for item in raw_turns[:1000]:
                if not isinstance(item, dict):
                    continue
                text = item.get("text")
                if not isinstance(text, str) or not text.strip():
                    continue
                speaker = item.get("user")
                spoken = item.get("created_at")
                turns.append(
                    PhoneCallTurn(
                        speaker if isinstance(speaker, str) and speaker else "unknown",
                        text.strip(),
                        spoken if isinstance(spoken, str) and len(spoken) <= 64 else None,
                    )
                )
        return PhoneCallDetails(
            found,
            _phone_status(value.get("status") or value.get("queue_status")),
            value.get("completed") is True,
            _duration(value.get("call_length")),
            _text(value.get("answered_by")),
            _text(value.get("summary")),
            tuple(turns),
        )

    async def close(self) -> None:
        await self._http.close()


@dataclass(frozen=True, slots=True)
class VoiceProviders:
    speech: OperatorSpeechProvider | None
    simli: SimliHttpProvider | None
    talking_avatar: TalkingAvatarHttpProvider | None
    phone: tuple[BlandPhoneProvider, ...]
    realtime: LiveCallProvider | None = None
    avatar_peer: PeerFactory | None = None
    connections: SpeechConnections = field(default_factory=SpeechConnections)

    async def close(self) -> None:
        items = (self.speech, self.simli, self.talking_avatar, *self.phone, self.connections)
        for provider in items:
            if provider is not None:
                await provider.close()


def voice_providers_from_environment(
    read: Callable[[str], str | None] = os.environ.get,
) -> VoiceProviders:
    speech_address = _optional(read("DROVER_VOICE_SPEECH_BASE_URL"))
    transcription_address = _optional(read("DROVER_VOICE_TRANSCRIPTION_BASE_URL"))
    speech = (
        OperatorSpeechProvider(
            speech_address,
            _optional(read("DROVER_VOICE_SPEECH_MODEL")) or "kokoro",
            _optional(read("DROVER_VOICE_SPEECH_VOICE")) or "af_heart",
            transcription_address,
            _optional(read("DROVER_VOICE_TRANSCRIPTION_MODEL")),
        )
        if speech_address or transcription_address
        else None
    )
    return VoiceProviders(
        speech,
        SimliHttpProvider(),
        TalkingAvatarHttpProvider(),
        (BlandPhoneProvider(),),
        avatar_peer=_media_peer(),
    )


def _media_peer() -> PeerFactory | None:
    """The receiving end of a live face's media, where this image carries the media stack.

    Only the image that serves calls installs the ``media`` extra. Without it a call that asks
    for a face is told ``avatar_unavailable`` and goes on with its voice.
    """
    try:
        from drover.voice.media_peer import MediaPeer
    except ImportError:
        return None
    return MediaPeer


async def _bounded(response: aiohttp.ClientResponse, limit: int) -> bytes:
    body = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        if len(body) + len(chunk) > limit:
            raise VoiceProviderError("The voice provider answer was too large.")
        body.extend(chunk)
    return bytes(body)


def _address(value: str, *, allow_private: bool = False) -> str:
    parsed = urlsplit(value.strip())
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Voice provider addresses must be HTTP origins without credentials.")
    try:
        outbound_host(value.strip(), allow_private_network=allow_private)
    except OutboundBlockedError:
        raise ValueError(
            "This server does not allow voice requests to private addresses."
        ) from None
    path = parsed.path.rstrip("/") + "/"
    return parsed._replace(path=path).geturl()


def _name(value: str | None, label: str) -> str:
    name = (value or "").strip()
    if not name or len(name) > 200 or any(character.isspace() for character in name):
        raise ValueError(f"The {label} is invalid.")
    return name


def _optional(value: str | None) -> str | None:
    text = value.strip() if value else ""
    return text or None


def _provider_headers(key: str | None) -> dict[str, str] | None:
    return {"Authorization": f"Bearer {key}"} if key else None


async def _list_voices(
    http: _Http, key: str | None, address: str, model: str
) -> tuple[VoiceOption, ...]:
    """ProtocolSpeech.ListVoices: the voices the server lists at ``audio/voices``; a server
    without the list (404, 405, 501) or with an empty one gives the voices known for the model."""
    try:
        async with http.open("GET", "audio/voices", headers=_provider_headers(key)) as response:
            if response.status in {404, 405, 501}:
                await _bounded(response, _MAX_JSON)
                return _known_speech_voices(address, model)
            body = await _bounded(response, 1024 * 1024)
            if response.status >= 400:
                raise _provider_status(response.status, body)
    except VoiceProviderError:
        raise
    except (aiohttp.ClientError, OSError, TimeoutError) as error:
        raise VoiceProviderError(
            "The voice provider could not be reached.", failure="unreachable"
        ) from error
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise VoiceProviderError("The voice provider returned an invalid answer.") from error
    return _read_voices(value) or _known_speech_voices(address, model)


def _provider_status(status: int, body: object) -> VoiceProviderError:
    """Distinguish a spent quota from a temporary limit without echoing provider text."""
    if status == 429:
        if isinstance(body, bytes):
            body = parse_json(body)
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict) and "insufficient_quota" in (
            error.get("code"),
            error.get("type"),
        ):
            status = 402
    failure = from_status(status)
    return VoiceProviderError(
        failure.message, status=status if status in (402, 429) else 502, failure=failure.kind
    )


def _read_voices(value: object) -> tuple[VoiceOption, ...]:
    if isinstance(value, dict):
        raw = value.get("voices")
        if not isinstance(raw, list):
            raw = value.get("data")
    else:
        raw = value
    if not isinstance(raw, list):
        return ()
    voices: list[VoiceOption] = []
    seen: set[str] = set()
    for item in raw:
        identifier: object
        name: object
        if isinstance(item, str):
            identifier, name = item, item
        elif isinstance(item, dict):
            identifier = item.get("id") or item.get("voice_id") or item.get("name")
            name = item.get("name")
        else:
            continue
        if not _safe_voice_field(identifier) or identifier in seen:
            continue
        shown = name if _safe_voice_field(name) else identifier
        voices.append(VoiceOption(identifier, shown))
        seen.add(identifier)
        if len(voices) == 2_000:
            break
    return tuple(voices)


def _safe_voice_field(value: object) -> TypeGuard[str]:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 200
        and not any(unicodedata.category(character) == "Cc" for character in value)
    )


def _known_speech_voices(address: str, model: str) -> tuple[VoiceOption, ...]:
    values: tuple[str, ...]
    name = model.casefold()
    host = (urlsplit(address).hostname or "").casefold()
    if host.endswith("x.ai") or name.startswith("grok"):
        values = _GROK
    elif "kokoro" in name:
        values = _KOKORO
    elif "orpheus" in name:
        values = _ORPHEUS
    elif host == "api.openai.com" and (name == "tts-1" or name.startswith("tts-1-")):
        values = _LEGACY_SPEECH
    elif name.startswith("tts-") or "-tts" in name:
        values = _HOSTED_SPEECH
    else:
        values = ()
    return tuple(VoiceOption(value, value) for value in values)


def _audio_name(media_type: str) -> str:
    return {
        "audio/wav": "speech.wav",
        "audio/x-wav": "speech.wav",
        "audio/wave": "speech.wav",
        "audio/mpeg": "speech.mp3",
        "audio/mp3": "speech.mp3",
        "audio/mp4": "speech.m4a",
        "audio/m4a": "speech.m4a",
        "audio/x-m4a": "speech.m4a",
        "audio/ogg": "speech.ogg",
    }.get(media_type, "speech.webm")


def _bland_status(status: int) -> None:
    if status < 400:
        return
    if status in {401, 403}:
        raise PhoneCallerError(
            "Bland refused the key. Check it in your Bland account, then paste it again.",
            "invalid_key",
            status=400,
        )
    if status == 404:
        raise PhoneCallerError("No call with that id exists.", "not_found", status=404)
    if status == 429:
        raise PhoneCallerError(
            "Bland is limiting requests. Try again in a minute.", "rate_limited", status=429
        )
    raise PhoneCallerError(f"Bland answered with status {status}.", "provider_error")


def _call_id(value: object) -> str | None:
    if isinstance(value, str):
        result = value.strip()
    elif isinstance(value, int) and not isinstance(value, bool):
        result = str(value)
    else:
        return None
    return result if 0 < len(result) <= 200 else None


def _phone_status(value: object) -> str:
    status = value.casefold() if isinstance(value, str) else ""
    if status in {"new", "queued", "allocated"}:
        return "queued"
    if status in {"started", "in-progress", "in_progress", "inprogress"}:
        return "in_progress"
    if status in {"complete", "completed"}:
        return "completed"
    if status in {"no-answer", "no_answer", "busy"}:
        return "no_answer"
    if status in {"canceled", "cancelled"}:
        return "cancelled"
    if status in {"failed", "error"} or status.endswith("_error"):
        return "failed"
    return "unknown"


def _duration(value: object) -> int | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
        return None
    return min(round(value * 60), 2_147_483_647)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and len(value) <= 200_000 else None


def _path(value: str) -> str:
    from urllib.parse import quote

    return quote(value, safe="")
