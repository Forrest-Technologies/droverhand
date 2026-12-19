"""What the model is sent for a tool's result, and where whether it failed is kept.

The reference server sends the model a tool's result itself, and a failure as ``{"error": ..}``
(ToolGate.cs, Finish; ToolCallLedger.Error). Whether a result failed travels beside it: the run's
record (RunContext.RecordOutcome, WasError) and, for a stored result, the content
(MessageParts.ToolResult). Earlier versions of this server sent ``{"is_error":..,"value":..}``;
a session kept by one of them is still read, and its results are then sent as themselves.
What clients see (events, message rows) does not change: the events are checked here, and
the rows are written from the governor's outcome, not from what the model is sent.
"""

import json
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from typing import Any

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
    MemoryCanonicalHistory,
    MemorySessionStore,
    RunRequest,
    SessionKey,
    TextPart,
    ToolCallDecision,
    ToolCallFinished,
    ToolCallRequest,
    ToolDefinition,
    ToolOutcome,
)
from drover.agents.fitting import fold_repeats, spill
from drover.agents.governance import ERROR_PROPERTY, ToolOutcomes, tool_result
from drover.agents.history import (
    ToolResultPart,
    _from_framework,
    to_framework_messages,
)
from drover.agents.runtime import mark_results, migrate_results

_KEY = SessionKey("space-1", "user-1", "thread-1", "bot-1")


class _Client(FunctionInvocationLayer, ChatTelemetryLayer, ChatMiddlewareLayer, BaseChatClient):
    OTEL_PROVIDER_NAME = "drover-tests"

    def __init__(self, turns: Sequence[Sequence[Content]]) -> None:
        super().__init__()
        self._turns = list(turns)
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
        self.requests.append(list(messages))
        update = ChatResponseUpdate(
            role="assistant", contents=list(self._turns.pop(0)), finish_reason="stop"
        )
        if stream:
            return self._build_response_stream(_one(update))

        async def whole() -> ChatResponse[Any]:
            return ChatResponse.from_updates([update])

        return whole()


async def _one(update: ChatResponseUpdate) -> AsyncIterator[ChatResponseUpdate]:
    yield update


class _Governor:
    def __init__(
        self,
        outcomes: Mapping[str, ToolOutcome],
        decisions: Mapping[str, ToolCallDecision] | None = None,
    ) -> None:
        self._outcomes = outcomes
        self._decisions = decisions or {}

    async def decide(self, request: ToolCallRequest) -> ToolCallDecision:
        return self._decisions.get(request.tool_name, ToolCallDecision("run"))

    async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
        return self._outcomes[request.tool_name]


def _tool(name: str) -> ToolDefinition:
    return ToolDefinition(f"id-{name}", name, name, {"type": "object", "properties": {}})


def _results(request: Sequence[Message]) -> dict[str, object]:
    return {
        content.call_id or "": content.result
        for message in request
        for content in message.contents
        if content.type == "function_result"
    }


def _calls(*names: str) -> list[Content]:
    return [Content.from_function_call(f"c-{name}", name, arguments={}) for name in names]


async def _run(
    client: _Client,
    governor: _Governor,
    tools: Sequence[str],
    sessions: MemorySessionStore | None = None,
) -> list[object]:
    request = RunRequest(
        "run-1",
        _KEY,
        [CanonicalMessage("user", [TextPart("Work")])],
        [_tool(name) for name in tools],
    )
    return [
        event
        async for event in AgentRuntime().execute(
            request,
            client,
            governor,
            sessions or MemorySessionStore(),
            MemoryCanonicalHistory(),
        )
    ]


