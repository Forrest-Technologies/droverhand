import asyncio
import base64
import json
import os
import secrets
import tempfile
from collections.abc import AsyncIterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI

from drover.accounts.routes import Authentication
from drover.connectors.auth import ConnectorAuthentication, ConnectorIdentity
from drover.data import DatabasePool, TenantWork
from drover.policy import DEFAULT
from drover.providers import ProviderConfig
from drover.vault import Vault
from drover.voice import CellularQueue, cellular_routes, voice_routes
from drover.voice import providers as voice_provider_module
from drover.voice.calls import _CallTranscript
from drover.voice.contracts import CellularPoll
from drover.voice.protocols import (
    CellularOffer,
    LiveCallInput,
    PhoneCallDetails,
    PhoneCallRequest,
    PhoneCallTurn,
    PhoneProvider,
    PlacedPhoneCall,
    SpeechRequest,
    VoiceOption,
)
from drover.voice.providers import (
    BlandPhoneProvider,
    ConnectionSpeechProvider,
    VoiceProviderError,
    VoiceProviders,
    _Http,
    voice_providers_from_environment,
)
from drover.voice.realtime import (
    GeminiRealtimeWire,
    RealtimeCallProvider,
    RealtimeCellularSession,
    RealtimePlan,
    RealtimeResolver,
    RealtimeUnavailable,
    _realtime_address,
    _refuse_redirect,
)
from drover.voice.relay import CellularRelayClient, CellularRelayServer
from drover.voice.tools import (
    PhoneToolContext,
    PhoneToolError,
    PhoneToolHandlers,
    PreparedPhoneTool,
    _callable,
    _require_authority,
    provider_loopback_result,
)


def test_phone_failure_exposes_only_fixed_setup_messages() -> None:
    from drover.worker.remote import phone_failure

    setup = "Enable cellular calling on one paired Android phone."
    assert phone_failure(PhoneToolError(setup)) == setup
    with pytest.raises(PhoneToolError) as invalid:
        _callable("(415) 555-0123")
    assert "E.164" in phone_failure(invalid.value)
    assert phone_failure(PhoneToolError("provider details")) == phone_failure(OSError(setup))
    assert phone_failure(OSError(setup)) == "The phone request could not be completed."


async def test_new_sim_setup_cannot_claim_the_previous_offer() -> None:
    queue = CellularQueue(DEFAULT)
    identity = ConnectorIdentity(uuid4(), uuid4(), uuid4(), uuid4())
    await queue.poll(identity, CellularPoll(build="verified", session=uuid4()))
    offer = await queue.place(identity, uuid4(), uuid4(), "model", "voice", "+14155550123")
    assert not await queue.bot_offer(offer)
    assert await queue.poll(identity, CellularPoll(build="verified", session=uuid4())) is None
    assert await queue.claim(identity, offer) is None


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


@pytest.mark.parametrize(
    "address",
    (
        "http://127.0.0.1/v1",
        "http://10.0.0.1/v1",
        "http://169.254.169.254/v1",
        "http://[::1]/v1",
        "http://[fc00::1]/v1",
        "http://[::ffff:127.0.0.1]/v1",
        "http://[::ffff:8.8.8.8]/v1",
    ),
)
def test_connection_speech_refuses_non_public_literal_origins(address: str) -> None:
    with pytest.raises(ValueError, match="private addresses"):
        ConnectionSpeechProvider(ProviderConfig("openai_compatible", "speech", address))


def test_connection_speech_private_literal_requires_explicit_policy() -> None:
    provider = ConnectionSpeechProvider(
        ProviderConfig(
            "openai_compatible",
            "speech",
            "http://127.0.0.1/v1",
            allow_private_network=True,
        )
    )

    assert provider._address == "http://127.0.0.1/v1"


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
    assert voice_paths.issuperset(
        {
            "/api/spaces/{space_id}/voice/options",
            "/api/spaces/{space_id}/voice/settings",
            "/api/spaces/{space_id}/voice/cellular",
            "/api/spaces/{space_id}/voice/voices",
            "/api/spaces/{space_id}/voice/transcribe",
            "/api/spaces/{space_id}/voice/speak",
            "/api/spaces/{space_id}/voice/live-sample",
            "/api/spaces/{space_id}/voice/simli/",
            "/api/spaces/{space_id}/voice/simli/key",
            "/api/spaces/{space_id}/voice/simli/faces",
            "/api/spaces/{space_id}/voice/talking-avatar/",
            "/api/spaces/{space_id}/voice/talking-avatar/key",
            "/api/spaces/{space_id}/threads/{thread_id}/call",
        }
    )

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


