"""Offline proofs for the real Microsoft Agent Framework runtime."""

import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Literal

import asyncpg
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
    ApprovalRequested,
    ApprovalResponse,
    CanonicalMessage,
    MemoryCanonicalHistory,
    MemorySessionStore,
    RunFinished,
    RunRequest,
    SessionKey,
    TextDelta,
    TextPart,
    ToolCallDecision,
    ToolCallFinished,
    ToolCallRequest,
    ToolCallRequested,
    ToolDefinition,
    ToolOutcome,
    UsageRecorded,
)
from drover.agents.fitting import RunBudget
from drover.data import database_was_away
from drover.policy import UNLIMITED
from drover.redaction import Secrets


class _ScriptedChatClient(
    FunctionInvocationLayer, ChatTelemetryLayer, ChatMiddlewareLayer, BaseChatClient
):
    OTEL_PROVIDER_NAME = "drover-tests"

    def __init__(self, turns: Sequence[Sequence[Content]]) -> None:
        super().__init__()
        self._turns = list(turns)
        self.requests: list[list[Message]] = []
        self.offered_tools: list[bool] = []

    def _inner_get_response(
        self,
        *,
        messages: Sequence[Message],
        stream: bool,
        options: Mapping[str, Any],
        **kwargs: Any,
    ) -> Awaitable[ChatResponse[Any]] | ResponseStream[ChatResponseUpdate, ChatResponse[Any]]:
        del kwargs
        self.offered_tools.append(bool(options.get("tools")))
        self.requests.append(list(messages))
        if not self._turns:
            raise AssertionError("The scripted client received an unexpected model call.")
        update = ChatResponseUpdate(
            role="assistant",
            contents=self._turns.pop(0),
            finish_reason="stop",
        )
        if stream:
            return self._build_response_stream(_updates(update))

        async def response() -> ChatResponse[Any]:
            return ChatResponse.from_updates([update])

        return response()


class _Governor:
    def __init__(
        self,
        decisions: Mapping[str, ToolCallDecision] | None = None,
        outcomes: Mapping[str, ToolOutcome] | None = None,
    ) -> None:
        self._decisions = decisions or {}
        self._outcomes = outcomes or {}
        self.decided: list[ToolCallRequest] = []
        self.invoked: list[ToolCallRequest] = []

    async def decide(self, request: ToolCallRequest) -> ToolCallDecision:
        self.decided.append(request)
        return self._decisions.get(request.tool_name, ToolCallDecision("run"))

    async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
        self.invoked.append(request)
        return self._outcomes.get(request.tool_name, ToolOutcome({"ok": True}))


class _FailingGovernor(_Governor):
    async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
        self.invoked.append(request)
        raise RuntimeError("secret provider detail")


async def _updates(update: ChatResponseUpdate) -> AsyncIterator[ChatResponseUpdate]:
    yield update


def _request(
    *,
    tools: Sequence[ToolDefinition] = (),
    approvals: Sequence[ApprovalResponse] = (),
    messages: Sequence[CanonicalMessage] | None = None,
) -> RunRequest:
    return RunRequest(
        run_id="run-1",
        session_key=SessionKey("space-1", "user-1", "thread-1", "bot-1"),
        messages=([CanonicalMessage("user", [TextPart("Work")])] if messages is None else messages),
        tools=tools,
        approvals=approvals,
    )


def _tool(requires_approval: bool = False) -> ToolDefinition:
    return ToolDefinition(
        tool_id="tool-1",
        name="lookup",
        description="Look up a value.",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
        requires_approval=requires_approval,
    )


async def _collect(
    runtime: AgentRuntime,
    request: RunRequest,
    client: _ScriptedChatClient,
    governor: _Governor,
    sessions: MemorySessionStore,
    history: MemoryCanonicalHistory | None = None,
) -> list[object]:
    return [event async for event in runtime.execute(request, client, governor, sessions, history)]


