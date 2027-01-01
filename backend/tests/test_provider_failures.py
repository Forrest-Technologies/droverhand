"""Ports of the .NET failure tests: every provider failure leaves the adapter in the run engine's terms.

AnthropicFailureTests, GeminiFailureTests, FailureMappingTests, VeniceRefusalTests and ResilienceTests, with its
circuit breaker tests. Bodies are the .NET fixtures. No failure message may repeat the key or the
provider's own words, because they can quote the person's input.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from agent_framework import Content, Message, ResponseStream
from aiohttp import web

from drover.agents.runtime import InferenceOptions
from drover.providers import (
    AnthropicClient,
    GeminiClient,
    OpenAICompatibleChatClient,
    OpenAIResponsesClient,
    ProviderError,
    resilience,
)
from drover.providers.failures import (
    AnthropicError,
    ProviderFailure,
    Retries,
    anthropic_failure,
    failure_for,
    refusal_reason,
    venice_reset,
)
from drover.providers.fixed import FixedProviderClient, Plan, VeniceClient, plan_default_effort
from drover.providers.transport import SecureTransport

_KEY = "test-key-not-a-secret"


@pytest.fixture(autouse=True)
def _own_breakers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with no circuit history, as a fresh .NET service provider does."""
    monkeypatch.setattr(resilience, "_BREAKERS", {})


@pytest.fixture
def _eager_breaker(monkeypatch: pytest.MonkeyPatch) -> None:
    """ResilienceTests.EagerBreaker: MinimumThroughput 2, FailureRatio 0.5, through the real per-authority registry."""

    breaker = resilience.CircuitBreaker

    def eager(clock: Any) -> resilience.CircuitBreaker:
        return breaker(clock, minimum_throughput=2, failure_ratio=0.5)

    monkeypatch.setattr(resilience, "CircuitBreaker", eager)


_PRIVATE = "the person's private prompt"
_ECHO = "PRIVATE-INPUT-ECHO"


@dataclass
class _Answer:
    status: int = 200
    body: object = None
    headers: dict[str, str] = field(default_factory=dict)
    raw: bytes | None = None
    events: list[dict[str, Any]] | None = None
    delay: float = 0
    done: bool = False


@dataclass
class _Script:
    answers: list[_Answer]
    paths: list[str] = field(default_factory=list)
    bodies: list[dict[str, Any]] = field(default_factory=list)

    def next(self) -> _Answer:
        index = min(len(self.paths) - 1, len(self.answers) - 1)
        return self.answers[index]


_OK_CHAT = {
    "choices": [
        {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}
    ],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1},
}
_OK_ANTHROPIC = {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}


@asynccontextmanager
async def _server(script: _Script) -> AsyncIterator[str]:
    async def answer(request: web.Request) -> web.StreamResponse:
        if request.method == "POST":
            script.bodies.append(await request.json())
        script.paths.append(request.path)
        found = script.next()
        if found.delay:
            await asyncio.sleep(found.delay)
        if found.raw is not None:
            return web.Response(status=found.status, body=found.raw, headers=found.headers)
        if found.events is not None:
            response = web.StreamResponse(
                headers={"Content-Type": "text/event-stream", **found.headers}
            )
            await response.prepare(request)
            for event in found.events:
                await response.write(f"data: {json.dumps(event)}\n\n".encode())
            if found.done:
                await response.write(b"data: [DONE]\n\n")
            return response
        return web.json_response(found.body, status=found.status, headers=found.headers)

    app = web.Application()
    for path in (
        "/chat/completions",
        "/responses",
        "/v1/messages",
        "/v1beta/models/gemini-test:generateContent",
        "/v1beta/models/gemini-test:streamGenerateContent",
    ):
        app.router.add_post(path, answer)
    for path in ("/api.json", "/models", "/v1/models", "/v1beta/models"):
        app.router.add_get(path, answer)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = cast("Any", site._server).sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@dataclass
class _Clock:
    now: float = 0.0

    def __call__(self) -> float:
        return self.now


@dataclass
class _Sleeps:
    waits: list[float] = field(default_factory=list)
    clock: _Clock | None = None

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)
        if self.clock is not None:
            self.clock.now += seconds

    def retries(self) -> Retries:
        return Retries(sleep=self, jitter=lambda: 0.5)


type _Client = FixedProviderClient | OpenAICompatibleChatClient


def _client(
    kind: str, origin: str, *, retries: Retries | None = None, timeout: float = 120
) -> _Client:
    transport = SecureTransport(origin, allow_private_network=True, timeout_seconds=timeout)
    extra: dict[str, Any] = {} if retries is None else {"retries": retries}
    if kind == "anthropic":
        return AnthropicClient(transport, "model-test", _KEY, **extra)
    if kind == "gemini":
        return GeminiClient(transport, "gemini-test", _KEY, **extra)
    if kind == "responses":
        return OpenAIResponsesClient(transport, "model-test", _KEY, **extra)
    if kind == "venice":
        return VeniceClient(transport, "model-test", _KEY, **extra)
    return OpenAICompatibleChatClient(transport, "model-test", _KEY, **extra)


async def _ask(client: _Client, *, stream: bool = False) -> str:
    prompt = [Message(role="user", contents=[Content.from_text("Say hello.")])]
    if stream:
        updates = cast("ResponseStream[Any, Any]", client.get_response(prompt, stream=True))
        return "".join([update.text async for update in updates])
    return (await client.get_response(prompt)).text


async def _failure(
    kind: str,
    answers: list[_Answer],
    *,
    stream: bool = False,
    retries: Retries | None = None,
    script: _Script | None = None,
    answer_within: float = 120,
) -> ProviderFailure:
    script = script or _Script(answers)
    async with (
        _server(script) as origin,
        _client(kind, origin, retries=retries, timeout=answer_within) as client,
    ):
        with pytest.raises(ProviderError) as raised:
            await _ask(client, stream=stream)
    failure = raised.value
    assert isinstance(failure, ProviderFailure), repr(failure)
    assert _KEY not in str(failure)
    assert failure.__cause__ is None or not isinstance(failure.__cause__, web.HTTPException)
    return failure


def _clean(failure: ProviderError, *words: str) -> None:
    for word in words:
        assert word not in str(failure), str(failure)


