"""tools_find, tools_use, tool_result_read and the shaped request through the real framework.

Ported from ToolLookupProofs.cs and ToolResultSpillTests.cs (engine): a looked-up call is the real
tool's call for the gate and every event, the model is never sent an unlisted tool or a call to
one, and a long result of the run's own tool is given shortened on every later call.
"""

import json
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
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
    ToolCallFinished,
    ToolCallPart,
    ToolCallRequest,
    ToolCallRequested,
    ToolDefinition,
    ToolOutcome,
    ToolResultPart,
)
from drover.agents.events import StepEstimated
from drover.agents.fitting import FitOptions
from drover.agents.governance import JsonValue


class _Client(FunctionInvocationLayer, ChatTelemetryLayer, ChatMiddlewareLayer, BaseChatClient):
    OTEL_PROVIDER_NAME = "drover-tests"

    def __init__(self, turns: Sequence[Sequence[Content]]) -> None:
        super().__init__()
        self._turns = list(turns)
        self.requests: list[list[Message]] = []
        self.tools: list[list[str]] = []

    def _inner_get_response(
        self,
        *,
        messages: Sequence[Message],
        stream: bool,
        options: Mapping[str, Any],
        **kwargs: Any,
    ) -> Awaitable[ChatResponse[Any]] | ResponseStream[ChatResponseUpdate, ChatResponse[Any]]:
        del kwargs
        self.requests.append(list(messages))
        self.tools.append([tool.name for tool in options.get("tools") or []])
        update = ChatResponseUpdate(
            role="assistant", contents=self._turns.pop(0), finish_reason="stop"
        )
        assert stream

        async def updates() -> AsyncIterator[ChatResponseUpdate]:
            yield update

        return self._build_response_stream(updates())


class _Governor:
    def __init__(self, outcomes: Mapping[str, ToolOutcome] | None = None) -> None:
        self.outcomes = outcomes or {}
        self.decided: list[str] = []
        self.invoked: list[ToolCallRequest] = []

    async def decide(self, request: ToolCallRequest) -> ToolCallDecision:
        self.decided.append(request.tool_name)
        return ToolCallDecision("run")

    async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
        self.invoked.append(request)
        return self.outcomes.get(request.tool_name, ToolOutcome({"ok": True}))


def _server(
    name: str, description: str, schema: Mapping[str, object] | None = None
) -> ToolDefinition:
    return ToolDefinition(
        f"id-{name}",
        name,
        description,
        schema or {"type": "object", "properties": {"id": {"type": "string"}}},
        defined_by_server=True,
    )


_TOOLS = [
    ToolDefinition("id-time", "time_now", "The time.", {"type": "object"}),
    _server("crm__update", "Changes a deal's stage."),
    _server("mail__send", "Sends an email."),
]


def _request(
    *,
    messages: Sequence[CanonicalMessage] | None = None,
    unlisted: frozenset[str] = frozenset({"crm__update", "mail__send"}),
    fit: FitOptions | None = None,
    read: Any = None,
) -> RunRequest:
    return RunRequest(
        run_id="run-1",
        session_key=SessionKey("space-1", "user-1", "thread-1", "bot-1"),
        messages=messages or [CanonicalMessage("user", [TextPart("Move deal 42")])],
        tools=_TOOLS,
        unlisted=unlisted,
        fit=fit,
        model="sample",
        read_result=read,
    )


async def _run(request: RunRequest, client: _Client, governor: _Governor) -> list[object]:
    return [
        event
        async for event in AgentRuntime().execute(request, client, governor, MemorySessionStore())
    ]


def _names(message: Message) -> list[str | None]:
    return [c.name for c in message.contents if c.type == "function_call"]


async def test_a_tools_use_call_reaches_the_real_tool_through_the_gate() -> None:
    client = _Client(
        [
            [
                Content.from_function_call(
                    "c1", "tools_use", arguments={"name": "crm__update", "arguments": {"id": "42"}}
                )
            ],
            [Content.from_text("Moved.")],
        ]
    )
    governor = _Governor()

    events = await _run(_request(), client, governor)

    assert governor.decided == ["crm__update"]
    assert [(r.call_id, r.tool_name, dict(r.arguments)) for r in governor.invoked] == [
        ("c1", "crm__update", {"id": "42"})
    ]
    assert ToolCallRequested("c1", "crm__update", '{"id":"42"}') in events
    # The model is sent only the listed tools and the lookup tools, on every call.
    assert client.tools == [["time_now", "tools_find", "tools_use"]] * 2
    # A call to a tool that is not listed goes back to the model as the tools_use call it made.
    shown = [c for m in client.requests[1] for c in m.contents if c.type == "function_call"]
    assert [(c.call_id, c.name) for c in shown] == [("c1", "tools_use")]
    assert shown[0].arguments == {"name": "crm__update", "arguments": {"id": "42"}}


async def test_a_wrong_tools_use_call_is_answered_with_the_schema_and_runs_nothing() -> None:
    client = _Client(
        [
            [
                Content.from_function_call(
                    "c1", "tools_use", arguments={"name": "crm__update", "arguments": {"id": 4}}
                )
            ],
            [Content.from_text("Sorry.")],
        ]
    )
    governor = _Governor()

    events = await _run(_request(), client, governor)

    assert governor.invoked == []
    finished = next(e for e in events if isinstance(e, ToolCallFinished))
    assert finished.is_error
    body = json.loads(finished.result)
    assert body["error"] == "crm__update: arguments.id must be a string, not a number."
    assert body["input_schema"]["properties"]["id"]["type"] == "string"