async def test_the_model_reads_each_result_itself_and_each_failure_as_its_error() -> None:
    outcomes = {
        "lookup": ToolOutcome({"answer": 42, "city": "Zoë"}),
        "say": ToolOutcome("plain words"),
        "broken": ToolOutcome({"error": "The disk is full."}, is_error=True),
        # A tool's own result shaped like the old wrapper is its result, not a wrapper.
        "shaped": ToolOutcome({"value": 1, "is_error": True}),
    }
    client = _Client([_calls("lookup", "say", "broken", "shaped", "refused"), [_text("Done")]])
    governor = _Governor(outcomes, {"refused": ToolCallDecision("refuse", "No grant.")})

    events = await _run(client, governor, [*outcomes, "refused"])

    assert _results(client.requests[1]) == {
        "c-lookup": '{"answer":42,"city":"Zoë"}',
        "c-say": '"plain words"',
        "c-broken": '{"error":"The disk is full."}',
        "c-shaped": '{"value":1,"is_error":true}',
        "c-refused": '{"error":"No grant."}',
    }
    finished = {e.call_id: e for e in events if isinstance(e, ToolCallFinished)}
    # The events read exactly as they did when the model was sent the wrapper.
    assert {call: (e.is_error, e.result) for call, e in finished.items()} == {
        "c-lookup": (False, '{"answer":42,"city":"Zo\\u00eb"}'),
        "c-say": (False, '"plain words"'),
        "c-broken": (True, '{"error":"The disk is full."}'),
        "c-shaped": (False, '{"is_error":true,"value":1}'),
        "c-refused": (True, '{"error":"No grant."}'),
    }


async def test_a_kept_session_keeps_no_result_for_a_later_run_to_read() -> None:
    """A later run reads each result, and whether it failed, from DroverHand's own messages
    (PostgresChatHistoryProvider); the session is working state and keeps no conversation."""
    sessions = MemorySessionStore()
    outcomes = {
        "lookup": ToolOutcome({"answer": 42}),
        "broken": ToolOutcome({"error": "x"}, is_error=True),
    }
    client = _Client([_calls("lookup", "broken"), [_text("Done")]])

    await _run(client, _Governor(outcomes), list(outcomes), sessions)

    kept = await sessions.load(_KEY)
    assert kept is not None
    assert _function_results(kept) == []
    # A result kept as working state still carries whether it failed.
    working: dict[str, object] = {
        "state": {
            "tool_approval": {"r": Content.from_function_result("c-broken", result="{}").to_dict()}
        }
    }
    failed = ToolOutcomes()
    failed.record("c-broken", True)
    assert [
        found["additional_properties"][ERROR_PROPERTY]
        for found in _function_results(mark_results(working, failed))
    ] == [True]


async def test_a_session_kept_with_the_old_wrapper_is_read_and_its_results_sent_as_themselves() -> (
    None
):
    legacy = _legacy_session(
        # As the gate sent it, and as an earlier version rebuilt a stored result.
        ("c-old", '{"is_error":false,"value":{"answer":42}}'),
        ("c-failed", '{"value": {"error": "gone"}, "is_error": true}'),
        # The framework's own error text was never wrapped.
        ("c-text", "Error: Requested function not found."),
    )
    read = {
        found["call_id"]: tool_result(Content.from_dict(found))
        for found in _function_results(migrate_results(json.loads(json.dumps(legacy))))
    }
    assert read == {
        "c-old": ({"answer": 42}, False),
        "c-failed": ({"error": "gone"}, True),
        "c-text": ("Error: Requested function not found.", False),
    }
    sessions = MemorySessionStore()
    await sessions.save(_KEY, legacy)
    client = _Client([[_text("Done")]])

    await _run(client, _Governor({}), [], sessions)

    # The framework's own copy of the conversation an earlier version kept is not replayed:
    # the run is given its request alone, read from DroverHand's own messages.
    assert [(m.role, m.text) for m in client.requests[0]] == [("user", "Work")]
    kept = await sessions.load(_KEY)
    assert kept is not None
    assert _function_results(kept) == []