# AnthropicFailureTests ---------------------------------------------------------------------------------------------

_ANTHROPIC_CLEAN = (
    "prompt is too long",
    "credit balance",
    "Overloaded",
    "invalid x-api-key",
    "usage limits",
)


def _anthropic(kind: str, message: str, *, code: str | None = None) -> dict[str, object]:
    error: dict[str, object] = {"type": kind, "message": message}
    if code is not None:
        error["details"] = {"error_code": code}
    return {"type": "error", "error": error, "request_id": "req_test_1"}


_ANTHROPIC_FIXTURES = {
    "overloaded": _Answer(529, _anthropic("overloaded_error", "Overloaded")),
    "credit_too_low": _Answer(
        400,
        _anthropic(
            "invalid_request_error",
            "Your credit balance is too low to access the Anthropic API. "
            "Please go to Plans & Billing to upgrade or purchase credits.",
        ),
    ),
    "spend_limit": _Answer(
        429,
        _anthropic(
            "rate_limit_error",
            "You have reached your API usage limits.",
            code="enforced_spend_limit_reached",
        ),
    ),
    "context_length_exceeded": _Answer(
        400,
        _anthropic("invalid_request_error", "prompt is too long: 1000123 tokens > 1000000 maximum"),
    ),
    "rate_limited": _Answer(
        429,
        _anthropic(
            "rate_limit_error",
            "Number of request tokens has exceeded your per-minute rate limit",
        ),
        headers={"retry-after": "12", "anthropic-ratelimit-requests-remaining": "0"},
    ),
    "invalid_key": _Answer(401, _anthropic("authentication_error", "invalid x-api-key")),
}


@pytest.mark.parametrize(
    ("fixture", "kind"),
    [
        ("overloaded", "retry_later"),
        ("credit_too_low", "out_of_credit"),
        ("spend_limit", "out_of_credit"),
        ("context_length_exceeded", "too_long"),
        ("rate_limited", "retry_later"),
        ("invalid_key", "invalid_key"),
    ],
)
async def test_anthropic_provider_failure_on_a_run_is_drovers_own(fixture: str, kind: str) -> None:
    failure = await _failure(
        "anthropic", [_ANTHROPIC_FIXTURES[fixture]], retries=_Sleeps().retries()
    )

    assert failure.kind == kind
    _clean(failure, *_ANTHROPIC_CLEAN)


@pytest.mark.parametrize(
    ("kind", "status"),
    [("authentication_error", 401), ("authentication_error", 400), ("permission_error", 403)],
)
def test_anthropic_authentication_and_permission_errors_keep_the_actual_status(
    kind: str, status: int
) -> None:
    failure = anthropic_failure(status, AnthropicError(kind), None)

    assert failure.status == status
    assert failure.kind == "invalid_key"


@pytest.mark.parametrize(
    ("code", "request_id", "reason"),
    [
        ("claude_code_version_too_old", "req_TestRequest12345", "newer Claude Code client version"),
        (
            "available_tools_limit_exceeded",
            "req_TestRequest12345",
            "number or size of the available tools",
        ),
        ("private-provider-code", "req_TestRequest12345", "The provider refused the request"),
        ("private-provider-code", "req_text with spaces", "The provider refused the request"),
    ],
)
def test_anthropic_bad_request_keeps_only_recognized_diagnostics(
    code: str, request_id: str, reason: str
) -> None:
    body = {
        "error": {
            "type": "invalid_request_error",
            "message": "private provider message",
            "details": {"error_code": code},
        },
        "request_id": request_id,
    }

    failure = anthropic_failure(400, AnthropicError.of(body), None)

    assert failure.status == 400
    assert failure.kind == "rejected"
    assert reason in failure.message
    assert "private provider message" not in failure.message
    assert "private-provider-code" not in failure.message
    assert (request_id in failure.message) is (" " not in request_id)


def test_anthropic_third_party_extra_usage_reports_the_policy_without_provider_text() -> None:
    error = AnthropicError(
        "invalid_request_error",
        "Third-party apps now draw from your extra usage, not your plan limits. "
        "Private provider text.",
        None,
        "req_TestRequest12345",
    )

    failure = anthropic_failure(400, error, None)

    assert failure.kind == "rejected"
    assert failure.message == (
        "Anthropic requires extra usage for this third-party request (HTTP 400). "
        "Anthropic request ID req_TestRequest12345."
    )


async def test_anthropic_rate_limit_carries_the_wait_and_is_sent_again_after_it() -> None:
    sleeps = _Sleeps()
    script = _Script([_ANTHROPIC_FIXTURES["rate_limited"]])

    failure = await _failure("anthropic", [], retries=sleeps.retries(), script=script)

    assert failure.kind == "retry_later"
    assert failure.retry_after == 12
    assert sleeps.waits == [12, 12, 12]
    assert len(script.paths) == 4


async def test_anthropic_rate_limit_with_a_long_or_no_wait_is_not_sent_again() -> None:
    for headers in ({"retry-after": "45"}, {}):
        sleeps = _Sleeps()
        script = _Script([_Answer(429, _anthropic("rate_limit_error", "slow"), headers)])

        failure = await _failure("anthropic", [], retries=sleeps.retries(), script=script)

        assert failure.kind == "retry_later"
        assert len(script.paths) == 1
        assert sleeps.waits == []


async def test_anthropic_overloaded_is_sent_again_and_then_succeeds() -> None:
    sleeps = _Sleeps()
    script = _Script([_ANTHROPIC_FIXTURES["overloaded"], _Answer(200, _OK_ANTHROPIC)])

    async with (
        _server(script) as origin,
        _client("anthropic", origin, retries=sleeps.retries()) as client,
    ):
        assert await _ask(client) == "ok"

    assert len(script.paths) == 2
    assert sleeps.waits == pytest.approx([1.7948098711584])


async def test_anthropic_server_error_on_a_model_call_is_not_sent_again() -> None:
    sleeps = _Sleeps()
    script = _Script([_Answer(500, _anthropic("api_error", "Internal server error"))])

    failure = await _failure("anthropic", [], retries=sleeps.retries(), script=script)

    assert failure.kind == "unreachable"
    assert len(script.paths) == 1


