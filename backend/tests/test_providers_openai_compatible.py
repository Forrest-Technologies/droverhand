"""Offline proofs for provider transport and OpenAI-compatible MAF mapping."""

from __future__ import annotations

import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from io import BytesIO
from typing import Any, cast

import pytest
from agent_framework import Content, Message, ResponseStream
from aiohttp import web
from PIL import Image

from drover.providers import (
    OutboundBlockedError,
    ProviderClientFactory,
    ProviderConfig,
    ProviderError,
)
from drover.providers.transport import ValidatedResolver


@asynccontextmanager
async def _provider_server() -> AsyncIterator[tuple[str, list[dict[str, Any]]]]:
    received: list[dict[str, Any]] = []

    async def models(request: web.Request) -> web.Response:
        received.append(
            {
                "path": request.path,
                "authorization": request.headers.get("Authorization"),
            }
        )
        response = web.json_response({"data": [{"id": "model-1", "owned_by": "test"}]})
        response.set_cookie("provider", "must-not-return")
        return response

    async def chat(request: web.Request) -> web.StreamResponse:
        body = cast("dict[str, Any]", await request.json())
        received.append(
            {
                "path": request.path,
                "authorization": request.headers.get("Authorization"),
                "cookie": request.headers.get("Cookie"),
                "body": body,
            }
        )
        if body.get("stream") is True:
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(request)
            if body.get("model") == "malformed":
                await response.write(b"data: {not-json}\n\n")
                return response
            if body.get("model") == "incomplete":
                await response.write(
                    b'data: {"choices":[{"delta":{"content":"cut"},"finish_reason":null}]}\n\n'
                )
                return response
            for event in (
                {"choices": [{"delta": {"content": "Hel"}, "finish_reason": None}]},
                {"choices": [{"delta": {"content": "lo"}, "finish_reason": "stop"}]},
                {
                    "choices": [],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2},
                },
            ):
                await response.write(f"data: {json.dumps(event)}\n\n".encode())
            await response.write(b"data: [DONE]\n\n")
            return response
        return web.json_response(
            {
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "Hello"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 3, "completion_tokens": 1},
            }
        )

    async def redirect(request: web.Request) -> web.Response:
        del request
        return web.json_response(
            {"error": "redirect"},
            status=302,
            headers={"Location": "/target"},
        )

    async def target(request: web.Request) -> web.Response:
        received.append({"path": request.path})
        return web.json_response({"data": []})

    app = web.Application()
    app.router.add_get("/v1/models", models)
    app.router.add_post("/v1/chat/completions", chat)
    app.router.add_get("/redirect/models", redirect)
    app.router.add_get("/target", target)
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


async def test_local_endpoint_requires_policy_and_ignores_proxy_and_cookies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _provider_server() as (origin, received):
        with pytest.raises(OutboundBlockedError):
            ProviderClientFactory.create(
                ProviderConfig("openai_compatible", "model-1", f"{origin}/v1")
            )
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
        client = ProviderClientFactory.create(
            ProviderConfig(
                "openai_compatible",
                "model-1",
                f"{origin}/v1",
                "secret-key",
                allow_private_network=True,
            )
        )
        async with client:
            models = await client.list_models()
            response = await client.get_response(
                [Message(role="user", contents=[Content.from_text("Hi")])]
            )

        assert models[0].model_id == "model-1"
        assert response.messages[0].text == "Hello"
        assert received[0]["authorization"] == "Bearer secret-key"
        assert received[1]["cookie"] is None
        assert received[1]["body"]["model"] == "model-1"


async def test_streaming_maps_text_and_usage_to_real_maf_updates() -> None:
    async with _provider_server() as (origin, _):
        client = ProviderClientFactory.create(
            ProviderConfig(
                "openai_compatible",
                "model-1",
                f"{origin}/v1",
                allow_private_network=True,
            )
        )
        async with client:
            stream = cast(
                "ResponseStream[Any, Any]",
                client.get_response(
                    [Message(role="user", contents=[Content.from_text("Hi")])],
                    stream=True,
                ),
            )
            updates = [update async for update in stream]

        assert "".join(update.text for update in updates) == "Hello"
        assert any(content.type == "usage" for update in updates for content in update.contents)


async def test_openai_compatible_sends_bounded_inline_user_images() -> None:
    async with _provider_server() as (origin, received):
        client = ProviderClientFactory.create(
            ProviderConfig(
                "openai_compatible",
                "model-1",
                f"{origin}/v1",
                allow_private_network=True,
            )
        )
        async with client:
            await client.get_response(
                [
                    Message(
                        role="user",
                        contents=[
                            Content.from_text("Describe this."),
                            Content.from_data(_picture(), "image/png"),
                        ],
                    )
                ]
            )

        blocks = received[-1]["body"]["messages"][0]["content"]
        assert blocks[0] == {"type": "text", "text": "Describe this."}
        assert blocks[1]["type"] == "image_url"
        assert blocks[1]["image_url"]["url"].startswith("data:image/png;base64,")


