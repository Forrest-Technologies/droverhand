"""What every image adapter must do, ported from
tests/Drover.Adapters.Conformance/Images/ImageGeneratorConformance.cs.

The shared wire and result contract: one bounded PNG for one request, and the reference picture
sent exactly when the model keeps one. An adapter joins by giving a rig that serves one recorded
answer and records what reached it.

Differences from the .NET protocol, so a reader can map one to the other:

- ``IModelImageGenerator.Generate`` is ``drover.providers.images.generate(config, prompt,
  transparent, limit, size=)``; ``ModelImageRequest.MaxBytes`` is ``limit`` and the connection,
  key and model are the ``ProviderConfig``.
- ``generate`` answers the picture's bytes, not ``ModelImageResult``. The suite checks the bytes;
  ``MediaType``, ``Model`` and ``Usage`` have nothing to be checked against, so those three
  assertions of ``Generates_one_bounded_png_and_reports_usage`` are not here. Porting them needs
  ``generate`` to answer them.
- ``generate`` takes no reference picture, so no Python adapter keeps one (the claim
  ``KeepsReference`` is false for every model) and ``Sends_the_reference_picture_exactly_when_the_
  model_keeps_one`` holds each adapter to the plain generation request, as .NET does for a model
  that keeps none. .NET's OpenAI adapter keeps one for ``gpt-image-*`` (the editing route); that
  needs a reference parameter on ``generate``.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any

from conformance_http import Sent

from drover.providers import ProviderConfig
from drover.providers.images import generate

PNG_SIGNATURE = bytes([137, 80, 78, 71, 13, 10, 26, 10])


@dataclass(frozen=True, slots=True)
class ImageRequest:
    """ModelImageRequest without the reference picture (see the module's docstring)."""

    prompt: str
    model: str
    size: str
    max_bytes: int


type WireCheck = Callable[[Sent, ImageRequest], None]


def assert_generation_request(sent: Sent, request: ImageRequest) -> None:
    """AssertGenerationRequest: the compatible images wire."""
    body: dict[str, Any] = json.loads(sent.body)
    assert sent.method == "POST"
    assert sent.path.endswith("/images/generations")
    assert body["prompt"] == request.prompt
    assert body["model"] == request.model
    assert body["size"] == request.size
    assert body["n"] == 1
    assert body["output_format"] == "png"
    assert "response_format" not in body


@dataclass(frozen=True, slots=True)
class ImageUnderTest:
    """ImageGeneratorUnderTest: the connection (key and model in it), the requests that reached
    the recorded server, whether the model keeps a reference picture, and how the adapter's wire
    carries a generation request (AssertGenerationRequest, overridden by an adapter)."""

    config: ProviderConfig
    sent: Callable[[], Sequence[Sent]]
    keeps_reference: Callable[[str], bool]
    generation_request: WireCheck = assert_generation_request

    @property
    def model(self) -> str:
        return self.config.model

    async def generate(self, request: ImageRequest, *, transparent: bool = False) -> bytes:
        config = ProviderConfig(
            self.config.kind,
            request.model,
            self.config.base_url,
            self.config.api_key,
            self.config.allow_private_network,
        )
        return await generate(
            config, request.prompt, transparent, request.max_bytes, size=request.size
        )

    def posted(self) -> Sent:
        posts = [sent for sent in self.sent() if sent.method == "POST"]
        assert len(posts) == 1, posts
        return posts[0]


type Rig = Callable[[], AbstractAsyncContextManager[ImageUnderTest]]


async def generates_one_bounded_png(rig: Rig) -> None:
    async with rig() as subject:
        request = ImageRequest(
            "A red square on a plain background.", subject.model, "1024x1024", 1024 * 1024
        )

        result = await subject.generate(request)

        assert result[:8] == PNG_SIGNATURE
        subject.generation_request(subject.posted(), request)


async def sends_the_reference_picture_exactly_when_the_model_keeps_one(rig: Rig) -> None:
    async with rig() as subject:
        request = ImageRequest(
            "The same character, smiling.", subject.model, "1024x1024", 1024 * 1024
        )
        # No Python adapter takes a reference picture: one that claimed to keep one could not
        # be asked to send it.
        assert not subject.keeps_reference(subject.model)

        result = await subject.generate(request)

        assert result[:8] == PNG_SIGNATURE
        subject.generation_request(subject.posted(), request)


CHECKS: dict[str, Callable[[Rig], Awaitable[None]]] = {
    "Generates_one_bounded_png_and_reports_usage": generates_one_bounded_png,
    "Sends_the_reference_picture_exactly_when_the_model_keeps_one": (
        sends_the_reference_picture_exactly_when_the_model_keeps_one
    ),
}