class _SpeechContent:
    def __init__(self, *chunks: bytes) -> None:
        self._chunks = chunks

    async def iter_chunked(self, size: int) -> AsyncIterator[bytes]:
        del size
        for chunk in self._chunks:
            yield chunk


class _SpeechResponse:
    def __init__(self, status: int, *chunks: bytes) -> None:
        self.status = status
        self.content = _SpeechContent(*chunks)


class _SpeechRequestContext:
    def __init__(self, response: _SpeechResponse) -> None:
        self._response = response

    async def __aenter__(self) -> _SpeechResponse:
        return self._response

    async def __aexit__(self, *_: object) -> None:
        return None


class _SpeechHttp:
    def __init__(self, responses: list[_SpeechResponse], transcript: object) -> None:
        self.responses = responses
        self.transcript = transcript
        self.requests: list[tuple[str, str, dict[str, object]]] = []
        self.closed = False

    def open(self, method: str, path: str, **values: object) -> _SpeechRequestContext:
        self.requests.append((method, path, values))
        return _SpeechRequestContext(self.responses.pop(0))

    async def json(self, method: str, path: str, **values: object) -> tuple[int, object]:
        self.requests.append((method, path, values))
        return 200, self.transcript

    async def close(self) -> None:
        self.closed = True


async def test_connection_speech_adapter_uses_bounded_offline_transport(
    monkeypatch: Any,
) -> None:
    key = secrets.token_urlsafe(24)
    provider = ConnectionSpeechProvider(
        ProviderConfig(
            "openai_compatible",
            "speech-model",
            "https://speech.example.test/v1",
            key,
        )
    )
    http = _SpeechHttp(
        [
            _SpeechResponse(
                200,
                json.dumps(
                    {
                        "voices": [
                            {"id": "voice-one", "name": "Voice one"},
                            {"id": "voice-one", "name": "Duplicate"},
                            {"id": "bad\nvoice"},
                        ]
                    }
                ).encode(),
            ),
            _SpeechResponse(200, b"audio-one", b"audio-two"),
        ],
        {"text": " heard words "},
    )
    provider._http = cast(_Http, http)

    assert await provider.voices("speech-model") == (VoiceOption("voice-one", "Voice one"),)
    assert await provider.transcribe(b"audio", "audio/wav", "speech-model") == "heard words"
    spoken = [
        chunk
        async for chunk in provider.speak(
            SpeechRequest("speech-model", "voice-one", "wav", "Read this")
        )
    ]
    assert spoken == [b"audio-one", b"audio-two"]
    assert [request[:2] for request in http.requests] == [
        ("GET", "audio/voices"),
        ("POST", "audio/transcriptions"),
        ("POST", "audio/speech"),
    ]
    for _, _, values in http.requests:
        headers = values.get("headers")
        assert isinstance(headers, dict)
        assert headers.get("Authorization") == f"Bearer {key}"

    monkeypatch.setattr(voice_provider_module, "_MAX_AUDIO", 4)
    http.responses.append(_SpeechResponse(200, b"abc", b"de"))
    try:
        _ = [
            chunk
            async for chunk in provider.speak(
                SpeechRequest("speech-model", "voice-one", "wav", "Read this")
            )
        ]
    except VoiceProviderError as error:
        assert "too much audio" in str(error)
    else:
        raise AssertionError("oversized speech audio should fail closed")
    await provider.close()
    assert http.closed


class _Resolver:
    def __init__(self, plan: RealtimePlan) -> None:
        self.plan = plan

    async def call(self, space: object, user: object, thread: object) -> RealtimePlan:
        del space, user, thread
        return self.plan

    async def cellular_allowed(
        self, identity: ConnectorIdentity, offer: CellularOffer, context: object
    ) -> bool:
        del identity, offer, context
        return True

    async def cellular(
        self,
        identity: ConnectorIdentity,
        offer: CellularOffer,
        request: object = None,
        prior_consent: bool = False,
        announce_as_ai: bool = True,
    ) -> RealtimePlan:
        del identity, offer, request, prior_consent, announce_as_ai
        return self.plan

    async def sample(
        self,
        space: UUID,
        user: UUID,
        connection: UUID,
        model: str,
        voice: str | None,
    ) -> RealtimePlan:
        del space, user, connection, model, voice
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


