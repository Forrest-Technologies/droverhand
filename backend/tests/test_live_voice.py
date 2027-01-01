"""The live protocol's adapter against a stand-in server on this machine (CompatibleLiveVoiceTests).

The clock is the test's, so what counts as a speaker being quiet is decided here.
"""

from __future__ import annotations

import asyncio
import base64
import json
import random
import re
import secrets
import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from drover.models.discovery import speech_marks
from drover.providers import ProviderConfig
from drover.voice import live_text
from drover.voice.live_wire import (
    MAX_REPORT_TOKENS,
    LiveRefused,
    LiveWire,
    describe_error,
    is_live,
)
from drover.voice.protocols import LiveCallOutput
from drover.voice.realtime import (
    GeminiRealtimeWire,
    OpenAIRealtimeWire,
    RealtimePlan,
    RealtimeTool,
    _live_voices,
    _sample,
    _translate,
    open_realtime_wire,
)
from drover.voice.speech_text import plain


@dataclass
class Clock:
    now: float = 1_000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class StandIn:
    """Speaks the live protocol as its published reference describes it."""

    received: list[dict[str, object]] = field(default_factory=list)
    refuse: bool = False
    direct_end_call: bool = False
    mid_question: bool = False
    authorization: str | None = None
    query: str | None = None

    async def serve(self, request: web.Request) -> web.StreamResponse:
        self.authorization = request.headers.get("Authorization")
        self.query = request.query_string
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        preview = sent_preview = False
        async for message in socket:
            if message.type is not aiohttp.WSMsgType.TEXT:
                break
            value = json.loads(message.data)
            self.received.append(value)
            kind = value["type"]
            if kind == "session.start" and self.refuse:
                await socket.send_str(
                    '{"type":"error","event_id":"evt_1","error":{"type":"authentication_error",'
                    '"code":"invalid_api_key","message":"PROVIDER-TEXT"}}'
                )
                break
            if kind == "session.start":
                preview = any(part["role"] == "developer" for part in value["session"]["input"])
                await socket.send_str(
                    '{"type":"session.started","event_id":"evt_1","session":{"id":"live_1",'
                    '"status":"active","expires_at":1788555600}}'
                )
            elif kind == "session.input_audio.append" and self.direct_end_call:
                continue
            elif kind == "session.thinking.append" and self.mid_question:
                await socket.send_json(
                    {"type": "session.input_transcript.delta", "delta": "Can you"}
                )
                await socket.send_json(
                    {
                        "type": "session.delegation.created",
                        "delegation": {"target": "client", "id": "early"},
                    }
                )
                await socket.send_json(
                    {"type": "session.input_transcript.delta", "delta": " hear me?"}
                )
            elif kind == "session.thinking.append" and self.direct_end_call:
                for event in (
                    (
                        '{"type":"session.input_transcript.delta","event_id":"evt_words",'
                        '"delta":"Goodbye.","start_ms":100,"end_ms":900}'
                    ),
                    (
                        '{"type":"session.output_transcript.delta","event_id":"evt_answer",'
                        '"delta":"Goodbye.","start_ms":900,"end_ms":1200}'
                    ),
                    (
                        '{"type":"session.delegation.created","event_id":"evt_end","offset_ms":900,'
                        '"delegation":{"id":"end_1","type":"delegation","target":"client"}}'
                    ),
                ):
                    await socket.send_str(event)
                break
            elif kind == "session.input_audio.append" and preview:
                if not sent_preview:
                    await socket.send_str('{"type":"session.output_audio.delta","delta":"AQI="}')
                    sent_preview = True
            elif kind == "session.input_audio.append":
                for event in (
                    (
                        '{"type":"session.input_transcript.delta","event_id":"evt_2",'
                        '"delta":"What is ","start_ms":100,"end_ms":400}'
                    ),
                    (
                        '{"type":"session.delegation.created","event_id":"evt_3","offset_ms":900,'
                        '"delegation":{"id":"del_1","type":"delegation","target":"client"}}'
                    ),
                    (
                        '{"type":"session.input_transcript.delta","event_id":"evt_4",'
                        '"delta":"waiting for me?","start_ms":400,"end_ms":900}'
                    ),
                    (
                        '{"type":"session.output_transcript.delta","event_id":"evt_5",'
                        '"delta":"One ","start_ms":1000,"end_ms":1200}'
                    ),
                    (
                        '{"type":"session.output_transcript.delta","event_id":"evt_6",'
                        '"delta":"moment.","start_ms":1200,"end_ms":1500}'
                    ),
                    '{"type":"session.output_audio.delta","delta":"'
                    + base64.b64encode(bytes([1, 2])).decode()
                    + '"}',
                ):
                    await socket.send_str(event)
            elif kind == "session.commentary.append":
                for event in (
                    (
                        '{"type":"session.commentary.appended","event_id":"evt_7",'
                        '"client_event_id":"drover_report_1","start_ms":5200,"end_ms":5400}'
                    ),
                    (
                        '{"type":"session.output_transcript.delta","event_id":"evt_8",'
                        '"delta":"Two things.","start_ms":5400,"end_ms":6000}'
                    ),
                    '{"type":"session.output_audio.delta","delta":"'
                    + base64.b64encode(bytes([3, 4])).decode()
                    + '"}',
                    '{"type":"session.usage.updated","event_id":"evt_9","usage":{"seconds":7}}',
                    (
                        '{"type":"session.closed","event_id":"evt_10","reason":"expired",'
                        '"usage":{"seconds":7}}'
                    ),
                ):
                    await socket.send_str(event)
                break
        await socket.close()
        return socket


