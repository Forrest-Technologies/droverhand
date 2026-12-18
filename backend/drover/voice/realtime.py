"""OpenAI-compatible realtime voice sessions resolved from tenant model connections."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
from collections import deque
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Protocol
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import UUID

import aiohttp
import asyncpg

from drover.connectors.auth import ConnectorIdentity
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.models.discovery import provider_config
from drover.policy import Policy
from drover.providers import ProviderConfig, ProviderError
from drover.providers.transport import ValidatedResolver
from drover.vault import Vault
from drover.voice.protocols import (
    CellularOffer,
    LiveCallInput,
    LiveCallOutput,
    VoiceOption,
)
from drover.voice.providers import VoiceProviderError

_MAX_PROVIDER_EVENT = 4 * 1024 * 1024
_MAX_AUDIO_FRAME = 256 * 1024
_CELLULAR_FRAME_BYTES = 960
_MAX_TRANSCRIPT = 200_000
_DEFAULT_VOICE = "alloy"
_GEMINI_VOICES = ("Kore", "Aoede", "Charon", "Fenrir", "Puck")
_OPENAI_REALTIME_VOICES = (
    "marin",
    "cedar",
    "alloy",
    "ash",
    "ballad",
    "coral",
    "echo",
    "sage",
    "shimmer",
    "verse",
)
_OPENAI_LIVE_VOICES = (
    "marin",
    "cedar",
    "alloy",
    "ash",
    "ballad",
    "beacon",
    "bossa",
    "brise",
    "calandria",
    "cinder",
    "compas",
    "coral",
    "delta",
    "destello",
    "echo",
    "flitz",
    "gleam",
    "halo",
    "harema",
    "hornero",
    "juni",
    "luciernaga",
    "meridian",
    "nira",
    "noeul",
    "nuri",
    "pearl",
    "quartz",
    "ripple",
    "sage",
    "shida",
    "shimmer",
    "sillage",
    "stone",
    "tempo",
    "verse",
    "vesper",
    "willow",
)
_CALL_INSTRUCTIONS = (
    "You are speaking for the configured bot in a live voice conversation. "
    "Answer in short plain sentences. Do not use lists, tables, code, or links unless asked."
)
_CELLULAR_INSTRUCTIONS = (
    "You are speaking on a cellular call with a consenting participant. Start by saying that "
    "you are an AI voice. Keep the conversation brief. Do not claim to be a person, record the "
    "call, or perform actions outside this conversation."
)


@dataclass(frozen=True, slots=True)
class RealtimePlan:
    config: ProviderConfig
    model: str
    voice: str
    instructions: str
    history: tuple[tuple[str, str], ...] = ()
    max_minutes: int | None = None
    max_seconds: float | None = None
    transcription_model: str | None = None
    authorization: RealtimeAuthorization | None = None


@dataclass(frozen=True, slots=True)
class RealtimeAuthorization:
    space_id: UUID
    user_id: UUID
    thread_id: UUID
    bot_id: UUID
    connection_id: UUID
    model: str
    config: ProviderConfig


class RealtimeWire(Protocol):
    async def send(self, value: Mapping[str, object]) -> None: ...

    async def receive(self) -> Mapping[str, object] | None: ...

    async def close(self) -> None: ...


type RealtimeWireFactory = Callable[[RealtimePlan], Awaitable[RealtimeWire]]


class QueryConnection(Protocol):
    async def fetch(self, query: str, *args: object) -> list[asyncpg.Record]: ...


class CellularCallObserver(Protocol):
    async def connected(self, offer: CellularOffer) -> None: ...

    async def append_turn(self, offer: CellularOffer, speaker: str, text: str) -> None: ...

    async def take_guidance(self, offer: CellularOffer) -> str | None: ...

    async def finished(self, offer: CellularOffer, *, failed: bool) -> None: ...


class RealtimeResolver:
    def __init__(self, pool: DatabasePool, vault: Vault, policy: Policy) -> None:
        self._pool = pool
        self._vault = vault
        self._policy = policy

    async def call(self, space: UUID, user: UUID, thread: UUID) -> RealtimePlan:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT t.origin,t.bot_id,b.status,b.instructions,b.voice::text bot_voice,
                          EXISTS(SELECT 1 FROM runs r WHERE r.thread_id=t.id
                                 AND r.status IN ('queued','running','waiting')) active_run,
                          s.settings::text space_settings
                     FROM threads t
                     JOIN bots b ON b.id=t.bot_id
                     JOIN spaces s ON s.id=t.space_id
                    WHERE t.id=$1 AND t.archived_at IS NULL""",
                thread,
            )
            if row is None or row["origin"] == "delegation":
                raise RealtimeUnavailable("This conversation cannot take a live call.")
            if row["status"] != "active":
                raise RealtimeUnavailable("This bot is paused or removed, so it cannot answer.")
            if row["active_run"]:
                raise RealtimeUnavailable(
                    "The bot is still working in this conversation. Call when it has finished."
                )
            candidates = await _candidates(work.connection)
            choice = _choice(row["bot_voice"], "live") or _choice(
                row["space_settings"], "voice", "live"
            )
            selected = _select(candidates, choice)
            if selected is None:
                raise RealtimeUnavailable(
                    "A live call needs a model that holds live calls. Connect one under Models."
                )
            connection, model = selected
            config = await provider_config(
                work, space, connection, self._vault, model, self._policy
            )
            history = await _history(work.connection, thread)
            voice = _voice(choice) or _DEFAULT_VOICE
            listening = _choice(row["space_settings"], "voice", "listen")
            transcription = _same_connection_model(listening, connection["id"])
            instructions = "\n\n".join(
                part for part in (row["instructions"], _CALL_INSTRUCTIONS) if part
            )
        max_minutes = _nullable_limit(self._policy.values["MaxCallMinutes"])
        return RealtimePlan(
            config,
            model,
            voice,
            instructions,
            history,
            max_minutes,
            None if max_minutes is None else max_minutes * 60,
            transcription,
            RealtimeAuthorization(
                space,
                user,
                thread,
                row["bot_id"],
                connection["id"],
                model,
                config,
            ),
        )

    async def revalidate(
        self,
        authorization: RealtimeAuthorization,
        work: TenantWork | None = None,
    ) -> None:
        if work is not None:
            await self._revalidate(work, authorization, lock=True)
            return
        async with TenantScope(
            self._pool.raw_pool,
            TenantContext(authorization.space_id, authorization.user_id),
        ).begin() as current:
            await self._revalidate(current, authorization, lock=False)

    async def _revalidate(
        self,
        work: TenantWork,
        authorization: RealtimeAuthorization,
        *,
        lock: bool,
    ) -> None:
        query = (
            """SELECT t.origin,t.bot_id,b.status,b.voice::text bot_voice,
                      EXISTS(SELECT 1 FROM runs r WHERE r.thread_id=t.id
                             AND r.status IN ('queued','running','waiting')) active_run,
                      s.settings::text space_settings
                 FROM threads t
                 JOIN bots b ON b.id=t.bot_id
                 JOIN spaces s ON s.id=t.space_id
                WHERE t.id=$1 AND t.archived_at IS NULL
                FOR SHARE OF b,s"""
            if lock
            else """SELECT t.origin,t.bot_id,b.status,b.instructions,
                            b.voice::text bot_voice,
                            EXISTS(SELECT 1 FROM runs r WHERE r.thread_id=t.id
                                   AND r.status IN ('queued','running','waiting')) active_run,
                            s.settings::text space_settings
                       FROM threads t
                       JOIN bots b ON b.id=t.bot_id
                       JOIN spaces s ON s.id=t.space_id
                      WHERE t.id=$1 AND t.archived_at IS NULL"""
        )
        row = await work.connection.fetchrow(query, authorization.thread_id)
        if (
            row is None
            or row["origin"] == "delegation"
            or row["bot_id"] != authorization.bot_id
            or row["status"] != "active"
            or row["active_run"]
        ):
            raise RealtimeUnavailable("This live call is no longer authorized.")
        choice = _choice(row["bot_voice"], "live") or _choice(
            row["space_settings"], "voice", "live"
        )
        selected = _select(await _candidates(work.connection, lock=lock), choice)
        if (
            selected is None
            or selected[0]["id"] != authorization.connection_id
            or selected[1] != authorization.model
        ):
            raise RealtimeUnavailable("This live call is no longer authorized.")
        config = await provider_config(
            work,
            authorization.space_id,
            selected[0],
            self._vault,
            authorization.model,
            self._policy,
        )
        if config != authorization.config:
            raise RealtimeUnavailable("This live call is no longer authorized.")

    async def cellular(self, identity: ConnectorIdentity, offer: CellularOffer) -> RealtimePlan:
        if identity.connector_id != offer.connector_id or identity.space_id != offer.space_id:
            raise RealtimeUnavailable("The paired phone is no longer authorized.")
        async with TenantScope(
            self._pool.raw_pool, TenantContext(offer.space_id, identity.user_id)
        ).begin() as work:
            connection = await work.connection.fetchrow(
                """SELECT c.* FROM model_connections c
                     JOIN model_catalog m ON m.model_connection_id=c.id
                    WHERE c.id=$1 AND m.model=$2 AND m.state='available'
                      AND coalesce((m.operator_capabilities->>'realtime_voice')::boolean,
                                   (m.capabilities->>'realtime_voice')::boolean,false)""",
                offer.connection_id,
                offer.model,
            )
            if connection is None:
                raise RealtimeUnavailable("That cellular voice model is no longer available.")
            config = await provider_config(
                work,
                offer.space_id,
                connection,
                self._vault,
                offer.model,
                self._policy,
            )
        expires = datetime.fromisoformat(offer.expires_at)
        remaining = max(0.0, (expires - datetime.now(UTC)).total_seconds())
        configured = _limit(self._policy.values["MaxPhoneCallMinutes"])
        seconds = min(configured * 60.0, remaining)
        return RealtimePlan(
            config,
            offer.model,
            offer.voice,
            _CELLULAR_INSTRUCTIONS,
            max_minutes=configured,
            max_seconds=seconds,
        )

    async def sample(
        self,
        space: UUID,
        user: UUID,
        connection_id: UUID,
        model: str,
        voice: str | None,
    ) -> RealtimePlan:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            selected = next(
                (
                    candidate
                    for candidate in await _candidates(work.connection)
                    if candidate[0]["id"] == connection_id and candidate[1] == model
                ),
                None,
            )
            if selected is None:
                raise RealtimeUnavailable(
                    "That model is no longer marked for live voice in this space."
                )
            connection, _ = selected
            config = await provider_config(
                work,
                space,
                connection,
                self._vault,
                model,
                self._policy,
            )
        choices = _live_voices(config.kind, model)
        chosen = voice or (choices[0].id if choices else None)
        if chosen is None:
            raise RealtimeUnavailable("This live model lists no voices. Choose a voice first.")
        return RealtimePlan(
            config,
            model,
            chosen,
            "Read the requested voice sample once in English.",
            max_seconds=20,
        )


