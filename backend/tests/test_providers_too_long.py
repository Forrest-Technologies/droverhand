"""Ports of the .NET adapter tests for a refusal that says the conversation is too long.

AnthropicFailureTests (context_length_exceeded, credit_too_low), GeminiFailureTests
(An_input_longer_than_the_model_reads_is_too_long), OpenAIResponsesWireTests and FailureMappingTests
(ResponsesChatClient.FailureFor codes, the openai-responses/context_length_exceeded fixture).
The provider's words can quote the person's input, so no failure message may repeat them or the key.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from agent_framework import Content, Message, ResponseStream
from aiohttp import web

from drover.providers import AnthropicClient, GeminiClient, OpenAIResponsesClient, ProviderError
from drover.providers.fixed import FixedProviderClient
from drover.providers.openai_compatible import ProviderTooLong
from drover.providers.transport import SecureTransport

_KEY = "test-key-not-a-secret"


@dataclass
class _Reply:
    status: int = 200
    body: object = None
    events: list[dict[str, Any]] = field(default_factory=list)
    raw: bytes | None = None


@asynccontextmanager
async def _server(reply: _Reply) -> AsyncIterator[str]:
    async def answer(request: web.Request) -> web.StreamResponse:
        await request.read()
        if reply.raw is not None:
            return web.Response(status=reply.status, body=reply.raw)
        if reply.events:
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(request)
            for event in reply.events:
                await response.write(f"data: {json.dumps(event)}\n\n".encode())
            return response
        return web.json_response(reply.body, status=reply.status)

    app = web.Application()
    app.router.add_post("/responses", answer)
    app.router.add_post("/v1/messages", answer)
    app.router.add_post("/v1beta/models/gemini-test:generateContent", answer)
    app.router.add_post("/v1beta/models/gemini-test:streamGenerateContent", answer)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    server = cast("Any", site._server)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


def _client(kind: str, origin: str) -> FixedProviderClient:
    transport = SecureTransport(origin, allow_private_network=True)
    if kind == "anthropic":
        return AnthropicClient(transport, "model-test", _KEY)
    if kind == "gemini":
        return GeminiClient(transport, "gemini-test", _KEY)
    return OpenAIResponsesClient(transport, "model-test", _KEY)


async def _failure(kind: str, reply: _Reply, *, stream: bool) -> ProviderError:
    prompt = [Message(role="user", contents=[Content.from_text("Say hello.")])]
    async with _server(reply) as origin, _client(kind, origin) as client:
        with pytest.raises(ProviderError) as raised:
            if stream:
                updates = cast("ResponseStream[Any, Any]", client.get_response(prompt, stream=True))
                async for _ in updates:
                    pass
            else:
                await client.get_response(prompt)
    failure = raised.value
    assert _KEY not in str(failure)
    return failure


def _clean(failure: ProviderError, *words: str) -> None:
    for word in words:
        assert word not in str(failure)


# AnthropicFailureTests: fixtures anthropic/context_length_exceeded.json and credit_too_low.json.
_ANTHROPIC_TOO_LONG = {
    "type": "error",
    "error": {
        "type": "invalid_request_error",
        "message": "prompt is too long: 1000123 tokens > 1000000 maximum",
    },
    "request_id": "req_test_1",
}
_ANTHROPIC_CREDIT = {
    "type": "error",
    "error": {
        "type": "invalid_request_error",
        "message": "Your credit balance is too low to access the Anthropic API. "
        "Please go to Plans & Billing to upgrade or purchase credits.",
    },
    "request_id": "req_test_1",
}


@pytest.mark.parametrize("stream", [False, True])
async def test_anthropic_prompt_too_long_is_too_long_and_clean(stream: bool) -> None:
    failure = await _failure("anthropic", _Reply(400, _ANTHROPIC_TOO_LONG), stream=stream)

    assert isinstance(failure, ProviderTooLong)
    _clean(failure, "prompt is too long", "1000123")


@pytest.mark.parametrize("stream", [False, True])
async def test_anthropic_credit_too_low_is_not_too_long(stream: bool) -> None:
    failure = await _failure("anthropic", _Reply(400, _ANTHROPIC_CREDIT), stream=stream)

    assert not isinstance(failure, ProviderTooLong)
    _clean(failure, "credit balance")


async def test_anthropic_stream_error_event_saying_too_long_is_too_long() -> None:
    events = [{"type": "error", "error": _ANTHROPIC_TOO_LONG["error"]}]

    failure = await _failure("anthropic", _Reply(events=events), stream=True)

    assert isinstance(failure, ProviderTooLong)
    _clean(failure, "prompt is too long")


async def test_anthropic_stream_overloaded_event_is_not_too_long() -> None:
    events = [{"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}]

    failure = await _failure("anthropic", _Reply(events=events), stream=True)

    assert not isinstance(failure, ProviderTooLong)
    _clean(failure, "Overloaded")


# GeminiFailureTests.An_input_longer_than_the_model_reads_is_too_long.
def _gemini_error(code: int, status: str, message: str) -> dict[str, object]:
    return {"error": {"code": code, "message": message, "status": status}}


_GEMINI_TOO_LONG = "The input token count (9) exceeds the maximum number of tokens allowed (5)."


@pytest.mark.parametrize("stream", [False, True])
async def test_gemini_input_token_count_exceeding_is_too_long(stream: bool) -> None:
    body = _gemini_error(400, "INVALID_ARGUMENT", _GEMINI_TOO_LONG)

    failure = await _failure("gemini", _Reply(400, body), stream=stream)

    assert isinstance(failure, ProviderTooLong)
    _clean(failure, "input token count")


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (500, _GEMINI_TOO_LONG),
        (400, "Request payload size exceeds the limit."),
        (400, "The input token count is missing."),
    ],
)
async def test_gemini_other_refusals_are_not_too_long(status: int, message: str) -> None:
    body = _gemini_error(status, "INVALID_ARGUMENT", message)

    failure = await _failure("gemini", _Reply(status, body), stream=False)

    assert not isinstance(failure, ProviderTooLong)
    _clean(failure, message)


async def test_gemini_stream_error_event_saying_too_long_is_too_long() -> None:
    events = [_gemini_error(400, "INVALID_ARGUMENT", _GEMINI_TOO_LONG)]

    failure = await _failure("gemini", _Reply(events=events), stream=True)

    assert isinstance(failure, ProviderTooLong)


# openai-responses/context_length_exceeded.json.
_RESPONSES_TOO_LONG = {
    "error": {
        "message": "Your input exceeds the context window of this model. "
        "Please adjust your input and try again.",
        "type": "invalid_request_error",
        "param": "input",
        "code": "context_length_exceeded",
    }
}


@pytest.mark.parametrize("stream", [False, True])
async def test_responses_http_400_context_length_exceeded_is_too_long(stream: bool) -> None:
    failure = await _failure("responses", _Reply(400, _RESPONSES_TOO_LONG), stream=stream)

    assert isinstance(failure, ProviderTooLong)
    _clean(failure, "context window")


# FailureMappingTests: ResponsesChatClient.FailureFor(code).
_CODES = [
    ("context_length_exceeded", True),
    ("ContextLengthExceeded", True),
    ("rate_limit_exceeded", False),
    ("RateLimitExceeded", False),
    ("server_error", False),
    (None, False),
]


@pytest.mark.parametrize(("code", "too_long"), _CODES)
async def test_responses_stream_failed_code_decides_too_long(
    code: str | None, too_long: bool
) -> None:
    failed: dict[str, Any] = {
        "type": "response.failed",
        "response": {
            "status": "failed",
            "error": {"code": code, "message": "Slow down for: the person's text"},
        },
    }
    events = [{"type": "response.output_text.delta", "delta": "Hel"}, failed]

    failure = await _failure("responses", _Reply(events=events), stream=True)

    assert isinstance(failure, ProviderTooLong) is too_long
    _clean(failure, "the person's text")


@pytest.mark.parametrize(("code", "too_long"), _CODES)
async def test_responses_stream_error_event_code_decides_too_long(
    code: str | None, too_long: bool
) -> None:
    events = [{"type": "error", "code": code, "message": "The server had an error.", "param": None}]

    failure = await _failure("responses", _Reply(events=events), stream=True)

    assert isinstance(failure, ProviderTooLong) is too_long


@pytest.mark.parametrize(("code", "too_long"), _CODES)
async def test_responses_failed_whole_answer_is_a_failure(code: str | None, too_long: bool) -> None:
    body = {
        "status": "failed",
        "output": [],
        "error": {"code": code, "message": "Made-up message for a test."},
    }

    failure = await _failure("responses", _Reply(200, body), stream=False)

    assert isinstance(failure, ProviderTooLong) is too_long
    _clean(failure, "Made-up message")


@pytest.mark.parametrize("kind", ["anthropic", "gemini", "responses"])
async def test_an_error_body_past_the_read_limit_says_nothing_more_than_its_status(
    kind: str,
) -> None:
    padding = "x" * (70 * 1024)
    body = {
        "anthropic": {"error": {"message": f"prompt is too long {padding}"}},
        "gemini": _gemini_error(400, "INVALID_ARGUMENT", f"{_GEMINI_TOO_LONG} {padding}"),
        "responses": {"error": {"code": "context_length_exceeded", "message": padding}},
    }[kind]

    failure = await _failure(kind, _Reply(400, raw=json.dumps(body).encode()), stream=True)

    assert not isinstance(failure, ProviderTooLong)
    assert str(failure) == "The provider refused the request (HTTP 400)."


@pytest.mark.parametrize("kind", ["anthropic", "gemini", "responses"])
async def test_an_error_body_that_is_not_json_is_a_plain_failure(kind: str) -> None:
    failure = await _failure(kind, _Reply(400, raw=b"<html>prompt is too long</html>"), stream=True)

    assert not isinstance(failure, ProviderTooLong)
    _clean(failure, "prompt is too long", "<html>")