async def test_plain_reply_streams_through_the_real_framework() -> None:
    client = _ScriptedChatClient(
        [
            [Content.from_text("Hel")],
        ]
    )

    events = await _collect(AgentRuntime(), _request(), client, _Governor(), MemorySessionStore())

    assert events == [TextDelta("Hel", None), RunFinished("completed")]
    assert client.requests[0][0].text == "Work"


async def test_usage_is_translated_without_framework_types() -> None:
    client = _ScriptedChatClient(
        [
            [
                Content(
                    type="usage",
                    usage_details={
                        "input_token_count": 10,
                        "output_token_count": 4,
                        "cache_read_input_token_count": 3,
                        "cache_creation_input_token_count": 2,
                        "reasoning_output_token_count": 1,
                    },
                ),
                Content.from_text("Done."),
            ]
        ]
    )

    events = await _collect(AgentRuntime(), _request(), client, _Governor(), MemorySessionStore())

    assert UsageRecorded(10, 4, 5, 1) in events


async def test_budget_is_current_only_on_the_outgoing_call_and_reserves_the_last_reply() -> None:
    client = _ScriptedChatClient(
        [
            [Content.from_function_call("call-1", "lookup", arguments={"query": "answer"})],
            [Content.from_text("It is 42.")],
        ]
    )
    history = MemoryCanonicalHistory()
    budgets = iter([RunBudget(0, 2, 0, 5000, 0, 8), RunBudget(1, 2, 450, 5000, 1, 8)])
    request = replace(_request(tools=[_tool()]), budget=lambda: next(budgets))
    events = await _collect(
        AgentRuntime(), request, client, _Governor(), MemorySessionStore(), history
    )
    assert client.offered_tools == [True, False]
    assert "model turns: 2 of 2" in client.requests[0][-2].text
    assert [m.role for m in client.requests[1][-3:]] == ["system", "assistant", "tool"]
    last = client.requests[1][-3].text
    assert "model turns: 1 of 2" in last
    assert "tokens: 4550 of 5000" in last
    assert "calls without usage reports: 7 of 8" in last
    assert "Answer now" in last
    assert sum("Run budget" in m.text for m in client.requests[1]) == 1
    assert "Run budget" not in repr(history.messages)
    assert events[-2:] == [TextDelta("It is 42.", None), RunFinished("completed")]


def test_token_and_unmetered_warnings_do_not_invent_a_turn_limit() -> None:
    unlimited = RunBudget(41, UNLIMITED, 800, UNLIMITED, 3, UNLIMITED)
    assert unlimited.notice(100) == ""
    metered = replace(unlimited, unmetered=0, unmetered_limit=200)
    assert metered.notice(100) == ""
    assert "199 of 200" in replace(metered, unmetered=1).notice(100)
    assert "1 of 1" in replace(metered, unmetered_limit=1).notice(100)
    for budget in (replace(unlimited, token_limit=1000), replace(unlimited, unmetered_limit=4)):
        assert "Answer now" in budget.notice(100)
        assert "model turns" not in budget.notice(100)


async def test_unlimited_run_answers_after_more_than_forty_tool_rounds() -> None:
    client = _ScriptedChatClient(
        [
            *[
                [Content.from_function_call(f"call-{i}", "lookup", arguments={"query": str(i)})]
                for i in range(41)
            ],
            [Content.from_text("All results collected.")],
        ]
    )
    governor = _Governor()
    events = await _collect(
        AgentRuntime(), _request(tools=[_tool()]), client, governor, MemorySessionStore()
    )
    assert len(governor.invoked) == 41
    assert events[-2:] == [TextDelta("All results collected.", None), RunFinished("completed")]


async def test_allowed_tool_is_gated_invoked_and_returned_to_the_model() -> None:
    client = _ScriptedChatClient(
        [
            [Content.from_function_call("call-1", "lookup", arguments={"query": "answer"})],
            [Content.from_text("It is 42.")],
        ]
    )
    governor = _Governor(outcomes={"lookup": ToolOutcome({"answer": 42})})

    events = await _collect(
        AgentRuntime(),
        _request(tools=[_tool()]),
        client,
        governor,
        MemorySessionStore(),
    )

    assert governor.decided[0].arguments == {"query": "answer"}
    assert governor.invoked == governor.decided
    assert any(isinstance(event, ToolCallRequested) for event in events)
    assert any(isinstance(event, ToolCallFinished) and not event.is_error for event in events)
    assert events[-2:] == [TextDelta("It is 42.", None), RunFinished("completed")]
    assert any(
        content.type == "function_result"
        for message in client.requests[1]
        for content in message.contents
    )