async def test_openai_compatible_refuses_remote_or_non_image_media() -> None:
    async with _provider_server() as (origin, received):
        client = ProviderClientFactory.create(
            ProviderConfig(
                "openai_compatible",
                "model-1",
                f"{origin}/v1",
                allow_private_network=True,
            )
        )
        async with client:
            with pytest.raises(ProviderError):
                await client.get_response(
                    [
                        Message(
                            role="user",
                            contents=[
                                Content.from_uri(
                                    "https://untrusted.example/picture.png",
                                    media_type="image/png",
                                )
                            ],
                        )
                    ]
                )
            with pytest.raises(ProviderError):
                await client.get_response(
                    [
                        Message(
                            role="user",
                            contents=[Content.from_data(b"secret", "application/pdf")],
                        )
                    ]
                )
            with pytest.raises(ProviderError, match="size limit"):
                await client.get_response(
                    [
                        Message(
                            role="user",
                            contents=[
                                Content.from_data(
                                    _picture() + b"\0" * 3_750_000,
                                    "image/png",
                                )
                            ],
                        )
                    ]
                )

        assert received == []


async def test_redirect_is_not_followed() -> None:
    async with _provider_server() as (origin, received):
        client = ProviderClientFactory.create(
            ProviderConfig(
                "openai_compatible",
                "model-1",
                f"{origin}/redirect",
                allow_private_network=True,
            )
        )
        async with client:
            result = await client.test_connection()

        assert not result.ok
        assert [request["path"] for request in received] == []


async def test_resolver_refuses_mixed_public_and_private_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def mixed(
        host: str,
        port: int,
        family: socket.AddressFamily,
    ) -> list[tuple[str, int, int]]:
        del host, family
        return [
            ("93.184.216.34", port, socket.AF_INET),
            ("169.254.169.254", port, socket.AF_INET),
        ]

    monkeypatch.setattr("drover.providers.transport._resolve", mixed)

    with pytest.raises(OutboundBlockedError):
        await ValidatedResolver(False).resolve("provider.test", 443)


@pytest.mark.parametrize("model", ["malformed", "incomplete"])
async def test_stream_refuses_malformed_or_incomplete_provider_data(model: str) -> None:
    async with _provider_server() as (origin, _):
        client = ProviderClientFactory.create(
            ProviderConfig(
                "openai_compatible",
                model,
                f"{origin}/v1",
                "do-not-disclose",
                allow_private_network=True,
            )
        )
        async with client:
            stream = cast(
                "ResponseStream[Any, Any]",
                client.get_response(
                    [Message(role="user", contents=[Content.from_text("Hi")])],
                    stream=True,
                ),
            )
            with pytest.raises(ProviderError) as failure:
                _ = [update async for update in stream]

        assert "do-not-disclose" not in str(failure.value)


def test_provider_config_repr_never_contains_key() -> None:
    config = ProviderConfig(
        "openai_compatible",
        "model-1",
        "https://provider.example/v1",
        "do-not-disclose",
    )

    assert "do-not-disclose" not in repr(config)


def _picture() -> bytes:
    output = BytesIO()
    Image.new("RGB", (2, 3), "blue").save(output, "PNG")
    return output.getvalue()


@pytest.mark.parametrize("fast", [False, True])
@pytest.mark.parametrize("stream", [False, True])
def test_browser_and_desktop_tools_have_compatible_function_parameters(
    fast: bool, stream: bool
) -> None:
    from test_sandbox_execution_postgres import ScriptedProvider

    from drover.agents.governance import ToolDefinition, build_tools
    from drover.catalog import builtins, model_name
    from drover.policy import DEFAULT
    from drover.providers.fixed import _responses_body
    from drover.providers.openai_compatible import _request_body
    from drover.sandboxes import sandbox_tools
    from drover.worker.browser_pilot import browser_schema_for

    catalog = {t.name: t for t in (*builtins(), *sandbox_tools(ScriptedProvider(), DEFAULT))}
    browser = browser_schema_for(
        catalog["local.browser"].inputSchema,
        ("Mobile",),
        catalog["local.pilot"].inputSchema,
        fast_ready=fast,
    )
    definitions = [
        ToolDefinition(
            name,
            model_name(name),
            tool.description,
            browser if name == "local.browser" else tool.inputSchema,
        )
        for name, tool in sorted(catalog.items())
        if name.startswith(("computer.", "conversation.")) or name == "local.browser"
    ]
    body = _request_body(
        "test", [], {"tools": build_tools(definitions)}, stream=stream, close_tool_objects=False
    )
    functions = [item["function"] for item in cast(list[dict[str, Any]], body["tools"])]
    responses = _responses_body("test", [], {"tools": build_tools(definitions)}, stream=stream)
    assert responses["tools"] == [{"type": "function", **function} for function in functions]
    parameters = {f["name"]: f["parameters"] for f in functions}
    assert len(parameters) == len(functions)
    assert (
        parameters["conversation_request_input"]["properties"]
        == catalog["conversation.request_input"].inputSchema["properties"]
    )
    for function in functions:
        schema = function["parameters"]
        assert schema["type"] == "object"
        assert not {"oneOf", "allOf", "anyOf", "not"} & schema.keys(), function["name"]
    assert parameters["local_browser"] == browser
    card = catalog["conversation.show"].inputSchema
    assert "oneOf" in card
    assert parameters["conversation_show"]["properties"] == card["properties"]
