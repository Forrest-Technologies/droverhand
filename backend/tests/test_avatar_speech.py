"""What the call says reaches the face in step, and each picture gets its place in that speech."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Self

import pytest

from drover.voice import video as video_module
from drover.voice.avatar_signaling import AvatarFrame
from drover.voice.avatar_speech import AvatarSpeech, SpeechPosition
from drover.voice.frames import AvatarPcm
from drover.voice.video import Video


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _jpeg(number: int) -> bytes:
    return b"\xff\xd8\xff" + bytes([number])


class ScriptedFace:
    def __init__(self) -> None:
        self.happened: asyncio.Queue[str] = asyncio.Queue()
        self.said: asyncio.Queue[bytes] = asyncio.Queue()
        self.pictures: asyncio.Queue[tuple[AvatarFrame, asyncio.Event]] = asyncio.Queue()
        self.clearing: asyncio.Event | None = None
        self.closed = False

    @asynccontextmanager
    async def open(self) -> AsyncIterator[ScriptedFace]:
        try:
            yield self
        finally:
            self.closed = True

    async def speak(self, pcm: bytes) -> None:
        self.said.put_nowait(pcm)
        self.happened.put_nowait(f"speak {len(pcm)}")

    async def clear(self) -> None:
        self.happened.put_nowait("clear")
        if self.clearing:
            await self.clearing.wait()

    async def video(self) -> AsyncIterator[AvatarFrame]:
        while True:
            frame, shown = await self.pictures.get()
            yield frame
            shown.set()

    async def picture(
        self, number: int, timestamp: int | None, speaking: bool | None = None
    ) -> None:
        shown = asyncio.Event()
        self.pictures.put_nowait((AvatarFrame(_jpeg(number), timestamp, speaking), shown))
        await shown.wait()


class Call:
    """A running face with the pictures the client was sent."""

    def __init__(self, *, acks: bool = False, open_face: object = None) -> None:
        self.clock = Clock()
        self.face = ScriptedFace()
        self.sent: asyncio.Queue[bytes | dict[str, object]] = asyncio.Queue()
        self.video = Video(
            open_face or self.face.open,  # type: ignore[arg-type]
            self.sent.put,
            binary=False,
            acks=acks,
            clock=self.clock,
        )

    async def __aenter__(self) -> Self:
        self.video.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.video.stop()

    @property
    def speech(self) -> AvatarSpeech:
        assert self.video.speech is not None
        return self.video.speech

    async def next(self) -> str:
        return await self.face.happened.get()

    async def shown(self) -> tuple[int, SpeechPosition | None]:
        frame = await self.sent.get()
        assert isinstance(frame, dict) and frame["type"] == "avatar_frame"
        jpeg = base64.b64decode(str(frame["jpeg"]))
        answer, ms = frame.get("avatarAnswer"), frame.get("avatarAudioMs")
        if answer is None:
            assert ms is None
            return jpeg[-1], None
        assert isinstance(answer, int) and isinstance(ms, int)
        return jpeg[-1], SpeechPosition(answer, ms)

    async def placed(
        self,
        number: int,
        timestamp: int | None,
        speaking: bool | None,
        expected: SpeechPosition | None,
    ) -> None:
        await self.face.picture(number, timestamp, speaking)
        assert await self.shown() == (number, expected)


@pytest.fixture(autouse=True)
async def deadline() -> AsyncIterator[None]:
    async with asyncio.timeout(10):
        yield


def test_pcm_conversion_keeps_its_phase_across_call_frames_and_resets_on_an_interrupt() -> None:
    resample = AvatarPcm()
    first = bytes([0, 0, 60, 0])
    second = bytes([120, 0, 180, 0, 240, 0, 44, 1, 104, 1])
    assert resample.from_call(first) == b""
    assert resample.from_call(second) == bytes([20, 0, 100, 0, 200, 0, 24, 1])
    resample.reset()
    assert resample.from_call(first) == b""
    assert resample.from_call(bytes([120, 0])) == bytes([20, 0, 100, 0])


def test_pcm_conversion_keeps_a_sample_split_across_call_frames() -> None:
    resample = AvatarPcm()
    assert resample.from_call(bytes([0, 0, 60])) == b""
    assert resample.from_call(bytes([0, 120, 0, 180, 0, 240, 0, 44, 1, 104, 1])) == bytes(
        [20, 0, 100, 0, 200, 0, 24, 1]
    )


def test_pcm_conversion_is_the_same_however_the_call_splits_its_frames() -> None:
    data = bytes([0, 0, 60, 0, 120, 0, 180, 0, 240, 0, 44, 1, 104, 1])
    whole = bytes([20, 0, 100, 0, 200, 0, 24, 1])
    for first in range(len(data) + 1):
        for second in range(first, len(data) + 1):
            resample = AvatarPcm()
            parts = (data[:first], data[first:second], data[second:])
            assert b"".join(resample.from_call(part) for part in parts) == whole


async def test_speech_during_video_setup_does_not_close_the_avatar_session() -> None:
    connected = asyncio.Event()
    face = ScriptedFace()

    @asynccontextmanager
    async def slow() -> AsyncIterator[ScriptedFace]:
        await connected.wait()
        async with face.open() as opened:
            yield opened

    call = Call(open_face=slow)
    call.face = face
    async with call:
        for _ in range(150):
            call.video.observe(bytes([1, 2, 3, 4, 5, 6]))
        await call.video.command({"type": "interrupt"})
        connected.set()
        assert not any(await face.said.get())
        call.video.observe(bytes([30, 0, 60, 0, 90, 0]))
        assert await face.said.get() == bytes([40, 0, 80, 0])
        assert await call.next() == "speak 3200"
        assert await call.next() == "speak 4"
        await call.video.command({"type": "interrupt"})
        assert await call.next() == "clear"


async def test_speech_the_client_drops_after_an_interruption_is_not_said_by_the_avatar() -> None:
    async with Call() as call:
        assert await call.next() == "speak 3200"
        call.video.observe(bytes(6))
        assert await call.next() == "speak 4"
        assert not await call.video.command({"type": "interrupt"})
        assert await call.next() == "clear"
        call.video.observe(bytes(12))
        call.video.observe({"type": "person_said"})
        call.video.observe(bytes(6))
        assert await call.next() == "speak 4"
        assert call.face.happened.empty()


async def test_the_answer_after_a_finished_one_is_said_even_when_its_end_was_talked_over() -> None:
    async with Call() as call:
        assert await call.next() == "speak 3200"
        call.video.observe(bytes(6))
        call.video.observe({"type": "bot_said"})
        assert await call.next() == "speak 4"
        call.video.observe({"type": "person_started"})
        assert not await call.video.command({"type": "interrupt"})
        assert await call.next() == "clear"
        call.video.observe(bytes(6))
        assert await call.next() == "speak 4"


@pytest.mark.parametrize("said_first", [True, False])
async def test_a_late_interruption_does_not_silence_the_next_answer(said_first: bool) -> None:
    async with Call() as call:
        assert await call.next() == "speak 3200"
        call.video.observe(bytes(6))
        assert await call.next() == "speak 4"
        for kind in (
            ("bot_said", "person_started") if said_first else ("person_started", "bot_said")
        ):
            call.video.observe({"type": kind})
        call.video.observe({"type": "bot_saying"})
        assert not await call.video.command({"type": "interrupt"})
        assert await call.next() == "clear"
        call.video.observe(bytes(6))
        async with asyncio.timeout(5):
            assert await call.next() == "speak 4"


@pytest.mark.parametrize("words", [True, False])
async def test_the_next_answer_does_not_wait_for_a_late_interruption_or_lose_its_start(
    words: bool,
) -> None:
    async with Call() as call:
        assert await call.next() == "speak 3200"
        call.video.observe(bytes(48_000))
        call.video.observe({"type": "bot_said"})
        assert await call.next() == "speak 32000"
        call.video.observe({"type": "person_started"})
        if words:
            call.video.observe({"type": "person_said", "text": "And then?"})
        call.video.observe(bytes(6))
        async with asyncio.timeout(5):
            assert [await call.next(), await call.next()] == ["clear", "speak 4"]
        assert not await call.video.command({"type": "interrupt"})
        call.video.observe(bytes(12))
        async with asyncio.timeout(5):
            assert await call.next() == "speak 8"
        # Talking over that answer as well stops the face again.
        call.video.observe({"type": "person_started"})
        assert not await call.video.command({"type": "interrupt"})
        async with asyncio.timeout(5):
            assert await call.next() == "clear"


async def test_speech_still_held_after_a_quiet_pause_is_cleared_before_the_next_answer() -> None:
    async with Call() as call:
        assert await call.next() == "speak 3200"
        # 100 ms of speech, then more while it is still being heard: one answer, nothing cleared.
        call.speech.speak(bytes(4806))
        assert await call.next() == "speak 3204"
        call.clock.advance(0.05)
        call.speech.speak(bytes(6))
        assert await call.next() == "speak 4"
        # Long after all of it was due, the next answer starts from an empty avatar.
        call.clock.advance(2)
        call.speech.speak(bytes(6))
        assert await call.next() == "clear"
        assert await call.next() == "speak 4"


async def test_pictures_wait_for_the_provider_clear_before_using_the_new_answer_clock() -> None:
    async with Call() as call:
        assert await call.next() == "speak 3200"
        call.face.clearing = asyncio.Event()
        call.speech.interrupt()
        assert await call.next() == "clear"
        call.speech.resume()
        call.speech.speak(bytes(4800), 2)
        await call.face.picture(1, 9000)
        await asyncio.sleep(0.02)
        assert call.sent.empty()

        call.face.clearing.set()
        assert await call.next() == "speak 3200"
        await call.placed(2, 18_000, None, SpeechPosition(2, 0))


async def test_pictures_of_a_face_that_says_when_it_talks_are_placed_from_when_it_starts() -> None:
    async with Call() as call:
        assert await call.next() == "speak 3200"
        # One second of the first answer. The face idles for 400 ms before it starts on it.
        call.speech.speak(bytes(48_000), 1)
        assert await call.next() == "speak 32000"
        await call.placed(1, 0, False, None)
        await call.placed(2, 27_000, False, None)
        await call.placed(3, 36_000, True, SpeechPosition(1, 0))
        await call.placed(4, 45_000, True, SpeechPosition(1, 100))
        await call.placed(5, 81_000, True, SpeechPosition(1, 500))

        # It cannot have said more than it was given, however late it says it stopped.
        await call.placed(6, 135_000, True, SpeechPosition(1, 1000))
        call.clock.advance(1.3)
        await call.placed(7, 144_000, False, SpeechPosition(1, 1000))

        # More of the same answer after a short pause: it starts again where that speech began.
        call.speech.speak(bytes(9_600), 1, 48_000)
        assert await call.next() == "speak 6400"
        await call.placed(8, 153_000, False, None)
        await call.placed(9, 162_000, True, SpeechPosition(1, 1000))
        await call.placed(10, 166_500, True, SpeechPosition(1, 1050))


async def test_a_face_that_stops_early_by_its_picture_clock_has_still_said_all_it_was_given() -> (
    None
):
    async with Call() as call:
        assert await call.next() == "speak 3200"
        call.speech.speak(bytes(4_800), 1)
        assert await call.next() == "speak 3200"
        await call.placed(1, 9_000, True, SpeechPosition(1, 0))
        await call.placed(2, 16_200, True, SpeechPosition(1, 80))

        # Speech sent a moment ago may not have reached it, so a quiet picture now proves nothing.
        await call.placed(3, 18_000, False, None)

        # The next answer follows within the pause that would clear the face, and starts there.
        call.clock.advance(0.4)
        call.speech.speak(bytes(4_800), 2)
        assert await call.next() == "speak 3200"
        await call.placed(4, 54_000, True, SpeechPosition(2, 0))
        await call.placed(5, 58_500, True, SpeechPosition(2, 50))
        call.clock.advance(0.3)
        await call.placed(6, 60_000, False, SpeechPosition(2, 100))


async def test_a_face_that_never_says_it_started_talking_is_placed_from_when_speech_was_sent() -> (
    None
):
    async with Call() as call:
        assert await call.next() == "speak 3200"
        call.speech.speak(bytes(4_800), 1)
        assert await call.next() == "speak 3200"
        await call.placed(1, 0, False, None)

        # Two seconds on it still has not said so. Its word is not waited for again.
        call.clock.advance(2)
        await call.placed(2, 180_000, False, None)
        call.speech.speak(bytes(4_800), 2)
        assert await call.next() == "clear"
        assert await call.next() == "speak 3200"
        await call.placed(3, 189_000, False, SpeechPosition(2, 0))
        await call.placed(4, 193_500, False, SpeechPosition(2, 50))


async def test_speech_pictures_carry_answer_relative_audio_positions() -> None:
    async with Call() as call:
        await call.placed(0, None, None, None)
        call.video.observe(bytes(48_000))
        assert await call.next() == "speak 3200"
        assert await call.next() == "speak 32000"
        await call.placed(1, 90_000, None, SpeechPosition(1, 0))
        await call.placed(2, 99_000, None, SpeechPosition(1, 100))


async def test_queued_answers_keep_their_own_picture_positions() -> None:
    async with Call() as call:
        await call.placed(0, None, None, None)
        call.video.observe(bytes(7_200))
        call.video.observe({"type": "bot_said", "text": ""})
        call.video.observe(bytes(4_800))
        call.video.observe({"type": "bot_saying", "text": "Next answer"})
        await call.placed(1, 90_000, None, SpeechPosition(1, 0))
        await call.placed(2, 99_000, None, SpeechPosition(1, 100))
        await call.placed(3, 108_000, None, SpeechPosition(2, 50))


async def test_barge_in_without_an_interrupt_starts_the_next_answer_with_a_new_picture_clock() -> (
    None
):
    async with Call() as call:
        await call.placed(0, None, None, None)
        call.video.observe({"type": "person_started"})
        call.video.observe(bytes(4_800))
        call.video.observe({"type": "person_said", "text": ""})
        call.video.observe(bytes(4_800))
        call.video.observe({"type": "bot_saying", "text": "Next answer"})
        await call.placed(1, 90_000, None, SpeechPosition(1, 0))
        await call.placed(2, 99_000, None, SpeechPosition(2, 0))


async def test_the_picture_clock_may_wrap_and_a_late_picture_stays_at_the_end_of_the_speech() -> (
    None
):
    async with Call() as call:
        assert await call.next() == "speak 3200"
        call.video.observe(bytes(9_600))
        await call.placed(1, 0xFFFFFF00, None, SpeechPosition(1, 0))
        await call.placed(2, (0xFFFFFF00 + 90 * 50) & 0xFFFFFFFF, None, SpeechPosition(1, 50))
        await call.placed(3, (0xFFFFFF00 + 90 * 900) & 0xFFFFFFFF, None, SpeechPosition(1, 200))
        # A picture stamped before the last one never moves the place back.
        await call.placed(4, 0xFFFFFF00, None, SpeechPosition(1, 200))


async def test_a_client_that_has_not_shown_its_pictures_is_sent_no_more_until_it_says_it_has() -> (
    None
):
    async with Call(acks=True) as call:
        for number in (1, 2, 3):
            await call.placed(number, 0, None, None)
        await call.face.picture(4, 0)
        await call.face.picture(5, 0)
        await asyncio.sleep(0.02)
        assert call.sent.empty()
        # It cannot acknowledge pictures it was never sent.
        assert await call.video.command({"type": "avatar_ack", "frames": 1_000_000})
        assert (await call.shown())[0] == 5
        for number in (6, 7):
            await call.placed(number, 0, None, None)
        await call.face.picture(8, 0)
        await asyncio.sleep(0.02)
        assert call.sent.empty()
        for refused in (-1, 2, "6", True, None):
            assert await call.video.command({"type": "avatar_ack", "frames": refused})
        await asyncio.sleep(0.02)
        assert call.sent.empty()


async def test_a_client_that_sends_no_acknowledgements_gets_every_picture() -> None:
    async with Call() as call:
        for number in range(1, 9):
            await call.placed(number, 0, None, None)


async def test_an_empty_picture_is_not_sent_and_takes_no_place_on_the_way() -> None:
    async with Call(acks=True) as call:
        for number in (1, 2):
            await call.placed(number, 0, None, None)
        shown = asyncio.Event()
        call.face.pictures.put_nowait((AvatarFrame(b"", 0), shown))
        await shown.wait()
        await call.placed(3, 0, None, None)


async def test_a_picture_that_waited_too_long_is_dropped_and_the_next_one_is_sent() -> None:
    held = asyncio.Event()
    async with Call() as call:
        send = call.video.send

        async def slow(frame: bytes | dict[str, object]) -> None:
            await held.wait()
            await send(frame)

        call.video.send = slow
        await call.face.picture(1, 0)
        await call.face.picture(2, 0)
        call.clock.advance(0.3)
        await call.face.picture(3, 0)
        held.set()
        assert (await call.shown())[0] == 1
        assert (await call.shown())[0] == 3
        assert call.sent.empty()


async def test_a_video_stall_falls_back_and_the_next_source_frame_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(video_module, "_STALL_SECONDS", 0.05)
    async with Call() as call:
        await call.placed(1, 0, None, None)
        assert await call.sent.get() == {"type": "avatar_stalled"}
        await call.placed(2, 9_000, None, None)
        assert await call.sent.get() == {"type": "avatar_stalled"}


async def test_a_face_that_shows_no_first_picture_is_unavailable_and_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(video_module, "_FIRST_PICTURE_SECONDS", 0.05)
    async with Call() as call:
        assert await call.sent.get() == {"type": "avatar_unavailable"}
        assert call.face.closed and call.video.speech is None


@pytest.mark.parametrize("failing", ["speak", "clear", "video"])
async def test_a_provider_failure_says_the_avatar_is_unavailable_and_keeps_the_call(
    failing: str,
) -> None:
    async def fail(*_: object) -> None:
        raise ConnectionError("provider detail that must not reach the client")

    async with Call() as call:
        assert await call.next() == "speak 3200"
        await call.placed(1, 0, None, None)
        if failing == "video":
            call.face.pictures.put_nowait((None, asyncio.Event()))  # type: ignore[arg-type]
        else:
            setattr(call.face, failing, fail)
            call.speech.speak(bytes(4_800), 1)
            call.speech.interrupt()
        assert await call.sent.get() == {"type": "avatar_unavailable"}
        assert call.face.closed and call.video.speech is None
        # The call's voice goes on, and the face can be asked for again.
        call.video.observe(bytes(4_800))
        assert not await call.video.command({"type": "hangup"})


async def test_an_avatar_that_falls_behind_the_call_is_closed_instead_of_saying_late_words() -> (
    None
):
    blocked = asyncio.Event()

    async def stuck(_: bytes) -> None:
        await blocked.wait()

    async with Call() as call:
        assert await call.next() == "speak 3200"
        call.face.speak = stuck  # type: ignore[method-assign,assignment]
        for _ in range(402):
            call.speech.speak(bytes(9_000), 1)
        assert call.speech.closed
        blocked.set()
        assert await call.sent.get() == {"type": "avatar_unavailable"}
        assert call.face.closed


def test_more_queued_answers_than_the_face_can_hold_close_it() -> None:
    clock = Clock()
    speech = AvatarSpeech(clock)
    speech.streaming = True
    for answer in range(1, 65):
        speech.speak(bytes(48), answer)
    assert not speech.closed
    speech.speak(bytes(48), 65)
    assert speech.closed


def test_waiting_speech_is_gathered_into_messages_of_about_the_size_providers_suggest() -> None:
    woken: list[None] = []
    speech = AvatarSpeech(Clock(), lambda: woken.append(None))
    speech.speak(bytes(6))
    assert speech.take() is None and not woken
    speech.streaming = True
    for _ in range(4):
        speech.speak(bytes(4_000))
    speech.interrupt()
    speech.speak(bytes(4_000))
    assert speech.resume() and not speech.resume()
    speech.speak(bytes(10_000))
    assert [len(item) for item in iter(speech.take, None)] == [12_000, 4_000, 0, 10_000]
    assert len(woken) == 6


async def test_a_face_connected_ahead_of_its_call_shows_nothing_until_the_call_shows_it() -> None:
    call = Call()
    call.video.connect()
    try:
        # The session is open and holds its opening silence before the call is ready for it.
        assert await call.next() == "speak 3200"
        call.face.pictures.put_nowait((AvatarFrame(_jpeg(1), 0), asyncio.Event()))
        await asyncio.sleep(0.02)
        assert call.sent.empty() and not call.video.ready.is_set()
        # What the call says meanwhile is kept for the face, in order.
        call.video.observe(bytes(4_800))
        call.video.start()
        assert (await call.shown())[0] == 1
        assert call.video.ready.is_set()
        assert await call.next() == "speak 3200"
    finally:
        await call.video.stop()
    assert call.face.closed


async def test_a_face_connected_ahead_of_a_call_that_never_shows_it_is_closed() -> None:
    call = Call()
    call.video.connect()
    assert await call.next() == "speak 3200"
    assert not call.face.closed
    await call.video.stop()
    assert call.face.closed and call.video.speech is None and call.sent.empty()


async def test_a_face_that_fails_ahead_of_its_call_says_so_once_the_call_can_be_told() -> None:
    @asynccontextmanager
    async def refused() -> AsyncIterator[ScriptedFace]:
        raise ConnectionError("provider detail that must not reach the client")
        yield  # pragma: no cover

    call = Call(open_face=refused)
    call.video.connect()
    # The call is not held for a face that will show nothing.
    await call.video.ready.wait()
    await asyncio.sleep(0.02)
    assert call.sent.empty()
    call.video.start()
    assert await call.sent.get() == {"type": "avatar_unavailable"}
    await call.video.stop()


async def test_pictures_give_way_to_sound_that_is_waiting_for_the_socket() -> None:
    async with Call() as call:
        await call.placed(1, 0, None, None)
        call.video.sound_waiting = 1
        # A picture was sent a moment ago and sound is waiting: this one is dropped, not queued.
        await call.face.picture(2, 0)
        await asyncio.sleep(0.02)
        assert call.sent.empty()
        # Sound that keeps waiting still lets a picture through once one is overdue.
        call.clock.advance(0.2)
        await call.placed(3, 0, None, None)
        call.video.sound_waiting = 0
        await call.placed(4, 0, None, None)


async def test_a_face_that_stays_stalled_is_closed_and_the_call_goes_on_with_its_voice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(video_module, "_STALL_SECONDS", 0.05)
    monkeypatch.setattr(video_module, "_GONE_SECONDS", 0.05)
    async with Call() as call:
        assert await call.next() == "speak 3200"
        await call.placed(1, 0, None, None)
        assert await call.sent.get() == {"type": "avatar_stalled"}
        assert await call.sent.get() == {"type": "avatar_unavailable"}
        assert call.face.closed and call.video.speech is None
        call.video.observe(bytes(4_800))
        # The person can ask for the face again.
        assert await call.video.command({"type": "video_on"})
        assert await call.next() == "speak 3200"


async def test_a_link_too_slow_for_its_pictures_gets_fewer_while_sound_is_waiting() -> None:
    async with Call() as call:
        send = call.video.send

        async def slow(frame: bytes | dict[str, object]) -> None:
            # Each picture takes half a second of the socket.
            call.clock.advance(0.5)
            await send(frame)

        call.video.send = slow
        await call.placed(1, 0, None, None)
        call.video.sound_waiting = 1
        # Pictures may take a quarter of the socket's time, so the next is due two seconds on.
        call.clock.advance(1.9)
        await call.face.picture(2, 0)
        await asyncio.sleep(0.02)
        assert call.sent.empty()
        call.clock.advance(0.1)
        await call.placed(3, 0, None, None)
