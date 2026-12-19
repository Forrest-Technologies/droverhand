"""Generate one bounded inline image without following provider-supplied URLs."""

import base64
import json
from urllib.parse import quote

import aiohttp

from drover.providers import ProviderConfig, ProviderError
from drover.providers.failures import (
    ProviderFailure,
    from_limit,
    from_malformed,
    from_refusal,
    from_status,
    transport_failure,
)
from drover.providers.transport import SecureTransport

PROVIDERS = {
    "venice": "Venice",
    "openai": "OpenAI",
    "gemini": "Google Gemini",
    "openai_compatible": "Compatible endpoint",
}
_FIXED = {
    "openai": "https://api.openai.com/v1",
    "venice": "https://api.venice.ai/api/v1",
    "gemini": "https://generativelanguage.googleapis.com",
}
_PNG = b"\x89PNG\r\n\x1a\n"
# OpenAIProvider.SupportsTransparentBackground: the models whose own background can be left clear.
_TRANSPARENT = frozenset(
    {
        "gpt-image-1",
        "gpt-image-1-mini",
        "gpt-image-1.5",
        "gpt-image-2.5-sunburst",
        "gpt-image-2.5-sunburst-2026-09-08",
        "gpt-image-2.5-flare",
        "gpt-image-2.5-flare-2026-09-08",
    }
)
_NOT_ONE = "The provider did not return one picture. Try another description."


def _inline(value: object, gemini: bool) -> str:
    """The one picture of the answer, base64 (ProtocolImageGenerator.Read, GeminiImageGenerator.Read):
    exactly one, and for Gemini exactly one that is not a thought, in a picture format."""
    if not isinstance(value, dict):
        raise from_malformed()
    if gemini:
        candidates = value["candidates"]
        if len(candidates) != 1:
            raise from_refusal(_NOT_ONE)
        images = [
            part["inlineData"]
            for part in candidates[0]["content"]["parts"]
            if "inlineData" in part and part.get("thought") is not True
        ]
        if len(images) != 1:
            raise from_refusal(_NOT_ONE)
        if images[0]["mimeType"] not in ("image/png", "image/jpeg", "image/webp"):
            raise from_malformed()
        encoded = images[0]["data"]
    else:
        data = value["data"]
        if not isinstance(data, list) or len(data) != 1:
            raise from_malformed()
        encoded = data[0]["b64_json"]
    if not isinstance(encoded, str):
        raise from_malformed()
    return encoded


async def generate(
    config: ProviderConfig,
    prompt: str,
    transparent: bool,
    limit: int,
    *,
    size: str = "1024x1024",
) -> bytes:
    kind = config.kind
    if kind not in PROVIDERS or (kind in _FIXED and not config.api_key):
        raise ProviderError("The picture provider is unavailable.")
    address = _FIXED.get(kind) or config.base_url
    if not address:
        raise ProviderError("Missing picture provider address.")
    headers: dict[str, str] = {}
    body: dict[str, object]
    if kind == "gemini":
        headers["x-goog-api-key"] = config.api_key or ""
        path = f"/v1beta/models/{quote(config.model, safe='')}:generateContent"
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseModalities": ["TEXT", "IMAGE"],
                "imageConfig": {
                    "aspectRatio": {
                        "1536x1024": "3:2",
                        "1024x1536": "2:3",
                    }.get(size, "1:1")
                },
            },
        }
    else:
        path = "/images/generations"
        if config.api_key:
            headers["Authorization"] = f"Bearer {config.api_key}"
        body = {"model": config.model, "prompt": prompt, "n": 1}
        if config.model.casefold().startswith("grok-"):
            body["response_format"] = "b64_json"
            body["aspect_ratio"] = {
                "1536x1024": "3:2",
                "1024x1536": "2:3",
            }.get(size, "1:1")
        else:
            body["size"] = size
            if config.model.casefold().startswith("dall-e-"):
                body["response_format"] = "b64_json"
            else:
                body["output_format"] = "png"
        if transparent and kind == "openai" and config.model.casefold() in _TRANSPARENT:
            body["background"] = "transparent"
    # Base64 of the largest accepted picture, and room for the rest of the answer.
    wire_limit = limit * 2 + 4096
    try:
        async with (
            SecureTransport(
                address,
                allow_private_network=kind == "openai_compatible" and config.allow_private_network,
            ) as client,
            client.stream("POST", path, headers=headers, body=body) as response,
        ):
            if response.status != 200:
                raise from_status(response.status)
            raw = bytearray()
            async for chunk in response.content.iter_chunked(64 * 1024):
                if len(raw) + len(chunk) > wire_limit:
                    raise from_limit("image answer")
                raw.extend(chunk)
        result = base64.b64decode(_inline(json.loads(raw), kind == "gemini"), validate=True)
    except ProviderFailure:
        raise
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise from_malformed() from exc
    except (TimeoutError, aiohttp.ClientError, OSError) as exc:
        raise transport_failure(exc, malformed=False) from exc
    if not 0 < len(result) <= limit:
        raise from_limit("image answer")
    jpeg = (
        kind != "gemini"
        and config.model.casefold().startswith("grok-")
        and result[:3] == b"\xff\xd8\xff"
    )
    if kind != "gemini" and not jpeg and not result.startswith(_PNG):
        raise from_malformed()
    return result
