"""Voice choices and bounded speech work with provider calls outside database transactions."""

from __future__ import annotations

import json
import unicodedata
from collections.abc import AsyncGenerator, AsyncIterator, Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.models.discovery import provider_config
from drover.policy import Policy
from drover.providers import ProviderError
from drover.providers.transport import address_literal, is_refused_address, outbound_host
from drover.vault import Vault
from drover.voice.contracts import LiveSampleRequest, VoiceChoice, VoiceSettingsRequest
from drover.voice.protocols import LiveCallProvider, SpeechProvider, SpeechRequest
from drover.voice.providers import (
    ConnectionSpeechProvider,
    OperatorSpeechProvider,
    SpeechConnections,
    VoiceProviderError,
)
from drover.voice.speech_text import plain, text_of

_AUDIO_TYPES = frozenset(
    {
        "audio/webm",
        "audio/wav",
        "audio/x-wav",
        "audio/wave",
        "audio/mp4",
        "audio/m4a",
        "audio/x-m4a",
        "audio/mpeg",
        "audio/mp3",
        "audio/ogg",
    }
)
_FORMATS = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "opus": "audio/ogg; codecs=opus",
    "pcm": "audio/pcm",
}
_DEFAULT_SPEECH_PIECE_UNITS = 4_000
_SHORT_SPEECH_PIECE_UNITS = 200
_SHORT_SPEECH_HOST = "api.groq.com"
_OPENAI_SPEECH_HOST = "api.openai.com"
_MAX_SPEECH_BYTES = 64 * 1024 * 1024
_WAV_HEADER_BYTES = 44
_UNKNOWN_WAV_LENGTH = (2**32 - 1).to_bytes(4, "little")


@dataclass(frozen=True, slots=True)
class Candidate:
    connection_id: UUID | None
    connection_name: str
    kind: str
    model: str
    address: str | None
    server: bool
    status: str
    default_voice: str | None = None


class SpokenAudio:
    """Audio as it is made, its first piece already here.

    Whoever reads it must call ``close`` however the reading ends, also when it never began: a
    generator that was not started runs none of its own cleanup, and the speech client would
    count as in use for ever.
    """

    def __init__(
        self,
        first: bytes,
        rest: AsyncGenerator[bytes],
        owned: SpeechProvider | None,
    ) -> None:
        self._first = first
        self._rest = rest
        self._owned = owned

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._first
        async for chunk in self._rest:
            yield chunk

    async def close(self) -> None:
        try:
            await self._rest.aclose()
        finally:
            if self._owned is not None:
                await self._owned.close()