async def test_tools_find_reads_only_the_runs_unlisted_tools() -> None:
    client = _Client(
        [
            [Content.from_function_call("f1", "tools_find", arguments={"query": "send email"})],
            [Content.from_text("Found it.")],
        ]
    )
    governor = _Governor()

    events = await _run(_request(), client, governor)

    assert governor.decided == []
    assert ToolCallRequested("f1", "tools_find", '{"query":"send email"}') in events
    finished = next(e for e in events if isinstance(e, ToolCallFinished))
    assert [t["name"] for t in json.loads(finished.result)] == ["mail__send"]


async def test_a_run_within_the_limit_lists_every_tool_and_offers_no_lookup() -> None:
    client = _Client([[Content.from_text("Hi.")]])
    await _run(_request(unlisted=frozenset()), client, _Governor())
    assert client.tools == [["time_now", "crm__update", "mail__send"]]


async def test_a_long_result_of_the_runs_own_tool_is_spilled_on_every_later_call() -> None:
    text = "a" * 7_000 + "m" * 20_000 + "z" * 3_000
    client = _Client(
        [
            [Content.from_function_call("c1", "time_now", arguments={})],
            [Content.from_function_call("c2", "time_now", arguments={})],
            [Content.from_text("Done.")],
        ]
    )
    governor = _Governor({"time_now": ToolOutcome(text)})
    stored: dict[str, JsonValue] = {}

    async def load(call: str) -> tuple[bool, JsonValue]:
        return call in stored, stored.get(call)

    events = await _run(
        _request(unlisted=frozenset(), fit=FitOptions("run-1"), read=load), client, governor
    )

    seen = [
        [str(c.result) for m in request for c in m.contents if c.type == "function_result"]
        for request in client.requests
    ]
    assert seen[1][0].startswith("[This result is 30,000 characters long.")
    assert seen[2][0] == seen[1][0], "the model sees one version of a result on every call"
    assert "m" * 10 not in seen[2][0]
    # The runtime still reports, and stores, the whole result.
    finished = [e for e in events if isinstance(e, ToolCallFinished)]
    assert json.loads(finished[0].result) == text
    assert "tool_result_read" in client.tools[0]
    estimates = [e for e in events if isinstance(e, StepEstimated)]
    assert len(estimates) == 3
    assert estimates[1].estimated_input_tokens < 3_000
    assert not any(e.shortened for e in estimates)


async def test_an_earlier_runs_long_result_is_cut_to_its_opening() -> None:
    history = [
        CanonicalMessage("user", [TextPart("List them")], run_id="run-0"),
        CanonicalMessage("assistant", [ToolCallPart("old", "time_now", {})], run_id="run-0"),
        CanonicalMessage("tool", [ToolResultPart("old", "r" * 5_000, False)], run_id="run-0"),
        CanonicalMessage("user", [TextPart("Again")]),
    ]
    client = _Client([[Content.from_text("Hi.")]])

    await _run(
        _request(messages=history, unlisted=frozenset(), fit=FitOptions("run-1")),
        client,
        _Governor(),
    )

    result = next(
        str(c.result) for m in client.requests[0] for c in m.contents if c.type == "function_result"
    )
    assert result.startswith(
        "[This result is from an earlier turn. It was 5,000 characters long; only the first 500"
    )


async def test_a_request_past_the_context_is_fitted_and_says_so() -> None:
    history = [
        CanonicalMessage("system", [TextPart("Be brief.")]),
        CanonicalMessage("user", [TextPart("Start")], run_id="run-0"),
        CanonicalMessage("assistant", [TextPart("x" * 8_000)], run_id="run-0"),
        CanonicalMessage("user", [TextPart("y" * 400)], run_id="run-0"),
        CanonicalMessage("assistant", [TextPart("z" * 8_000)], run_id="run-0"),
        CanonicalMessage("user", [TextPart("Now")]),
    ]
    client = _Client([[Content.from_text("Hi.")]])

    events = await _run(
        _request(
            messages=history,
            unlisted=frozenset(),
            fit=FitOptions("run-1", context_tokens=2_000, output_tokens=200, keep_recent=1),
        ),
        client,
        _Governor(),
    )

    sent = [m.text for m in client.requests[0]]
    assert "x" * 8_000 not in sent
    assert "Earlier parts of this conversation were left out to fit this model." in sent
    assert sent[0] == "Be brief."
    estimate = next(e for e in events if isinstance(e, StepEstimated))
    assert estimate.shortened
    assert estimate.estimated_input_tokens <= 2_000


async def test_an_indivisible_request_fails_with_the_reason() -> None:
    client = _Client([[Content.from_text("Hi.")]])
    request = _request(
        messages=[CanonicalMessage("user", [TextPart("x" * 20_000)])],
        unlisted=frozenset(),
        fit=FitOptions("run-1", context_tokens=1_000),
    )
    with pytest.raises(Exception, match="Send a shorter message or fewer files"):
        await _run(request, client, _Governor())
