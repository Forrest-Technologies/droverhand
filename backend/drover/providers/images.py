"""Generate one bounded inline image without following provider-supplied URLs."""

import base64
from urllib.parse import quote

import aiohttp

from drover.providers import ProviderConfig, ProviderError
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


def _inline(value: object, gemini: bool) -> str:
    if isinstance(value, dict):
        if gemini:
            for candidate in value.get("candidates", []):
                for part in candidate["content"]["parts"]:
                    if "inlineData" in part:
                        data = part["inlineData"]["data"]
                        if isinstance(data, str):
                            return data
        else:
            encoded = value["data"][0]["b64_json"]
            if isinstance(encoded, str):
                return encoded
    raise ProviderError("The provider did not return an inline picture.")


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
        if transparent and kind == "openai":
            body["background"] = "transparent"
    try:
        async with SecureTransport(
            address,
            allow_private_network=kind == "openai_compatible" and config.allow_private_network,
        ) as client:
            response = await client.request_json("POST", path, headers=headers, body=body)
        if response.status != 200:
            raise ProviderError("Picture generation failed.")
        result = base64.b64decode(_inline(response.body, kind == "gemini"), validate=True)
        if not 0 < len(result) <= limit:
            raise ProviderError("The generated picture exceeds the file limit.")
        return result
    except (TimeoutError, aiohttp.ClientError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise ProviderError("The picture provider returned no usable image.") from exc
