"""Turn texts into vectors through a provider that offers it."""

import json
import math
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace

import aiohttp

from drover.providers import OPENAI_ADDRESS, ProviderConfig
from drover.providers.failures import (
    Retries,
    compatible_failure,
    compatible_retry_after,
    compatible_rule,
    from_limit,
    from_malformed,
    from_refusal,
    respond,
    transport_failure,
)
from drover.providers.resilience import breaker_for
from drover.providers.transport import SecureTransport


@dataclass(frozen=True, slots=True)
class EmbeddingRequest:
    inputs: tuple[str, ...]
    max_response_bytes: int
    dimensions: int | None = None


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    """``vectors[i]`` belongs to ``inputs[i]``, and every vector is ``dimensions`` long."""

    vectors: tuple[tuple[float, ...], ...]
    dimensions: int
    input_tokens: int | None


# What an adapter offers. A failure is a ProviderFailure, as for chat.
type Embed = Callable[[ProviderConfig, EmbeddingRequest, Retries], Awaitable[EmbeddingResult]]


async def embed_compatible(
    config: ProviderConfig, request: EmbeddingRequest, retries: Retries
) -> EmbeddingResult:
    """The compatible wire: POST {base}/embeddings."""
    if not request.inputs:
        raise from_refusal("Give at least one text to turn into a vector.")
    if not config.base_url:
        raise from_refusal("This connection has no address.")
    body: dict[str, object] = {
        "model": config.model,
        "input": list(request.inputs),
        "encoding_format": "float",
    }
    if request.dimensions is not None:
        body["dimensions"] = request.dimensions
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    raw = bytearray()
    try:
        async with (
            SecureTransport(
                config.base_url, allow_private_network=config.allow_private_network
            ) as transport,
            respond(
                transport,
                "POST",
                "/embeddings",
                headers=headers,
                body=body,
                describe=lambda status, answer, found: compatible_failure(
                    status, answer, found, compatible_retry_after(found)
                ),
                rule=compatible_rule(),
                retries=retries,
                malformed=False,
                # A breaker of its own: failing to index in the background never pauses chat.
                breaker=breaker_for(
                    "openai-compatible-embeddings", transport.url("/"), time.monotonic
                ),
            ) as response,
        ):
            async for chunk in response.content.iter_chunked(64 * 1024):
                if len(raw) + len(chunk) > request.max_response_bytes:
                    raise from_limit("answer")
                raw.extend(chunk)
    except (aiohttp.ClientError, OSError, ValueError) as error:
        raise transport_failure(error, malformed=False) from None
    try:
        answer = json.loads(raw)
    except (ValueError, RecursionError):
        raise from_malformed() from None
    return _result(answer, len(request.inputs), request.dimensions)


async def embed_openai(
    config: ProviderConfig, request: EmbeddingRequest, retries: Retries
) -> EmbeddingResult:
    """OpenAI's own address, which serves the compatible wire. Without a key no text is sent."""
    if not config.api_key:
        raise from_refusal("This connection has no API key.")
    fixed = replace(config, base_url=OPENAI_ADDRESS, allow_private_network=False)
    return await embed_compatible(fixed, request, retries)


EMBEDDERS: Mapping[str, Embed] = {
    "openai": embed_openai,
    "openai_compatible": embed_compatible,
}
NO_EMBEDDER = (
    "This kind of connection cannot make embeddings. Use an OpenAI connection or a compatible "
    "endpoint."
)


def _result(answer: object, inputs: int, requested: int | None) -> EmbeddingResult:
    data = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(answer, dict) or not isinstance(data, list) or len(data) != inputs:
        raise from_malformed()
    placed: dict[int, tuple[float, ...]] = {}
    for position, item in enumerate(data):
        if not isinstance(item, dict):
            raise from_malformed()
        index = item.get("index", position)
        if type(index) is not int or not 0 <= index < inputs or index in placed:
            raise from_malformed()
        placed[index] = _vector(item.get("embedding"))
    vectors = tuple(placed[index] for index in range(inputs))
    dimensions = len(vectors[0])
    if any(len(vector) != dimensions for vector in vectors) or requested not in (None, dimensions):
        raise from_malformed()
    usage = answer.get("usage")
    tokens = usage.get("prompt_tokens") if isinstance(usage, dict) else None
    return EmbeddingResult(
        vectors, dimensions, tokens if type(tokens) is int and tokens >= 0 else None
    )


def _vector(values: object) -> tuple[float, ...]:
    if not isinstance(values, list) or not values:
        raise from_malformed()
    if any(type(value) not in (float, int) for value in values):
        raise from_malformed()
    vector = tuple(map(float, values))
    if not all(map(math.isfinite, vector)):
        raise from_malformed()
    return vector