class _SilentWire(_Wire):
    """A provider that says nothing. ``stuck`` is one that takes no audio either."""

    def __init__(self, *, stuck: bool) -> None:
        super().__init__([])
        self._stuck = stuck

    async def send(self, value: Mapping[str, object]) -> None:
        if self._stuck:
            raise TimeoutError
        await super().send(value)

    async def receive(self) -> Mapping[str, object] | None:
        await asyncio.Event().wait()
        return None


@pytest.mark.parametrize(
    ("stuck", "seconds", "ending"),
    [
        (
            True,
            60,
            [
                {"type": "failed", "message": "The live voice provider could not be reached."},
                {"type": "ended", "reason": "provider"},
            ],
        ),
        (False, 0.05, [{"type": "ended", "reason": "time_limit"}]),
    ],
)
async def test_a_send_that_times_out_is_the_providers_failure_and_not_the_time_limit(
    stuck: bool, seconds: float, ending: list[dict[str, object]]
) -> None:
    wire = _SilentWire(stuck=stuck)

    async def open_wire(plan: RealtimePlan) -> _Wire:
        return wire

    provider = RealtimeCallProvider(
        cast(RealtimeResolver, _Resolver(replace(_plan(), max_seconds=seconds))), open_wire
    )
    async with asyncio.timeout(10):
        outputs = [
            item
            async for item in provider.connect(
                uuid4(), uuid4(), uuid4(), _waiting_audio(b"microphone")
            )
        ]

    assert outputs[1:] == ending
    assert wire.closed


async def test_realtime_sample_is_bounded_and_closes_synthetic_transport() -> None:
    wire = _Wire(
        [
            {
                "type": "response.output_audio.delta",
                "delta": base64.b64encode(b"sample").decode("ascii"),
            },
            {"type": "response.done"},
        ]
    )

    async def open_wire(plan: RealtimePlan) -> _Wire:
        assert plan.model == "gpt-realtime"
        return wire

    provider = RealtimeCallProvider(
        cast(RealtimeResolver, _Resolver(_plan(minutes=None))), open_wire
    )
    sample = await provider.sample(uuid4(), uuid4(), uuid4(), "gpt-realtime", "alloy")

    assert sample == b"sample"
    assert [message["type"] for message in wire.sent] == [
        "conversation.item.create",
        "response.create",
    ]
    assert wire.closed
    assert provider.voices("gemini", "gemini-live")[0].id == "Kore"


@pytest.mark.parametrize(
    ("code", "status"), [("insufficient_quota", 402), ("rate_limit_exceeded", 429)]
)
@pytest.mark.parametrize("terminal", [False, True])
async def test_live_sample_stops_on_a_provider_refusal(
    code: str, status: int, terminal: bool
) -> None:
    private = secrets.token_urlsafe(24)
    details = {"error": {"code": code, "message": private}}
    wire = _Wire(
        [
            {"type": "response.done", "response": {"status": "failed", "status_details": details}}
            if terminal
            else {"type": "error", **details}
        ]
    )

    async def open_wire(plan: RealtimePlan) -> _Wire:
        return wire

    provider = RealtimeCallProvider(cast(RealtimeResolver, _Resolver(_plan())), open_wire)
    with pytest.raises(VoiceProviderError) as refusal:
        await provider.sample(uuid4(), uuid4(), uuid4(), "gpt-realtime", "alloy")
    assert refusal.value.status == status
    assert private not in str(refusal.value)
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


def test_phone_number_rules_refuse_emergency_and_premium_destinations() -> None:
    for number in ("+1911", "+19005551212", "+4491234567"):
        try:
            _callable(number)
        except PhoneToolError:
            pass
        else:
            raise AssertionError(f"{number} should be refused")

    _callable("+14155550123")


def test_provider_loopback_result_has_no_provider_secret_or_spoken_text() -> None:
    request = PhoneCallRequest("+14155550123", "ask for hours", None, 2, None)
    assert request.max_duration_minutes == 2
    placed = PlacedPhoneCall("provider-call", "queued")
    details = PhoneCallDetails(
        "provider-call",
        "completed",
        True,
        45,
        "human",
        "private spoken summary",
        (PhoneCallTurn("user", "private spoken words"),),
    )

    assert provider_loopback_result(placed, details) == {
        "call_id_matches": True,
        "placed_status": "queued",
        "read_status": "completed",
        "completed": True,
        "turns": 1,
    }


