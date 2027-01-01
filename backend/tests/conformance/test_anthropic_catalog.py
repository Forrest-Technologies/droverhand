import json
from base64 import b64decode
from secrets import token_urlsafe

import pytest
from conformance_http import RecordedServer, load

from drover.agents.summary import summarize
from drover.providers import ProviderClientFactory, ProviderConfig
from drover.providers.transport import SecureTransport
from drover.worker.shaping import anthropic_settings, reasoning_effort
from drover.worker.summaries import MAX_SUMMARY_TOKENS

PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


@pytest.mark.parametrize(
    ("purpose", "limit", "thinking", "bot", "expected"),
    [
        ("run", 731, False, None, 731),
        ("run", 731, True, 300, 300),
        ("run", 731, True, 900, 731),
        ("run", None, False, None, 4096),
        ("screen", 731, False, None, 731),
        ("image", 731, True, None, 731),
        ("summary", 731, False, None, 731),
        ("summary", 8192, True, None, MAX_SUMMARY_TOKENS),
    ],
)
async def test_anthropic_catalog_on_wire(
    monkeypatch: pytest.MonkeyPatch,
    purpose: str,
    limit: int | None,
    thinking: bool,
    bot: int | None,
    expected: int,
) -> None:
    from agent_framework import Content, Message

    from drover.agents.runtime import InferenceOptions

    streaming = purpose in ("run", "screen")
    server = RecordedServer(load("anthropic", "streaming" if streaming else "plain_reply"))
    root = await server.start()
    try:
        transport = SecureTransport(root, allow_private_network=True)
        monkeypatch.setattr("drover.providers.SecureTransport", lambda *a, **kw: transport)
        config = ProviderConfig("anthropic", "claude-test-model", api_key=token_urlsafe())
        caps = {
            "maxOutputSize": limit,
            "reasoning": thinking,
            "reasoningEfforts": ["high"] if thinking else [],
        }
        settings = {"maxOutputTokens": bot}
        config = anthropic_settings(config, caps, settings)
        async with ProviderClientFactory.create(config) as client:
            if streaming:
                contents = [Content.from_text("Describe")]
                if purpose == "screen":
                    contents.append(Content.from_data(PNG, "image/png"))
                effort = reasoning_effort("high", settings, caps)
                async for _ in client.get_response(
                    [Message(role="user", contents=contents)],
                    stream=True,
                    options=InferenceOptions(reasoning_effort=effort)
                    if effort
                    else InferenceOptions(),
                ):
                    pass
            elif purpose == "image":
                await summarize(client, "Describe", "Image", 1500, picture=(PNG, "image/png"))
            else:
                await summarize(client, "Summarize", "Text", MAX_SUMMARY_TOKENS)
        assert [(r.method, r.path) for r in server.sent] == [("POST", "/v1/messages")]
        body = json.loads(server.sent[0].body)
        assert body["max_tokens"] == expected
        assert body.get("thinking") == (
            {"type": "adaptive", "display": "summarized"} if thinking else None
        )
        assert body.get("output_config", {}).get("effort") == (
            "high" if streaming and thinking else None
        )
        if purpose in ("screen", "image"):
            assert body["messages"][0]["content"][1]["type"] == "image"
    finally:
        await server.close()


async def test_anthropic_discovery_retains_output_and_thinking() -> None:
    from drover.providers import AnthropicClient

    server = RecordedServer(load("anthropic", "list_models"))
    root = await server.start()
    try:
        async with AnthropicClient(
            SecureTransport(root, allow_private_network=True), "claude-test-model", token_urlsafe()
        ) as client:
            models = await client.list_models()
        assert models[0].max_output_tokens == 128000
        assert models[0].reasoning is True
        assert models[1].reasoning is False
    finally:
        await server.close()


async def test_hand_named_model_reads_once(monkeypatch: pytest.MonkeyPatch) -> None:
    server = RecordedServer(load("anthropic", "plain_reply"))
    root = await server.start()
    try:
        transport = SecureTransport(root, allow_private_network=True)
        monkeypatch.setattr("drover.providers.SecureTransport", lambda *a, **kw: transport)
        config = ProviderConfig("anthropic", "claude-test-model", api_key=token_urlsafe())
        async with ProviderClientFactory.create(
            anthropic_settings(config, {}, {"maxOutputTokens": 350})
        ) as client:
            for _ in range(2):
                await summarize(client, "Summarize", "Text", MAX_SUMMARY_TOKENS)
        assert [(r.method, r.path) for r in server.sent] == [
            ("GET", "/v1/models/claude-test-model"),
            ("POST", "/v1/messages"),
            ("POST", "/v1/messages"),
        ]
        for request in server.sent[1:]:
            body = json.loads(request.body)
            assert body["max_tokens"] == 350
            assert body["thinking"]["type"] == "adaptive"
    finally:
        await server.close()