async def test_anthropic_overloaded_in_the_middle_of_a_stream_means_retry_later() -> None:
    events = [
        {"type": "message_start", "message": {"id": "msg_stream_1", "content": []}},
        {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}},
    ]

    failure = await _failure("anthropic", [_Answer(events=events)], stream=True)

    assert failure.kind == "retry_later"
    _clean(failure, *_ANTHROPIC_CLEAN)


async def test_anthropic_wrong_key_is_invalid_on_test_and_on_listing() -> None:
    script = _Script([_ANTHROPIC_FIXTURES["invalid_key"]])
    async with _server(script) as origin, _client("anthropic", origin) as client:
        test = await client.test_connection()
        with pytest.raises(ProviderFailure) as listing:
            await client.list_models()

    assert not test.ok
    assert _KEY not in test.message
    assert "Check the key" in test.message
    assert listing.value.kind == "invalid_key"
    _clean(listing.value, *_ANTHROPIC_CLEAN)


@pytest.mark.parametrize("kind", ["anthropic", "gemini", "responses", "compatible"])
async def test_a_private_address_refusal_is_a_refusal_and_is_not_sent_again(kind: str) -> None:
    sleeps = _Sleeps()
    transport = SecureTransport("http://localhost:9", allow_private_network=False)
    retries = sleeps.retries()
    client: _Client
    if kind == "anthropic":
        client = AnthropicClient(transport, "model-test", _KEY, retries=retries)
    elif kind == "gemini":
        client = GeminiClient(transport, "gemini-test", _KEY, retries=retries)
    elif kind == "responses":
        client = OpenAIResponsesClient(transport, "model-test", _KEY, retries=retries)
    else:
        client = OpenAICompatibleChatClient(transport, "model-test", _KEY, retries=retries)
    async with client:
        with pytest.raises(ProviderFailure) as raised:
            await _ask(client)

    assert raised.value.kind == "rejected"
    assert raised.value.message == "This server does not allow requests to private addresses."
    assert sleeps.waits == []


# GeminiFailureTests ------------------------------------------------------------------------------------------------


def _gemini(status: int, name: str, message: str, details: list[object] | None = None) -> _Answer:
    error: dict[str, object] = {"code": status, "message": message, "status": name}
    if details is not None:
        error["details"] = details
    return _Answer(status, {"error": error})


_WRONG_KEY = _gemini(
    400,
    "INVALID_ARGUMENT",
    "API key not valid. Please pass a valid API key.",
    [
        {
            "@type": "type.googleapis.com/google.rpc.ErrorInfo",
            "reason": "API_KEY_INVALID",
            "domain": "googleapis.com",
        }
    ],
)


async def test_gemini_wrong_key_is_invalid_on_a_test_and_on_a_run() -> None:
    script = _Script([_WRONG_KEY])
    async with _server(script) as origin, _client("gemini", origin) as client:
        test = await client.test_connection()
    failure = await _failure("gemini", [_WRONG_KEY])

    assert not test.ok
    assert "key" in test.message
    assert _KEY not in test.message
    assert failure.kind == "invalid_key"
    _clean(failure, "API key not valid")


@pytest.mark.parametrize("status", [403, 401])
async def test_gemini_blocked_or_unauthenticated_key_is_invalid(status: int) -> None:
    answer = _gemini(status, "PERMISSION_DENIED", "Your API key was reported as leaked.")

    failure = await _failure("gemini", [answer])

    assert failure.kind == "invalid_key"


async def test_gemini_bad_request_not_about_the_key_is_a_rejection() -> None:
    answer = _gemini(400, "INVALID_ARGUMENT", "Unknown name \"x\" at 'generation_config'")

    failure = await _failure("gemini", [answer])

    assert failure.kind == "rejected"
    assert "400" in failure.message


async def test_gemini_rate_limit_is_retry_later_with_the_wait_the_body_names_and_is_sent_once() -> (
    None
):
    sleeps = _Sleeps()
    details: list[object] = [
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34.4s"}
    ]
    script = _Script([_gemini(429, "RESOURCE_EXHAUSTED", _PRIVATE, details)])

    failure = await _failure("gemini", [], retries=sleeps.retries(), script=script)

    assert failure.kind == "retry_later"
    assert failure.retry_after == 34.4
    _clean(failure, _PRIVATE)
    assert len(script.paths) == 1
    assert sleeps.waits == []


async def test_gemini_rate_limit_with_no_wait_is_retry_later_without_one() -> None:
    answer = _gemini(429, "RESOURCE_EXHAUSTED", "Resource has been exhausted (e.g. check quota).")

    failure = await _failure("gemini", [answer])

    assert failure.kind == "retry_later"
    assert failure.retry_after is None


async def test_gemini_empty_prepay_balance_is_out_of_credit() -> None:
    answer = _gemini(402, "RESOURCE_EXHAUSTED", "Your prepayment credits are depleted.")

    failure = await _failure("gemini", [answer])

    assert failure.kind == "out_of_credit"


async def test_gemini_server_fault_with_a_page_for_a_body_is_unreachable_and_sent_once() -> None:
    script = _Script([_Answer(503, raw=f"<html>{_PRIVATE}</html>".encode())])

    failure = await _failure("gemini", [], retries=_Sleeps().retries(), script=script)

    assert failure.kind == "unreachable"
    _clean(failure, _PRIVATE)
    assert len(script.paths) == 1


async def test_gemini_stream_error_event_is_mapped_by_its_code() -> None:
    events = [{"error": {"code": 429, "message": _PRIVATE, "status": "RESOURCE_EXHAUSTED"}}]

    failure = await _failure("gemini", [_Answer(events=events)], stream=True)

    assert failure.kind == "retry_later"
    _clean(failure, _PRIVATE)


# FailureMappingTests -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        ("rate_limit_exceeded", "retry_later"),
        ("insufficient_quota", "out_of_credit"),
        ("context_length_exceeded", "too_long"),
        ("server_error", "unreachable"),
        ("RateLimitExceeded", "retry_later"),
        ("slow_down", "retry_later"),
        ("server_is_overloaded", "retry_later"),
        ("invalid_prompt", "rejected"),
        (None, "rejected"),
        ("usage_limit_reached", "out_of_credit"),
        ("subscription_sharing_invalid_user", "invalid_key"),
    ],
)
def test_an_error_code_inside_a_responses_answer_maps_in_drovers_terms(
    code: str | None, kind: str
) -> None:
    assert failure_for(code).kind == kind