class RealtimeCallProvider:
    def __init__(
        self,
        resolver: RealtimeResolver,
        wire: RealtimeWireFactory | None = None,
    ) -> None:
        self._resolver = resolver
        self._wire = wire or open_realtime_wire
        self._active: dict[tuple[UUID, UUID, UUID], dict[object, RealtimePlan]] = {}

    async def check_call(self, space: UUID, user: UUID, thread: UUID) -> None:
        try:
            await self._resolver.call(space, user, thread)
        except (RealtimeUnavailable, ProviderError, ValueError) as error:
            raise VoiceProviderError(_safe_failure(error), status=409) from error

    def voices(self, kind: str, model: str) -> tuple[VoiceOption, ...]:
        return _live_voices(kind, model)

    async def authorize_call(
        self,
        space_id: UUID,
        user_id: UUID,
        thread_id: UUID,
        work: TenantWork | None = None,
    ) -> bool:
        plans = tuple(self._active.get((space_id, user_id, thread_id), {}).values())
        if not plans:
            return False
        try:
            for plan in plans:
                if plan.authorization is None:
                    return False
                await self._resolver.revalidate(plan.authorization, work)
        except (RealtimeUnavailable, ProviderError, ValueError, asyncpg.PostgresError):
            return False
        return True

    async def sample(
        self,
        space_id: UUID,
        user_id: UUID,
        connection_id: UUID,
        model: str,
        voice: str | None,
    ) -> bytes:
        try:
            plan = await self._resolver.sample(space_id, user_id, connection_id, model, voice)
            return await _sample(plan, self._wire)
        except TimeoutError as error:
            raise VoiceProviderError(
                "The live voice took too long to play a sample. Try again."
            ) from error
        except VoiceProviderError:
            raise
        except (
            RealtimeUnavailable,
            ProviderError,
            ValueError,
            OSError,
            aiohttp.ClientError,
        ) as error:
            raise VoiceProviderError(_safe_failure(error)) from error

    async def connect(
        self,
        space_id: UUID,
        user_id: UUID,
        thread_id: UUID,
        incoming: AsyncIterator[LiveCallInput],
    ) -> AsyncIterator[LiveCallOutput]:
        token = object()
        key = (space_id, user_id, thread_id)
        try:
            plan = await self._resolver.call(space_id, user_id, thread_id)
            self._active.setdefault(key, {})[token] = plan
            conversation = _conversation(plan, incoming, self._wire)
            try:
                async for output in conversation:
                    yield output
            finally:
                await conversation.aclose()
                active = self._active.get(key)
                if active is not None:
                    active.pop(token, None)
                    if not active:
                        self._active.pop(key, None)
        except (
            RealtimeUnavailable,
            ProviderError,
            ValueError,
            OSError,
            aiohttp.ClientError,
        ) as error:
            yield {"type": "failed", "message": _safe_failure(error)}
            yield {"type": "ended", "reason": "provider"}


