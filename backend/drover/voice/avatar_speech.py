"""What a live face has been given to say, and where in it each picture belongs.

The face has to say exactly what the person hears, when they hear it. Speech the client drops after
an interruption is not sent. When the bot has been quiet for longer than everything already sent
takes to say, whatever the face still holds is stale and is cleared before the next words.

A face takes a moment to start saying what it is given. A provider that says when its face is
talking gives each picture its place from that: the place advances with the picture clock only while
the face talks. A provider that does not say is taken to start at the first picture after the speech
was sent.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

# The call's voice is mono PCM16 at 24 kHz.
CALL_BYTES_PER_MS = 48
_RTP_TICKS_PER_MS = 90
_MAX_PENDING_ANSWERS = 64
_MAX_BURSTS = 64
_MAX_QUEUED = 400
# About 190 ms at 24 kHz, the size the providers suggest for one message.
MOST_BYTES_PER_MESSAGE = 9000
# How late a face may still be finishing speech before what it holds is treated as stale.
_STALE_AFTER = 0.75
# How long a face that says when it talks may take to start, before it is taken not to say.
_TALKING_REPORT_TIMEOUT = 2.0
# Speech sent this recently may not have reached a face that has just gone quiet.
_SPEECH_IN_FLIGHT = 0.25
# How far the measured place may be from where a run of speech began and still be that start.
_BURST_TOLERANCE_MS = 250


@dataclass(frozen=True, slots=True)
class SpeechPosition:
    answer: int
    milliseconds: int


@dataclass(slots=True)
class _Segment:
    answer: int
    answer_offset: int
    start: int
    end: int


def _signed(ticks: int) -> int:
    ticks &= 0xFFFFFFFF
    return ticks - (1 << 32) if ticks & 0x80000000 else ticks


def _clamp(value: int, low: int, high: int) -> int:
    return min(max(value, low), high)


class AvatarSpeech:
    """One face's queue of speech. Every method is synchronous and runs on the call's event loop."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        wake: Callable[[], None] = lambda: None,
    ) -> None:
        self._clock = clock
        self._wake = wake
        self._sound: deque[bytes] = deque()
        self.streaming = False
        self.closed = False
        # Mirrors the client: after an interruption it drops the rest of the answer.
        self._dropping = False
        # Whether the face may still hold speech that a clear has not removed.
        self._holding = False
        # When the person finishes hearing everything sent so far.
        self._heard_until = 0.0
        self._segments: deque[_Segment] = deque()
        self._latest: _Segment | None = None
        self._first_speech_picture: int | None = None
        # How far into the speech sent since the last clear the pictures are.
        self._last_picture_ms = 0
        # The same on the picture clock, so that many short steps do not round away.
        self._said_ticks = 0
        self._last_talking_picture: int | None = None
        self._said: SpeechPosition | None = None
        # Where each run of speech sent after a pause began.
        self._bursts: deque[int] = deque()
        self._unsaid_sent_at: float | None = None
        self._last_speech_sent_at = 0.0
        # A face that reports talking but never did is timed like one that does not report.
        self._talking_unreported = False
        self._pending_clears = 0

    # The call's side

    def speak(self, pcm: bytes, answer: int = 0, answer_byte_offset: int = 0) -> None:
        if not pcm or not self.streaming or self._dropping:
            return
        now = self._clock()
        if self._holding and now > self._heard_until + _STALE_AFTER:
            # Everything sent before was due long ago. What the face still holds would play late.
            self._add(b"")
        if answer > 0 and now > self._heard_until and len(self._bursts) < _MAX_BURSTS:
            # Nothing is waiting to be said, so the face may have gone quiet and start from here.
            self._bursts.append(self._latest.end if self._latest else 0)
        if answer > 0 and not self._remember(answer, answer_byte_offset, len(pcm)):
            self._close()
            return
        self._heard_until = max(now, self._heard_until) + len(pcm) / CALL_BYTES_PER_MS / 1000
        self._holding = True
        self._add(pcm)

    def interrupt(self, *, more: bool = True) -> None:
        """The person talked over the bot: the face stops. When ``more`` of the answer is still to
        come it is dropped; after a whole answer, what comes next is the next one."""
        if self.streaming:
            self._dropping = more
            self._add(b"")

    @property
    def unheard(self) -> bool:
        """Whether some of the speech sent so far is still to be heard."""
        return self._holding and self._clock() < self._heard_until

    def resume(self) -> bool:
        """A new exchange began, so the bot's speech is heard again, as it is on the client."""
        was, self._dropping = self._dropping, False
        return was

    # The sender's side

    def take(self) -> bytes | None:
        """The next message for the face: speech, ``b""`` for a clear, or None when none waits."""
        if not self._sound:
            return None
        first = self._sound.popleft()
        if not first or len(first) >= MOST_BYTES_PER_MESSAGE:
            return first
        # Speech already waiting goes in one message: each small one costs the provider a round.
        parts, size = [first], len(first)
        while size < MOST_BYTES_PER_MESSAGE and self._sound and self._sound[0]:
            parts.append(self._sound.popleft())
            size += len(parts[-1])
        return b"".join(parts)

    def sending(self) -> None:
        self._last_speech_sent_at = self._clock()
        if (
            self._latest
            and self._last_picture_ms < self._latest.end
            and self._unsaid_sent_at is None
        ):
            self._unsaid_sent_at = self._last_speech_sent_at

    def cleared(self) -> None:
        self._pending_clears -= 1

    # The pictures' side

    def place(
        self, rtp_timestamp: int | None, speaking: bool | None
    ) -> tuple[bool, SpeechPosition | None]:
        """Whether a picture may be shown, and its place in the call's speech when it has one."""
        if self._pending_clears > 0:
            return False, None
        if rtp_timestamp is None or self._dropping:
            self._last_talking_picture = None
            return True, None
        if speaking is not None and not self._talking_unreported:
            return True, self._talking(rtp_timestamp) if speaking else self._quiet()
        if not self._segments:
            return True, None
        # Presentation timestamps share the provider's picture clock, with an arbitrary start.
        if self._first_speech_picture is None:
            self._first_speech_picture = rtp_timestamp
        elapsed = max(0, _signed(rtp_timestamp - self._first_speech_picture)) // _RTP_TICKS_PER_MS
        elapsed = max(elapsed, self._last_picture_ms)
        self._last_picture_ms = elapsed
        segment = self._current(elapsed)
        return True, SpeechPosition(
            segment.answer,
            segment.answer_offset + _clamp(elapsed, segment.start, segment.end) - segment.start,
        )

    # Private

    def _close(self) -> None:
        # A face that falls behind would show the wrong words. It drains and closes.
        self.closed = True
        self._wake()

    def _add(self, pcm: bytes) -> None:
        if not pcm:
            self._holding = False
            self._forget_speech()
            self._heard_until = self._clock()
        if self.closed or len(self._sound) >= _MAX_QUEUED:
            self._close()
            return
        self._sound.append(pcm)
        if not pcm:
            self._pending_clears += 1
        self._wake()

    def _forget_speech(self) -> None:
        self._segments.clear()
        self._latest = None
        self._first_speech_picture = None
        self._last_picture_ms = 0
        self._said_ticks = 0
        self._last_talking_picture = None
        self._said = None
        self._bursts.clear()
        self._unsaid_sent_at = None

    def _remember(self, answer: int, answer_byte_offset: int, size: int) -> bool:
        # Answers already queued share one picture clock until speech is cleared.
        speech = self._latest
        if speech is None or speech.answer != answer:
            if len(self._segments) >= _MAX_PENDING_ANSWERS:
                return False
            start = max(speech.end if speech else 0, self._last_picture_ms)
            speech = _Segment(answer, answer_byte_offset // CALL_BYTES_PER_MS, start, start)
            self._latest = speech
            self._segments.append(speech)
        speech.end = (
            speech.start + (answer_byte_offset + size) // CALL_BYTES_PER_MS - speech.answer_offset
        )
        return True

    def _current(self, elapsed: int) -> _Segment:
        while len(self._segments) > 1 and elapsed >= self._segments[0].end:
            self._segments.popleft()
        return self._segments[0]

    def _talking(self, picture: int) -> SpeechPosition | None:
        newest = self._latest
        if newest is None:
            # The silence that starts a session, or cleared speech: nothing the call's voice says.
            self._last_talking_picture = None
            return self._said
        if self._last_talking_picture is not None:
            self._said_ticks += max(0, _signed(picture - self._last_talking_picture))
        else:
            self._said_ticks = (
                self._start_of_talking(self._said_ticks // _RTP_TICKS_PER_MS) * _RTP_TICKS_PER_MS
            )
        self._last_talking_picture = picture
        self._unsaid_sent_at = None
        # A face cannot have said more than it was given, however late it says it stopped.
        self._said_ticks = min(self._said_ticks, newest.end * _RTP_TICKS_PER_MS)
        return self._place_in_speech()

    def _quiet(self) -> SpeechPosition | None:
        newest = self._latest
        stopped = self._last_talking_picture is not None
        self._last_talking_picture = None
        if newest is None:
            return self._said
        now = self._clock()
        if stopped and now - self._last_speech_sent_at >= _SPEECH_IN_FLIGHT:
            # It stopped because it has said all it was given, whatever the picture clock made of it.
            self._said_ticks = newest.end * _RTP_TICKS_PER_MS
            self._unsaid_sent_at = None
            return self._place_in_speech()
        if self._last_picture_ms >= newest.end:
            return self._said
        if (
            self._unsaid_sent_at is not None
            and now - self._unsaid_sent_at >= _TALKING_REPORT_TIMEOUT
        ):
            # It never said when it started, so its pictures are timed from when speech was sent.
            self._talking_unreported = True
            self._forget_speech()
        # Speech is waiting to be said. This picture belongs to none of it.
        return None

    def _place_in_speech(self) -> SpeechPosition:
        self._last_picture_ms = self._said_ticks // _RTP_TICKS_PER_MS
        segment = self._current(self._last_picture_ms)
        self._said = SpeechPosition(
            segment.answer,
            segment.answer_offset
            + _clamp(self._last_picture_ms, segment.start, segment.end)
            - segment.start,
        )
        return self._said

    def _start_of_talking(self, said_ms: int) -> int:
        # A face that was quiet starts with speech sent after a pause. When what it has said so far
        # is close to where such speech began, that is where it is.
        while self._bursts and self._bursts[0] < said_ms - _BURST_TOLERANCE_MS:
            self._bursts.popleft()
        if self._bursts and self._bursts[0] <= said_ms + _BURST_TOLERANCE_MS:
            return self._bursts.popleft()
        return said_ms