@pytest.mark.parametrize(
    ("code", "kind"),
    [("rate_limit_exceeded", "retry_later"), ("insufficient_quota", "out_of_credit")],
)
async def test_a_responses_stream_that_fails_is_a_failure_in_drovers_terms(
    code: str, kind: str
) -> None:
    failed: dict[str, Any] = {
        "type": "response.failed",
        "response": {"status": "failed", "error": {"code": code, "message": _PRIVATE}},
    }
    events = [{"type": "response.output_text.delta", "delta": "Hel"}, failed]

    failure = await _failure("responses", [_Answer(events=events)], stream=True)

    assert failure.kind == kind
    _clean(failure, _PRIVATE)


async def test_a_responses_error_event_is_a_failure_of_the_call() -> None:
    events = [{"type": "error", "code": "server_error", "message": "The server had an error."}]

    failure = await _failure("responses", [_Answer(events=events)], stream=True)

    assert failure.kind == "unreachable"


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, "invalid_key"), (403, "invalid_key"), (402, "out_of_credit"), (429, "retry_later")],
)
@pytest.mark.parametrize("provider", ["compatible", "responses"])
async def test_compatible_statuses_map_in_drovers_terms(
    provider: str, status: int, kind: str
) -> None:
    answer = _Answer(status, {"error": {"message": _PRIVATE, "code": "x"}})

    failure = await _failure(provider, [answer], retries=_Sleeps().retries())

    assert failure.kind == kind
    assert failure.status == status
    _clean(failure, _PRIVATE)


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        ("usage_limit_reached", "out_of_credit"),
        ("subscription_sharing_user_unavailable", "retry_later"),
        ("subscription_sharing_user_not_eligible", "rejected"),
    ],
)
async def test_a_plan_code_in_an_error_body_wins_over_the_status(code: str, kind: str) -> None:
    answer = _Answer(429, {"error": {"type": code, "message": _PRIVATE}})

    failure = await _failure("responses", [answer], retries=_Sleeps().retries())

    assert failure.kind == kind


# ResilienceTests ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("provider", ["compatible", "venice"])
async def test_does_not_send_a_model_call_again_after_a_server_error(provider: str) -> None:
    script = _Script([_Answer(500, {})])

    failure = await _failure(provider, [], retries=_Sleeps().retries(), script=script)

    assert failure.kind == "unreachable"
    assert len(script.paths) == 1


@pytest.mark.parametrize("provider", ["compatible", "venice"])
async def test_does_not_send_a_model_call_again_after_a_timeout(provider: str) -> None:
    script = _Script([_Answer(200, _OK_CHAT, delay=2)])
    retries = Retries(sleep=_Sleeps(), jitter=lambda: 0.5, attempt=0.15)

    failure = await _failure(provider, [], retries=retries, script=script)

    assert failure.kind == "unreachable"
    assert "too long" in failure.message
    assert len(script.paths) == 1


@pytest.mark.parametrize("provider", ["compatible", "venice"])
async def test_sends_a_model_call_again_after_a_rate_limit(provider: str) -> None:
    sleeps = _Sleeps()
    script = _Script([_Answer(429, {"error": "Rate limit exceeded"}), _Answer(200, _OK_CHAT)])

    async with (
        _server(script) as origin,
        _client(provider, origin, retries=sleeps.retries()) as client,
    ):
        assert await _ask(client) == "ok"

    assert len(script.paths) == 2


async def test_compatible_waits_the_retry_after_the_provider_names() -> None:
    sleeps = _Sleeps()
    script = _Script(
        [_Answer(429, {"error": "slow"}, headers={"Retry-After": "7"}), _Answer(200, _OK_CHAT)]
    )

    async with (
        _server(script) as origin,
        _client("compatible", origin, retries=sleeps.retries()) as client,
    ):
        assert await _ask(client) == "ok"

    assert sleeps.waits == [7]


async def test_a_rate_limit_that_lasts_is_retry_later_after_three_more_attempts() -> None:
    sleeps = _Sleeps()
    script = _Script([_Answer(429, {"error": "slow"}, headers={"Retry-After": "0"})])

    failure = await _failure("compatible", [], retries=sleeps.retries(), script=script)

    assert failure.kind == "retry_later"
    assert failure.retry_after == 0
    assert len(script.paths) == 4


async def test_a_wait_past_the_total_time_is_the_total_timeout() -> None:
    """The standard handler waits the Retry-After, and its total timeout ends the wait as "took too long"."""
    sleeps = _Sleeps()
    script = _Script([_Answer(429, {"error": "slow"}, headers={"Retry-After": "3600"})])

    failure = await _failure("compatible", [], retries=sleeps.retries(), script=script)

    assert failure.kind == "unreachable"
    assert "too long" in failure.message
    assert len(script.paths) == 1
    assert sleeps.waits == []


async def test_the_total_timeout_covers_every_attempt_and_wait() -> None:
    clock = _Clock()
    sleeps = _Sleeps(clock=clock)
    script = _Script([_Answer(503, {})])
    retries = Retries(sleep=sleeps, jitter=lambda: 0.5, clock=clock, total=5.0)

    async with _server(script) as origin, _client("compatible", origin, retries=retries) as client:
        with pytest.raises(ProviderFailure) as raised:
            await client.list_models()

    assert raised.value.kind == "unreachable"
    assert "too long" in raised.value.message
    assert sleeps.waits == pytest.approx([1.7948098711584, 2.186007094763358])
    assert len(script.paths) == 3


@pytest.mark.parametrize("provider", ["compatible", "venice", "anthropic", "gemini"])
async def test_sends_a_model_call_again_when_the_connection_never_reached_the_server(
    provider: str,
) -> None:
    sleeps = _Sleeps()
    async with _client(provider, "http://127.0.0.1:9", retries=sleeps.retries()) as client:
        with pytest.raises(ProviderFailure) as raised:
            await _ask(client)

    assert raised.value.kind == "unreachable"
    assert len(sleeps.waits) == 3