class _PhoneHttp:
    def __init__(self, answers: list[tuple[int, object]]) -> None:
        self.answers = answers
        self.requests: list[tuple[str, str, dict[str, object]]] = []

    async def json(self, method: str, path: str, **values: object) -> tuple[int, object]:
        self.requests.append((method, path, values))
        return self.answers.pop(0)

    async def close(self) -> None:
        return None


async def test_bland_provider_place_and_read_loopback_contract() -> None:
    http = _PhoneHttp(
        [
            (200, {"call_id": "call-1", "status": "queued"}),
            (
                200,
                {
                    "call_id": "call-1",
                    "status": "completed",
                    "completed": True,
                    "call_length": 0.5,
                    "summary": "Reached the office.",
                    "transcripts": [
                        {"user": "assistant", "text": "Hello", "created_at": "2026-12-18T12:00:00Z"}
                    ],
                },
            ),
        ]
    )
    provider = BlandPhoneProvider()
    provider._http = cast(_Http, http)
    request = PhoneCallRequest("+14155550123", "ask for hours", "June", 2, "Hello")

    placed = await provider.place_call("private-key", request)
    details = await provider.get_call("private-key", placed.call_id)

    assert provider_loopback_result(placed, details) == {
        "call_id_matches": True,
        "placed_status": "queued",
        "read_status": "completed",
        "completed": True,
        "turns": 1,
    }
    assert http.requests[0][0:2] == ("POST", "calls")
    assert http.requests[1][0:2] == ("GET", "calls/call-1")


class _AuthorityConnection:
    def __init__(self, allowed: bool) -> None:
        self.allowed = allowed

    async def fetchval(self, query: str, *values: object) -> object:
        assert "effective_grants" in query
        assert "root.lease_owner" in query
        assert len(values) == 9
        return self.allowed


class _AuthorityWork:
    def __init__(self, allowed: bool) -> None:
        self.connection = _AuthorityConnection(allowed)


async def test_phone_tool_authority_fails_closed_after_grant_revocation() -> None:
    context = PhoneToolContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker-1", 2
    )
    await _require_authority(cast(TenantWork, _AuthorityWork(True)), context, "phone.status")

    try:
        await _require_authority(cast(TenantWork, _AuthorityWork(False)), context, "phone.status")
    except PhoneToolError as error:
        assert "no longer authorized" in str(error)
    else:
        raise AssertionError("revoked phone grant should stop invocation")


@pytest.mark.parametrize("answer", [None, 0, "", "false", []])
async def test_only_an_explicit_relay_answer_can_rule_out_a_sim(answer: object) -> None:
    class Relay(CellularRelayClient):
        async def _call(self, command: str, context: PhoneToolContext, **values: object) -> object:
            assert command == "ready"
            return answer

    context = PhoneToolContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker-1", 2
    )
    with pytest.raises(PhoneToolError, match="relay is unavailable"):
        await Relay(Path(Path.cwd().anchor) / "relay.sock").ready(context)


class _ReassignedPhoneTools(PhoneToolHandlers):
    async def _verify(self, prepared: PreparedPhoneTool) -> None:
        del prepared
        raise PhoneToolError("This phone tool is no longer authorized.")


class _CountingPhoneProvider:
    kind = "test"
    display_name = "Test"
    capabilities = ("calls",)

    def __init__(self) -> None:
        self.placed = 0

    async def place_call(self, key: str, request: PhoneCallRequest) -> PlacedPhoneCall:
        del key, request
        self.placed += 1
        return PlacedPhoneCall("unexpected", "queued")

    async def get_call(self, key: str, call_id: str) -> PhoneCallDetails:
        raise AssertionError((key, call_id))


class _CountingCellularBridge:
    def __init__(self) -> None:
        self.placed = 0

    async def ready(self, context: PhoneToolContext) -> bool:
        del context
        return True

    async def place(self, context: PhoneToolContext, request: PhoneCallRequest) -> PlacedPhoneCall:
        del context, request
        self.placed += 1
        return PlacedPhoneCall("unexpected", "queued")

    async def guide(self, context: PhoneToolContext, call_id: str, guidance: str) -> None:
        raise AssertionError((context, call_id, guidance))

    async def get_call(self, context: PhoneToolContext, call_id: str) -> PhoneCallDetails:
        raise AssertionError((context, call_id))


