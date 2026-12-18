import asyncio
import base64
from collections.abc import AsyncIterator, Mapping
from typing import cast
from uuid import uuid4

from fastapi import FastAPI

from drover.accounts.routes import Authentication
from drover.connectors.auth import ConnectorAuthentication, ConnectorIdentity
from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.providers import ProviderConfig
from drover.vault import Vault
from drover.voice import CellularQueue, cellular_routes, voice_routes
from drover.voice.contracts import CellularPoll
from drover.voice.protocols import CellularOffer, LiveCallInput
from drover.voice.providers import VoiceProviders, voice_providers_from_environment
from drover.voice.realtime import (
    RealtimeCallProvider,
    RealtimeCellularSession,
    RealtimePlan,
    RealtimeResolver,
)


async def test_cellular_queue_binds_offer_to_current_handset() -> None:
    queue = CellularQueue(DEFAULT)
    identity = ConnectorIdentity(uuid4(), uuid4(), uuid4(), uuid4())
    poll = CellularPoll(build="verified-build", session=uuid4())

    assert await queue.poll(identity, poll) is None
    placed = await queue.place(
        identity,
        uuid4(),
        uuid4(),
        "realtime-model",
        "voice",
        "+14155550123",
    )

    assert await queue.pending(identity) == placed
    assert await queue.poll(identity, poll) == placed
    assert await queue.claim(identity, placed) == placed
    assert await queue.pending(identity) is None


def test_voice_and_cellular_route_inventory_has_wire_compatible_paths() -> None:
    auth = cast(Authentication, object())
    connector_auth = cast(ConnectorAuthentication, object())
    pool = cast(DatabasePool, object())
    vault = cast(Vault, object())
    providers = VoiceProviders(None, None, None, ())

    voice = voice_routes(auth, pool, vault, DEFAULT, providers)
    voice_app = FastAPI()
    voice_app.include_router(voice)
    voice_paths = set(voice_app.openapi()["paths"])
    assert "/api/spaces/{space_id}/voice/transcribe" in voice_paths
    assert "/api/spaces/{space_id}/voice/speak" in voice_paths
    assert "/api/spaces/{space_id}/voice/simli/faces" in voice_paths
    assert "/api/spaces/{space_id}/threads/{thread_id}/call" in voice_paths

    cellular = cellular_routes(connector_auth, CellularQueue(DEFAULT), None, DEFAULT)
    cellular_app = FastAPI()
    cellular_app.include_router(cellular)
    cellular_paths = set(cellular_app.openapi()["paths"])
    assert cellular_paths.issuperset(
        {
            "/api/connector/cellular/v1/offer",
            "/api/connector/cellular/v1/poll",
            "/api/connector/cellular/v1/call",
            "/api/connector/cellular/v1/media",
        }
    )


def test_environment_factory_is_import_safe_without_speech_configuration() -> None:
    providers = voice_providers_from_environment(lambda _: None)
    assert providers.speech is None
    assert [provider.kind for provider in providers.phone] == ["bland"]


class _Resolver:
    def __init__(self, plan: RealtimePlan) -> None:
        self.plan = plan

    async def call(self, space: object, user: object, thread: object) -> RealtimePlan:
        del space, user, thread
        return self.plan

    async def cellular(self, identity: ConnectorIdentity, offer: CellularOffer) -> RealtimePlan:
        del identity, offer
        return self.plan


class _Wire:
    def __init__(self, events: list[Mapping[str, object] | None]) -> None:
        self.events = events
        self.sent: list[Mapping[str, object]] = []
        self.closed = False

    async def send(self, value: Mapping[str, object]) -> None:
        self.sent.append(value)

    async def receive(self) -> Mapping[str, object] | None:
        await asyncio.sleep(0)
        return self.events.pop(0)

    async def close(self) -> None:
        self.closed = True


def _plan(*, minutes: int | None = 1) -> RealtimePlan:
    return RealtimePlan(
        ProviderConfig("openai", "gpt-realtime", api_key="test"),
        "gpt-realtime",
        "alloy",
        "instructions",
        max_minutes=minutes,
        max_seconds=None if minutes is None else minutes * 60,
    )


async def _waiting_audio(first: bytes) -> AsyncIterator[LiveCallInput]:
    yield first
    await asyncio.Event().wait()


async def _waiting_cellular(*frames: bytes) -> AsyncIterator[bytes]:
    for frame in frames:
        yield frame
    await asyncio.Event().wait()


async def test_realtime_call_translates_provider_audio_and_transcripts() -> None:
    wire = _Wire(
        [
            {"type": "input_audio_buffer.speech_started"},
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "transcript": "hello",
            },
            {
                "type": "response.output_audio.delta",
                "delta": base64.b64encode(b"voice").decode("ascii"),
            },
            {"type": "response.output_audio_transcript.delta", "delta": "hi"},
            {"type": "response.done"},
            None,
        ]
    )

    async def open_wire(plan: RealtimePlan) -> _Wire:
        assert plan.model == "gpt-realtime"
        return wire

    provider = RealtimeCallProvider(
        cast(RealtimeResolver, _Resolver(_plan(minutes=None))), open_wire
    )
    outputs = [
        item
        async for item in provider.connect(uuid4(), uuid4(), uuid4(), _waiting_audio(b"microphone"))
    ]

    assert outputs == [
        {"type": "ready", "model": "gpt-realtime", "voice": "alloy", "maxMinutes": None},
        {"type": "person_started"},
        {"type": "person_said", "text": "hello"},
        b"voice",
        {"type": "bot_saying", "text": "hi"},
        {"type": "bot_said", "text": "hi"},
        {"type": "ended", "reason": "provider"},
    ]
    assert wire.sent[0]["type"] == "input_audio_buffer.append"
    assert wire.closed


async def test_cellular_session_dials_then_emits_exact_pcm_frames() -> None:
    wire = _Wire(
        [
            {
                "type": "response.output_audio.delta",
                "delta": base64.b64encode(b"a" * 960).decode("ascii"),
            },
            None,
        ]
    )

    async def open_wire(plan: RealtimePlan) -> _Wire:
        del plan
        return wire

    session = RealtimeCellularSession(cast(RealtimeResolver, _Resolver(_plan())), open_wire)
    offer = CellularOffer(
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        "gpt-realtime",
        "alloy",
        "+14155550123",
        "build",
        "2099-01-01T00:00:00+00:00",
    )
    identity = ConnectorIdentity(offer.space_id, uuid4(), offer.connector_id, uuid4())
    outputs = [
        item
        async for item in session.connect(identity, offer, _waiting_cellular(b"\x03", b"m" * 960))
    ]

    assert outputs == [b"\x02", b"\x04", b"a" * 960]
    assert wire.closed