class VoiceService:
    def __init__(
        self,
        pool: DatabasePool,
        vault: Vault,
        policy: Policy,
        speech: OperatorSpeechProvider | None,
        realtime: LiveCallProvider | None,
        connections: SpeechConnections,
    ) -> None:
        self._pool = pool
        self._vault = vault
        self._policy = policy
        self._speech = speech
        self._realtime = realtime
        self._connections = connections

    def _scope(self, space: UUID, user: UUID) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(space, user))

    async def options(self, space: UUID, user: UUID) -> dict[str, object]:
        candidates, settings = await self._load(space, user)
        return self._view(candidates, settings)

    async def save(self, space: UUID, user: UUID, body: VoiceSettingsRequest) -> dict[str, object]:
        candidates, settings = await self._load(space, user)
        next_settings = {
            "listen": _choice(body.listen),
            "speak": _choice(body.speak),
            "live": _choice(body.live),
            "cellular": settings.get("cellular"),
        }
        for slot in ("listen", "speak", "live"):
            choice = next_settings[slot]
            if isinstance(choice, dict) and not _find(candidates[slot], choice):
                raise Problem(400, f"That model is not available for {slot} in this space.")
        await self._store(space, user, next_settings)
        return self._view(candidates, next_settings)

    async def save_cellular(
        self, space: UUID, user: UUID, choice: VoiceChoice | None
    ) -> dict[str, object]:
        candidates, settings = await self._load(space, user)
        selected = _choice(choice)
        if selected is not None:
            candidate = _find(candidates["live"], selected)
            realtime = self._realtime
            if (
                candidate is None
                or realtime is None
                or candidate not in self._cellular(candidates["live"])
            ):
                raise Problem(400, "Choose a connected Live model and a voice it supports.")
            voice = selected.get("voice")
            if (
                isinstance(voice, str)
                and candidate.kind != "openai_compatible"
                and all(
                    option.id != voice
                    for option in realtime.voices(candidate.kind, candidate.model)
                )
            ):
                raise Problem(400, "Choose a connected Live model and a voice it supports.")
        settings["cellular"] = selected
        await self._store(space, user, settings)
        return self._view(candidates, settings)

    async def voices(
        self, space: UUID, user: UUID, connection: UUID | None, model: str
    ) -> list[dict[str, str]]:
        name = _model(model)
        candidates, _ = await self._load(space, user)
        live = next(
            (
                item
                for item in candidates["live"]
                if item.connection_id == connection and item.model == name
            ),
            None,
        )
        if live is not None:
            if not self._policy.offers(live.kind):
                raise Problem(409, "This model provider is disabled on this server.")
            if self._realtime is None:
                return []
            return [
                {"id": item.id, "name": item.name}
                for item in self._realtime.voices(live.kind, name)
            ]
        candidate = next(
            (
                item
                for item in candidates["speak"]
                if item.connection_id == connection and item.model == name
            ),
            None,
        )
        if candidate is None:
            raise Problem(404, "That model is not marked for speech in this space.")
        provider, owned = await self._speech_provider(
            space,
            user,
            candidate,
            "text_to_speech",
            "speech",
        )
        try:
            return [{"id": item.id, "name": item.name} for item in await provider.voices(name)]
        except VoiceProviderError as error:
            raise Problem(error.status, str(error)) from error
        finally:
            if owned:
                await provider.close()

    async def transcribe(
        self, space: UUID, user: UUID, audio: bytes, media_type: str | None
    ) -> str:
        content_type = (media_type or "").partition(";")[0].strip().casefold()
        if content_type not in _AUDIO_TYPES:
            raise Problem(400, "Send the recording as WebM, WAV, MP4, MP3 or Ogg audio.")
        maximum = _limit(self._policy.values["MaxVoiceRecordingBytes"])
        if not audio:
            raise Problem(400, "Send a recording to write down.")
        if len(audio) > maximum:
            raise Problem(413, f"A recording may be at most {maximum} bytes.")
        candidate, _ = await self._selected(space, user, "listen")
        provider, owned = await self._speech_provider(
            space,
            user,
            candidate,
            "speech_to_text",
            "transcription",
        )
        try:
            return await provider.transcribe(audio, content_type, candidate.model)
        except VoiceProviderError as error:
            raise Problem(error.status, str(error)) from error
        finally:
            if owned:
                await provider.close()

    async def prepare_speech(
        self,
        space: UUID,
        user: UUID,
        *,
        message_id: UUID | None,
        text: str | None,
        voice: str | None,
        format_name: str | None,
        connection_id: UUID | None,
        model: str | None,
    ) -> tuple[str, SpokenAudio]:
        if (message_id is None) == (text is None):
            raise Problem(400, "Give a message or text to read aloud, but not both.")
        if message_id is not None and (connection_id is not None or model is not None):
            raise Problem(400, "A model to try reads sample text, named with its connection.")
        bot_choice: Mapping[str, object] | None = None
        if text is not None:
            words = text.strip()
        else:
            words, bot_choice = await self._message_speech(space, user, message_id)
        if not words:
            raise Problem(400, "Give text to read aloud.")
        maximum = _limit(self._policy.values["MaxReadAloudCharacters"])
        if _utf16(words) > maximum:
            raise Problem(413, f"Text to read aloud may be at most {maximum} characters.")
        output = (format_name or "mp3").strip().casefold()
        media_type = _FORMATS.get(output)
        if media_type is None:
            raise Problem(400, "Choose mp3, wav, opus or pcm audio.")
        chosen_voice = None
        if connection_id is not None or model is not None:
            if connection_id is None or model is None:
                raise Problem(400, "Name both the connection and model for a speech sample.")
            candidates, _ = await self._load(space, user)
            candidate = next(
                (
                    item
                    for item in candidates["speak"]
                    if item.connection_id == connection_id and item.model == _model(model)
                ),
                None,
            )
            if candidate is None:
                raise Problem(404, "That model is not marked to speak in this space.")
        else:
            candidate, chosen_voice = await self._selected(space, user, "speak", bot_choice)
        spoken = _voice(voice) or _voice(chosen_voice)
        provider, owned = await self._speech_provider(
            space,
            user,
            candidate,
            "text_to_speech",
            "speech",
        )
        if spoken is None:
            try:
                choices = await provider.voices(candidate.model)
            except VoiceProviderError as error:
                if owned:
                    await provider.close()
                raise Problem(error.status, str(error)) from error
            except BaseException:
                if owned:
                    await provider.close()
                raise
            spoken = choices[0].id if choices else None
        if spoken is None:
            if owned:
                await provider.close()
            raise Problem(
                409, "This speech model lists no voices. Choose a voice in the voice settings."
            )
        pieces = _split_speech(words, _piece_units(candidate))
        output = _speech_format(output, candidate, len(pieces))
        media_type = _FORMATS[output]
        stream = _speech_audio(provider, candidate.model, spoken, output, pieces)
        try:
            first = await anext(stream)
        except StopAsyncIteration as error:
            if owned:
                await provider.close()
            raise Problem(502, "The speech provider returned no audio.") from error
        except VoiceProviderError as error:
            if owned:
                await provider.close()
            raise Problem(error.status, str(error)) from error
        except BaseException:
            if owned:
                await provider.close()
            raise

        return media_type, SpokenAudio(first, stream, provider if owned else None)

    async def live_sample(
        self, space: UUID, user: UUID, choice: VoiceChoice | LiveSampleRequest | None
    ) -> bytes:
        if choice is None:
            chosen, voice = await self._selected(space, user, "live")
        else:
            candidates, _ = await self._load(space, user)
            raw = {
                "connection_id": str(choice.connectionId),
                "model": _model(choice.model or ""),
                "voice": _voice(choice.voice),
            }
            found = _find(candidates["live"], raw)
            voice = choice.voice
            if found is None:
                raise Problem(404, "That model is not marked for live voice in this space.")
            chosen = found
        if chosen.connection_id is None or self._realtime is None:
            raise Problem(409, "This model's live voice adapter is not available on this server.")
        try:
            return await self._realtime.sample(
                space,
                user,
                chosen.connection_id,
                chosen.model,
                _voice(voice),
            )
        except VoiceProviderError as error:
            raise Problem(error.status, str(error)) from error

    async def _selected(
        self,
        space: UUID,
        user: UUID,
        slot: str,
        bot_choice: Mapping[str, object] | None = None,
    ) -> tuple[Candidate, str | None]:
        """The bot's own choice, then the space's, each while its model is still offered; else the
        first that works."""
        candidates, settings = await self._load(space, user)
        choice = bot_choice
        explicit = _find(candidates[slot], choice)
        if explicit is None:
            raw = settings.get(slot)
            choice = raw if isinstance(raw, dict) else None
            explicit = _find(candidates[slot], choice)
        selected = explicit or next(
            (
                candidate
                for candidate in candidates[slot]
                if candidate.status not in {"failed", "disabled"}
            ),
            None,
        )
        if selected is None:
            raise Problem(409, f"No model is available for {slot} in this space.")
        voice = choice.get("voice") if choice is not None and explicit is not None else None
        return selected, voice if isinstance(voice, str) else selected.default_voice

    async def _speech_provider(
        self,
        space: UUID,
        user: UUID,
        candidate: Candidate,
        capability: str,
        label: str,
    ) -> tuple[SpeechProvider, bool]:
        if candidate.server:
            if self._speech is None:
                raise Problem(409, f"This model's {label} adapter is not available on this server.")
            return self._speech, False
        if candidate.connection_id is None or candidate.kind not in {
            "openai",
            "openai_compatible",
        }:
            raise Problem(409, "This server has no speech adapter for that connection.")
        async with self._scope(space, user).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT c.* FROM model_connections c
                JOIN model_catalog m ON m.model_connection_id=c.id
                WHERE c.id=$1 AND m.model=$2 AND m.state='available'
                  AND coalesce((m.operator_capabilities->>$3)::boolean,
                               (m.capabilities->>$3)::boolean,false)""",
                candidate.connection_id,
                candidate.model,
                capability,
            )
            if row is None:
                raise Problem(409, "That speech model is no longer available.")
            try:
                config = await provider_config(
                    work,
                    space,
                    row,
                    self._vault,
                    candidate.model,
                    self._policy,
                )
            except (ProviderError, ValueError) as error:
                raise Problem(409, f"This model's {label} connection is not ready.") from error
        try:
            return ConnectionSpeechProvider(config, (self._connections, space, user)), True
        except VoiceProviderError as error:
            raise Problem(error.status, str(error)) from error

    async def _load(
        self, space: UUID, user: UUID
    ) -> tuple[dict[str, list[Candidate]], dict[str, object]]:
        async with self._scope(space, user).begin() as work:
            raw = await work.connection.fetchval(
                "SELECT settings::text FROM spaces WHERE id=$1", space
            )
            rows = await work.connection.fetch(
                """SELECT c.id,c.name,c.kind,c.base_url,c.status,m.model,
                m.capabilities::text capabilities,
                m.operator_capabilities::text operator_capabilities
                FROM model_connections c JOIN model_catalog m ON m.model_connection_id=c.id
                WHERE m.state='available' ORDER BY lower(c.name),c.id,m.model"""
            )
        settings = json.loads(raw or "{}")
        voice = settings.get("voice") if isinstance(settings, dict) else None
        choices = dict(voice) if isinstance(voice, dict) else {}
        candidates: dict[str, list[Candidate]] = {"listen": [], "speak": [], "live": []}
        for row in rows:
            actual = json.loads(row["capabilities"] or "{}") | json.loads(
                row["operator_capabilities"] or "{}"
            )
            item = Candidate(
                row["id"],
                row["name"],
                row["kind"],
                row["model"],
                row["base_url"],
                False,
                row["status"],
            )
            if actual.get("speech_to_text") is True:
                candidates["listen"].append(item)
            if actual.get("text_to_speech") is True:
                candidates["speak"].append(item)
            if actual.get("realtime_voice") is True:
                candidates["live"].append(item)
        if self._speech is not None:
            if self._speech.can_transcribe and self._speech.transcription_model:
                candidates["listen"].append(
                    Candidate(
                        None,
                        "This server",
                        "server_speech",
                        self._speech.transcription_model,
                        getattr(self._speech, "transcription_address", None),
                        True,
                        "ready",
                    )
                )
            if self._speech.can_speak:
                candidates["speak"].append(
                    Candidate(
                        None,
                        "This server",
                        "server_speech",
                        self._speech.speech_model,
                        getattr(self._speech, "speech_address", None),
                        True,
                        "ready",
                        self._speech.speech_voice,
                    )
                )
        return candidates, choices

    def _cellular(self, candidates: list[Candidate]) -> list[Candidate]:
        if self._realtime is None:
            return []
        return [
            candidate
            for candidate in candidates
            if candidate.status not in {"failed", "disabled"}
            and self._policy.offers(candidate.kind)
            and (
                candidate.kind == "openai_compatible"
                or bool(self._realtime.voices(candidate.kind, candidate.model))
            )
        ]

    async def _store(self, space: UUID, user: UUID, settings: Mapping[str, object]) -> None:
        kept = {key: value for key, value in settings.items() if value is not None}
        async with self._scope(space, user).begin() as work:
            await work.connection.execute("SELECT id FROM spaces WHERE id=$1 FOR UPDATE", space)
            if kept:
                await work.connection.execute(
                    "UPDATE spaces SET settings=jsonb_set(settings,'{voice}',$2::jsonb) WHERE id=$1",
                    space,
                    json.dumps(kept),
                )
            else:
                await work.connection.execute(
                    "UPDATE spaces SET settings=settings-'voice' WHERE id=$1", space
                )
            await work.commit()

    async def _message_speech(
        self, space: UUID, user: UUID, message: UUID | None
    ) -> tuple[str, Mapping[str, object] | None]:
        """A message as it should be heard, and the speak choice of the bot that wrote it."""
        if message is None:
            raise Problem(400, "Name a message to read aloud.")
        async with self._scope(space, user).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT m.parts::text parts,(b.voice->'speak')::text speak
                FROM messages m LEFT JOIN bots b ON b.id=m.author_bot_id
                WHERE m.id=$1 AND m.shelved_at IS NULL""",
                message,
            )
        if row is None:
            raise Problem(404, "That message is not here.")
        speak = json.loads(row["speak"] or "null")
        return plain(text_of(row["parts"])), speak if isinstance(speak, dict) else None

    def _view(
        self, candidates: Mapping[str, list[Candidate]], settings: Mapping[str, object]
    ) -> dict[str, object]:
        return {
            "listen": _slot(candidates["listen"], settings.get("listen")),
            "speak": _slot(candidates["speak"], settings.get("speak")),
            "live": _slot(candidates["live"], settings.get("live")),
            "limits": {
                "maxRecordingBytes": _nullable(self._policy.values["MaxVoiceRecordingBytes"]),
                "maxReadAloudCharacters": _nullable(self._policy.values["MaxReadAloudCharacters"]),
                "maxCallMinutes": _nullable(self._policy.values["MaxCallMinutes"]),
            },
            "cellular": _slot(
                self._cellular(candidates["live"]),
                settings.get("cellular"),
                cellular=True,
            ),
        }