class RealtimeCellularSession:
    def __init__(
        self,
        resolver: RealtimeResolver,
        wire: RealtimeWireFactory | None = None,
        observer: CellularCallObserver | None = None,
    ) -> None:
        self._resolver = resolver
        self._wire = wire or open_realtime_wire
        self._observer = observer

    async def connect(
        self,
        identity: ConnectorIdentity,
        offer: CellularOffer,
        incoming: AsyncIterator[bytes],
    ) -> AsyncIterator[bytes]:
        yield b"\x02"
        try:
            active = await anext(incoming)
        except StopAsyncIteration:
            return
        if active != b"\x03":
            return
        try:
            plan = await self._resolver.cellular(identity, offer)
            if not plan.max_seconds:
                return
            yield b"\x04"
            if self._observer is not None:
                await self._observer.connected(offer)

            async def observed() -> AsyncIterator[LiveCallInput]:
                async for frame in incoming:
                    if self._observer is not None:
                        guidance = await self._observer.take_guidance(offer)
                        if guidance:
                            yield {"type": "guidance", "text": guidance}
                    yield frame

            pending = bytearray()
            async for output in _conversation(plan, observed(), self._wire, cellular=True):
                if isinstance(output, bytes):
                    pending.extend(output)
                    while len(pending) >= _CELLULAR_FRAME_BYTES:
                        yield bytes(pending[:_CELLULAR_FRAME_BYTES])
                        del pending[:_CELLULAR_FRAME_BYTES]
                elif output.get("type") == "person_started":
                    pending.clear()
                    yield b"\x01"
                elif self._observer is not None and output.get("type") in {
                    "person_said",
                    "bot_said",
                }:
                    text = output.get("text")
                    if isinstance(text, str):
                        await self._observer.append_turn(
                            offer,
                            "user" if output["type"] == "person_said" else "assistant",
                            text,
                        )
            if pending:
                pending.extend(b"\0" * (_CELLULAR_FRAME_BYTES - len(pending)))
                yield bytes(pending)
        except (RealtimeUnavailable, ProviderError, ValueError, OSError, aiohttp.ClientError):
            if self._observer is not None:
                await self._observer.finished(offer, failed=True)
            return
        finally:
            if self._observer is not None:
                await self._observer.finished(offer, failed=False)


