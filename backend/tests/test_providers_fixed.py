"""Offline protocol proofs for fixed-origin model providers."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from io import BytesIO
from typing import Any, cast

import pytest
from agent_framework import Content, Message, ResponseStream
from aiohttp import web
from PIL import Image

from drover.providers import (
    AnthropicClient,
    GeminiClient,
    OpenAIResponsesClient,
    ProviderClientFactory,
    ProviderConfig,
    ProviderError,
)
from drover.providers.transport import SecureTransport


@asynccontextmanager
async def _fixed_server() -> AsyncIterator[tuple[str, list[dict[str, Any]]]]:
    received: list[dict[str, Any]] = []

    async def openai(request: web.Request) -> web.StreamResponse:
        body = cast("dict[str, Any]", await request.json())
        received.append({"provider": "openai", "headers": request.headers, "body": body})
        if body.get("stream") is True:
            return await _events(
                request,
                [
                    {"type": "response.output_text.delta", "delta": "Hi"},
                    {
                        "type": "response.completed",
                        "response": {"usage": {"input_tokens": 2, "output_tokens": 1}},
                    },
                ],
            )
        return web.json_response(
            {
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "Hi"}],
                    }
                ],
                "usage": {"input_tokens": 2, "output_tokens": 1},
            }
        )

    async def anthropic(request: web.Request) -> web.StreamResponse:
        body = cast("dict[str, Any]", await request.json())
        received.append({"provider": "anthropic", "headers": request.headers, "body": body})
        if body.get("stream") is True:
            return await _events(
                request,
                [
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": "Hi"},
                    },
                    {
                        "type": "message_delta",
                        "delta": {"stop_reason": "end_turn"},
                        "usage": {"output_tokens": 1},
                    },
                    {"type": "message_stop"},
                ],
            )
        return web.json_response(
            {
                "content": [{"type": "text", "text": "Hi"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 2, "output_tokens": 1},
            }
        )

    async def gemini(request: web.Request) -> web.StreamResponse:
        body = cast("dict[str, Any]", await request.json())
        received.append({"provider": "gemini", "headers": request.headers, "body": body})
        answer = {
            "candidates": [
                {
                    "content": {"parts": [{"text": "Hi"}]},
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {"promptTokenCount": 2, "candidatesTokenCount": 1},
        }
        if request.query.get("alt") == "sse":
            return await _events(request, [answer])
        return web.json_response(answer)

    async def models(request: web.Request) -> web.Response:
        if request.path.startswith("/v1beta"):
            return web.json_response({"models": [{"name": "models/gemini-test"}]})
        return web.json_response({"data": [{"id": "model-test"}]})

    app = web.Application()
    app.router.add_post("/responses", openai)
    app.router.add_post("/v1/messages", anthropic)
    app.router.add_post("/v1beta/models/gemini-test:generateContent", gemini)
    app.router.add_post("/v1beta/models/gemini-test:streamGenerateContent", gemini)
    app.router.add_get("/models", models)
    app.router.add_get("/v1/models", models)
    app.router.add_get("/v1beta/models", models)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    server = cast("Any", site._server)
    assert server is not None
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", received
    finally:
        await runner.cleanup()


async def _events(request: web.Request, events: list[dict[str, Any]]) -> web.StreamResponse:
    response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
    await response.prepare(request)
    for event in events:
        await response.write(f"data: {json.dumps(event)}\n\n".encode())
    return response


async def test_fixed_provider_non_streaming_mapping_and_headers() -> None:
    async with _fixed_server() as (origin, received):
        clients = [
            OpenAIResponsesClient(
                SecureTransport(origin, allow_private_network=True), "model-test", "openai-key"
            ),
            AnthropicClient(
                SecureTransport(origin, allow_private_network=True),
                "model-test",
                "anthropic-key",
            ),
            GeminiClient(
                SecureTransport(origin, allow_private_network=True),
                "gemini-test",
                "gemini-key",
            ),
        ]
        for client in clients:
            async with client:
                response = await client.get_response(
                    [Message(role="user", contents=[Content.from_text("Hello")])]
                )
                assert response.messages[0].text == "Hi"

        assert received[0]["headers"]["Authorization"] == "Bearer openai-key"
        assert received[0]["body"]["store"] is False
        assert received[1]["headers"]["anthropic-version"] == "2026-10-21"
        assert received[1]["body"]["max_tokens"] == 4096
        assert received[2]["headers"]["x-goog-api-key"] == "gemini-key"


async def test_fixed_provider_streams_finish_and_usage() -> None:
    async with _fixed_server() as (origin, _):
        clients = [
            OpenAIResponsesClient(
                SecureTransport(origin, allow_private_network=True), "model-test", "key"
            ),
            AnthropicClient(
                SecureTransport(origin, allow_private_network=True), "model-test", "key"
            ),
            GeminiClient(SecureTransport(origin, allow_private_network=True), "gemini-test", "key"),
        ]
        for client in clients:
            async with client:
                stream = cast(
                    "ResponseStream[Any, Any]",
                    client.get_response(
                        [Message(role="user", contents=[Content.from_text("Hello")])],
                        stream=True,
                    ),
                )
                updates = [update async for update in stream]
                assert "".join(update.text for update in updates) == "Hi"
                assert any(
                    content.type == "usage" for update in updates for content in update.contents
                )


async def test_fixed_providers_send_native_inline_image_blocks() -> None:
    async with _fixed_server() as (origin, received):
        clients = [
            OpenAIResponsesClient(
                SecureTransport(origin, allow_private_network=True), "model-test", "key"
            ),
            AnthropicClient(
                SecureTransport(origin, allow_private_network=True), "model-test", "key"
            ),
            GeminiClient(SecureTransport(origin, allow_private_network=True), "gemini-test", "key"),
        ]
        message = Message(
            role="user",
            contents=[Content.from_text("Describe."), Content.from_data(_picture(), "image/png")],
        )
        for client in clients:
            async with client:
                await client.get_response([message])

        openai = received[0]["body"]["input"][0]["content"]
        assert openai[0] == {"type": "input_text", "text": "Describe."}
        assert openai[1]["type"] == "input_image"
        assert openai[1]["image_url"].startswith("data:image/png;base64,")
        anthropic = received[1]["body"]["messages"][0]["content"]
        assert anthropic[1]["type"] == "image"
        assert anthropic[1]["source"]["media_type"] == "image/png"
        gemini = received[2]["body"]["contents"][0]["parts"]
        assert gemini[1]["inlineData"]["mimeType"] == "image/png"


async def test_fixed_providers_refuse_images_outside_user_messages() -> None:
    async with _fixed_server() as (origin, received):
        clients = [
            OpenAIResponsesClient(
                SecureTransport(origin, allow_private_network=True), "model-test", "key"
            ),
            AnthropicClient(
                SecureTransport(origin, allow_private_network=True), "model-test", "key"
            ),
            GeminiClient(SecureTransport(origin, allow_private_network=True), "gemini-test", "key"),
        ]
        message = Message(
            role="system",
            contents=[Content.from_data(_picture(), "image/png")],
        )
        for client in clients:
            async with client:
                with pytest.raises(ProviderError, match="user messages only"):
                    await client.get_response([message])

        assert received == []


async def test_factory_uses_fixed_origins_and_optional_compatible_origin() -> None:
    openai = ProviderClientFactory.create(
        ProviderConfig("openai", "gpt-test", base_url="http://127.0.0.1", api_key="key")
    )
    compatible = ProviderClientFactory.create(
        ProviderConfig(
            "openai_compatible",
            "model-test",
            "http://127.0.0.1:11434/v1",
            allow_private_network=True,
        )
    )
    try:
        assert isinstance(openai, OpenAIResponsesClient)
        assert openai.transport.url("/models") == "https://api.openai.com/v1/models"
    finally:
        await openai.aclose()
        await compatible.aclose()


def _picture() -> bytes:
    output = BytesIO()
    Image.new("RGB", (2, 3), "blue").save(output, "PNG")
    return output.getvalue()


@pytest.mark.parametrize("model", ["gpt-6.2-sol-2026-12-01", "gpt-6.2-astra", "gpt-6.3-astra"])
async def test_api_models_apply_operator_limits_and_keep_compatible_hosts(model: str) -> None:
    from drover.providers import OpenAICompatibleChatClient

    async with ProviderClientFactory.create(
        ProviderConfig("openai", model, api_key="test", allowed_efforts=frozenset({"low"}))
    ) as client:
        assert isinstance(client, OpenAIResponsesClient)
        assert client._body([], {"reasoning_effort": "high"}, stream=True)["reasoning"] == {
            "summary": "auto",
            "effort": "low",
        }
    async with ProviderClientFactory.create(
        ProviderConfig("openai_compatible", model, "https://models.example/v1", api_key="test")
    ) as compatible:
        assert isinstance(compatible, OpenAICompatibleChatClient)