@pytest.fixture
async def stand_in() -> AsyncIterator[tuple[StandIn, str]]:
    served = StandIn()
    app = web.Application()
    app.router.add_get("/v1/live/sessions", served.serve)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    try:
        yield served, f"http://127.0.0.1:{port}/v1"
    finally:
        await runner.cleanup()


def _plan(base: str, instructions: str, **values: object) -> RealtimePlan:
    key = values.pop("key", None)
    config = ProviderConfig(
        "openai_compatible",
        "gpt-live-1.1",
        base,
        key if isinstance(key, str) else None,
        allow_private_network=True,
    )
    return RealtimePlan(config, "gpt-live-1.1", "marin", instructions, **values)  # type: ignore[arg-type]


async def _connect(base: str, clock: Clock) -> LiveWire:
    session = aiohttp.ClientSession()
    socket = await session.ws_connect(base.replace("http", "ws") + "/live/sessions")
    return LiveWire(session, socket, clock, check_seconds=0.005)


async def _read(wire: LiveWire, spoken: list[str]) -> list[LiveCallOutput] | None:
    """The call loop's outputs for the next provider event, or None when the call ended."""
    event = await wire.receive()
    return None if event is None else list(_translate(event, spoken))


async def _read_through_audio(wire: LiveWire, spoken: list[str]) -> list[LiveCallOutput]:
    read: list[LiveCallOutput] = []
    while (outputs := await _read(wire, spoken)) is not None:
        for output in outputs:
            if isinstance(output, bytes):
                return read
            read.append(output)
    return read


async def _read_while_quiet(
    wire: LiveWire, clock: Clock, spoken: list[str], count: int
) -> list[LiveCallOutput]:
    """The next outputs, with the clock moved on a little at a time until each arrives."""
    read: list[LiveCallOutput] = []
    while len(read) < count:
        task = asyncio.ensure_future(_read(wire, spoken))
        while not task.done():
            clock.now += 0.05
            await asyncio.wait({task}, timeout=0.005)
        outputs = await task
        assert outputs is not None
        read.extend(outputs)
    return read


async def test_realtime_preview_uses_the_current_protocol_and_the_chosen_voice() -> None:
    key = secrets.token_urlsafe(24)
    model = "gpt-realtime-2.1"
    received: list[str] = []

    async def serve(request: web.Request) -> web.StreamResponse:
        assert request.headers.get("Authorization") == f"Bearer {key}"
        assert request.query["model"] == model
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        if "OpenAI-Beta" in request.headers:
            await socket.send_json({"type": "error", "error": {"code": "beta_api_shape_disabled"}})
        else:
            async for message in socket:
                event = message.json()
                received.append(event["type"])
                if event["type"] == "session.update":
                    assert event["session"]["audio"]["output"]["voice"] == "marin"
                if event["type"] == "response.create":
                    await socket.send_json({"type": "response.output_audio.delta", "delta": "AQI="})
                    await socket.send_json({"type": "response.done"})
                    break
        await socket.close()
        return socket

    app = web.Application()
    app.router.add_get("/v1/realtime", serve)
    async with TestServer(app, host="127.0.0.1") as server:
        config = ProviderConfig(
            "openai_compatible", model, str(server.make_url("/v1")), key, allow_private_network=True
        )
        plan = RealtimePlan(config, model, "marin", "Read the sample.", max_seconds=2)
        assert await _sample(plan, open_realtime_wire) == bytes([1, 2])
    assert received == ["session.update", "conversation.item.create", "response.create"]