@dataclass(frozen=True, slots=True)
class RealtimeProviders:
    calls: RealtimeCallProvider
    cellular: RealtimeCellularSession


def realtime_providers(
    pool: DatabasePool,
    vault: Vault,
    policy: Policy,
    cellular_observer: CellularCallObserver | None = None,
) -> RealtimeProviders:
    resolver = RealtimeResolver(pool, vault, policy)
    return RealtimeProviders(
        RealtimeCallProvider(resolver),
        RealtimeCellularSession(resolver, observer=cellular_observer),
    )


class RealtimeUnavailable(RuntimeError):
    pass


async def open_realtime_wire(plan: RealtimePlan) -> RealtimeWire:
    if plan.config.kind == "gemini":
        return await GeminiRealtimeWire.open(plan)
    return await OpenAIRealtimeWire.open(plan)


class OpenAIRealtimeWire:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        socket: aiohttp.ClientWebSocketResponse,
    ) -> None:
        self._session = session
        self._socket = socket

    @classmethod
    async def open(cls, plan: RealtimePlan) -> OpenAIRealtimeWire:
        if plan.config.kind not in {"openai", "openai_compatible"}:
            raise RealtimeUnavailable(
                "This model is marked for live voice, but its Python adapter is not available."
            )
        base = (
            "https://api.openai.com/v1/" if plan.config.kind == "openai" else plan.config.base_url
        )
        if base is None:
            raise RealtimeUnavailable("The live voice connection has no address.")
        address = _realtime_address(base, plan.model, plan.config.allow_private_network)
        resolver = ValidatedResolver(plan.config.allow_private_network)
        connector = aiohttp.TCPConnector(resolver=resolver, limit=8, limit_per_host=8)
        redirects = aiohttp.TraceConfig()
        redirects.on_request_redirect.append(_refuse_redirect)
        session = aiohttp.ClientSession(
            connector=connector,
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=None, connect=15, sock_connect=15),
            trust_env=False,
            trace_configs=[redirects],
        )
        headers = {"OpenAI-Beta": "realtime=v1"}
        if plan.config.api_key:
            headers["Authorization"] = f"Bearer {plan.config.api_key}"
        try:
            socket = await session.ws_connect(
                address,
                headers=headers,
                autoping=True,
                heartbeat=20,
                compress=0,
                max_msg_size=_MAX_PROVIDER_EVENT,
            )
            wire = cls(session, socket)
            await wire._configure(plan)
            return wire
        except BaseException:
            await session.close()
            raise

    async def send(self, value: Mapping[str, object]) -> None:
        async with asyncio.timeout(10):
            await self._socket.send_json(value, dumps=_compact)

    async def receive(self) -> Mapping[str, object] | None:
        message = await self._socket.receive()
        if message.type is aiohttp.WSMsgType.TEXT:
            value = json.loads(message.data)
            if not isinstance(value, dict):
                raise ValueError("The realtime provider returned a non-object event.")
            return value
        if message.type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED}:
            return None
        if message.type is aiohttp.WSMsgType.ERROR:
            error = self._socket.exception()
            raise OSError("The realtime provider connection failed.") from error
        return {}

    async def close(self) -> None:
        with suppress(TimeoutError, aiohttp.ClientError):
            async with asyncio.timeout(2):
                await self._socket.close()
        await self._session.close()

    async def _configure(self, plan: RealtimePlan) -> None:
        audio_format = {"type": "audio/pcm", "rate": 24000}
        audio_input: dict[str, object] = {
            "format": audio_format,
            "turn_detection": {
                "type": "server_vad",
                "create_response": True,
                "interrupt_response": True,
            },
        }
        if plan.transcription_model:
            audio_input["transcription"] = {"model": plan.transcription_model}
        session: dict[str, object] = {
            "type": "realtime",
            "instructions": plan.instructions,
            "output_modalities": ["audio"],
            "audio": {
                "input": audio_input,
                "output": {"format": audio_format, "voice": plan.voice},
            },
        }
        await self.send({"type": "session.update", "session": session})
        for role, text in plan.history:
            await self.send(
                {
                    "type": "conversation.item.create",
                    "item": {
                        "type": "message",
                        "role": role,
                        "content": [
                            {
                                "type": "output_text" if role == "assistant" else "input_text",
                                "text": text,
                            }
                        ],
                    },
                }
            )