def _slot(
    candidates: list[Candidate], choice: object, *, cellular: bool = False
) -> dict[str, object]:
    raw = choice if isinstance(choice, dict) else None
    selected = _find(candidates, raw) if raw else None
    automatic = not cellular and selected is None and bool(candidates)
    if cellular and raw is not None and selected is None:
        try:
            connection = UUID(str(raw.get("connection_id")))
        except ValueError:
            connection = None
        model = raw.get("model")
        if connection is not None and isinstance(model, str):
            selected = Candidate(
                connection,
                "Unavailable connection",
                "",
                model,
                None,
                False,
                "disabled",
            )
    elif not cellular:
        selected = selected or next(
            (
                candidate
                for candidate in candidates
                if candidate.status not in {"failed", "disabled"}
            ),
            None,
        )
    return {
        "sources": [
            {
                "connectionId": item.connection_id,
                "connectionName": item.connection_name,
                "model": item.model,
                "isServer": item.server,
                "isPrivateAddress": _private(item.address),
                "allowCustomVoice": cellular and item.kind == "openai_compatible",
            }
            for item in candidates
        ],
        "selected": None
        if selected is None
        else {
            "connectionId": selected.connection_id,
            "connectionName": selected.connection_name,
            "model": selected.model,
            "voice": (
                raw.get("voice")
                if raw and selected is _find(candidates, raw)
                else selected.default_voice
            ),
            "isServer": selected.server,
            "isPrivateAddress": _private(selected.address),
            "automatic": automatic,
        },
    }


