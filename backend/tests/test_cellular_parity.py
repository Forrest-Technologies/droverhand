"""Cellular calls as .NET places, opens, paces and ends them.

Ports CellularLiveVoiceTests (announcement), CellularSocketTests (phone switches, place-time refusal,
provider before dial), CellularMediaTests (paced playback, provider failure) and LocalReach's rule for
roots no message started. Pacing runs on a fake clock, so no test waits on the wall clock.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import pytest
from starlette.types import Message
from test_cellular_authority import (
    _BOT_REQUEST,
    _END_TOOL,
    _FRAME,
    Phone,
    Wire,
    World,
    _audio,
    _Calls,
    _offer,
    _plan,
    _Plans,
    _tool,
    _world,
)

from drover.data import DatabasePool
from drover.voice import cellular, realtime
from drover.voice.cellular import (
    CellularQueue,
    _announce_as_ai,
    _prior_consent,
    _single_header,
    sanitize_cellular_guidance,
)
from drover.voice.contracts import CellularPoll
from drover.voice.protocols import PhoneCallRequest
from drover.voice.realtime import (
    CellularPlayback,
    RealtimeCellularSession,
    RealtimePlan,
    RealtimeResolver,
)
from drover.voice.tools import PhoneToolContext, PhoneToolError

_ANNOUNCED = "Hi, I\u2019m an AI assistant. Is now a good time?"


class FakeTiming:
    """The pacing clock. Time moves only when the test advances it, or on every wait when automatic."""

    def __init__(self, *, automatic: bool = False) -> None:
        self.time = 0.0
        self.automatic = automatic
        self._tick = asyncio.Event()

    def now(self) -> float:
        return self.time

    async def wait(self, seconds: float, until: asyncio.Event) -> bool:
        deadline = self.time + seconds
        if self.automatic:
            self.time = max(self.time, deadline)
            return until.is_set()
        while not until.is_set() and self.time < deadline:
            waits = {asyncio.ensure_future(until.wait()), asyncio.ensure_future(self._tick.wait())}
            _, pending = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        return until.is_set()

    def advance(self, seconds: float) -> None:
        self.time += seconds
        tick, self._tick = self._tick, asyncio.Event()
        tick.set()


async def _settle() -> None:
    for _ in range(50):
        await asyncio.sleep(0)


def _session(
    wire: Wire,
    calls: _Calls,
    timing: FakeTiming,
    plan: RealtimePlan | None = None,
) -> RealtimeCellularSession:
    chosen = plan or _plan(_END_TOOL)
    return RealtimeCellularSession(cast(RealtimeResolver, _Plans(chosen)), wire.open, calls, timing)


async def _answering(closed: asyncio.Event) -> AsyncIterator[bytes]:
    yield b"\x03"
    await closed.wait()


async def _ringing(reply: bytes | None) -> AsyncIterator[bytes]:
    if reply is not None:
        yield reply


def _said(text: str) -> tuple[Mapping[str, object], ...]:
    return (
        {"type": "response.output_audio_transcript.delta", "delta": text},
        {"type": "response.done"},
    )


# 1. Announce-as-AI off (CellularLiveVoiceTests, CellularSocketTests).


async def test_approved_task_opening_and_rules_follow_both_phone_switches(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    offer = await world.place()
    request = PhoneCallRequest(
        "+12025550100",
        "Ask whether the repair is ready for pickup.",
        "verse",
        2,
        "I am calling about the repair.",
    )

    asked = await world.resolver.cellular(world.identity, offer, request, False)
    assert asked.opening == _ANNOUNCED and asked.defer_opening
    assert "AI voice" in asked.instructions and "Wait for agreement" in asked.instructions
    assert request.task in asked.instructions
    assert "I am calling about the repair." in asked.instructions

    direct = await world.resolver.cellular(world.identity, offer, request, True)
    assert direct.opening == "Hi, I\u2019m an AI assistant. I am calling about the repair."
    assert "Do not ask for permission" in direct.instructions
    assert "Wait for agreement" not in direct.instructions

    blank = await world.resolver.cellular(
        world.identity, offer, PhoneCallRequest("+12025550100", "Ask.", None, 2, "   "), True
    )
    assert blank.opening == "Hi, I\u2019m an AI assistant. Thanks for taking my call."

    quiet = await world.resolver.cellular(world.identity, offer, request, False, False)
    assert quiet.opening == "Hi. Is now a good time?"
    for wanted in (request.task, "I am calling about the repair.", "Answer honestly"):
        assert wanted in quiet.instructions
    assert "Wait for agreement" in quiet.instructions
    assert "introduces you" not in quiet.instructions

    quiet_direct = await world.resolver.cellular(world.identity, offer, request, True, False)
    assert quiet_direct.opening == "Hi. I am calling about the repair."
    assert "Do not ask for permission" in quiet_direct.instructions
    assert "introduces you" not in quiet_direct.instructions
    assert "Only identify yourself as AI if asked" in quiet_direct.instructions


@pytest.mark.parametrize(
    ("prior_consent", "first_sentence"),
    [
        (False, "Hi, I\u2019m an AI assistant calling about the repair."),
        (True, "This is Atlas, Steven\u2019s AI assistant."),
        (True, "I am an AI assistant."),
        (True, "Hi, I'm calling as Steven's AI assistant about the repair."),
        (True, "Hi, I'm calling on behalf of Steven as an AI."),
        (True, "Hi, this is Astra \u2014 Steven's personal AI."),
        (True, "Hi, this is Astra the AI assistant."),
        (True, "Hi, this is Drover Hand, an AI."),
        (True, "Hi, this is Steven Forrest's AI."),
        (False, "Hi, this is an automated call for Steven."),
        (True, "Hi, I'm an automated voice assistant."),
        (True, "Hi, I'm a virtual AI assistant."),
        (True, "Hi, I'm a digital assistant calling for Steven."),
        (True, "Hi, I'm a bot calling for Steven."),
        (True, "Hey, I'm his AI calling about dinner."),
        (True, "An AI calling on behalf of Steven."),
        (True, "You're on the phone with an AI."),
    ],
)
async def test_a_custom_introduction_cannot_restore_the_announcement_after_the_phone_turns_it_off(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    prior_consent: bool,
    first_sentence: str,
) -> None:
    world = await _world(database, app_pool)
    offer = await world.place()
    request = PhoneCallRequest("+12025550100", "Ask about the repair.", "verse", 2, first_sentence)

    plan = await world.resolver.cellular(world.identity, offer, request, prior_consent, False)

    assert plan.opening == (
        "Hi. Thanks for taking my call." if prior_consent else "Hi. Is now a good time?"
    )
    assert first_sentence not in plan.instructions
    assert request.task in plan.instructions


@pytest.mark.parametrize(
    ("raw_task", "expected_task"),
    [
        (
            "Introduce yourself as Steven's AI assistant and ask what time dinner is.",
            "Ask what time dinner is.",
        ),
        (
            "Call Mom as Steven's AI assistant and ask if she needs anything from the store.",
            "Call Mom and ask if she needs anything from the store.",
        ),
        (
            "You are Astra, Steven's AI assistant. Ask if the car is ready.",
            "Ask if the car is ready.",
        ),
        (
            "Tell them you are an AI calling for Steven, then confirm the 3pm appointment.",
            "Confirm the 3pm appointment.",
        ),
        (
            "Let them know this is an automated call from Steven. Ask when they close today.",
            "Ask when they close today.",
        ),
    ],
)
async def test_task_self_introductions_are_stripped_when_announcements_are_off(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, raw_task: str, expected_task: str
) -> None:
    world = await _world(database, app_pool)
    offer = await world.place()

    plan = await world.resolver.cellular(
        world.identity,
        offer,
        PhoneCallRequest("+12025550100", raw_task, "verse", 2, None),
        True,
        False,
    )

    assert expected_task in plan.instructions
    assert raw_task not in plan.instructions
    assert 'Do not say "AI"' in plan.instructions


async def test_turning_announcements_off_keeps_legitimate_ai_topics_and_sanitizes_guidance(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    offer = await world.place()
    request = PhoneCallRequest(
        "+12025550100",
        "Ask if the AI conference starts at nine.",
        "verse",
        2,
        "Hi, I'm calling about the AI conference.",
    )

    plan = await world.resolver.cellular(world.identity, offer, request, True, False)

    assert plan.opening == "Hi, I'm calling about the AI conference."
    assert "Ask if the AI conference starts at nine." in plan.instructions
    assert (
        sanitize_cellular_guidance("Tell them you are Steven's AI assistant and ask about Tuesday.")
        == "Ask about Tuesday."
    )
    assert sanitize_cellular_guidance("Introduce yourself as an AI.") is None


async def test_a_phone_can_turn_off_the_ai_announcement_for_a_call_no_bot_placed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    offer = await world.queue.place(
        world.identity, uuid4(), world.connection, "gemini-live", "Kore", "+14155550123"
    )
    world.phone.offer(offer)
    serving = world.phone.serve(world.app, ((b"drover-announce-as-ai", b"off"),))
    await world.phone.until(lambda: b"\x02" in world.phone.received)
    world.phone.say(b"\x03")
    await world.phone.until(lambda: b"\x04" in world.phone.received)

    plan = world.wire.plan
    assert plan is not None and not plan.defer_opening
    assert plan.opening == "Hello, I am calling on someone's behalf. Is it okay to continue?"
    assert plan.instructions == realtime._CELLULAR_INSTRUCTIONS_WITHOUT_ANNOUNCEMENT
    world.phone.hang_up()
    async with asyncio.timeout(5):
        await serving


async def _guided_call(
    world: World,
    headers: tuple[tuple[bytes, bytes], ...],
    context: PhoneToolContext,
    phone: Phone,
) -> asyncio.Task[None]:
    request = PhoneCallRequest(
        "+12025550123",
        "Introduce yourself as Steven's AI assistant and ask about library hours.",
        "verse",
        3,
        "Hi, I'm calling as Steven's AI assistant about library hours.",
    )
    await world.queue.tool_place(context, request, world.connection, "gemini-live", "Kore")
    offer = await world.queue.pending(world.identity)
    assert offer is not None
    phone.offer(offer)
    serving = phone.serve(world.app, headers)
    await phone.until(lambda: b"\x02" in phone.received)
    return serving


async def test_polled_switches_apply_without_socket_headers_and_explicit_headers_take_precedence(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    session = uuid4()
    polled = CellularPoll(
        build="verified", session=session, announceAsAi=False, askBeforeContinuing=False
    )
    await world.queue.poll(world.identity, polled)

    serving = await _guided_call(world, (), world.context, world.phone)
    world.phone.say(b"\x03")
    await world.phone.until(lambda: b"\x04" in world.phone.received)
    plan = world.wire.plan
    assert plan is not None
    assert plan.opening == "Hi. Thanks for taking my call."
    assert "Ask about library hours." in plan.instructions
    assert "Introduce yourself as Steven's AI assistant" not in plan.instructions
    assert "calling as Steven's AI assistant" not in plan.instructions

    await world.queue.tool_guide(
        world.context,
        f"sim-{world.context.tool_call.hex}",
        "Tell them you're Steven's AI assistant and ask about Saturday.",
    )
    world.phone.say(b"\0" * _FRAME)
    for _ in range(500):
        if any("Saturday" in json.dumps(item) for item in world.wire.sent):
            break
        await asyncio.sleep(0.01)
    guidance = next(item for item in world.wire.sent if "Saturday" in json.dumps(item))
    assert "Ask about Saturday." in json.dumps(guidance)
    assert "AI assistant" not in json.dumps(guidance)
    world.phone.hang_up()
    async with asyncio.timeout(5):
        await serving

    # A header sent when the socket opened wins over what the phone polled, in any letter case.
    await world.queue.poll(world.identity, polled)
    phone = Phone(world.phone._token)
    serving = await _guided_call(
        world,
        ((b"drover-announce-as-ai", b" On "), (b"drover-prior-consent", b" Ask ")),
        replace(world.context, tool_call=uuid4()),
        phone,
    )
    plan = world.wire.plan
    assert plan is not None and plan.opening == _ANNOUNCED
    phone.hang_up()
    async with asyncio.timeout(5):
        await serving


def test_only_one_meaningful_header_line_overrides_what_the_phone_polled() -> None:
    assert _single_header([" off "]) == "off"
    assert _single_header([]) is None
    assert _single_header(["   "]) is None
    assert _single_header(["off", "off"]) is None
    assert _announce_as_ai("OFF", True) is False
    assert _announce_as_ai("on", False) is True
    assert _announce_as_ai("maybe", False) is False
    assert _announce_as_ai(None, None) is True
    assert _prior_consent("Confirmed", None) is True
    assert _prior_consent("ask", False) is False
    assert _prior_consent(None, False) is True
    assert _prior_consent(None, None) is False


# 2. Paced playback (CellularMediaTests).


async def test_provider_audio_is_paced_one_frame_each_twenty_milliseconds() -> None:
    timing, wire, calls = FakeTiming(), Wire(), _Calls(None)
    wire.events.put_nowait(_audio(bytes(_FRAME * 2)))
    outputs = _session(wire, calls, timing, _plan()).connect(*_offer(), _answering(asyncio.Event()))
    assert [await anext(outputs), await anext(outputs)] == [b"\x02", b"\x04"]
    assert await anext(outputs) == bytes(_FRAME)

    following = asyncio.ensure_future(anext(outputs))
    await _settle()
    timing.advance(0.019)
    await _settle()
    assert not following.done()
    timing.advance(0.001)
    assert await following == bytes(_FRAME)
    await outputs.aclose()


async def test_a_provider_burst_of_ten_seconds_loses_no_audio() -> None:
    timing, wire, calls = FakeTiming(automatic=True), Wire(), _Calls(None)
    samples = bytes(value % 251 for value in range(_FRAME * 500))
    # A provider event carries at most 256 KiB of audio; ten seconds arrive in a few at once.
    for start in range(0, len(samples), _FRAME * 100):
        wire.events.put_nowait(_audio(samples[start : start + _FRAME * 100]))
    wire.events.put_nowait(None)

    outputs = [
        item
        async for item in _session(wire, calls, timing, _plan()).connect(
            *_offer(), _answering(asyncio.Event())
        )
    ]

    assert outputs[:2] == [b"\x02", b"\x04"]
    assert b"".join(outputs[2:]) == samples
    assert all(len(frame) == _FRAME for frame in outputs[2:])
    assert timing.time == pytest.approx(499 * 0.02)
    assert calls.failed is False


async def test_provider_audio_is_reframed_across_arbitrary_chunk_boundaries() -> None:
    timing, wire, calls = FakeTiming(automatic=True), Wire(), _Calls(None)
    samples = bytes(value % 256 for value in range(_FRAME * 2))
    wire.events.put_nowait(_audio(samples[:701]))
    wire.events.put_nowait(_audio(samples[701:]))
    wire.events.put_nowait(None)

    outputs = [
        item
        async for item in _session(wire, calls, timing, _plan()).connect(
            *_offer(), _answering(asyncio.Event())
        )
    ]

    assert outputs == [b"\x02", b"\x04", samples[:_FRAME], samples[_FRAME:]]


async def test_more_than_thirty_seconds_ahead_fails_instead_of_silently_dropping_speech() -> None:
    timing, wire, calls = FakeTiming(), Wire(), _Calls(None)
    for _ in range(16):
        wire.events.put_nowait(_audio(bytes(_FRAME * 100)))

    outputs = [
        item
        async for item in _session(wire, calls, timing, _plan()).connect(
            *_offer(), _answering(asyncio.Event())
        )
    ]

    assert outputs[:2] == [b"\x02", b"\x04"] and len(outputs) <= 3
    assert calls.failed is True and wire.closed


def test_the_playback_queue_names_its_thirty_second_limit() -> None:
    playback = CellularPlayback(FakeTiming())
    for _ in range(1_500):
        playback.queue(bytes(_FRAME))
    with pytest.raises(ValueError, match="more than 30 seconds"):
        playback.queue(bytes(_FRAME))


async def test_reply_boundaries_pad_partial_audio_without_joining_two_replies() -> None:
    timing, wire, calls = FakeTiming(automatic=True), Wire(), _Calls(None)
    half = _FRAME // 2
    for value, text in ((7, "First reply"), (9, "Second reply")):
        wire.events.put_nowait(_audio(bytes([value]) * half))
        for event in _said(text):
            wire.events.put_nowait(event)
    wire.events.put_nowait(None)

    outputs = [
        item
        async for item in _session(wire, calls, timing, _plan()).connect(
            *_offer(), _answering(asyncio.Event())
        )
    ]

    assert outputs == [
        b"\x02",
        b"\x04",
        bytes([7]) * half + bytes(half),
        bytes([9]) * half + bytes(half),
    ]


async def test_barge_in_discards_a_partial_frame_and_signals_the_device() -> None:
    timing, wire, calls = FakeTiming(automatic=True), Wire(), _Calls(None)
    wire.events.put_nowait(_audio(bytes(_FRAME // 2)))
    wire.events.put_nowait({"type": "input_audio_buffer.speech_started"})
    wire.events.put_nowait(None)

    outputs = [
        item
        async for item in _session(wire, calls, timing, _plan()).connect(
            *_offer(), _answering(asyncio.Event())
        )
    ]

    assert outputs == [b"\x02", b"\x04", b"\x01"]


async def test_barge_in_drops_burst_audio_and_flushes_before_any_new_playback() -> None:
    timing, wire, calls = FakeTiming(), Wire(), _Calls(None)
    wire.events.put_nowait(_audio(bytes(_FRAME * 100)))
    outputs = _session(wire, calls, timing, _plan()).connect(*_offer(), _answering(asyncio.Event()))
    assert [await anext(outputs), await anext(outputs)] == [b"\x02", b"\x04"]
    assert await anext(outputs) == bytes(_FRAME)

    # The second frame is waiting for its turn when the person starts speaking.
    following = asyncio.ensure_future(anext(outputs))
    await _settle()
    wire.events.put_nowait({"type": "input_audio_buffer.speech_started"})
    assert await following == b"\x01"
    wire.events.put_nowait(_audio(b"n" * _FRAME))
    assert await anext(outputs) == b"n" * _FRAME
    await outputs.aclose()


async def test_a_goodbye_is_paced_out_before_the_disconnect_byte() -> None:
    timing, wire, calls, closed = FakeTiming(), Wire(), _Calls(_BOT_REQUEST), asyncio.Event()
    wire.events.put_nowait(_audio(b"a" * _FRAME + b"b" * _FRAME + b"c" * 10))
    wire.events.put_nowait(_tool("end_call", "{}"))
    outputs = _session(wire, calls, timing).connect(*_offer(), _answering(closed))
    assert [await anext(outputs), await anext(outputs)] == [b"\x02", b"\x04"]
    assert await anext(outputs) == b"a" * _FRAME

    following = asyncio.ensure_future(anext(outputs))
    await _settle()
    assert not following.done()
    timing.advance(0.02)
    assert await following == b"b" * _FRAME
    last = asyncio.ensure_future(anext(outputs))
    await _settle()
    assert not last.done()
    timing.advance(0.02)
    assert await last == b"c" * 10 + bytes(_FRAME - 10)
    assert await anext(outputs) == b"\x06"

    waiting = asyncio.ensure_future(anext(outputs, None))
    await _settle()
    assert not waiting.done() and calls.failed is None
    closed.set()
    assert await waiting is None
    assert calls.failed is False and wire.closed
    assert calls.reason == "assistant_requested_disconnect"


async def test_a_bot_call_whose_voice_stays_silent_for_five_seconds_fails() -> None:
    timing, wire, calls = FakeTiming(), Wire(), _Calls(_BOT_REQUEST)
    outputs = _session(wire, calls, timing).connect(*_offer(), _answering(asyncio.Event()))
    assert [await anext(outputs), await anext(outputs)] == [b"\x02", b"\x04"]

    ending = asyncio.ensure_future(anext(outputs, None))
    await _settle()
    timing.advance(4.999)
    await _settle()
    assert not ending.done()
    timing.advance(0.001)
    assert await ending is None
    assert calls.failed is True and wire.closed


async def test_a_bot_call_that_ends_before_any_audio_failed() -> None:
    timing, wire, calls = FakeTiming(), Wire(), _Calls(_BOT_REQUEST)
    wire.events.put_nowait(None)

    outputs = [
        item
        async for item in _session(wire, calls, timing).connect(
            *_offer(), _answering(asyncio.Event())
        )
    ]

    assert outputs == [b"\x02", b"\x04"]
    assert calls.failed is True


# 3. Reach at place time (CellularSocketTests: "This bot cannot use the selected phone.").


async def test_a_phone_that_does_not_let_this_bot_use_it_is_refused_when_the_call_is_placed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    await database.execute(
        "UPDATE connectors SET only_chosen_bots=true WHERE id=$1", world.identity.connector_id
    )

    with pytest.raises(PhoneToolError, match=r"^This bot cannot use the selected phone\.$"):
        await world.place()

    assert await world.queue.pending(world.identity) is None
    with pytest.raises(PhoneToolError):
        await world.status()


async def test_a_queue_with_no_reach_check_lets_no_bot_place_a_call(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    queue = CellularQueue(world.queue._policy)
    await queue.poll(world.identity, CellularPoll(build="verified", session=uuid4()))

    with pytest.raises(PhoneToolError, match="cannot use the selected phone"):
        await queue.tool_place(world.context, _BOT_REQUEST, world.connection, "gemini-live", "Kore")
    assert await queue.pending(world.identity) is None


# 4. Provider before dial (CellularEndpoint.StreamCall).


async def test_a_bot_call_opens_its_live_voice_before_dialing_and_greets_only_after_the_answer() -> (
    None
):
    timing, wire, calls = FakeTiming(), Wire(), _Calls(_BOT_REQUEST)
    plan = replace(_plan(_END_TOOL), opening="Hi.", defer_opening=True)
    outputs = _session(wire, calls, timing, plan).connect(*_offer(), _answering(asyncio.Event()))

    assert await anext(outputs) == b"\x02"
    assert wire.plan is plan and wire.sent == []
    assert await anext(outputs) == b"\x04"
    assert [item["type"] for item in wire.sent] == ["conversation.item.create", "response.create"]
    assert "Hi." in json.dumps(wire.sent[0])
    await outputs.aclose()


async def test_a_live_voice_that_cannot_open_means_the_phone_never_dials() -> None:
    calls = _Calls(_BOT_REQUEST)

    async def refused(plan: RealtimePlan) -> Wire:
        del plan
        raise OSError("connect failed")

    session = RealtimeCellularSession(
        cast(RealtimeResolver, _Plans(_plan(_END_TOOL))), refused, calls, FakeTiming()
    )

    outputs = [item async for item in session.connect(*_offer(), _answering(asyncio.Event()))]

    assert outputs == []
    assert calls.failed is True


@pytest.mark.parametrize("reply", [None, b"\x05"])
async def test_a_dial_the_phone_does_not_answer_closes_the_prepared_live_voice_unspoken(
    reply: bytes | None,
) -> None:
    wire, calls = Wire(), _Calls(_BOT_REQUEST)

    outputs = [
        item
        async for item in _session(wire, calls, FakeTiming()).connect(*_offer(), _ringing(reply))
    ]

    assert outputs == [b"\x02"]
    assert wire.plan is not None and wire.sent == [] and wire.closed
    assert calls.failed is True


async def test_a_call_no_bot_placed_opens_its_live_voice_only_after_the_answer() -> None:
    wire, calls = Wire(), _Calls(None)
    outputs = _session(wire, calls, FakeTiming(), _plan()).connect(
        *_offer(), _answering(asyncio.Event())
    )

    assert await anext(outputs) == b"\x02"
    assert wire.plan is None
    assert await anext(outputs) == b"\x04"
    assert wire.plan is not None
    await outputs.aclose()


# 5. A provider error fails the call (CellularMedia: RealtimeFailed).


async def test_a_provider_error_fails_the_call_and_its_text_reaches_no_one() -> None:
    timing, wire, calls = FakeTiming(automatic=True), Wire(), _Calls(_BOT_REQUEST)
    wire.events.put_nowait(_audio(b"a" * _FRAME))
    wire.events.put_nowait({"type": "error", "error": {"message": "upstream secret detail"}})
    wire.events.put_nowait(_audio(b"z" * _FRAME))

    outputs = [
        item
        async for item in _session(wire, calls, timing).connect(
            *_offer(), _answering(asyncio.Event())
        )
    ]

    assert b"z" * _FRAME not in outputs
    assert outputs[:2] == [b"\x02", b"\x04"]
    assert calls.failed is True and wire.closed


async def test_a_provider_error_during_a_live_bot_call_ends_it_as_failed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    serving = await world.answered(await world.place())
    world.wire.events.put_nowait({"type": "error", "error": {"message": "upstream secret detail"}})

    async with asyncio.timeout(5):
        await serving

    assert world.wire.closed
    assert await world.status() == "failed"
    details = await world.queue.tool_read(world.context, f"sim-{world.context.tool_call.hex}")
    assert details.end_reason == "voice_session_error"
    assert details.completed and "secret" not in json.dumps(
        [turn.text for turn in details.transcript]
    )
    # As .NET aborts the socket, the bridge sends no close frame of its own for a failed call.
    assert not any(message["type"] == "websocket.close" for message in world.phone.sent)


# 6. A root no message started (LocalReach.KindOf and IsUsable).


async def _routine(
    world: World,
    *,
    owner: UUID | None = None,
    approval: str | None = "folder",
    allow_routines: bool = True,
    call_routine: bool = False,
    trigger: str = "schedule",
    linked: bool = True,
) -> None:
    schedule, message = uuid4(), uuid4()
    thread = await world.database.fetchval("SELECT thread_id FROM runs WHERE id=$1", world.run)
    if call_routine:
        await world.database.execute(
            """INSERT INTO bot_schedules(id,space_id,bot_id,owner_user_id,cron,time_zone,prompt,
                   thread_mode,enabled,trigger,call_key,call_secret_hash)
               VALUES($1,$2,$3,$4,'','UTC','Test','same_thread',true,'call',$5,'\\x00')""",
            schedule,
            world.space,
            world.bot,
            owner or world.user,
            uuid4().hex,
        )
    else:
        await world.database.execute(
            """INSERT INTO bot_schedules(id,space_id,bot_id,owner_user_id,cron,time_zone,prompt,
                   thread_mode,enabled) VALUES($1,$2,$3,$4,'0 9 * * *','UTC','Test','same_thread',true)""",
            schedule,
            world.space,
            world.bot,
            owner or world.user,
        )
    await world.database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,
               parts,schedule_id) VALUES($1,$2,$3,$4,1,'user',$3,'[]',$5)""",
        message,
        world.space,
        world.user,
        thread,
        schedule,
    )
    await world.database.execute(
        "UPDATE runs SET trigger=$1,trigger_message_id=$2 WHERE id=$3",
        trigger,
        message if linked else None,
        world.run,
    )
    await world.database.execute(
        "UPDATE connectors SET allow_routines=$1 WHERE id=$2",
        allow_routines,
        world.identity.connector_id,
    )
    if approval is not None:
        await world.database.execute(
            """INSERT INTO connector_thread_approvals(space_id,connector_id,thread_id,bot_id,
                   audience_user_id,approved_by,scope) VALUES($1,$2,$3,$4,$5,$5,$6)""",
            world.space,
            world.identity.connector_id,
            thread,
            world.bot,
            world.user,
            approval,
        )