class GeminiRealtimeWire:
    _ADDRESS = (
        "wss://generativelanguage.googleapis.com/ws/"
        "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
    )

    def __init__(
        self,
        session: aiohttp.ClientSession,
        socket: aiohttp.ClientWebSocketResponse,
    ) -> None:
        self._session = session
        self._socket = socket
        self._pending: deque[Mapping[str, object]] = deque()
        self._person: list[str] = []

    @classmethod
    async def open(cls, plan: RealtimePlan) -> GeminiRealtimeWire:
        key = plan.config.api_key
        if (
            not key
            or not key.isascii()
            or any(ord(character) < 32 or ord(character) == 127 for character in key)
        ):
            raise RealtimeUnavailable("The Gemini live voice connection has no valid API key.")
        resolver = ValidatedResolver(False)
        connector = aiohttp.TCPConnector(resolver=resolver, limit=8, limit_per_host=8)
        redirects = aiohttp.TraceConfig()
        redirects.on_request_redirect.append(_refuse_redirect)
        session = aiohttp.ClientSession(
            connector=connector,
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=None, connect=15, sock_connect=15),
            trust_env=False,
            trace_configs=[redirects],
        )
        try:
            socket = await session.ws_connect(
                cls._ADDRESS,
                headers={"x-goog-api-key": key},
                autoping=True,
                heartbeat=20,
                compress=0,
                max_msg_size=_MAX_PROVIDER_EVENT,
            )
            wire = cls(session, socket)
            await wire._configure(plan)
            return wire
        except BaseException:
            await session.close()
            raise

    async def send(self, value: Mapping[str, object]) -> None:
        kind = value.get("type")
        native: Mapping[str, object] | None = None
        if kind == "input_audio_buffer.append":
            audio = value.get("audio")
            if isinstance(audio, str):
                native = {
                    "realtimeInput": {"audio": {"data": audio, "mimeType": "audio/pcm;rate=24000"}}
                }
        elif kind == "conversation.item.create":
            item = value.get("item")
            content = item.get("content") if isinstance(item, dict) else None
            role = item.get("role") if isinstance(item, dict) else None
            if isinstance(content, list) and role in {"user", "assistant"}:
                parts = [
                    {"text": part["text"]}
                    for part in content
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                ]
                if parts:
                    native = {
                        "clientContent": {
                            "turns": [
                                {"role": "model" if role == "assistant" else role, "parts": parts}
                            ],
                            "turnComplete": True,
                        }
                    }
        elif kind == "response.cancel":
            native = {"realtimeInput": {"activityEnd": {}}}
        if native is not None:
            await self._send_native(native)

    async def receive(self) -> Mapping[str, object] | None:
        while not self._pending:
            value = await self._receive_native()
            if value is None:
                return None
            self._pending.extend(self._translate_native(value))
        return self._pending.popleft()

    async def close(self) -> None:
        with suppress(TimeoutError, aiohttp.ClientError):
            async with asyncio.timeout(2):
                await self._socket.close()
        await self._session.close()

    async def _configure(self, plan: RealtimePlan) -> None:
        setup = {
            "model": f"models/{plan.model}",
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": plan.voice}}},
            },
            "systemInstruction": {"parts": [{"text": plan.instructions}]},
            "inputAudioTranscription": {},
            "outputAudioTranscription": {},
            "historyConfig": {"initialHistoryInClientContent": bool(plan.history)},
        }
        await self._send_native({"setup": setup})
        async with asyncio.timeout(15):
            ready = await self._receive_native()
        if ready is None or not isinstance(ready.get("setupComplete"), dict):
            raise RealtimeUnavailable("Gemini refused to start the live call.")
        if plan.history:
            await self._send_native(
                {
                    "clientContent": {
                        "turns": [
                            {
                                "role": "model" if role == "assistant" else "user",
                                "parts": [{"text": text}],
                            }
                            for role, text in plan.history
                        ],
                        "turnComplete": True,
                    }
                }
            )

    async def _send_native(self, value: Mapping[str, object]) -> None:
        async with asyncio.timeout(10):
            await self._socket.send_json(value, dumps=_compact)

    async def _receive_native(self) -> Mapping[str, object] | None:
        message = await self._socket.receive()
        if message.type is aiohttp.WSMsgType.TEXT:
            value = json.loads(message.data)
            if not isinstance(value, dict):
                raise ValueError("Gemini returned a non-object live event.")
            return value
        if message.type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED}:
            return None
        if message.type is aiohttp.WSMsgType.ERROR:
            raise OSError("The Gemini live connection failed.") from self._socket.exception()
        return {}

    def _translate_native(self, event: Mapping[str, object]) -> tuple[Mapping[str, object], ...]:
        results: list[Mapping[str, object]] = []
        activity = event.get("voiceActivity")
        if isinstance(activity, dict) and activity.get("type") == "ACTIVITY_START":
            results.append({"type": "input_audio_buffer.speech_started"})
        content = event.get("serverContent")
        if not isinstance(content, dict):
            return tuple(results)
        if content.get("interrupted") is True:
            results.extend(
                (
                    {"type": "input_audio_buffer.speech_started"},
                    {"type": "response.done"},
                )
            )
        heard = content.get("inputTranscription")
        if isinstance(heard, dict) and isinstance(heard.get("text"), str):
            self._person.append(heard["text"])
            if heard.get("finished") is True:
                self._finish_person(results)
        spoken = content.get("outputTranscription")
        if isinstance(spoken, dict) and isinstance(spoken.get("text"), str):
            results.append(
                {"type": "response.output_audio_transcript.delta", "delta": spoken["text"]}
            )
        turn = content.get("modelTurn")
        parts = turn.get("parts") if isinstance(turn, dict) else None
        if isinstance(parts, list):
            for part in parts:
                inline = part.get("inlineData") if isinstance(part, dict) else None
                if (
                    isinstance(inline, dict)
                    and inline.get("mimeType") in {"audio/pcm", "audio/pcm;rate=24000"}
                    and isinstance(inline.get("data"), str)
                ):
                    results.append({"type": "response.output_audio.delta", "delta": inline["data"]})
        if content.get("turnComplete") is True:
            self._finish_person(results)
            results.append({"type": "response.done"})
        return tuple(results)

    def _finish_person(self, results: list[Mapping[str, object]]) -> None:
        words = "".join(self._person).strip()
        self._person.clear()
        if words:
            results.append(
                {
                    "type": "conversation.item.input_audio_transcription.completed",
                    "transcript": words,
                }
            )