def _find(candidates: list[Candidate], choice: Mapping[str, object] | None) -> Candidate | None:
    if choice is None:
        return None
    try:
        connection = UUID(str(choice.get("connection_id")))
    except ValueError:
        return None
    model = choice.get("model")
    return next(
        (
            item
            for item in candidates
            if item.connection_id == connection and item.model == model and not item.server
        ),
        None,
    )


def _choice(choice: VoiceChoice | None) -> dict[str, object] | None:
    if choice is None:
        return None
    return {
        "connection_id": str(choice.connectionId),
        "model": _model(choice.model or ""),
        "voice": _voice(choice.voice),
    }


def _model(value: str) -> str:
    if not value or _utf16(value) > 200:
        raise Problem(400, "Name the model.")
    return value


def _voice(value: str | None) -> str | None:
    if value is None:
        return None
    if _utf16(value) > 200 or any(unicodedata.category(character) == "Cc" for character in value):
        raise Problem(400, "Name a valid voice.")
    return value.strip() or None


def _private(address: str | None) -> bool:
    if not address:
        return False
    try:
        host = outbound_host(address, allow_private_network=True)
        literal = address_literal(host)
    except ValueError:
        # A host that only reads as an address after normalization is never a public name.
        return True
    if literal is not None:
        return is_refused_address(literal)
    normalized = host.casefold().rstrip(".")
    return "." not in normalized or normalized.endswith(
        (".local", ".internal", ".lan", ".home.arpa", ".localhost")
    )