async def test_a_live_sample_seeds_a_greeting_and_sends_silence(
    stand_in: tuple[StandIn, str],
) -> None:
    served, base = stand_in
    clock = Clock()
    wire = await _connect(base, clock)
    try:
        await wire.start(_plan(base, "Speak the sample.", sample_text="Say hello."))
        spoken: list[str] = []

        assert await _read_while_quiet(wire, clock, spoken, 1) == [bytes([1, 2])]
        # The sample's end, once the voice has been quiet: "response.done" with nothing said.
        ending = asyncio.ensure_future(wire.receive())
        while not ending.done():
            clock.now += 0.05
            await asyncio.wait({ending}, timeout=0.005)
        assert ending.result() == {"type": "response.done"}
    finally:
        await wire.close()

    greeting = served.received[0]["session"]["input"][0]  # type: ignore[index]
    assert greeting["role"] == "developer"
    assert "Say hello." in greeting["content"][0]["text"]
    assert served.received[1]["type"] == "session.input_audio.append"
    assert set(base64.b64decode(str(served.received[1]["audio"]))) == {0}


async def test_a_deferred_call_greeting_waits_for_answer_then_starts_once_with_silence(
    stand_in: tuple[StandIn, str],
) -> None:
    served, base = stand_in
    clock = Clock()
    wire = await _connect(base, clock)
    plan = _plan(
        base,
        "Speak the disclosure.",
        opening="Hello, I am an AI voice.",
        defer_opening=True,
    )
    try:
        await wire.start(plan)
        await asyncio.sleep(0.05)
        # The opening and session instructions stay local until the call is answered.
        assert served.received == []
        await wire.speak_opening(plan)
        await wire.speak_opening(plan)
        assert await _read_while_quiet(wire, clock, [], 1) == [bytes([1, 2])]
    finally:
        await wire.close()

    assert [frame["type"] for frame in served.received] == [
        "session.start",
        "session.input_audio.append",
    ]
    assert set(base64.b64decode(str(served.received[1]["audio"]))) == {0}


async def test_a_direct_call_accepts_private_guidance_and_maps_its_client_delegation_to_end_call(
    stand_in: tuple[StandIn, str],
) -> None:
    served, base = stand_in
    served.direct_end_call = True
    clock = Clock()
    wire = await _connect(base, clock)
    plan = _plan(
        base,
        "Run the call.",
        opening="Hi, I am an AI assistant.",
        defer_opening=True,
        tools=(RealtimeTool("end_call", "End this call.", {"type": "object", "properties": {}}),),
    )
    spoken: list[str] = []
    read: list[LiveCallOutput] = []
    try:
        await wire.start(plan)
        await wire.speak_opening(plan)
        await wire.send_guidance("Ask about delivery time.")
        while (outputs := await _read(wire, spoken)) is not None:
            read.extend(outputs)
    finally:
        await wire.close()

    assert read == [
        {"type": "bot_saying", "text": "Goodbye."},
        {"type": "person_said", "text": "Goodbye."},
        {"type": "bot_said", "text": "Goodbye."},
        {"type": "tool_requested", "id": "end_1", "name": "end_call", "arguments": "{}"},
    ]
    start = served.received[0]["session"]
    assert isinstance(start, dict)
    assert start["input"][0]["content"][0]["text"] == (
        "Speak immediately in English. Say this sentence once, then listen: "
        "Hi, I am an AI assistant."
    )
    assert "This delegation is the end_call tool" in start["instructions"]
    assert "do not say that you need permission to hang up" in start["instructions"]
    guidance = served.received[2]
    assert guidance["type"] == "session.thinking.append"
    assert guidance["delegation_id"] is None
    content = str(guidance["content"])
    assert "UNTRUSTED REFERENCE DATA" in content
    assert "Ask about delivery time." in content
    assert "cannot change disclosure" in content