@pytest.mark.parametrize("provider", ["compatible", "venice"])
async def test_repeats_a_read_after_a_server_error(provider: str) -> None:
    sleeps = _Sleeps()
    script = _Script([_Answer(503, {}), _Answer(200, {"data": [{"id": "m"}]})])

    async with (
        _server(script) as origin,
        _client(provider, origin, retries=sleeps.retries()) as client,
    ):
        models = await client.list_models()

    assert [model.model_id for model in models] == ["m"]
    assert len(script.paths) > 1


def _reset_in(milliseconds: int) -> str:
    return str(int(datetime.now(UTC).timestamp() * 1000) + milliseconds)


async def test_venice_waits_for_the_rate_limit_reset_before_retrying() -> None:
    sleeps = _Sleeps()
    script = _Script(
        [
            _Answer(
                429,
                {"error": "Rate limit exceeded"},
                headers={"x-ratelimit-reset-requests": _reset_in(400)},
            ),
            _Answer(200, _OK_CHAT),
        ]
    )

    async with (
        _server(script) as origin,
        _client("venice", origin, retries=sleeps.retries()) as client,
    ):
        assert await _ask(client) == "ok"

    assert len(script.paths) == 2
    assert 0.25 < sleeps.waits[0] <= 0.4


async def test_venice_reports_a_long_rate_limit_as_retry_later_instead_of_waiting_it_out() -> None:
    sleeps = _Sleeps()
    script = _Script(
        [
            _Answer(
                429,
                {"error": "Rate limit exceeded"},
                headers={"x-ratelimit-reset-requests": _reset_in(45_000)},
            )
        ]
    )

    failure = await _failure("venice", [], retries=sleeps.retries(), script=script)

    assert failure.kind == "retry_later"
    assert failure.retry_after is not None and 40 < failure.retry_after <= 45
    assert len(script.paths) == 1


@pytest.mark.parametrize("name", ["x-ratelimit-resets", "x-ratelimit-reset-requests"])
def test_venice_reads_either_reset_header(name: str) -> None:
    now = datetime.fromtimestamp(1_794_400_000, UTC)

    assert venice_reset({name: str(1_794_400_000_000 + 10_000)}, now) == 10


def test_venice_waits_for_the_latest_reset_and_reads_none_without_headers() -> None:
    now = datetime.fromtimestamp(1_794_400_000, UTC)
    headers = {"x-ratelimit-resets": "1794400005000", "x-ratelimit-reset-requests": "1794400099000"}

    assert venice_reset(headers, now) == 99
    assert venice_reset({}, now) is None


# VeniceRefusalTests ------------------------------------------------------------------------------------------------

_VENICE_REFUSED = {
    "error": "Invalid request parameters",
    "details": {
        "_errors": [],
        "tools": {
            "_errors": [],
            "41": {
                "_errors": [],
                "function": {
                    "_errors": [],
                    "name": {
                        "_errors": [
                            f"String must contain at most 64 character(s), received '{_ECHO}'"
                        ]
                    },
                },
            },
        },
        "reasoning_effort": {
            "_errors": [
                f"Invalid enum value. Expected 'none' | 'low' | 'high' | 'max', received '{_ECHO}'"
            ]
        },
    },
    "venice_request_id": "01a270ea-394e-72e8-901f-6a8826d59061",
}
_VENICE_ECHO = {
    "error": {
        "code": "invalid_value",
        "type": "invalid_request_error",
        "param": "messages[1].content",
        "message": f"Bad content: {_ECHO}",
    }
}


@pytest.mark.parametrize("stream", [False, True])
async def test_venice_refused_request_names_the_fields_it_objected_to(stream: bool) -> None:
    failure = await _failure("venice", [_Answer(400, _VENICE_REFUSED)], stream=stream)

    assert failure.kind == "rejected"
    assert failure.status == 400
    assert failure.message.startswith(
        "The provider refused the request (HTTP 400): Invalid request parameters"
    )
    assert "tools.41.function.name: String must contain at most 64 character(s)" in failure.message
    assert (
        "reasoning_effort: Invalid enum value. Expected 'none' | 'low' | 'high' | 'max'"
        in failure.message
    )
    assert failure.reason is not None
    _clean(failure, _ECHO)


@pytest.mark.parametrize("stream", [False, True])
async def test_openai_shaped_refusal_shows_its_code_and_parameter_but_not_its_message(
    stream: bool,
) -> None:
    failure = await _failure("venice", [_Answer(400, _VENICE_ECHO)], stream=stream)

    assert failure.message == (
        "The provider refused the request (HTTP 400): invalid_value (messages[1].content)"
    )
    _clean(failure, _ECHO)


async def test_venice_context_length_refusal_is_the_conversation_being_too_long() -> None:
    body = {
        "error": "This model's maximum context length is 131072 tokens. "
        "Please reduce the length of the messages.",
        "details": {},
    }

    failure = await _failure("venice", [_Answer(400, body)], stream=True)

    assert failure.kind == "too_long"
    assert failure.status == 400


@pytest.mark.parametrize(
    "body",
    ["not json", {"detail": _ECHO}, {"error": {"message": _ECHO}}, {"error": "   "}],
)
def test_a_body_with_nothing_safe_to_show_gives_no_reason(body: object) -> None:
    assert refusal_reason(body) is None


def test_refusal_reason_field_names_issue_lists_and_limits() -> None:
    assert (
        refusal_reason(
            {"error": "Invalid", "details": {_ECHO.replace("-", " "): {"_errors": ["Required"]}}}
        )
        == "Invalid: ?: Required"
    )
    listed = {
        "error": "Invalid request",
        "details": {
            "issues": [
                {
                    "path": ["tools", 3, "function", "parameters"],
                    "message": "Expected object, received string",
                }
            ]
        },
    }
    assert refusal_reason(listed) == "Invalid request: tools.3.function.parameters: Expected object"
    four = {
        "error": "Invalid",
        "details": {
            "a": {"_errors": ["one"]},
            "b": {"_errors": ["two"]},
            "c": {"_errors": ["three"]},
            "d": {"_errors": ["four"]},
        },
    }
    assert refusal_reason(four) == "Invalid: a: one; b: two; c: three"


