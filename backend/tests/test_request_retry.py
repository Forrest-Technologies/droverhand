"""One shorter retry when the provider refuses a request as too long, through the real framework.

Ported from ContextCheckTests.cs (engine): An_unknown_context_gets_one_shorter_retry_after_the_
provider_refuses_it (both cases) and A_single_oversized_message_is_refused_before_the_provider_is_
called, with MeteredModelClient.cs's rule that a refusal after output has started is not retried.
"""

from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from dataclasses import replace
from typing import Any

import pytest
from agent_framework import (
    BaseChatClient,
    ChatMiddlewareLayer,
    ChatResponse,
    ChatResponseUpdate,
    Content,
    FunctionInvocationLayer,
    Message,
    ResponseStream,
)
from agent_framework.observability import ChatTelemetryLayer

from drover.agents import (
    AgentRuntime,
    CanonicalMessage,
    MemorySessionStore,
    RunRequest,
    SessionKey,
    TextPart,
    ToolCallDecision,
    ToolCallRequest,
    ToolOutcome,
)
from drover.agents.events import StepEstimated, TextDelta
from drover.agents.fitting import FitOptions, message_tokens


class _TooLong(RuntimeError):
    pass


class _Stopped(ValueError):
    pass


class _Client(FunctionInvocationLayer, ChatTelemetryLayer, ChatMiddlewareLayer, BaseChatClient):
    OTEL_PROVIDER_NAME = "drover-tests"

    def __init__(self, refuse: set[int], *, after_output: bool = False) -> None:
        super().__init__()
        self.refuse = refuse
        self.after_output = after_output
        self.requests: list[list[Message]] = []

    def _inner_get_response(
        self,
        *,
        messages: Sequence[Message],
        stream: bool,
        options: Mapping[str, Any],
        **kwargs: Any,
    ) -> Awaitable[ChatResponse[Any]] | ResponseStream[ChatResponseUpdate, ChatResponse[Any]]:
        del options, kwargs
        call = len(self.requests)
        self.requests.append(list(messages))
        assert stream

        async def updates() -> AsyncIterator[ChatResponseUpdate]:
            if call in self.refuse:
                if self.after_output:
                    yield ChatResponseUpdate(role="assistant", contents=[Content.from_text("Par")])
                raise _TooLong("Too long.")
            yield ChatResponseUpdate(
                role="assistant", contents=[Content.from_text("Finished.")], finish_reason="stop"
            )

        return self._build_response_stream(updates())


class _Governor:
    async def decide(self, request: ToolCallRequest) -> ToolCallDecision:
        return ToolCallDecision("run")

    async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
        return ToolOutcome({"ok": True})


_LONG_ANSWER = "x" * 8000


def _request(context: int | None, messages: Sequence[CanonicalMessage] | None = None) -> RunRequest:
    return RunRequest(
        run_id="run-2",
        session_key=SessionKey("space-1", "user-1", "thread-1", "bot-1"),
        messages=messages
        or [
            CanonicalMessage("user", [TextPart("First")], run_id="run-1"),
            CanonicalMessage("assistant", [TextPart(_LONG_ANSWER)], run_id="run-1"),
            CanonicalMessage("user", [TextPart("Continue")]),
        ],
        fit=FitOptions("run-2", context_tokens=context, keep_recent=1),
        model="sample",
        too_long=lambda message: _Stopped(message),
        refusals=(_TooLong,),
    )


async def _run(request: RunRequest, client: _Client) -> list[object]:
    return [
        event
        async for event in AgentRuntime().execute(
            request, client, _Governor(), MemorySessionStore()
        )
    ]


def _tokens(messages: list[Message]) -> int:
    return sum(message_tokens(m) for m in messages)


async def test_an_unknown_context_gets_one_shorter_retry_after_the_provider_refuses_it() -> None:
    client = _Client({0})

    events = await _run(_request(None), client)

    assert len(client.requests) == 2
    assert _tokens(client.requests[1]) < _tokens(client.requests[0])
    assert not any(_LONG_ANSWER in str(m.text) for m in client.requests[1])
    assert TextDelta("Finished.", None) in [
        TextDelta(e.text, None) for e in events if isinstance(e, TextDelta)
    ]
    # Each try is a step of its own, the second one shortened.
    steps = [e for e in events if isinstance(e, StepEstimated)]
    assert [s.shortened for s in steps] == [False, True]
    assert steps[1].estimated_input_tokens < steps[0].estimated_input_tokens


async def test_a_second_refusal_ends_the_run_as_too_long() -> None:
    client = _Client({0, 1})

    with pytest.raises(_Stopped, match="sample"):
        await _run(_request(None), client)

    assert len(client.requests) == 2
    assert _tokens(client.requests[1]) < _tokens(client.requests[0])


async def test_a_refusal_after_output_started_is_not_retried() -> None:
    client = _Client({0}, after_output=True)

    with pytest.raises(_Stopped):
        await _run(_request(None), client)

    assert len(client.requests) == 1


async def test_a_single_oversized_message_is_refused_before_the_provider_is_called() -> None:
    client = _Client(set())

    with pytest.raises(_Stopped):
        await _run(_request(2048, [CanonicalMessage("user", [TextPart("x" * 10_000)])]), client)

    assert client.requests == []


async def test_without_a_known_refusal_a_provider_failure_is_not_retried() -> None:
    client = _Client({0})
    request = replace(_request(None), refusals=())

    with pytest.raises(_TooLong):
        await _run(request, client)

    assert len(client.requests) == 1