async def test_phone_tool_reassignment_after_preparation_prevents_dial() -> None:
    context = PhoneToolContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker-1", 2
    )
    provider = _CountingPhoneProvider()
    handlers = _ReassignedPhoneTools(
        cast(DatabasePool, object()), cast(Vault, object()), DEFAULT, {}
    )
    prepared = PreparedPhoneTool(
        "phone.call",
        context,
        provider.kind,
        provider.display_name,
        cast(PhoneProvider, provider),
        "private-key",
        request=PhoneCallRequest("+14155550123", "ask for hours", None, 2, None),
    )

    try:
        await handlers.invoke(prepared)
    except PhoneToolError as error:
        assert "no longer authorized" in str(error)
    else:
        raise AssertionError("reassigned run should stop the prepared dispatch")

    assert provider.placed == 0


async def test_phone_tool_reassignment_after_preparation_prevents_cellular_offer() -> None:
    context = PhoneToolContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker-1", 2
    )
    cellular = _CountingCellularBridge()
    handlers = _ReassignedPhoneTools(
        cast(DatabasePool, object()),
        cast(Vault, object()),
        DEFAULT,
        {},
        cellular,
    )
    prepared = PreparedPhoneTool(
        "phone.call",
        context,
        "cellular",
        "This phone's SIM",
        None,
        request=PhoneCallRequest("+14155550123", "ask for hours", None, 2, None),
    )

    try:
        await handlers.invoke(prepared)
    except PhoneToolError:
        pass
    else:
        raise AssertionError("reassigned run should stop a cellular offer")

    assert cellular.placed == 0


async def test_realtime_refuses_private_literal_addresses_and_redirects() -> None:
    for base in ("http://127.0.0.1/v1", "https://[::1]/v1"):
        try:
            _realtime_address(base, "voice")
        except ValueError as error:
            assert "not public" in str(error)
        else:
            raise AssertionError("private literal address should be refused")

    assert _realtime_address("http://127.0.0.1/v1", "voice", True).startswith("ws://127.0.0.1/")
    try:
        await _refuse_redirect(cast(object, None), cast(object, None), cast(object, None))  # type: ignore[arg-type]
    except RealtimeUnavailable as error:
        assert "redirect" in str(error)
    else:
        raise AssertionError("realtime WebSocket redirects should be refused")


def test_gemini_live_events_translate_audio_and_transcripts() -> None:
    wire = GeminiRealtimeWire(cast(object, None), cast(object, None))  # type: ignore[arg-type]
    events = wire._translate_native(
        {
            "voiceActivity": {"type": "ACTIVITY_START"},
            "serverContent": {
                "inputTranscription": {"text": "Hello", "finished": True},
                "outputTranscription": {"text": "Hi there"},
                "modelTurn": {
                    "parts": [
                        {
                            "inlineData": {
                                "mimeType": "audio/pcm;rate=24000",
                                "data": base64.b64encode(b"\x00\x01").decode(),
                            }
                        }
                    ]
                },
                "turnComplete": True,
            },
        }
    )

    assert [event["type"] for event in events] == [
        "input_audio_buffer.speech_started",
        "conversation.item.input_audio_transcription.completed",
        "response.output_audio_transcript.delta",
        "response.output_audio.delta",
        "response.done",
    ]


def test_live_call_transcript_pairs_person_and_bot_turns() -> None:
    transcript = _CallTranscript()

    assert transcript.add({"type": "bot_said", "text": "Opening"}) is None
    assert transcript.add({"type": "person_said", "text": "Hello "}) is None
    assert transcript.add({"type": "person_said", "text": "there"}) is None
    assert transcript.add({"type": "bot_said", "text": "Hi"}) == ("Hello there", "Hi")