async def test_refused_tool_never_invokes_the_governor() -> None:
    client = _ScriptedChatClient(
        [
            [Content.from_function_call("call-1", "lookup", arguments={"query": "secret"})],
            [Content.from_text("I cannot.")],
        ]
    )
    governor = _Governor(decisions={"lookup": ToolCallDecision("refuse", "No grant.")})

    events = await _collect(
        AgentRuntime(),
        _request(tools=[_tool()]),
        client,
        governor,
        MemorySessionStore(),
    )

    assert governor.invoked == []
    assert any(isinstance(event, ToolCallFinished) and event.is_error for event in events)


async def test_gate_rewrites_arguments_before_invocation_and_event_emission() -> None:
    client = _ScriptedChatClient(
        [
            [Content.from_function_call("call-1", "lookup", arguments={"query": "private"})],
            [Content.from_text("Done.")],
        ]
    )
    governor = _Governor(
        decisions={"lookup": ToolCallDecision("run", arguments={"query": "[removed]"})}
    )

    events = await _collect(
        AgentRuntime(),
        _request(tools=[_tool()]),
        client,
        governor,
        MemorySessionStore(),
    )

    assert governor.invoked[0].arguments == {"query": "[removed]"}
    requested = next(event for event in events if isinstance(event, ToolCallRequested))
    assert "private" not in requested.arguments
    assert requested.arguments == '{"query":"[removed]"}'


async def test_tool_failure_is_redacted_and_reported_as_an_error() -> None:
    client = _ScriptedChatClient(
        [
            [Content.from_function_call("call-1", "lookup", arguments={"query": "x"})],
            [Content.from_text("It failed.")],
        ]
    )

    events = await _collect(
        AgentRuntime(),
        _request(tools=[_tool()]),
        client,
        _FailingGovernor(),
        MemorySessionStore(),
    )

    finished = next(event for event in events if isinstance(event, ToolCallFinished))
    assert finished.is_error
    assert "secret provider detail" not in finished.result
    assert "The tool failed." in finished.result


class _AwayGovernor(_Governor):
    """A governor whose database goes away: as the tool runs, or as a refusal is recorded."""

    async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
        self.invoked.append(request)
        raise asyncpg.ConnectionDoesNotExistError("connection was closed")

    async def refused(
        self, call: str, model_name: str, reason: str, *, held: ApprovalRequested | None
    ) -> None:
        raise asyncpg.ConnectionDoesNotExistError("connection was closed")


@pytest.mark.parametrize("verdict", ["run", "refuse"])
async def test_a_database_that_goes_away_in_a_tool_call_ends_the_execution(
    verdict: Literal["run", "refuse"],
) -> None:
    client = _ScriptedChatClient(
        [
            [Content.from_function_call("call-1", "lookup", arguments={"query": "x"})],
            [Content.from_text("The tool failed, so I stop.")],
        ]
    )
    governor = _AwayGovernor({"lookup": ToolCallDecision(verdict, "No.")})

    with pytest.raises(Exception, match="database") as raised:
        await _collect(
            AgentRuntime(), _request(tools=[_tool()]), client, governor, MemorySessionStore()
        )

    assert database_was_away(raised.value)
    assert len(client.requests) == 1, "the model is not told that the tool failed"


class _SlowGovernor(_Governor):
    """A governor whose tool gives its own statement a time limit, as a search does."""

    async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
        self.invoked.append(request)
        raise asyncpg.QueryCanceledError("canceling statement due to statement timeout")