def _utf16(value: str) -> int:
    try:
        return len(value.encode("utf-16-le")) // 2
    except UnicodeEncodeError as error:
        raise Problem(400, "The text contains invalid characters.") from error


def _limit(value: str) -> int:
    return 2_147_483_647 if value.casefold().replace(" ", "") == "nolimit" else int(value)


def _nullable(value: str) -> int | None:
    limit = _limit(value)
    return None if limit == 2_147_483_647 else limit


def _piece_units(candidate: Candidate) -> int:
    return (
        _SHORT_SPEECH_PIECE_UNITS
        if _speech_host(candidate) == _SHORT_SPEECH_HOST
        else _DEFAULT_SPEECH_PIECE_UNITS
    )


def _speech_format(asked: str, candidate: Candidate, pieces: int) -> str:
    host = _speech_host(candidate)
    if host == _SHORT_SPEECH_HOST:
        return "wav"
    if pieces <= 1:
        return asked
    if host == _OPENAI_SPEECH_HOST and asked in {"wav", "pcm"}:
        return "pcm"
    return "mp3"


def _speech_host(candidate: Candidate) -> str:
    if candidate.kind == "openai":
        return _OPENAI_SPEECH_HOST
    return (urlsplit(candidate.address or "").hostname or "").casefold().rstrip(".")