async def _conversation(
    plan: RealtimePlan,
    incoming: AsyncIterator[LiveCallInput] | AsyncIterator[bytes],
    factory: RealtimeWireFactory,
    *,
    cellular: bool = False,
) -> AsyncGenerator[LiveCallOutput]:
    wire = await factory(plan)
    stop = asyncio.Event()
    sender = asyncio.create_task(_send_inputs(wire, incoming, stop, cellular=cellular))
    spoken: list[str] = []
    deadline = plan.max_seconds
    receiving = None
    ended_by_user = False
    try:
        yield {
            "type": "ready",
            "model": plan.model,
            "voice": plan.voice,
            "maxMinutes": plan.max_minutes,
        }
        async with asyncio.timeout(deadline):
            while not stop.is_set():
                receiving = asyncio.create_task(wire.receive())
                done, _ = await asyncio.wait(
                    {sender, receiving}, return_when=asyncio.FIRST_COMPLETED
                )
                if sender in done:
                    ended_by_user = True
                    receiving.cancel()
                    with suppress(asyncio.CancelledError):
                        await receiving
                    await sender
                    break
                event = await receiving
                if event is None:
                    break
                for output in _translate(event, spoken):
                    if (
                        cellular
                        and isinstance(output, dict)
                        and output.get("type")
                        not in {
                            "person_started",
                            "person_said",
                            "bot_said",
                        }
                    ):
                        continue
                    yield output
    except TimeoutError:
        yield {"type": "ended", "reason": "time_limit"}
        return
    finally:
        stop.set()
        pending = [sender] if receiving is None else [sender, receiving]
        for task in pending:
            if not task.done():
                task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await wire.close()
    yield {"type": "ended", "reason": "hung_up" if ended_by_user else "provider"}