def test_migrating_a_kept_session_leaves_current_results_alone() -> None:
    current: dict[str, object] = {
        "type": "function_result",
        "call_id": "c1",
        "result": '{"value":1,"is_error":true}',
        "additional_properties": {ERROR_PROPERTY: False},
    }
    stored: dict[str, object] = {
        "state": {"in_memory": {"messages": [{"contents": [dict(current)]}]}}
    }

    assert migrate_results(stored) == {
        "state": {"in_memory": {"messages": [{"contents": [current]}]}}
    }
    assert mark_results(stored, ToolOutcomes()) == stored


def test_a_stored_result_is_sent_as_itself_and_read_back_unchanged() -> None:
    parts = [ToolResultPart("c1", {"error": "gone"}, True), ToolResultPart("c2", "fine", False)]
    message = to_framework_messages([CanonicalMessage("tool", parts)])[0]

    assert [(c.result, c.additional_properties) for c in message.contents] == [
        ('{"error":"gone"}', {ERROR_PROPERTY: True}),
        ('"fine"', {ERROR_PROPERTY: False}),
    ]
    back = _from_framework(message)
    assert back is not None
    assert list(back.parts) == parts


def test_a_result_the_run_recorded_is_read_by_its_record() -> None:
    outcomes = ToolOutcomes()
    outcomes.record("c1", True)
    plain = Content.from_function_result("c1", result='{"is_error":false,"value":3}')

    # Recorded: the text is the result itself, however it is shaped.
    assert tool_result(plain, outcomes) == ({"is_error": False, "value": 3}, True)
    # Not recorded and not marked: a result an earlier version wrapped.
    assert tool_result(plain) == (3, False)
    assert tool_result(Content.from_function_result("c9", result="not json")) == (
        "not json",
        False,
    )


def test_identical_failures_the_run_recorded_are_not_folded() -> None:
    payload = json.dumps({"rows": "x" * 600})
    outcomes = ToolOutcomes()
    messages = [_text_message("user", "Go")]
    for call in ("one", "two"):
        outcomes.record(call, True)
        messages.append(
            Message(
                role="assistant", contents=[Content.from_function_call(call, "check", arguments={})]
            )
        )
        messages.append(
            Message(role="tool", contents=[Content.from_function_result(call, result=payload)])
        )
    messages.extend(_text_message("user", f"later {n}") for n in range(8))

    assert fold_repeats(messages, 2, outcomes) is messages
    # The same results, recorded as succeeded, are folded.
    fine = ToolOutcomes()
    fine.record("one", False)
    fine.record("two", False)
    assert fold_repeats(messages, 2, fine) is not messages


def test_a_long_result_is_measured_as_the_model_reads_it() -> None:
    marked = Content.from_function_result(
        "c1", result=json.dumps("x" * 40_000), additional_properties={ERROR_PROPERTY: True}
    )

    spilled = spill(Message(role="tool", contents=[marked]), 24_000).contents[0]

    assert str(spilled.result).startswith("[This result is 40,000 characters long.")
    # The shortened copy still says the result failed.
    assert tool_result(spilled) == (spilled.result, True)


def _text(text: str) -> Content:
    return Content.from_text(text)


def _text_message(role: str, text: str) -> Message:
    return Message(role=role, contents=[Content.from_text(text)])


def _legacy_session(*results: tuple[str, str]) -> dict[str, object]:
    messages: list[dict[str, object]] = []
    for call, text in results:
        messages.append(
            Message(
                role="assistant",
                contents=[Content.from_function_call(call, "gone", arguments={})],
            ).to_dict()
        )
        messages.append(
            Message(
                role="tool", contents=[Content.from_function_result(call, result=text)]
            ).to_dict()
        )
    return {
        "type": "session",
        "session_id": "s-1",
        "service_session_id": None,
        "state": {"in_memory": {"messages": messages}},
    }


def _function_results(value: object) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        if value.get("type") == "function_result":
            return [value]
        return [found for item in value.values() for found in _function_results(item)]
    if isinstance(value, list):
        return [found for item in value for found in _function_results(item)]
    return []
