from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from typing import cast

import pytest

from drover.voice import service as voice_service
from drover.voice.protocols import SpeechProvider, SpeechRequest, VoiceOption
from drover.voice.providers import VoiceProviderError
from drover.voice.service import (
    Candidate,
    _piece_units,
    _speech_audio,
    _speech_format,
    _split_speech,
)


class SpeechAnswers:
    def __init__(self, answers: tuple[bytes, ...], *, fragment: int = 65_536) -> None:
        self.answers = answers
        self.fragment = fragment
        self.requests: list[SpeechRequest] = []

    async def voices(self, model: str) -> tuple[VoiceOption, ...]:
        del model
        return ()

    async def transcribe(self, audio: bytes, media_type: str, model: str) -> str:
        del audio, media_type, model
        raise AssertionError("not used")

    async def speak(self, request: SpeechRequest) -> AsyncGenerator[bytes]:
        self.requests.append(request)
        answer = self.answers[len(self.requests) - 1]
        for offset in range(0, len(answer), self.fragment):
            yield answer[offset : offset + self.fragment]

    async def live_sample(self, model: str, voice: str | None) -> bytes:
        del model, voice
        raise AssertionError("not used")

    async def close(self) -> None:
        return None


class BlockingSpeech(SpeechAnswers):
    def __init__(self) -> None:
        super().__init__(())
        self.waiting = asyncio.Event()
        self.closed = asyncio.Event()

    async def speak(self, request: SpeechRequest) -> AsyncGenerator[bytes]:
        self.requests.append(request)
        try:
            yield b"first"
            self.waiting.set()
            await asyncio.Event().wait()
        finally:
            self.closed.set()


def _candidate(*, kind: str = "openai_compatible", address: str | None = None) -> Candidate:
    return Candidate(None, "Speech", kind, "tts", address, True, "ready", "voice")


def _wav(samples: bytes, *, rate: int = 24_000) -> bytes:
    header = bytearray(44)
    header[:4] = b"RIFF"
    header[4:8] = (36 + len(samples)).to_bytes(4, "little")
    header[8:16] = b"WAVEfmt "
    header[16:20] = (16).to_bytes(4, "little")
    header[20:22] = (1).to_bytes(2, "little")
    header[22:24] = (1).to_bytes(2, "little")
    header[24:28] = rate.to_bytes(4, "little")
    header[28:32] = (rate * 2).to_bytes(4, "little")
    header[32:34] = (2).to_bytes(2, "little")
    header[34:36] = (16).to_bytes(2, "little")
    header[36:40] = b"data"
    header[40:44] = len(samples).to_bytes(4, "little")
    return bytes(header) + samples


def test_speech_split_matches_legacy_sentence_space_and_utf16_boundaries() -> None:
    assert _split_speech("  Hello there.  ", 200) == ("Hello there.",)
    assert _split_speech("   ", 200) == ()
    assert _split_speech("One two three. Four five six! Seven eight nine? Ten.", 32) == (
        "One two three. Four five six!",
        "Seven eight nine? Ten.",
    )
    assert _split_speech("It costs 3.50 at example.org today and more later on", 30) == (
        "It costs 3.50 at example.org",
        "today and more later on",
    )
    pieces = _split_speech(f"{'a' * 9}😀{'b' * 9}", 10)
    assert "".join(pieces) == f"{'a' * 9}😀{'b' * 9}"
    assert all(len(piece.encode("utf-16-le")) // 2 <= 10 for piece in pieces)


def test_provider_host_selects_piece_limit_and_playable_multi_piece_format() -> None:
    groq = _candidate(address="https://API.GROQ.COM/openai/v1")
    openai = _candidate(kind="openai")
    other = _candidate(address="https://speech.example.test/v1")

    assert _piece_units(groq) == 200
    assert _piece_units(other) == 4_000
    assert _speech_format("opus", groq, 3) == "wav"
    assert _speech_format("wav", openai, 2) == "pcm"
    assert _speech_format("pcm", openai, 2) == "pcm"
    assert _speech_format("wav", other, 2) == "mp3"
    assert _speech_format("opus", other, 1) == "opus"


async def test_multi_piece_wav_is_validated_joined_and_requested_in_order() -> None:
    provider = SpeechAnswers((_wav(b"1234"), _wav(b"56"), _wav(b"789")), fragment=7)
    stream = _speech_audio(
        cast(SpeechProvider, provider),
        "tts",
        "heart",
        "wav",
        ("one", "two", "three"),
    )

    joined = b"".join([chunk async for chunk in stream])

    assert joined[:4] == b"RIFF"
    assert joined[4:8] == b"\xff\xff\xff\xff"
    assert joined[36:40] == b"data"
    assert joined[40:44] == b"\xff\xff\xff\xff"
    assert joined[44:] == b"123456789"
    assert [(item.text, item.format) for item in provider.requests] == [
        ("one", "wav"),
        ("two", "wav"),
        ("three", "wav"),
    ]


@pytest.mark.parametrize(
    "answers,match",
    [
        ((_wav(b"12"), b"RIFF"), "invalid WAV"),
        ((_wav(b"12"), _wav(b"34", rate=16_000)), "changed WAV format"),
        ((_wav(b"12"), _wav(b"34")[:-1]), "invalid WAV"),
    ],
)
async def test_multi_piece_wav_rejects_truncated_or_incompatible_answers(
    answers: tuple[bytes, bytes], match: str
) -> None:
    provider = SpeechAnswers(answers, fragment=5)

    with pytest.raises(VoiceProviderError, match=match):
        _ = [
            chunk
            async for chunk in _speech_audio(
                cast(SpeechProvider, provider), "tts", "heart", "wav", ("one", "two")
            )
        ]


async def test_speech_aggregate_limit_covers_all_pieces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(voice_service, "_MAX_SPEECH_BYTES", 6)
    provider = SpeechAnswers((b"1234", b"567"))

    with pytest.raises(VoiceProviderError, match="too much audio"):
        _ = [
            chunk
            async for chunk in _speech_audio(
                cast(SpeechProvider, provider), "tts", "heart", "mp3", ("one", "two")
            )
        ]


async def test_cancellation_closes_the_active_provider_stream() -> None:
    provider = BlockingSpeech()
    stream = _speech_audio(cast(SpeechProvider, provider), "tts", "heart", "mp3", ("one", "two"))
    assert await anext(stream) == b"first"
    pending: asyncio.Future[bytes] = asyncio.ensure_future(anext(stream))
    await provider.waiting.wait()

    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending

    await asyncio.wait_for(provider.closed.wait(), timeout=1)
    await stream.aclose()