async def test_a_tool_whose_own_time_limit_ran_out_has_failed_and_the_model_goes_on() -> None:
    client = _ScriptedChatClient(
        [
            [Content.from_function_call("call-1", "lookup", arguments={"query": "x"})],
            [Content.from_text("I could not search.")],
        ]
    )

    events = await _collect(
        AgentRuntime(), _request(tools=[_tool()]), client, _SlowGovernor(), MemorySessionStore()
    )

    assert ToolCallFinished("call-1", True, '{"error":"The tool failed."}') in events
    assert events[-1] == RunFinished("completed")


async def test_approval_survives_a_new_runtime_and_runs_exactly_once() -> None:
    sessions = MemorySessionStore()
    history = MemoryCanonicalHistory()
    first_client = _ScriptedChatClient(
        [[Content.from_function_call("call-1", "lookup", arguments={"query": "private"})]]
    )
    first_governor = _Governor(
        decisions={"lookup": ToolCallDecision("run", arguments={"query": "[removed]"})}
    )

    first = await _collect(
        AgentRuntime(),
        _request(tools=[_tool(requires_approval=True)]),
        first_client,
        first_governor,
        sessions,
        history,
    )

    approval = next(event for event in first if isinstance(event, ApprovalRequested))
    assert first[-1] == RunFinished("waiting")
    assert first_governor.invoked == []
    saved = await sessions.load(_request().session_key)
    assert saved is not None
    assert "private" not in json.dumps(saved)

    second_client = _ScriptedChatClient([[Content.from_text("Approved and finished.")]])
    second_governor = _Governor(outcomes={"lookup": ToolOutcome({"answer": 42})})
    complete_context = [
        CanonicalMessage("user", [TextPart("Work")]),
        *history.messages,
    ]
    resumed = await _collect(
        AgentRuntime(),
        _request(
            tools=[_tool(requires_approval=True)],
            approvals=[ApprovalResponse(approval.request_id, True)],
            messages=complete_context,
        ),
        second_client,
        second_governor,
        sessions,
        history,
    )

    assert len(second_governor.invoked) == 1
    assert second_governor.invoked[0].approved
    assert second_governor.invoked[0].arguments == {"query": "[removed]"}
    assert resumed[-1] == RunFinished("completed")
    assert sum(message.text == "Work" for message in second_client.requests[0]) == 1
    assert any(message.role == "assistant" for message in history.messages)


async def test_denied_approval_never_invokes_the_tool() -> None:
    sessions = MemorySessionStore()
    first_client = _ScriptedChatClient(
        [[Content.from_function_call("call-1", "lookup", arguments={"query": "answer"})]]
    )
    asked = await _collect(
        AgentRuntime(),
        _request(tools=[_tool(requires_approval=True)]),
        first_client,
        _Governor(),
        sessions,
    )
    approval = next(event for event in asked if isinstance(event, ApprovalRequested))
    second_client = _ScriptedChatClient([[Content.from_text("Not run.")]])
    governor = _Governor()

    resumed = await _collect(
        AgentRuntime(),
        _request(
            tools=[_tool(requires_approval=True)],
            approvals=[ApprovalResponse(approval.request_id, False)],
        ),
        second_client,
        governor,
        sessions,
    )

    assert governor.invoked == []
    assert resumed[-1] == RunFinished("completed")


async def test_rule_refused_approval_call_is_settled_without_asking_a_person() -> None:
    client = _ScriptedChatClient(
        [
            [Content.from_function_call("call-1", "lookup", arguments={"query": "private"})],
            [Content.from_text("I cannot.")],
        ]
    )
    governor = _Governor(decisions={"lookup": ToolCallDecision("refuse", "Blocked by policy.")})

    events = await _collect(
        AgentRuntime(),
        _request(tools=[_tool(requires_approval=True)]),
        client,
        governor,
        MemorySessionStore(),
    )

    assert not any(isinstance(event, ApprovalRequested) for event in events)
    assert governor.invoked == []
    assert events[-1] == RunFinished("completed")