def _split_speech(text: str, max_units: int) -> tuple[str, ...]:
    if max_units < 2:
        raise ValueError("A speech piece must hold at least two UTF-16 units.")
    pieces: list[str] = []
    rest = text.strip()
    while _utf16(rest) > max_units:
        end = _utf16_prefix(rest, max_units)
        window = rest[:end]
        cut = _sentence_cut(window)
        if cut == 0:
            space = max(window.rfind(" "), window.rfind("\t"))
            cut = space if space > 0 else end
        piece = window[:cut].strip()
        if piece:
            pieces.append(piece)
        rest = rest[cut:].lstrip()
    if rest:
        pieces.append(rest)
    return tuple(pieces)


def _utf16_prefix(text: str, max_units: int) -> int:
    used = 0
    for index, character in enumerate(text):
        width = 2 if ord(character) > 0xFFFF else 1
        if used + width > max_units:
            return index
        used += width
    return len(text)


def _sentence_cut(window: str) -> int:
    for index in range(len(window) - 1, 0, -1):
        character = window[index]
        if character in "\n。！？":
            return index + 1
        if character in ".!?" and (index == len(window) - 1 or window[index + 1].isspace()):
            return index + 1
    return 0


async def _speech_audio(
    provider: SpeechProvider,
    model: str,
    voice: str,
    format_name: str,
    pieces: tuple[str, ...],
) -> AsyncGenerator[bytes]:
    join = _WavJoin() if format_name == "wav" and len(pieces) > 1 else None
    total = 0
    for piece in pieces:
        stream = provider.speak(SpeechRequest(model, voice, format_name, piece))
        received = False
        if join is not None:
            join.start_piece()
        try:
            async for chunk in stream:
                if not chunk:
                    continue
                received = True
                audio = join.take(chunk) if join is not None else chunk
                if not audio:
                    continue
                total += len(audio)
                if total > _MAX_SPEECH_BYTES:
                    raise VoiceProviderError("The speech provider returned too much audio.")
                yield audio
        finally:
            await stream.aclose()
        if not received:
            raise VoiceProviderError("The speech provider returned no audio.")
        if join is not None:
            join.finish_piece()


class _WavJoin:
    def __init__(self) -> None:
        self._header = bytearray()
        self._format: bytes | None = None
        self._declared_samples = 0
        self._samples = 0
        self._pieces = 0

    def start_piece(self) -> None:
        self._pieces += 1
        self._header.clear()
        self._declared_samples = 0
        self._samples = 0

    def take(self, chunk: bytes) -> bytes:
        if len(self._header) == _WAV_HEADER_BYTES:
            self._samples += len(chunk)
            return chunk
        needed = _WAV_HEADER_BYTES - len(self._header)
        self._header.extend(chunk[:needed])
        samples = chunk[needed:]
        if len(self._header) < _WAV_HEADER_BYTES:
            return b""
        self._validate_header()
        self._samples += len(samples)
        if self._pieces > 1:
            return samples
        header = bytearray(self._header)
        header[4:8] = _UNKNOWN_WAV_LENGTH
        header[40:44] = _UNKNOWN_WAV_LENGTH
        return bytes(header) + samples

    def finish_piece(self) -> None:
        if len(self._header) != _WAV_HEADER_BYTES:
            raise VoiceProviderError("The speech provider returned an invalid WAV file.")
        if self._declared_samples not in {self._samples, 2**32 - 1}:
            raise VoiceProviderError("The speech provider returned an invalid WAV file.")

    def _validate_header(self) -> None:
        header = self._header
        if (
            header[:4] != b"RIFF"
            or header[8:16] != b"WAVEfmt "
            or int.from_bytes(header[16:20], "little") != 16
            or header[36:40] != b"data"
        ):
            raise VoiceProviderError("The speech provider returned an invalid WAV file.")
        format_bytes = bytes(header[8:36])
        if self._format is None:
            self._format = format_bytes
        elif format_bytes != self._format:
            raise VoiceProviderError("The speech provider changed WAV format between pieces.")
        self._declared_samples = int.from_bytes(header[40:44], "little")