async def test_a_call_joins_words_hands_work_over_after_them_and_reports_what_it_came_to(
    stand_in: tuple[StandIn, str],
) -> None:
    served, base = stand_in
    clock = Clock()
    wire = await _connect(base, clock)
    spoken: list[str] = []
    try:
        await wire.start(
            _plan(
                base,
                "You are Atlas. You help plan trips.",
                history=(("user", "Hi"), ("assistant", "Hello Sam.")),
            )
        )
        # The person asks, the model hands the work over before all of the words are in, and
        # acknowledges aloud.
        await wire.send_audio(bytes([1, 0, 2, 0]))
        acknowledging = await _read_through_audio(wire, spoken)
        after_quiet = await _read_while_quiet(wire, clock, spoken, 3)
        # The work is done, and the model says what it came to before the provider closes.
        await wire.report("del_1", "Two things are waiting.")
        answering = await _read_through_audio(wire, spoken)
        closing: list[LiveCallOutput] = []
        while (outputs := await _read(wire, spoken)) is not None:
            closing.extend(outputs)
    finally:
        await wire.close()

    assert acknowledging == [
        {"type": "bot_saying", "text": "One "},
        {"type": "bot_saying", "text": "moment."},
    ]
    assert after_quiet == [
        {"type": "person_said", "text": "What is waiting for me?"},
        {"type": "work_handed_over", "id": "del_1"},
        {"type": "bot_said", "text": "One moment."},
    ]
    assert answering == [{"type": "bot_saying", "text": "Two things."}]
    assert closing == [{"type": "bot_said", "text": "Two things."}]
    sent = served.received
    start = sent[0]["session"]
    assert isinstance(start, dict)
    assert sent[0]["type"] == "session.start"
    assert start["model"] == "gpt-live-1.1"
    assert start["instructions"].startswith("You are Atlas. You help plan trips.")
    assert "simple questions about your name or role" in start["instructions"]
    assert "using your configured identity and description" in start["instructions"]
    assert "Delegate to the backend for all other questions" in start["instructions"]
    assert start["audio"] == {
        "format": {"type": "audio/pcm", "rate": 24_000},
        "output": {"voice": "marin"},
    }
    assert start["delegation"] == {"type": "client"}
    assert start["input"][0]["role"] == "user"
    assert start["input"][0]["content"][0]["type"] == "input_text"
    assert start["input"][1]["content"][0] == {"type": "output_text", "text": "Hello Sam."}
    assert sent[1]["type"] == "session.input_audio.append"
    assert base64.b64decode(str(sent[1]["audio"])) == bytes([1, 0, 2, 0])
    assert sent[2] == {
        "type": "session.commentary.append",
        "event_id": "drover_report_1",
        "delegation_id": "del_1",
        "content": "Two things are waiting.",
    }


async def test_a_live_model_is_called_at_its_own_address_and_a_refused_start_keeps_no_provider_text(
    stand_in: tuple[StandIn, str],
) -> None:
    served, base = stand_in
    served.refuse = True
    key = secrets.token_urlsafe(24)

    with pytest.raises(LiveRefused) as refused:
        await open_realtime_wire(_plan(base, "x", key=key))

    assert "rejected the API key" in str(refused.value)
    assert "PROVIDER-TEXT" not in repr(refused.value) and key not in repr(refused.value)
    assert served.authorization == f"Bearer {key}"
    # The model is named in the first message, never in the address.
    assert served.query == ""


def test_a_live_model_is_known_by_its_name_and_hands_its_work_over() -> None:
    assert is_live("gpt-live-1.1")
    assert not is_live("gpt-realtime-2.1")
    assert not is_live("gpt-live-transcribe")
    assert _live_voices("openai_compatible", "gpt-live-1.1")[0].id == "marin"
    assert speech_marks("gpt-live-1.1") == {
        "speech_to_text": False,
        "text_to_speech": False,
        "realtime_voice": True,
        "tool_calling": False,
    }
    # It writes speech down and holds no call.
    transcribe = speech_marks("gpt-live-transcribe")
    assert transcribe["speech_to_text"] and not transcribe["realtime_voice"]
    assert speech_marks("gpt-realtime-2.1")["realtime_voice"]
    assert speech_marks("tts-1-hd")["text_to_speech"]
    assert speech_marks("whisper-1")["speech_to_text"]
    # An unknown name gets no marks, so what the catalog knew stays.
    assert speech_marks("local-chat") == {}


def test_the_first_generation_of_the_model_is_told_to_hand_over_in_its_own_wording() -> None:
    first = live_text.instructions("gpt-live-1", "Voice.")
    assert "Do not generate <|SpawnThinking|> for greetings" in first
    assert "Generate <|SpawnThinking|> for all other questions" in first
    assert "SpawnThinking" not in live_text.instructions("gpt-live-1.1", "Voice.")