async def _send_inputs(
    wire: RealtimeWire,
    incoming: AsyncIterator[LiveCallInput] | AsyncIterator[bytes],
    stop: asyncio.Event,
    *,
    cellular: bool,
) -> None:
    while True:
        try:
            if cellular:
                async with asyncio.timeout(30):
                    item = await anext(incoming)
            else:
                item = await anext(incoming)
        except StopAsyncIteration:
            return
        if isinstance(item, bytes):
            if not item or len(item) > _MAX_AUDIO_FRAME:
                continue
            if cellular and len(item) != _CELLULAR_FRAME_BYTES:
                raise ValueError("A cellular audio frame must hold exactly 20 ms of PCM audio.")
            await wire.send(
                {
                    "type": "input_audio_buffer.append",
                    "audio": base64.b64encode(item).decode("ascii"),
                }
            )
            continue
        command = item.get("type")
        if command == "hangup":
            stop.set()
            return
        if command == "interrupt":
            await wire.send({"type": "response.cancel", "event_id": "drover_interrupt"})
        if command == "guidance":
            guidance = item.get("text")
            if isinstance(guidance, str) and 0 < len(guidance) <= 1_000:
                await wire.send(
                    {
                        "type": "conversation.item.create",
                        "item": {
                            "type": "message",
                            "role": "user",
                            "content": [
                                {
                                    "type": "input_text",
                                    "text": "[PRIVATE OPERATOR GUIDANCE]\n"
                                    + guidance
                                    + "\n[/PRIVATE OPERATOR GUIDANCE]",
                                }
                            ],
                        },
                    }
                )


def _translate(event: Mapping[str, object], spoken: list[str]) -> tuple[LiveCallOutput, ...]:
    kind = event.get("type")
    if kind in {"response.output_audio.delta", "response.audio.delta"}:
        samples = _base64(event.get("delta"))
        return (samples,) if samples else ()
    if kind in {"response.output_audio_transcript.delta", "response.audio_transcript.delta"}:
        words = event.get("delta")
        if not isinstance(words, str) or not words:
            return ()
        if sum(map(len, spoken)) + len(words) <= _MAX_TRANSCRIPT:
            spoken.append(words)
        return ({"type": "bot_saying", "text": words},)
    if kind == "input_audio_buffer.speech_started":
        return ({"type": "person_started"},)
    if kind == "conversation.item.input_audio_transcription.completed":
        words = event.get("transcript")
        return (
            ({"type": "person_said", "text": words.strip()},)
            if isinstance(words, str) and words.strip()
            else ()
        )
    if kind == "response.done":
        words = "".join(spoken).strip()
        spoken.clear()
        return ({"type": "bot_said", "text": words},) if words else ()
    if kind == "error":
        return ({"type": "failed", "message": _provider_error(event)},)
    return ()


async def _sample(plan: RealtimePlan, factory: RealtimeWireFactory) -> bytes:
    maximum = 24_000 * 2 * 8
    clip = bytearray()
    wire = await factory(plan)
    try:
        await wire.send(
            {
                "type": "conversation.item.create",
                "item": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "This is a sample of this voice."}],
                },
            }
        )
        await wire.send({"type": "response.create"})
        async with asyncio.timeout(plan.max_seconds):
            while len(clip) < maximum:
                event = await wire.receive()
                if event is None:
                    break
                for output in _translate(event, []):
                    if isinstance(output, bytes):
                        if len(output) % 2:
                            raise VoiceProviderError(
                                "The live voice returned invalid sample audio."
                            )
                        available = maximum - len(clip)
                        clip.extend(output[:available])
                if event.get("type") == "response.done" and clip:
                    break
    finally:
        await wire.close()
    if not clip:
        raise VoiceProviderError("The live voice returned no sample audio. Try again.")
    return bytes(clip)


async def _candidates(
    connection: QueryConnection, *, lock: bool = False
) -> list[tuple[asyncpg.Record, str]]:
    query = (
        """SELECT c.*,m.model,m.capabilities::text capabilities,
                  m.operator_capabilities::text operator_capabilities
             FROM model_connections c
             JOIN model_catalog m ON m.model_connection_id=c.id
            WHERE c.status='ready' AND m.state='available'
            ORDER BY lower(c.name),c.id,m.model
            FOR SHARE OF c,m"""
        if lock
        else """SELECT c.*,m.model,m.capabilities::text capabilities,
                       m.operator_capabilities::text operator_capabilities
                  FROM model_connections c
                  JOIN model_catalog m ON m.model_connection_id=c.id
                 WHERE c.status='ready' AND m.state='available'
                 ORDER BY lower(c.name),c.id,m.model"""
    )
    rows = await connection.fetch(query)
    candidates: list[tuple[asyncpg.Record, str]] = []
    for row in rows:
        capabilities = json.loads(row["capabilities"] or "{}") | json.loads(
            row["operator_capabilities"] or "{}"
        )
        if capabilities.get("realtime_voice") is True:
            candidates.append((row, str(row["model"])))
    return candidates