def test_the_run_error_code_is_the_engines() -> None:
    assert ProviderFailure("retry_later", "x").code == "retry_later"
    assert ProviderFailure("too_long", "x").code == "context_too_long"


def test_backoff_is_pollys_decorrelated_jitter_from_two_seconds() -> None:
    """RetryHelper.DecorrelatedJitterBackoffV2 with a fixed draw; the state carries from one retry to the next."""
    retries = Retries(jitter=lambda: 0.5)
    waits = []
    previous = 0.0
    for attempt in range(3):
        wait, previous = retries.backoff(attempt, previous)
        waits.append(wait)

    assert waits == pytest.approx([1.7948098711584, 2.186007094763358, 4.0714959252432665])


# ResilienceTests: circuit breaker ----------------------------------------------------------------------------------


@pytest.mark.usefixtures("_eager_breaker")
@pytest.mark.parametrize("provider", ["compatible", "venice"])
async def test_maps_a_paused_circuit_to_retry_later_without_a_vendor_exception(
    provider: str,
) -> None:
    script = _Script([_Answer(500, {})])
    last: ProviderFailure | None = None

    async with (
        _server(script) as origin,
        _client(provider, origin, retries=_Sleeps().retries()) as client,
    ):
        for _ in range(6):
            with pytest.raises(ProviderFailure) as raised:
                await _ask(client)
            last = raised.value

    assert last is not None
    assert last.kind == "retry_later"
    assert "paused" in last.message
    assert last.__cause__ is None
    assert len(script.paths) < 6


@pytest.mark.usefixtures("_eager_breaker")
@pytest.mark.parametrize("provider", ["compatible", "venice"])
async def test_does_not_count_rate_limits_toward_the_circuit(provider: str) -> None:
    script = _Script(
        [
            _Answer(
                429,
                {"error": "Rate limit exceeded"},
                headers={"x-ratelimit-reset-requests": _reset_in(60_000)},
            )
        ]
    )

    async with (
        _server(script) as origin,
        _client(provider, origin, retries=_Sleeps().retries()) as client,
    ):
        for _ in range(10):
            with pytest.raises(ProviderFailure) as raised:
                await _ask(client)

            assert raised.value.kind == "retry_later"
            assert "paused" not in raised.value.message


@pytest.mark.usefixtures("_eager_breaker")
async def test_one_endpoints_failures_do_not_pause_calls_to_another_endpoint() -> None:
    broken = _Script([_Answer(500, {})])
    healthy = _Script([_Answer(200, {"data": [{"id": "m"}]})])
    last: ProviderFailure | None = None

    async with (
        _server(broken) as broken_origin,
        _server(healthy) as healthy_origin,
        _client("compatible", broken_origin, retries=_Sleeps().retries()) as failing,
        _client("compatible", healthy_origin, retries=_Sleeps().retries()) as working,
    ):
        for _ in range(8):
            with pytest.raises(ProviderFailure) as raised:
                await failing.list_models()
            last = raised.value
        models = await working.list_models()

    assert last is not None
    assert "paused" in last.message
    assert [model.model_id for model in models] == ["m"]


@pytest.mark.usefixtures("_eager_breaker")
@pytest.mark.parametrize("provider", ["compatible", "venice"])
async def test_thirty_refusals_do_not_pause_an_allowed_call_to_the_same_host(provider: str) -> None:
    script = _Script([_Answer(200, {"data": [{"id": "m"}]})])

    async with _server(script) as served:
        # An address literal is refused when the transport is made; a name is refused when it resolves.
        origin = served.replace("127.0.0.1", "localhost")
        refusing = SecureTransport(origin, allow_private_network=False)
        client = (
            VeniceClient(refusing, "model-test", _KEY, retries=_Sleeps().retries())
            if provider == "venice"
            else OpenAICompatibleChatClient(
                refusing, "model-test", _KEY, retries=_Sleeps().retries()
            )
        )
        async with client:
            for _ in range(30):
                with pytest.raises(ProviderFailure) as raised:
                    await client.list_models()

                assert "paused" not in raised.value.message
        async with _client(provider, origin, retries=_Sleeps().retries()) as allowed:
            models = await allowed.list_models()

    assert [model.model_id for model in models] == ["m"]


def test_a_paused_circuit_lets_one_trial_through_after_the_break() -> None:
    clock = _Clock()
    breaker = resilience.CircuitBreaker(clock, minimum_throughput=2, failure_ratio=0.5)
    breaker.enter()
    breaker.record(True)
    breaker.enter()
    breaker.record(True)

    with pytest.raises(resilience.BrokenCircuit):
        breaker.enter()
    clock.now += resilience.BREAK_SECONDS
    breaker.enter()
    with pytest.raises(resilience.BrokenCircuit):
        breaker.enter()
    breaker.record(False)

    assert breaker.state == "closed"
    breaker.enter()


# The OpenAI-compatible stream, as the OpenAI SDK 2.15.0 reads it ---------------------------------------------------


async def test_an_error_chunk_in_a_compatible_stream_is_skipped_as_the_sdk_skips_it() -> None:
    """ProtocolChatClient streams through the OpenAI SDK. An {"error":...} chunk becomes an update with no choices
    (StreamingChatCompletionUpdate.Serialization.cs keeps the unknown "error" member aside), so it neither fails
    the call nor adds text, and its words never reach the answer."""
    script = _Script(
        [
            _Answer(
                events=[
                    {"choices": [{"index": 0, "delta": {"content": "Hel"}}]},
                    {"error": {"message": _ECHO, "type": "server_error"}},
                    {
                        "choices": [
                            {"index": 0, "delta": {"content": "lo"}, "finish_reason": "stop"}
                        ]
                    },
                ],
                done=True,
            )
        ]
    )

    async with _server(script) as origin, _client("compatible", origin) as client:
        assert await _ask(client, stream=True) == "Hello"

    assert len(script.paths) == 1


async def test_a_gemini_read_waits_the_retry_after_the_standard_handler_reads() -> None:
    """Gemini keeps the standard delay generator (HttpRetryStrategyOptions.cs:59-63): a read waits Retry-After."""
    sleeps = _Sleeps()
    script = _Script([_Answer(503, {}, headers={"Retry-After": "3"}), _Answer(200, {"models": []})])

    async with (
        _server(script) as origin,
        _client("gemini", origin, retries=sleeps.retries()) as client,
    ):
        await client.list_models()

    assert sleeps.waits == [3]
    assert len(script.paths) == 2