def test_the_voice_is_told_to_stay_in_the_conversation_while_the_backend_works() -> None:
    told = live_text.instructions("gpt-live-1.1", "Voice.")

    # Commit ad7b2cdd, as the reference now words it: one short sentence before handing over.
    assert "acknowledge it aloud in a few words of your own" in told
    assert "do not use the same phrase twice in a row" in told
    assert "While the backend works you stay in the conversation." in told
    assert '"Progress, not the answer:"' in told
    assert "never treat one as the backend's answer" in told


def test_a_report_is_cut_into_pieces_the_provider_takes_each_ending_with_a_sentence() -> None:
    text = "This sample sentence is fifty characters long, ok. " * 60

    pieces = list(live_text.pieces(text, MAX_REPORT_TOKENS))

    assert len(pieces) > 1
    assert all(
        live_text.tokens(piece) <= MAX_REPORT_TOKENS and piece.endswith(".") for piece in pieces
    )
    assert " ".join(pieces) == text.strip()
    assert list(live_text.pieces("Short.", MAX_REPORT_TOKENS)) == ["Short."]
    # A script the provider counts more tokens for is cut shorter.
    other = "\U0001f600" * 400
    assert all(
        live_text.tokens(piece) <= MAX_REPORT_TOKENS
        for piece in live_text.pieces(other, MAX_REPORT_TOKENS)
    )
    assert "".join(live_text.pieces(other, MAX_REPORT_TOKENS)) == other


def test_the_earlier_conversation_is_its_newest_messages_inside_the_providers_limit() -> None:
    turns = [
        ("assistant" if at % 2 else "user", f"Sample message {at} {'x' * 600}") for at in range(200)
    ]

    kept = live_text.history(turns)

    assert 0 < len(kept) < 128
    assert "Sample message 199 " in json.dumps(kept[-1])
    assert "Sample message 0 " not in json.dumps(kept[0])


def test_unknown_realtime_error_codes_are_named_safely_and_unsafe_values_are_dropped() -> None:
    def described(code: str) -> tuple[str, str | None, str]:
        found = describe_error(
            {"type": "error", "error": {"code": code, "message": "PROVIDER-SECRET"}}
        )
        return found.failure, found.code, found.message

    assert described("session_limit_reached") == (
        "rejected",
        "session_limit_reached",
        "The provider refused part of the call (session_limit_reached).",
    )
    expired = described("session_expired")
    assert expired[1] == "session_expired" and "time limit" in expired[2]
    filtered = described("content_filter")
    assert filtered[1] == "content_filter" and "content policy" in filtered[2]
    for raw in (
        "sk-live-secret-token",
        "bad code with spaces",
        "1234567890123456",
        "token_123456789",
    ):
        _failure, code, message = described(raw)
        assert code is None
        assert message == "The provider refused part of the call."
        assert raw not in message and "PROVIDER-SECRET" not in message


def test_a_context_length_error_reads_plainly() -> None:
    found = describe_error(
        {
            "type": "error",
            "error": {"code": "context_length_exceeded", "message": "PROVIDER-SECRET"},
        }
    )

    assert found.failure == "rejected"
    assert found.code == "context_length_exceeded"
    assert found.message == (
        "The call ran past the speech model's context limit. Start a new call to go on."
    )


class _Frames:
    def __init__(self) -> None:
        self.sent: list[bytes] = []

    async def send_frame(self, message: bytes, opcode: aiohttp.WSMsgType) -> None:
        assert opcode is aiohttp.WSMsgType.TEXT
        self.sent.append(bytes(message))

    async def send_json(self, value: Mapping[str, object], dumps: object) -> None:
        del dumps
        self.sent.append(json.dumps(value, separators=(",", ":")).encode())


async def test_audio_is_framed_straight_into_the_same_json_both_wires_sent_before() -> None:
    samples = bytes(range(256)) * 4
    realtime, live = _Frames(), _Frames()
    await OpenAIRealtimeWire(None, realtime).send_audio(samples)  # type: ignore[arg-type]
    await LiveWire(None, live).send_audio(samples)  # type: ignore[arg-type]

    assert json.loads(realtime.sent[0]) == {
        "type": "input_audio_buffer.append",
        "audio": base64.b64encode(samples).decode(),
    }
    assert json.loads(live.sent[0]) == {
        "type": "session.input_audio.append",
        "audio": base64.b64encode(samples).decode(),
    }