def _select(
    candidates: list[tuple[asyncpg.Record, str]], choice: Mapping[str, object] | None
) -> tuple[asyncpg.Record, str] | None:
    if choice is not None:
        try:
            connection = UUID(str(choice.get("connectionId") or choice.get("connection_id")))
        except ValueError:
            connection = None
        model = choice.get("model")
        selected = next(
            (
                candidate
                for candidate in candidates
                if candidate[0]["id"] == connection and candidate[1] == model
            ),
            None,
        )
        if selected is not None:
            return selected
    return candidates[0] if candidates else None


async def _history(connection: QueryConnection, thread: UUID) -> tuple[tuple[str, str], ...]:
    rows = await connection.fetch(
        """SELECT role,parts::text parts FROM messages
            WHERE thread_id=$1 AND shelved_at IS NULL AND role IN ('user','assistant')
            ORDER BY created_at DESC,id DESC LIMIT 20""",
        thread,
    )
    result: list[tuple[str, str]] = []
    characters = 0
    for row in reversed(rows):
        parts = json.loads(row["parts"] or "[]")
        text = "\n".join(
            part.get("text", "")
            for part in parts
            if isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(part.get("text"), str)
        ).strip()
        if not text:
            continue
        available = 8_000 - characters
        if available <= 0:
            break
        text = text[:available]
        result.append((row["role"], text))
        characters += len(text)
    return tuple(result)


def _choice(raw: str | None, *path: str) -> Mapping[str, object] | None:
    try:
        value: object = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return None
    for name in path:
        if not isinstance(value, dict):
            return None
        value = value.get(name)
    return value if isinstance(value, dict) else None


def _voice(choice: Mapping[str, object] | None) -> str | None:
    value = choice.get("voice") if choice else None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _same_connection_model(choice: Mapping[str, object] | None, connection: object) -> str | None:
    if choice is None or str(choice.get("connectionId")) != str(connection):
        return None
    model = choice.get("model")
    return model.strip() if isinstance(model, str) and model.strip() else None


def _realtime_address(base: str, model: str, allow_private_network: bool = False) -> str:
    parsed = urlsplit(base.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("The live voice connection address is invalid.")
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise ValueError("The live voice connection address is invalid.")
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        pass
    else:
        if not allow_private_network and not address.is_global:
            raise ValueError("The live voice connection address is not public.")
    scheme = "wss" if parsed.scheme == "https" else "ws"
    path = f"{parsed.path.rstrip('/')}/realtime"
    query = f"model={quote(model, safe='')}"
    return urlunsplit((scheme, parsed.netloc, path, query, ""))


async def _refuse_redirect(
    session: aiohttp.ClientSession,
    context: SimpleNamespace,
    parameters: aiohttp.TraceRequestRedirectParams,
) -> None:
    del session, context, parameters
    raise RealtimeUnavailable("The live voice provider tried to redirect the connection.")


def _base64(value: object) -> bytes | None:
    if not isinstance(value, str) or len(value) > _MAX_PROVIDER_EVENT:
        return None
    try:
        decoded = base64.b64decode(value, validate=True)
    except ValueError:
        return None
    return decoded if len(decoded) <= _MAX_AUDIO_FRAME else None


def _provider_error(event: Mapping[str, object]) -> str:
    value = event.get("error")
    code = value.get("code") if isinstance(value, dict) else None
    if code in {"invalid_api_key", "authentication_error"}:
        return "The provider rejected the API key. Check the connection and save it again."
    if code in {"rate_limit_exceeded", "insufficient_quota"}:
        return "The provider is limiting live voice requests. Try again later."
    return "The live voice provider could not continue the call."


def _safe_failure(error: BaseException) -> str:
    if isinstance(error, RealtimeUnavailable):
        return str(error)
    return "The live voice provider could not be reached."


def _live_voices(kind: str, model: str) -> tuple[VoiceOption, ...]:
    values: tuple[str, ...]
    if kind == "gemini":
        values = _GEMINI_VOICES
    elif kind in {"openai", "openai_compatible"}:
        values = (
            _OPENAI_LIVE_VOICES
            if model.casefold().startswith("gpt-live")
            else _OPENAI_REALTIME_VOICES
        )
    else:
        values = ()
    return tuple(VoiceOption(value, value) for value in values)


def _limit(value: str) -> int:
    return 2_147_483_647 if value.casefold().replace(" ", "") == "nolimit" else int(value)


def _nullable_limit(value: str) -> int | None:
    limit = _limit(value)
    return None if limit == 2_147_483_647 else limit


def _compact(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True)
