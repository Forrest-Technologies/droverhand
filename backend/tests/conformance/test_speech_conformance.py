"""Every Python speech adapter through the one speech suite (speech_suite.py), offline.

Ports CompatibleSpeechConformanceTests.cs and OperatorSpeechConformanceTests.cs: a local HTTP
server answers ``audio/transcriptions``, ``audio/speech`` and ``audio/voices`` as .NET's
ScriptedHandler does, and 404 for anything else (so a server without a voice list is a 404).
"""

from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

pytest.register_assert_rewrite("speech_suite")

from speech_suite import CHECKS, SpeechRig, SpeechUnderTest

from drover.providers import ProviderConfig
from drover.voice.protocols import SpeechRequest
from drover.voice.providers import (
    ConnectionSpeechProvider,
    OperatorSpeechProvider,
    VoiceProviderError,
)

type Answer = Callable[[web.Request], Awaitable[web.StreamResponse]]


class _Provider:
    """The stand-in provider: counts requests and answers each with ``answer``."""

    def __init__(self, answer: Answer) -> None:
        self.count = 0
        self._answer = answer
        self._server: TestServer | None = None

    async def start(self) -> str:
        async def handle(request: web.Request) -> web.StreamResponse:
            await request.read()
            self.count += 1
            return await self._answer(request)

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", handle)
        self._server = TestServer(app, host="127.0.0.1")
        await self._server.start_server()
        return str(self._server.make_url("/v1/"))

    async def close(self) -> None:
        if self._server is not None:
            await self._server.close()


def _normal(transcript: str, audio: bytes, voices: list[str]) -> Answer:
    async def answer(request: web.Request) -> web.StreamResponse:
        if request.path.endswith("/audio/transcriptions"):
            return web.json_response({"text": transcript})
        if request.path.endswith("/audio/speech"):
            # Streamed in pieces with no length, as a non-seekable stream is.
            response = web.StreamResponse()
            response.content_type = "audio/mpeg"
            await response.prepare(request)
            for start in range(0, len(audio), 4096):
                await response.write(audio[start : start + 4096])
            await response.write_eof()
            return response
        if request.path.endswith("/audio/voices") and voices:
            return web.json_response({"voices": [{"id": item, "name": item} for item in voices]})
        return web.Response(status=404)

    return answer


def _failing(status: int, provider_text: str) -> Answer:
    async def answer(request: web.Request) -> web.StreamResponse:
        del request
        return web.Response(
            status=status,
            body=json.dumps({"error": {"message": provider_text}}),
            content_type="application/json",
        )

    return answer


class _Rig(SpeechRig):
    def __init__(self, make: Callable[[str, str], SpeechUnderTest]) -> None:
        self._make = make
        self._providers: list[_Provider] = []
        self._adapters: list[SpeechUnderTest] = []

    async def _subject(self, answer: Answer) -> SpeechUnderTest:
        provider = _Provider(answer)
        self._providers.append(provider)
        address = await provider.start()
        subject = self._make(address, secrets.token_urlsafe(24))
        subject = SpeechUnderTest(
            subject.provider, subject.api_key, subject.model, lambda: provider.count
        )
        self._adapters.append(subject)
        return subject

    async def start(self, transcript: str, audio: bytes, voices: list[str]) -> SpeechUnderTest:
        return await self._subject(_normal(transcript, audio, voices))

    async def start_failing(self, status: int, provider_text: str) -> SpeechUnderTest:
        return await self._subject(_failing(status, provider_text))

    async def close(self) -> None:
        for subject in self._adapters:
            await subject.provider.close()
        for provider in self._providers:
            await provider.close()


def _compatible(address: str, key: str) -> SpeechUnderTest:
    config = ProviderConfig(
        "openai_compatible", "speech-model", address, key, allow_private_network=True
    )
    return SpeechUnderTest(ConnectionSpeechProvider(config), key, "speech-model", lambda: 0)


def _operator(address: str, key: str) -> SpeechUnderTest:
    """The server's own speech service is the same protocol on a client of its own. It is sent
    no key (the operator's configuration has none), so the key only proves none leaks."""
    provider = OperatorSpeechProvider(address, "speech-model", "af_heart", address, "speech-model")
    return SpeechUnderTest(provider, key, "speech-model", lambda: 0)


ADAPTERS: dict[str, Callable[[str, str], SpeechUnderTest]] = {
    "compatible": _compatible,
    "operator": _operator,
}


@pytest.fixture
async def rig(request: pytest.FixtureRequest) -> AsyncIterator[_Rig]:
    made = _Rig(ADAPTERS[request.param])
    try:
        yield made
    finally:
        await made.close()


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("rig", list(ADAPTERS), indirect=True)
async def test_passes_the_speech_suite(rig: _Rig, check: str) -> None:
    await CHECKS[check](rig)


@pytest.mark.parametrize("rig", list(ADAPTERS), indirect=True)
@pytest.mark.parametrize(
    ("detail", "status", "kind"),
    [
        ({"type": "insufficient_quota", "code": None}, 402, "out_of_credit"),
        ({"code": "insufficient_quota"}, 402, "out_of_credit"),
        ({"code": "rate_limit_exceeded"}, 429, "retry_later"),
        ({}, 429, "retry_later"),
    ],
)
async def test_speech_distinguishes_exhausted_credit_from_throttling(
    rig: _Rig, detail: dict[str, str | None], status: int, kind: str
) -> None:
    private = secrets.token_urlsafe(24)

    async def refuse(request: web.Request) -> web.Response:
        del request
        return web.json_response({"error": {**detail, "message": private}}, status=429)

    subject = await rig._subject(refuse)
    sample = SpeechRequest(subject.model, "alloy", "pcm", "This is how I sound.")
    with pytest.raises(VoiceProviderError) as spoken:
        await anext(subject.provider.speak(sample))
    with pytest.raises(VoiceProviderError) as recorded:
        await subject.provider.transcribe(b"audio", "audio/wav", subject.model)
    with pytest.raises(VoiceProviderError) as listed:
        await subject.provider.voices(subject.model)
    for failure in (spoken.value, recorded.value, listed.value):
        assert failure.status == status
        assert failure.failure == kind
        assert private not in str(failure)
    assert subject.request_count() == 3