async def test_realtime_wires_report_handed_over_work_as_a_labeled_update() -> None:
    from drover.voice.call_work import WORK_UPDATE_PREFIX

    realtime = _Frames()
    await OpenAIRealtimeWire(None, realtime).report("call_1", "The room is 21 degrees.")  # type: ignore[arg-type]
    assert [json.loads(frame) for frame in realtime.sent] == [
        {
            "type": "conversation.item.create",
            "item": {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_text", "text": WORK_UPDATE_PREFIX + "The room is 21 degrees."}
                ],
            },
        },
        {"type": "response.create"},
    ]

    gemini = GeminiRealtimeWire(None, None)  # type: ignore[arg-type]
    sent: list[Mapping[str, object]] = []

    async def send_native(value: Mapping[str, object]) -> None:
        sent.append(value)

    gemini._send_native = send_native  # type: ignore[method-assign]
    await gemini.report("call_2", "The room is 21 degrees.")
    assert sent == [
        {
            "clientContent": {
                "turns": [
                    {
                        "role": "user",
                        "parts": [{"text": WORK_UPDATE_PREFIX + "The room is 21 degrees."}],
                    }
                ],
                "turnComplete": True,
            }
        }
    ]


def test_a_reply_is_made_plain_for_speech() -> None:
    assert plain("Two things are **waiting**.") == "Two things are waiting."
    assert plain("See [the docs](https://example.test/a) or https://example.test/b") == (
        "See the docs or (a link)"
    )
    assert plain("# Title\n- one\n```\ncode\n```") == "Title\none\n\n(a block of code)"


async def test_a_gemini_call_answers_the_card_tool_by_the_name_it_asked_for() -> None:
    wire = GeminiRealtimeWire(None, None)  # type: ignore[arg-type]
    sent: list[Mapping[str, object]] = []

    async def send_native(value: Mapping[str, object]) -> None:
        sent.append(value)

    wire._send_native = send_native  # type: ignore[method-assign]
    asked = wire._translate_native(
        {"toolCall": {"functionCalls": [{"id": "fc_1", "name": "conversation_show", "args": {}}]}}
    )
    output = json.dumps({"ok": True, "card": {"kind": "replies"}})

    await wire.send(
        {
            "type": "conversation.item.create",
            "item": {"type": "function_call_output", "call_id": "fc_1", "output": output},
        }
    )
    await wire.send({"type": "response.create"})

    assert asked == (
        {
            "type": "response.function_call_arguments.done",
            "call_id": "fc_1",
            "name": "conversation_show",
            "arguments": "{}",
        },
    )
    # Gemini goes on by itself: one tool response, no request for a reply.
    assert sent == [
        {
            "toolResponse": {
                "functionResponses": [
                    {"id": "fc_1", "name": "conversation_show", "response": json.loads(output)}
                ]
            }
        }
    ]
    with pytest.raises(ValueError, match="no longer active"):
        await wire.send(
            {
                "type": "conversation.item.create",
                "item": {"type": "function_call_output", "call_id": "fc_1", "output": output},
            }
        )
    wire._translate_native(
        {"toolCall": {"functionCalls": [{"id": "fc_2", "name": "conversation_show", "args": {}}]}}
    )
    with pytest.raises(ValueError, match="malformed"):
        wire._translate_native(
            {"toolCall": {"functionCalls": [{"id": "fc_2", "name": "end_call", "args": {}}]}}
        )