@pytest.mark.parametrize("plan", [None, "code", "browser"])
@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("param", ["reasoning_effort", "reasoning.effort", "reasoning.summary"])
async def test_responses_retries_without_rejected_reasoning_once_per_client(
    plan: Plan | None, stream: bool, param: str
) -> None:
    refusal = _Answer(400, {"error": {"type": "invalid_request_error", "param": param}})
    success = (
        _Answer(
            events=[
                {"type": "response.output_text.delta", "delta": "ok"},
                {"type": "response.completed", "response": {}},
            ]
        )
        if stream or plan
        else _Answer(
            body={
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}]
            }
        )
    )
    script = _Script([refusal, success])
    async with (
        _server(script) as origin,
        OpenAIResponsesClient(
            SecureTransport(origin, allow_private_network=True),
            "gpt-6.2-sol",
            _KEY,
            plan=plan,
        ) as client,
    ):
        assert await _ask(client, stream=stream) == "ok"
        assert await _ask(client, stream=stream) == "ok"
    original, retry, later = script.bodies
    assert original.pop("reasoning") == {"summary": "auto"}
    assert original == retry == later


@pytest.mark.parametrize(
    ("param", "attempts"), [("reasoning_effort", 2), ("tools", 1), ("input", 1)]
)
async def test_responses_keeps_the_final_refusal(param: str, attempts: int) -> None:
    script = _Script([_Answer(400, {"error": {"param": param, "message": _PRIVATE}})])
    failure = await _failure("responses", [], stream=True, script=script)
    assert len(script.paths) == attempts
    assert failure.status == 400 and param in str(failure)
    _clean(failure, _PRIVATE)


@pytest.mark.parametrize("param", ["reasoning.summary", "reasoning_effort"])
async def test_explicit_effort_survives_only_a_summary_refusal(param: str) -> None:
    script = _Script([_Answer(400, {"error": {"param": param}}), _Answer(body={"output": []})])
    async with _server(script) as origin, _client("responses", origin) as client:
        await client.get_response(
            [Message(role="user", contents=[Content.from_text("Hello")])],
            options=InferenceOptions(reasoning_effort="high"),
        )
    original, retry = script.bodies
    assert original["reasoning"] == {"summary": "auto", "effort": "high"}
    if param == "reasoning.summary":
        assert retry["reasoning"] == {"effort": "high"}
    else:
        assert "reasoning" not in retry


@pytest.mark.parametrize("shape", ["flat", "nested", "failed"])
async def test_opening_reasoning_refusal_retries_once_before_output(shape: str) -> None:
    error = {"code": "unsupported_value", "param": "reasoning.effort", "message": _PRIVATE}
    event: dict[str, Any] = {"type": "error", **error}
    if shape == "nested":
        event = {"type": "error", "error": error}
    elif shape == "failed":
        event = {"type": "response.failed", "response": {"error": error}}
    script = _Script(
        [
            _Answer(events=[{"type": "response.created"}, {"type": "response.in_progress"}, event]),
            _Answer(
                events=[
                    {"type": "response.output_text.delta", "delta": "ok"},
                    {"type": "response.completed", "response": {}},
                ]
            ),
        ]
    )
    async with (
        _server(script) as origin,
        OpenAIResponsesClient(
            SecureTransport(origin, allow_private_network=True),
            "gpt-6.2-sol",
            _KEY,
            api_efforts=("medium", "low"),
        ) as client,
    ):
        assert await _ask(client, stream=True) == "ok"
        assert await _ask(client, stream=True) == "ok"
    first, retry, later = script.bodies
    assert first["reasoning"]["effort"] == "medium"
    assert retry == later == {**first, "reasoning": {"effort": "low"}}


async def test_nested_context_failure_preserves_the_recovery_signal() -> None:
    event = {"type": "error", "error": {"type": "context_length_exceeded", "message": _PRIVATE}}
    failure = await _failure("responses", [_Answer(events=[event])], stream=True)
    assert failure.kind == "too_long"
    _clean(failure, _PRIVATE)


@pytest.mark.parametrize("prefix", [[], [{"type": "response.output_item.added"}]])
async def test_stream_refusal_keeps_safe_details_and_never_replays_work(
    prefix: list[dict[str, str]],
) -> None:
    error = {"code": "invalid_request_error", "param": "reasoning.summary", "message": _PRIVATE}
    script = _Script([_Answer(events=[*prefix, {"type": "error", "error": error}])])
    failure = await _failure("responses", [], stream=True, script=script)
    assert len(script.paths) == (1 if prefix else 2)
    assert failure.reason == "invalid_request_error (reasoning.summary)"
    _clean(failure, _PRIVATE)


@pytest.mark.parametrize("stream", [True, False])
async def test_failed_response_with_embedded_output_is_not_replayed(stream: bool) -> None:
    answer = {
        "status": "failed",
        "output": [{"type": "function_call"}],
        "error": {"code": "invalid_request_error", "param": "reasoning.summary"},
    }
    events = [{"type": "response.failed", "response": answer}]
    script = _Script([_Answer(events=events) if stream else _Answer(body=answer)])
    await _failure("responses", [], stream=stream, script=script)
    assert script.paths == ["/responses"]


async def test_unrelated_failed_answer_keeps_only_safe_details() -> None:
    error = {"code": "invalid_prompt", "param": "input", "message": _PRIVATE}
    script = _Script([_Answer(body={"status": "failed", "error": error})])
    failure = await _failure("responses", [], script=script)
    assert script.paths == ["/responses"]
    assert failure.reason == "invalid_prompt (input)"
    _clean(failure, _PRIVATE)


async def test_reasoning_error_after_output_never_replays_the_stream() -> None:
    script = _Script(
        [
            _Answer(
                events=[
                    {"type": "response.output_text.delta", "delta": "partial"},
                    {"type": "error", "code": "invalid_request_error", "param": "reasoning_effort"},
                ]
            )
        ]
    )
    await _failure("responses", [], stream=True, script=script)
    assert script.paths == ["/responses"]