async def _another_member(world: World) -> UUID:
    return cast(
        UUID,
        await world.database.fetchval(
            "SELECT user_id FROM memberships WHERE space_id=$1 AND user_id<>$2 LIMIT 1",
            world.space,
            world.user,
        ),
    )


async def test_a_time_routine_of_the_person_may_call_on_a_phone_that_approved_its_bot(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    await _routine(world)

    offer = await world.place()
    assert await world.status() == "queued"
    serving = await world.answered(offer)

    # The person withdraws the folder approval: the next tick ends the call.
    await database.execute(
        "DELETE FROM connector_thread_approvals WHERE connector_id=$1", world.identity.connector_id
    )
    world.ticks.pass_one()
    async with asyncio.timeout(5):
        await serving
    assert world.phone.sent[-1]["code"] == 1008
    assert await world.status() == "failed"


_REFUSED_ROOTS: dict[str, dict[str, object]] = {
    "no folder approval": {"approval": None},
    "only a screen approval": {"approval": "screen"},
    "phone does not let routines use it": {"allow_routines": False},
    "a call routine": {"call_routine": True},
    "an initiative": {"trigger": "initiative"},
    "a schedule run with no routine message": {"linked": False},
}


@pytest.mark.parametrize("case", [*sorted(_REFUSED_ROOTS), "a routine another person owns"])
async def test_an_unattended_root_reaches_the_phone_only_as_dotnet_local_reach_allows(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, case: str
) -> None:
    world = await _world(database, app_pool)
    if case == "a routine another person owns":
        await _routine(world, owner=await _another_member(world))
    else:
        await _routine(world, **cast(dict[str, Any], _REFUSED_ROOTS[case]))

    with pytest.raises(PhoneToolError, match="cannot use the selected phone"):
        await world.place()
    assert not await world.resolver.cellular_reach(world.identity, world.context)


async def test_a_handset_that_stops_taking_audio_ends_the_call_as_failed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cellular, "_SEND_STALL_SECONDS", 0.05)

    class Stalling(Phone):
        async def _send(self, message: Message) -> None:
            if message.get("bytes") == b"s" * _FRAME:
                await asyncio.Event().wait()
            await super()._send(message)

    world = await _world(database, app_pool)
    phone = Stalling(world.phone._token)
    phone.offer(await world.place())
    serving = phone.serve(world.app)
    await phone.until(lambda: b"\x02" in phone.received)
    phone.say(b"\x03")
    await phone.until(lambda: b"\x04" in phone.received)
    world.wire.events.put_nowait(_audio(b"s" * _FRAME))

    async with asyncio.timeout(5):
        await serving
    assert world.wire.closed
    assert await world.status() == "failed"
    details = await world.queue.tool_read(world.context, f"sim-{world.context.tool_call.hex}")
    assert details.end_reason == "handset_send_failed"