async def test_unknown_approval_is_rejected_before_the_model_or_tool_runs() -> None:
    client = _ScriptedChatClient([[Content.from_text("unexpected")]])
    governor = _Governor()

    with pytest.raises(ValueError, match="Unknown approval request"):
        await _collect(
            AgentRuntime(),
            _request(
                tools=[_tool(requires_approval=True)],
                approvals=[ApprovalResponse("unknown", True)],
            ),
            client,
            governor,
            MemorySessionStore(),
        )

    assert client.requests == []
    assert governor.invoked == []


async def test_duplicate_tool_names_fail_before_a_model_call() -> None:
    request = _request(tools=[_tool(), _tool()])
    client = _ScriptedChatClient([[Content.from_text("unexpected")]])

    with pytest.raises(ValueError, match="Tool names must be unique"):
        await _collect(AgentRuntime(), request, client, _Governor(), MemorySessionStore())

    assert client.requests == []


async def test_reusable_consent_invokes_only_the_bound_call_without_another_card() -> None:
    client = _ScriptedChatClient(
        [
            [Content.from_function_call("call-1", "lookup", arguments={"query": "requested"})],
            [Content.from_text("Finished.")],
        ]
    )
    governor = _Governor(
        decisions={
            "lookup": ToolCallDecision("run", arguments={"query": "bound"}, reuse_consent=True)
        }
    )
    events = await _collect(
        AgentRuntime(),
        _request(tools=[_tool(requires_approval=True)]),
        client,
        governor,
        MemorySessionStore(),
    )
    assert not any(isinstance(event, ApprovalRequested) for event in events)
    assert len(governor.invoked) == 1
    assert governor.invoked[0].arguments == {"query": "bound"}
    assert events[-1] == RunFinished("completed")


async def test_reused_consent_keeps_other_calls_waiting_for_a_person() -> None:
    from uuid import uuid4

    from drover.agents.events import ApprovalRule

    rule = ApprovalRule(uuid4(), "Confirm", "Ask before reading")

    class Partial(_Governor):
        async def decide(self, request: ToolCallRequest) -> ToolCallDecision:
            if request.call_id == "private":
                return ToolCallDecision("run", rule=rule)
            return ToolCallDecision("run", reuse_consent=True)

    client = _ScriptedChatClient(
        [
            [
                Content.from_function_call("reusable", "lookup", arguments={"query": "allowed"}),
                Content.from_function_call("private", "lookup", arguments={"query": "ask"}),
            ],
            [Content.from_text("First result.")],
        ]
    )
    governor = Partial()
    sessions = MemorySessionStore()
    history = MemoryCanonicalHistory()
    events = await _collect(
        AgentRuntime(), _request(tools=[_tool(True)]), client, governor, sessions, history
    )
    pending = [event for event in events if isinstance(event, ApprovalRequested)]
    assert [event.call_id for event in pending] == ["private"]
    assert pending[0].rule == rule
    assert events[-1] == RunFinished("waiting")
    assert all(call.call_id == "reusable" for call in governor.invoked)
    await _collect(
        AgentRuntime(),
        _request(
            tools=[_tool(True)],
            approvals=[ApprovalResponse(pending[0].request_id, True)],
            messages=[CanonicalMessage("user", [TextPart("Work")]), *history.messages],
        ),
        _ScriptedChatClient([[Content.from_text("Done.")]]),
        governor,
        sessions,
        history,
    )
    assert sorted(call.call_id for call in governor.invoked) == ["private", "reusable"]


async def test_the_runs_model_key_is_removed_from_tool_arguments_and_results() -> None:
    # RunExecutor's session Redactor holds the run's own key; a key of no known shape is found
    # only by its exact value (RunGovernor redacts results, RunSession redacts arguments).
    key = "AIza" + secrets.token_urlsafe(26)
    client = _ScriptedChatClient(
        [
            [Content.from_function_call("call-1", "lookup", arguments={"query": key})],
            [Content.from_text("Done.")],
        ]
    )
    governor = _Governor(outcomes={"lookup": ToolOutcome({"echo": f"key={key}"})})
    request = replace(_request(tools=[_tool()]), secrets=(key,))

    events = await _collect(AgentRuntime(), request, client, governor, MemorySessionStore())

    assert governor.invoked[0].arguments == {"query": "[redacted]"}
    finished = next(event for event in events if isinstance(event, ToolCallFinished))
    assert key not in finished.result
    assert "key=[redacted]" in finished.result
    assert all(key not in str(message) for request in client.requests for message in request)
    assert key not in repr(request)