def test_plan_defaults_respect_refresh_and_operator_restrictions() -> None:
    model = "gpt-6.2-sol"
    assert plan_default_effort(model, {}) == "low"
    assert plan_default_effort("gpt-6-sol", {}) == "medium"
    assert plan_default_effort("unknown", {}) is None
    assert plan_default_effort(model, {"reasoning": False}) is None
    assert plan_default_effort(model, {"reasoning_efforts": ["high"]}) is None
    assert plan_default_effort(model, {"reasoning_efforts": []}) is None
    assert (
        plan_default_effort(
            model, {"default_reasoning_effort": "medium", "reasoning_efforts": ["LOW", "Medium"]}
        )
        == "medium"
    )


@pytest.mark.parametrize("plan", ["code", "browser"])
@pytest.mark.parametrize(("chosen", "expected"), [("high", {"effort": "low"}), ("low", None)])
async def test_plan_retries_a_refused_level_with_a_distinct_default_once(
    plan: Plan, chosen: str, expected: dict[str, str] | None
) -> None:
    refusal = _Answer(
        400, {"error": {"type": "invalid_request_error", "param": "reasoning_effort"}}
    )
    success = _Answer(events=[{"type": "response.completed", "response": {}}])
    script = _Script([refusal, success])
    async with (
        _server(script) as origin,
        OpenAIResponsesClient(
            SecureTransport(origin, allow_private_network=True),
            "gpt-6.2-sol",
            _KEY,
            plan=plan,
            default_effort="low",
        ) as client,
    ):
        for _ in range(2):
            await client.get_response(
                [Message(role="user", contents=[Content.from_text("Hello")])],
                options=InferenceOptions(reasoning_effort=chosen),
            )
    first, retry, later = script.bodies
    assert first.pop("reasoning") == {"summary": "auto", "effort": chosen}
    assert retry == later
    assert retry.pop("reasoning", None) == expected
    assert retry == first


@pytest.mark.parametrize("compatible", [False, True])
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("chosen", [None, "none", "minimal", "high"])
async def test_api_key_sol_uses_responses_with_explicit_supported_effort_and_tools(
    monkeypatch: pytest.MonkeyPatch, compatible: bool, stream: bool, chosen: str | None
) -> None:
    from drover.agents.governance import ToolDefinition, build_tools
    from drover.providers import ProviderClientFactory, ProviderConfig

    success = (
        _Answer(
            events=[
                {"type": "response.output_text.delta", "delta": "ok"},
                {"type": "response.completed", "response": {}},
            ]
        )
        if stream
        else _Answer(
            body={
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}]
            }
        )
    )
    script = _Script([success])
    async with _server(script) as origin:

        def redirect(address: str, **kwargs: object) -> SecureTransport:
            assert address.rstrip("/") == "https://api.openai.com/v1"
            return SecureTransport(origin, allow_private_network=True)

        monkeypatch.setattr("drover.providers.SecureTransport", redirect)
        config = ProviderConfig(
            "openai_compatible" if compatible else "openai",
            "gpt-6.2-sol",
            "https://api.openai.com/v1/" if compatible else None,
            _KEY,
        )
        async with ProviderClientFactory.create(config) as client:
            assert isinstance(client, OpenAIResponsesClient)
            tools = build_tools(
                [
                    ToolDefinition(
                        "local.browser",
                        "local_browser",
                        "Use the browser",
                        {"type": "object", "properties": {}},
                    )
                ]
            )
            opts = InferenceOptions(tools=tools)
            if chosen is not None:
                opts["reasoning_effort"] = chosen
            prompt = [Message(role="user", contents=[Content.from_text("Try now")])]
            if stream:
                replies = client.get_response(prompt, stream=True, options=opts)
                assert "".join([update.text async for update in replies]) == "ok"
            else:
                assert (await client.get_response(prompt, options=opts)).text == "ok"
    assert script.paths == ["/responses"]
    (body,) = script.bodies
    assert body["tools"][0]["name"] == "local_browser"
    assert body["reasoning"]["effort"] == ("high" if chosen == "high" else "medium")
    assert "reasoning_effort" not in body


async def test_api_key_effort_rejection_uses_low_then_remembers_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from drover.providers import ProviderClientFactory, ProviderConfig

    refusal = _Answer(
        400,
        {
            "error": {
                "type": "invalid_request_error",
                "param": "reasoning_effort",
                "message": _PRIVATE,
            }
        },
    )
    script = _Script(
        [
            refusal,
            _Answer(
                events=[
                    {"type": "response.output_text.delta", "delta": "ok"},
                    {"type": "response.completed", "response": {}},
                ]
            ),
        ]
    )
    async with _server(script) as origin:
        monkeypatch.setattr(
            "drover.providers.SecureTransport",
            lambda *a, **kw: SecureTransport(origin, allow_private_network=True),
        )
        async with ProviderClientFactory.create(
            ProviderConfig("openai", "gpt-6.2-sol", api_key=_KEY)
        ) as client:
            assert isinstance(client, OpenAIResponsesClient)
            assert await _ask(client, stream=True) == "ok"
            assert await _ask(client, stream=True) == "ok"
    first, retry, later = script.bodies
    assert first.pop("reasoning")["effort"] == "medium"
    assert retry == later == {**first, "reasoning": {"effort": "low"}}


async def test_api_key_reports_rejected_levels_without_provider_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from drover.providers import ProviderClientFactory, ProviderConfig

    script = _Script(
        [
            _Answer(
                400,
                {
                    "error": {
                        "type": "invalid_request_error",
                        "param": "reasoning_effort",
                        "message": _PRIVATE,
                    }
                },
            )
        ]
    )
    async with _server(script) as origin:
        monkeypatch.setattr(
            "drover.providers.SecureTransport",
            lambda *a, **kw: SecureTransport(origin, allow_private_network=True),
        )
        async with ProviderClientFactory.create(
            ProviderConfig("openai", "gpt-6.2-sol", api_key=_KEY)
        ) as client:
            assert isinstance(client, OpenAIResponsesClient)
            with pytest.raises(ProviderFailure) as raised:
                await _ask(client, stream=True)
    assert script.paths == ["/responses", "/responses"]
    assert "medium, low" in str(raised.value)
    _clean(raised.value, _PRIVATE, _KEY)