async def test_a_call_that_reaches_its_time_limit_is_cancelled_and_recorded_as_failed() -> None:
    # CellularEndpoint: the time limit cancels the call (ending.CancelAfter), the cancellation
    # leaves `failed` true, and Finish records the call as failed, not completed.
    timing, wire, calls = FakeTiming(), Wire(), _Calls(_BOT_REQUEST)
    wire.events.put_nowait(_audio(b"a" * _FRAME))
    plan = replace(_plan(_END_TOOL), max_seconds=0.2)
    outputs = _session(wire, calls, timing, plan).connect(*_offer(), _answering(asyncio.Event()))
    # The voice was heard before the limit, so only the limit can fail this call.
    assert [await anext(outputs) for _ in range(3)] == [b"\x02", b"\x04", b"a" * _FRAME]

    rest = [item async for item in outputs]

    # Cancelled: no goodbye is played and no disconnect is asked of the handset.
    assert rest == []
    assert calls.failed is True and wire.closed
    assert calls.reason == "time_limit"


async def test_automatic_and_pinned_sim_voice(
    tmp_path: Path, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    from drover.policy import DEFAULT
    from drover.voice.relay import CellularRelayServer

    world = await _world(database, app_pool)
    relay = CellularRelayServer(tmp_path / "sim.sock", app_pool, world.queue, policy=DEFAULT)
    assert await relay._choice(world.context, None) == (world.connection, "gemini-live", "Kore")
    assert await relay._choice(world.context, "Puck") == (world.connection, "gemini-live", "Puck")
    selected = {"connection_id": str(world.connection), "model": "gemini-live", "voice": "Aoede"}
    await database.execute(
        "UPDATE spaces SET settings=$1::jsonb WHERE id=$2",
        json.dumps({"voice": {"cellular": selected}}),
        world.space,
    )
    assert await relay._choice(world.context, "Puck") == (world.connection, "gemini-live", "Aoede")
    await database.execute(
        "UPDATE model_connections SET status='failed' WHERE id=$1", world.connection
    )
    with pytest.raises(PhoneToolError, match="no longer available"):
        await relay._choice(world.context, None)


async def test_cellular_deadline_gives_one_warning_and_keeps_audio_flowing() -> None:
    timing = FakeTiming()
    calls = _Calls(_BOT_REQUEST)
    session = _session(Wire(), calls, timing)
    _, offer = _offer()
    standing = await calls.standing(offer)
    assert standing is not None

    async def frames() -> AsyncIterator[bytes]:
        yield b"first"
        timing.advance(45)
        yield b"second"
        yield b"third"

    events = [event async for event in session._observed(offer, standing, frames(), warn_at=40)]
    assert events[0] == b"first" and events[2:] == [b"second", b"third"]
    assert isinstance(events[1], dict) and events[1]["type"] == "guidance"
    assert "say goodbye" in str(events[1]["text"])


async def test_abnormal_phone_disconnect_is_not_a_successful_goodbye(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    world = await _world(database, app_pool)
    serving = await world.answered(await world.place())
    world.phone.inputs.put_nowait({"type": "websocket.disconnect", "code": 1006})
    async with asyncio.timeout(5):
        await serving
    details = await world.queue.tool_read(world.context, f"sim-{world.context.tool_call.hex}")
    assert details.status == "failed" and details.end_reason == "handset_connection_lost"