async def test_a_token_renewed_during_the_run_is_removed_from_the_calls_after_it() -> None:
    # RenewingChatClient hands a renewed token to redactor.Remember: the run's ToolGate holds the
    # run's Secrets, not a copy, so a token told during the model call is removed from the call.
    renewed = "renewed-" + secrets.token_urlsafe(24)
    held = Secrets()

    class _Renewing(_ScriptedChatClient):
        def _inner_get_response(self, **kwargs: Any) -> Any:
            held.remember(renewed)
            return super()._inner_get_response(**kwargs)

    client = _Renewing(
        [
            [Content.from_function_call("call-1", "lookup", arguments={"query": renewed})],
            [Content.from_text("Done.")],
        ]
    )
    governor = _Governor(outcomes={"lookup": ToolOutcome({"echo": f"token={renewed}"})})
    request = replace(_request(tools=[_tool()]), secrets=held)

    events = await _collect(AgentRuntime(), request, client, governor, MemorySessionStore())

    assert governor.invoked[0].arguments == {"query": "[redacted]"}
    finished = next(event for event in events if isinstance(event, ToolCallFinished))
    assert renewed not in finished.result


async def test_a_settled_call_is_given_as_its_row_says_and_answered_when_nothing_answered_it() -> (
    None
):
    """ToolCallLedger.PreferRows: a settled call's result is its row's, whatever was made for it,
    and a call of the round left with no result is answered from its row, after its call."""
    from agent_framework import ChatContext, Content, Message

    from drover.agents.governance import ERROR_PROPERTY
    from drover.agents.runtime import SettledResults

    settled = SettledResults({"a": ({"error": "Stopped."}, True), "b": ({"ok": 1}, False)})
    asked = Message(
        role="assistant",
        contents=[
            Content.from_function_call("a", "x", arguments={}),
            Content.from_function_call("b", "x", arguments={}),
        ],
    )
    made = Message(role="tool", contents=[Content.from_function_result("a", result="rejected")])
    original = [Message(role="user", contents=[Content.from_text("Hi")]), asked, made]
    context = ChatContext(client=None, messages=original, options={})  # type: ignore[arg-type]
    seen: list[Message] = []

    async def call() -> None:
        seen.extend(context.messages)

    await settled.process(context, call)

    assert context.messages is original
    assert [m.role for m in seen] == ["user", "assistant", "tool", "tool"]
    assert [(c.call_id, c.result) for c in seen[2].contents + seen[3].contents] == [
        ("b", '{"ok":1}'),
        ("a", '{"error":"Stopped."}'),
    ]
    assert seen[3].contents[0].additional_properties == {ERROR_PROPERTY: True}


async def test_tool_frame_only_reaches_the_next_model_call() -> None:
    from drover.agents.fitting import FitOptions

    client = _ScriptedChatClient(
        [
            [Content.from_function_call("frame", "lookup", arguments={"query": "capture"})],
            [Content.from_function_call("next", "lookup", arguments={"query": "read"})],
            [Content.from_text("OK")],
        ]
    )

    class Capture(_Governor):
        async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
            if request.call_id == "frame":
                return ToolOutcome({"width": 1}, picture=(b"sample", "image/png"))
            return ToolOutcome({"text": "ok"})

    request = replace(_request(tools=[_tool()]), fit=FitOptions("run-1"))
    sessions = MemorySessionStore()
    history = MemoryCanonicalHistory()
    events = await _collect(AgentRuntime(), request, client, Capture(), sessions, history)
    assert [
        [c.uri for m in turn for c in m.contents if c.type == "data"] for turn in client.requests
    ] == [[], ["data:image/png;base64,c2FtcGxl"], []]
    assert "c2FtcGxl" not in repr(
        (events, await sessions.load(request.session_key), await history.load())
    )
