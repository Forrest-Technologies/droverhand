"""Bounded no-redirect adapters for operator speech, avatars and Bland phone service."""

from __future__ import annotations

import json
import os
import unicodedata
from collections.abc import AsyncGenerator, Callable, Mapping
from dataclasses import dataclass
from typing import TypeGuard
from urllib.parse import urlsplit
from uuid import UUID

import aiohttp

from drover.providers import ProviderConfig
from drover.providers.failures import Kind, from_status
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
    def __init__(self, base_url: str, *, timeout: float = 120, allow_private: bool = False) -> None:
        self._base = _address(base_url, allow_private=allow_private)
        self._timeout = timeout
        self._allow_private = allow_private
        self._session: aiohttp.ClientSession | None = None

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
                connector=guarded_connector(self._allow_private, limit=32, limit_per_host=16),
                cookie_jar=aiohttp.DummyCookieJar(),
                timeout=aiohttp.ClientTimeout(total=self._timeout),
                trust_env=False,
            )
        return self._session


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
            raise _provider_status(status)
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
                    await _bounded(response, _MAX_JSON)
                    raise _provider_status(response.status)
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
    def __init__(self, config: ProviderConfig) -> None:
        if config.kind not in {"openai", "openai_compatible"}:
            raise VoiceProviderError(
                "This server has no speech adapter for that connection.", status=409
            )
        address = "https://api.openai.com/v1/" if config.kind == "openai" else config.base_url
        if address is None:
            raise VoiceProviderError("The speech connection has no address.", status=409)
        self._http = _Http(address, allow_private=config.allow_private_network)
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
            raise _provider_status(status)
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
                    await _bounded(response, _MAX_JSON)
                    raise _provider_status(response.status)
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
        await self._http.close()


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
            raise VoiceProviderError("Bland refused to place the call.")
        call_id = _call_id(value.get("call_id"))
        if call_id is None:
            raise VoiceProviderError("Bland's answer did not name the call it placed.")
        return PlacedPhoneCall(call_id, "queued")

    async def get_call(self, key: str, call_id: str) -> PhoneCallDetails:
        if not call_id or len(call_id) > 200:
            raise VoiceProviderError("No call with that id exists.", status=404)
        status, value = await self._http.json(
            "GET", f"calls/{_path(call_id)}", headers={"authorization": key}
        )
        _bland_status(status)
        if not isinstance(value, dict):
            raise VoiceProviderError("Bland's answer could not be read.")
        found = _call_id(value.get("call_id"))
        if found is None:
            raise VoiceProviderError("Bland's answer did not name the call.")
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

    async def close(self) -> None:
        items = (self.speech, self.simli, self.talking_avatar, *self.phone)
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
                raise _provider_status(response.status)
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


def _provider_status(status: int) -> VoiceProviderError:
    """ModelProviderException.FromStatus, in its words and kinds. The provider's own text is
    never read into it."""
    failure = from_status(status)
    return VoiceProviderError(failure.message, failure=failure.kind)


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
        raise VoiceProviderError(
            "Bland refused the key. Check it in your Bland account, then paste it again.",
            status=400,
        )
    if status == 404:
        raise VoiceProviderError("No call with that id exists.", status=404)
    if status == 429:
        raise VoiceProviderError("Bland is limiting requests. Try again in a minute.", status=429)
    raise VoiceProviderError(f"Bland answered with status {status}.")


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