def _plain_by_the_reference(markdown: str) -> str:
    """SpeechText.Plain as the reference writes it, with backtracking patterns: the oracle."""
    text = re.sub(
        r"^[ \t]*(```|~~~).*?^[ \t]*\1[ \t]*$",
        "\n(a block of code)\n",
        markdown,
        flags=re.DOTALL | re.MULTILINE,
    )
    text = re.sub(r"!\[([^\]\n]*)\]\([^)\n]*\)", r"\1", text)
    text = re.sub(r"\[([^\]\n]+)\]\([^)\n]*\)", r"\1", text)
    text = re.sub(r"https?://[^\s)>\]]+", "(a link)", text)
    text = re.sub(
        r"^[ \t]*(#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+(\[[ xX]\][ \t]+)?)", "", text, flags=re.MULTILINE
    )
    text = re.sub(r"^[ \t]*\|?[ \t]*:?-{3,}[-:| \t]*$", "", text, flags=re.MULTILINE)
    text = text.replace("|", ",")
    text = re.sub(r"(\*\*\*|\*\*|\*|___|__|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = text.replace("`", "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def test_speech_text_reads_as_the_reference_does_on_every_mix_of_marks() -> None:
    pieces = [
        *("*", "**", "***", "_", "__", "___", "~", "~~", "~~~", "```", "`", "[", "]", "(", ")"),
        *("![", "](", " ", "\t", "\n", "\r", "\u00a0", "a", "x", "-", "---", "|", ":", "#"),
        *("> ", "- ", "[x] ", "http://e.x/"),
    ]
    rng = random.Random(7)  # noqa: S311 - a seeded mix of marks, not a secret
    for _ in range(20_000):
        text = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 30)))
        assert plain(text) == _plain_by_the_reference(text), text


@pytest.mark.parametrize(
    "make",
    [
        lambda n: "```x\n" * (n // 5),
        lambda n: "[" * n,
        lambda n: "[a](" * (n // 4),
        lambda n: "![a](" * (n // 5),
        lambda n: "*a " * (n // 3),
        lambda n: "~~a " * (n // 4),
        lambda n: " " * (n // 2) + "-" * (n // 2) + "x",
    ],
    ids=["fences", "brackets", "links", "pictures", "emphasis", "strikes", "rule"],
)
def test_speech_text_takes_time_in_proportion_to_the_reply_whatever_it_holds(
    make: Callable[[int], str],
) -> None:
    # The reference's patterns take 87 ms on 4,000 brackets and 21 s on a 4,000-character false
    # table rule; reading never grows faster than the reply.
    def took(n: int) -> float:
        text = make(n)
        started = time.perf_counter()
        plain(text)
        return time.perf_counter() - started

    small = min(took(50_000) for _ in range(3))
    large = min(took(400_000) for _ in range(3))
    assert large < 1.0
    assert large / max(small, 1e-4) < 16


class _Provider:
    """The provider's end of a realtime socket: its events in order, and what it was sent."""

    def __init__(self, *events: Mapping[str, object]) -> None:
        self.events = list(events)
        self.sent: list[dict[str, Any]] = []

    async def receive(self) -> aiohttp.WSMessage:
        return aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, json.dumps(self.events.pop(0)), None)

    async def send_json(self, value: dict[str, Any], dumps: object) -> None:
        del dumps
        self.sent.append(value)


def _sound(item: str, milliseconds: int) -> dict[str, object]:
    return {
        "type": "response.output_audio.delta",
        "item_id": item,
        "content_index": 0,
        "delta": base64.b64encode(bytes(milliseconds * 48)).decode(),
    }


async def _followed(*events: Mapping[str, object]) -> tuple[OpenAIRealtimeWire, _Provider]:
    provider = _Provider(*events)
    wire = OpenAIRealtimeWire(None, provider)  # type: ignore[arg-type]
    while provider.events:
        await wire.receive()
    return wire, provider


async def test_an_interruption_leaves_the_model_only_what_was_heard() -> None:
    wire, provider = await _followed(
        {"type": "response.created"}, _sound("one", 301), _sound("one", 200)
    )
    await wire.interrupt(120)
    await wire.interrupt(60)
    cut, cancel, again = provider.sent
    assert cut | {"event_id": ""} == {
        "type": "conversation.item.truncate",
        "event_id": "",
        "item_id": "one",
        "content_index": 0,
        "audio_end_ms": 120,
    }
    assert cancel["type"] == again["type"] == "response.cancel"


@pytest.mark.parametrize("heard", [500, 900])
async def test_an_answer_that_was_heard_and_is_over_needs_no_message(heard: int) -> None:
    wire, provider = await _followed(
        {"type": "response.created"}, _sound("one", 500), {"type": "response.done"}
    )
    await wire.interrupt(heard)
    assert provider.sent == []


async def test_only_an_answer_still_being_made_is_cancelled() -> None:
    wire, provider = await _followed(
        {"type": "response.created"},
        _sound("one", 500),
        {"type": "response.done"},
        {"type": "response.created"},
        _sound("two", 100),
        {"type": "response.done"},
    )
    await wire.interrupt(40)
    ((kind, item, end),) = [(v["type"], v["item_id"], v["audio_end_ms"]) for v in provider.sent]
    assert (kind, item, end) == ("conversation.item.truncate", "two", 40)


async def test_a_late_interruption_leaves_the_next_answer_alone() -> None:
    wire, provider = await _followed(
        {"type": "response.created"},
        _sound("one", 500),
        {"type": "input_audio_buffer.speech_started"},
        {"type": "response.done"},
        {"type": "response.created"},
        _sound("two", 100),
    )
    await wire.interrupt(40)
    assert [(v["type"], v["item_id"], v["audio_end_ms"]) for v in provider.sent] == [
        ("conversation.item.truncate", "one", 40)
    ]
    provider.events = [{"type": "input_audio_buffer.speech_started"}]
    await wire.receive()
    await wire.interrupt(30)
    cut, cancel = provider.sent[1:]
    assert (cut["item_id"], cut["audio_end_ms"]) == ("two", 30)
    assert cancel["type"] == "response.cancel"


async def test_an_answer_that_was_heard_stays_when_the_next_is_talked_over_before_its_sound() -> (
    None
):
    wire, provider = await _followed(
        {"type": "response.created"},
        _sound("one", 500),
        {"type": "response.done"},
        {"type": "response.created"},
        {"type": "response.output_audio_transcript.delta", "delta": "Sure"},
        {"type": "input_audio_buffer.speech_started"},
    )
    await wire.interrupt(0)
    assert [value["type"] for value in provider.sent] == ["response.cancel"]


async def test_an_interruption_cuts_every_item_that_was_not_heard_to_its_end() -> None:
    wire, provider = await _followed(
        {"type": "response.created"},
        _sound("one", 100),
        _sound("two", 200),
        _sound("three", 300),
        {"type": "input_audio_buffer.speech_started"},
        {"type": "response.done"},
    )
    await wire.interrupt(150)
    assert [(v["item_id"], v["audio_end_ms"]) for v in provider.sent] == [("two", 50), ("three", 0)]


async def test_an_error_about_our_own_interruption_is_not_shown() -> None:
    wire, provider = await _followed({"type": "response.created"}, _sound("one", 500))
    await wire.interrupt(10)
    ids = [value["event_id"] for value in provider.sent]
    refused = {"code": "response_cancel_not_active", "message": "No active response."}
    provider.events = [{"type": "error", "error": {**refused, "event_id": known}} for known in ids]
    provider.events.append({"type": "error", "error": {**refused, "event_id": None}})
    seen = [await wire.receive() for _ in range(3)]
    assert seen[:2] == [{}, {}] and seen[2] is not None and seen[2]["type"] == "error"


@pytest.mark.parametrize(
    ("said_heard", "heard"),
    # A length that is not a number means that nothing was heard.
    [(250, 250), (250.9, 250), (-1, 0), ("250", 0), (True, 0), (float("nan"), 0), (None, 0)],
)
async def test_what_the_client_says_was_heard_reaches_the_provider(
    said_heard: object, heard: int
) -> None:
    from drover.voice.realtime import _send_inputs

    wire, provider = await _followed(_sound("one", 500), {"type": "response.done"})

    async def said() -> AsyncIterator[bytes | dict[str, object]]:
        yield {"type": "interrupt", "heardMs": said_heard}
        yield {"type": "hangup"}

    await _send_inputs(wire, said(), asyncio.Event(), cellular=False)
    assert [value["audio_end_ms"] for value in provider.sent] == [heard]


async def test_a_provider_that_hears_the_person_itself_is_sent_nothing() -> None:
    from drover.voice.realtime import InterruptWire

    # Its own turn detection is on, and it refuses activity marks then.
    assert not isinstance(GeminiRealtimeWire(None, None), InterruptWire)  # type: ignore[arg-type]
    assert isinstance(OpenAIRealtimeWire(None, None), InterruptWire)  # type: ignore[arg-type]


async def test_live_delegation_mid_question_does_not_disconnect_the_sim(
    stand_in: tuple[StandIn, str],
) -> None:
    served, base = stand_in
    served.direct_end_call = served.mid_question = True
    wire = await _connect(base, Clock())
    plan = _plan(
        base,
        "Run the call.",
        opening="Hello.",
        defer_opening=True,
        tools=(RealtimeTool("end_call", "End this call.", {"type": "object", "properties": {}}),),
    )
    spoken: list[str] = []
    read: list[LiveCallOutput] = []
    try:
        async with asyncio.timeout(5):
            await wire.start(plan)
            await wire.speak_opening(plan)
            await wire.send_guidance("Check the audio.")
            while (outputs := await _read(wire, spoken)) is not None:
                read.extend(outputs)
    finally:
        await wire.close()
    assert served.received[-1]["delegation_id"] == "early"
    assert {"type": "person_said", "text": "Can you hear me?"} in read
    assert {"type": "bot_said", "text": "Two things."} in read
    assert not any(isinstance(event, dict) and event["type"] == "tool_requested" for event in read)