async def test_cellular_unix_relay_is_owner_only_and_cross_process_safe() -> None:
    directory = Path(tempfile.mkdtemp(prefix="dh-relay-"))
    path = directory / "cellular.sock"
    queue = CellularQueue(DEFAULT)
    connection = uuid4()

    async def reach(identity: ConnectorIdentity, context: PhoneToolContext) -> bool:
        del identity, context
        return True

    queue.bind_reach(reach)

    async def choice(context: PhoneToolContext, requested: str | None) -> tuple[UUID, str, str]:
        del context
        return connection, "gpt-realtime", "alloy"

    async def authorize(context: PhoneToolContext, command: str) -> None:
        del context
        assert command in {"ready", "place", "read"}

    server = CellularRelayServer(
        path,
        cast(DatabasePool, object()),
        queue,
        choice,
        authorize,
    )
    context = PhoneToolContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker-1", 2
    )
    client = CellularRelayClient(path)
    try:
        await server.start()
        try:
            assert os.stat(path).st_mode & 0o777 == 0o600
            assert not await client.ready(context)
            identity = ConnectorIdentity(context.space, context.user, uuid4(), uuid4())
            await queue.poll(identity, CellularPoll(build="verified", session=uuid4()))
            assert await client.ready(context)
            placed = await client.place(
                context,
                PhoneCallRequest("+14155550123", "ask for hours", None, 2, None),
            )
            assert placed.status == "queued"
            pending = await queue.pending(identity)
            assert pending is not None
            assert await queue.bot_offer(pending)
            assert pending.connection_id == connection
            assert pending.destination == "+14155550123"
            details = await client.get_call(context, placed.call_id)
            assert details.status == "queued"
            assert details.connected_at is None and details.end_reason is None
            assert await queue.claim(identity, pending) == pending
            await queue.connected(pending)
            await queue.append_turn(pending, "user", "Can you hear me?")
            await queue.finished(pending, failed=True, reason="voice_session_error")
            details = await client.get_call(context, placed.call_id)
            assert details.connected_at and details.transcript[0].spoken_at
            assert details.end_reason == "voice_session_error"
        finally:
            await server.close()
    finally:
        os.rmdir(directory)


def test_call_instructions_name_the_bot_then_its_role_then_its_rules_and_end_with_speech() -> None:
    # VoiceService.CallInstructions, as VoiceCallWorkTests reads it.
    from drover.voice.realtime import SPOKEN_REPLY_INSTRUCTION, call_instructions

    full = call_instructions(
        " Inbox Desk ", "Helps triage the inbox.", "Answer briefly.", live_face=True
    )
    assert full == (
        "You are Inbox Desk, the bot this person called. Speak in the first person as Inbox Desk.\n"
        "Use Inbox Desk when asked who you are. The speech model and its provider are separate "
        "from your identity.\n\n"
        "Bot description (use this to explain your role):\nHelps triage the inbox.\n\n"
        "Bot instructions:\nAnswer briefly.\n\n"
        "The person can see your live face when video is on in this call.\n\n"
        + SPOKEN_REPLY_INSTRUCTION
    )
    bare = call_instructions("Helper", "  ", None)
    assert "Bot description" not in bare and "Bot instructions" not in bare
    assert bare.endswith("separate from your identity.\n\n" + SPOKEN_REPLY_INSTRUCTION)


def test_call_instructions_offer_the_handover_tool_to_models_without_native_delegation() -> None:
    from drover.voice.call_work import HANDOVER_CALL_GUIDANCE, HANDOVER_TOOL
    from drover.voice.realtime import SPOKEN_REPLY_INSTRUCTION, call_instructions

    told = call_instructions(
        "Inbox Desk",
        "Helps triage the inbox.",
        "Answer briefly.",
        hands_over=True,
        handover_tool=HANDOVER_TOOL,
    )
    assert HANDOVER_CALL_GUIDANCE in told
    assert HANDOVER_TOOL in told
    assert "Answer briefly." not in told
    assert "conversation_show" not in told
    assert told.endswith(SPOKEN_REPLY_INSTRUCTION)


def test_same_connection_model_reads_the_stored_snake_case_voice_choice() -> None:
    from drover.voice.realtime import _same_connection_model

    connection = uuid4()
    assert (
        _same_connection_model(
            {"connection_id": str(connection), "model": "gpt-4o-transcribe"}, connection
        )
        == "gpt-4o-transcribe"
    )
    assert (
        _same_connection_model(
            {"connectionId": str(connection), "model": "gpt-4o-transcribe"}, connection
        )
        == "gpt-4o-transcribe"
    )
    assert _same_connection_model({"connection_id": str(uuid4()), "model": "x"}, connection) is None
    assert _same_connection_model(None, connection) is None
