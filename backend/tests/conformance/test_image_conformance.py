"""Every Python image adapter through the one image suite (image_suite.py), offline.

Ports ImageGeneratorConformanceTests.cs and GeminiImageGeneratorConformanceTests.cs: the compatible
endpoint (the operator's own address) and the Venice adapter are served the recorded answers in
tests/Drover.Adapters.Tests/Fixtures; the OpenAI and Gemini rigs serve the answers those .NET rigs
write inline. The fixed provider addresses (api.openai.com, api.venice.ai and Google's) are answered
by a local server over https (standin_tls.py). A new adapter joins by adding a rig.

Below the suite are the adapters' own checks from the same .NET files. Not ported:
``Discards_invalid_costs_and_token_counts`` (``generate`` reports no usage) and Venice's catalog
pricing tests (the Python adapter reads no catalog before generating).
"""

import base64
import json
import secrets
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Literal

import pytest

pytest.register_assert_rewrite("image_suite")

from conformance_http import Exchange, RecordedServer, Sent, exchange, load
from image_suite import CHECKS, ImageRequest, ImageUnderTest, Rig, WireCheck
from standin_tls import recorded_at

from drover.providers import ProviderConfig, ProviderError, transport
from drover.providers.failures import ProviderFailure

_ONE_PIXEL = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZzB8AAAAASUVORK5CYII="
)
_ANSWER = {"data": [{"b64_json": _ONE_PIXEL}], "usage": {"input_tokens": 12, "output_tokens": 34}}


def _new_key() -> str:
    """TestKeys.Generate: a key made here that no account has."""
    return f"image-test-{secrets.token_hex(16)}"


def _never(_: str) -> bool:
    return False


@asynccontextmanager
async def compatible(
    exchanges: list[Exchange] | None = None,
) -> AsyncIterator[ImageUnderTest]:
    """CompatibleImageGeneratorConformanceTests: the operator's own endpoint, on a private address
    the operator allowed."""
    server = RecordedServer(exchanges or load("openai-compatible", "image_generation"))
    root = (await server.start()).rstrip("/")
    try:
        yield ImageUnderTest(
            ProviderConfig("openai_compatible", "picture-model", root, _new_key(), True),
            lambda: server.sent,
            _never,
        )
    finally:
        await server.close()


@asynccontextmanager
async def _fixed(
    kind: Literal["openai", "venice", "gemini"],
    host: str,
    model: str,
    exchanges: list[Exchange],
    generation_request: WireCheck | None = None,
) -> AsyncIterator[ImageUnderTest]:
    async with recorded_at((host,), exchanges, transport) as server:
        subject = ImageUnderTest(
            ProviderConfig(kind, model, None, _new_key()), lambda: server.sent, _never
        )
        if generation_request is not None:
            subject = ImageUnderTest(
                subject.config, subject.sent, subject.keeps_reference, generation_request
            )
        yield subject


def openai() -> AbstractAsyncContextManager[ImageUnderTest]:
    """OpenAIImageGeneratorConformanceTests: the hand-written answers for both routes."""
    return _fixed(
        "openai",
        "api.openai.com",
        "gpt-image-1",
        [
            exchange({"method": "POST", "path": "/images/generations", "body": _ANSWER}),
            exchange({"method": "POST", "path": "/images/edits", "body": _ANSWER}),
        ],
    )


def venice() -> AbstractAsyncContextManager[ImageUnderTest]:
    return _fixed("venice", "api.venice.ai", "picture-model", load("venice", "image_generation"))


def _gemini_generation_request(sent: Sent, request: ImageRequest) -> None:
    """GeminiImageGeneratorConformanceTests.AssertGenerationRequest."""
    body = json.loads(sent.body)
    assert sent.method == "POST"
    assert sent.path.endswith(f"/models/{request.model}:generateContent")
    assert body["contents"][0]["parts"][0]["text"] == request.prompt
    configuration = body["generationConfig"]
    assert configuration["responseModalities"] == ["TEXT", "IMAGE"]
    assert configuration["imageConfig"]["aspectRatio"] == "1:1"


def gemini() -> AbstractAsyncContextManager[ImageUnderTest]:
    answer = {
        "candidates": [
            {"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": _ONE_PIXEL}}]}}
        ],
        "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 5},
    }
    return _fixed(
        "gemini",
        "generativelanguage.googleapis.com",
        "gemini-2.5-flash-image",
        [exchange({"method": "POST", "path": ":generateContent", "body": answer})],
        _gemini_generation_request,
    )


ADAPTERS: dict[str, Rig] = {
    "openai_compatible": compatible,
    "openai": openai,
    "venice": venice,
    "gemini": gemini,
}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_image_suite(adapter: str, check: str) -> None:
    await CHECKS[check](ADAPTERS[adapter])


async def test_every_adapter_is_asked_exactly_its_claims() -> None:
    """KeepsReference decides how the reference scenario holds an adapter. No Python adapter
    claims it, so each is held to its plain generation request, and every adapter is asked both
    scenarios. Every provider kind images.py serves has a rig."""
    from drover.providers.images import PROVIDERS

    assert set(ADAPTERS) == set(PROVIDERS)
    assert set(CHECKS) == {
        "Generates_one_bounded_png_and_reports_usage",
        "Sends_the_reference_picture_exactly_when_the_model_keeps_one",
    }
    for rig in ADAPTERS.values():
        async with rig() as subject:
            assert not subject.keeps_reference(subject.model)


# CompatibleImageGeneratorConformanceTests: the compatible endpoint's own checks.


def _answering(body: object) -> list[Exchange]:
    return [exchange({"method": "POST", "path": "/images/generations", "body": body})]


async def _refused(subject: ImageUnderTest, request: ImageRequest) -> ProviderFailure:
    with pytest.raises(ProviderError) as raised:
        await subject.generate(request)
    assert isinstance(raised.value, ProviderFailure), repr(raised.value)
    assert raised.value.kind == "rejected"
    return raised.value


async def test_a_compatible_endpoint_never_receives_the_native_background_field() -> None:
    async with compatible() as subject:
        await subject.generate(
            ImageRequest("A red square.", "gpt-image-1.5", "1024x1024", 1024 * 1024),
            transparent=True,
        )

        assert "background" not in json.loads(subject.posted().body)


async def test_refuses_non_png_image_bytes() -> None:
    gif = base64.b64encode(bytes([0x47, 0x49, 0x46, 0x38, 0x39, 0x61])).decode()
    async with compatible(_answering({"data": [{"b64_json": gif}]})) as subject:
        await _refused(subject, ImageRequest("A red square.", "picture-model", "1024x1024", 1024))


async def test_refuses_an_image_larger_than_requested_max_bytes() -> None:
    oversized = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]) + bytes(121)
    encoded = base64.b64encode(oversized).decode()
    async with compatible(_answering({"data": [{"b64_json": encoded}]})) as subject:
        failure = await _refused(
            subject, ImageRequest("A red square.", "picture-model", "1024x1024", 128)
        )

    assert "larger than this server accepts" in str(failure)


@pytest.mark.parametrize(
    "data", [[], [{"b64_json": "AAAA"}, {"b64_json": "BBBB"}]], ids=["none", "two"]
)
async def test_refuses_a_response_that_does_not_hold_exactly_one_image(
    data: list[dict[str, str]],
) -> None:
    async with compatible(_answering({"data": data})) as subject:
        await _refused(subject, ImageRequest("A red square.", "picture-model", "1024x1024", 1024))


async def test_refuses_an_http_response_exceeding_the_wire_cap() -> None:
    max_bytes = 64
    too_long = "A" * (max_bytes * 2 + 4096 + 100)
    async with compatible(_answering({"data": [{"b64_json": too_long}]})) as subject:
        failure = await _refused(
            subject, ImageRequest("A red square.", "picture-model", "1024x1024", max_bytes)
        )

    assert "larger than this server accepts" in str(failure)


# OpenAIImageGeneratorConformanceTests: native transparency.


@pytest.mark.parametrize(
    ("model", "requested", "supported"),
    [
        ("gpt-image-1", True, True),
        ("GpT-ImAgE-1", True, True),
        ("GPT-IMAGE-1.5", True, True),
        ("gpt-image-1-mini", True, True),
        ("gpt-image-1.5", True, True),
        ("gpt-image-1.5", False, True),
        ("gpt-image-2.5-sunburst", True, True),
        ("gpt-image-2.5-flare-2026-09-08", True, True),
        ("gpt-image-2", True, False),
        ("gpt-image-unknown", True, False),
        ("dall-e-3", True, False),
    ],
)
async def test_native_transparency_is_sent_only_when_requested_and_supported(
    model: str, requested: bool, supported: bool
) -> None:
    async with openai() as subject:
        await subject.generate(
            ImageRequest("A red square.", model, "1024x1024", 1024 * 1024), transparent=requested
        )

        sent = json.loads(subject.posted().body)
        assert ("background" in sent) == (requested and supported)
        if requested and supported:
            assert sent["background"] == "transparent"
            assert sent["output_format"] == "png"
