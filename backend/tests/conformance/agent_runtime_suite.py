"""What every agent runtime must do against a scripted model, ported from
tests/Drover.Adapters.Conformance/Agents/AgentRuntimeConformance.cs. "Kill" always means a new
host (a new runtime and model client sharing only the stores, the model's script and the tools),
never a retry inside one host.

Differences from the .NET protocol, so a reader can map one to the other:

- ``IAgentRuntime.Execute(run, governor)`` is ``drover.agents.AgentRuntime.execute(request,
  client, governor, sessions, history)``. A run is a ``RunRequest``; the governor is a
  ``ToolGovernor`` (``decide`` and ``invoke``); the stores are a ``SessionStore`` and a
  ``CanonicalHistory``. A tool's sensitivity is ``ToolDefinition.read_only``.
- ``ApprovalRequested``, ``ToolCallRequested``, ``ToolCallFinished``, ``TextDelta`` and
  ``RunFinished`` are drover.agents.events; ``RunOutcome.Completed`` is ``"completed"``.
- The canonical history holds what the runtime stored; the rig stores the person's message, as
  .NET's ``NewRun`` does (the runtime stores outputs only).

Not here, because in Python they are not the agent runtime's: the .NET runtime (Drover.Agents)
writes ``tool_calls`` rows, recovers a killed run, runs delegations and applies the governor's reply
rule; in Python those live in drover/worker (``Runner``, ``Governor``, ``recover``) above
``AgentRuntime``, which has no tool call rows, no reply rule and no delegation. Porting them needs
a rig over the worker with real PostgreSQL, so each is an API change at this boundary:
``A_reply_the_governor_rules_on_leaves_the_runtime_only_as_ruled``,
``An_approved_tool_cut_off_by_a_kill_is_reported_interrupted_not_rejected``,
``A_wrapped_call_cleared_without_a_person_runs_exactly_once``,
``History_saved_per_service_call_lets_a_killed_run_continue_without_repeating_a_finished_model_call``,
``A_tool_call_cut_off_by_a_kill_is_reported_interrupted_and_not_repeated``,
``A_cut_off_call_that_runs_again_gets_the_arguments_the_gate_left``,
``A_read_only_tool_call_cut_off_by_a_kill_runs_again_and_its_result_reaches_the_model``,
``A_cut_off_read_only_call_the_bot_may_no_longer_make_is_reported_interrupted``,
``A_call_id_reused_by_a_later_run_is_repaired_from_that_runs_own_row``,
``A_delegate_call_is_begun_run_and_completed_through_the_governor_and_its_result_is_the_tool_result``
and ``A_refused_delegation_runs_no_child_and_the_refusal_is_the_tool_result``. Of the scenarios
here, the ``ReadToolCalls`` assertions (a row's status) are left for the same reason; everything
the runtime itself shows (events, the model's requests, the tools run, what is stored) is asserted.
``An_approval_response_for_an_unknown_request_is_rejected_and_the_tool_never_runs``: the Python
runtime refuses the response by raising before the model or any tool runs, where .NET finishes the
run and marks the call denied; the suite holds the part both promise (rejected, never run).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal

from drover.agents import (
    AgentRuntime,
    ApprovalRequested,
    ApprovalResponse,
    CanonicalMessage,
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
)
from drover.agents.events import AgentEvent
from drover.agents.history import (
    CanonicalHistory,
    ReasoningPart,
    ToolCallPart,
    ToolResultPart,
)
from drover.agents.sessions import SessionStore

PATIENCE = 30


# The scripted model


@dataclass(frozen=True, slots=True)
class TextOutput:
    text: str


@dataclass(frozen=True, slots=True)
class ToolCallOutput:
    call_id: str
    name: str
    arguments: str = "{}"


@dataclass(frozen=True, slots=True)
class PauseOutput:
    """The model stops here and never goes on, as a call cut off by a kill."""


type Output = TextOutput | ToolCallOutput | PauseOutput


@dataclass(frozen=True, slots=True)
class SeenMessage:
    """A message as the model saw it: ``tool`` messages read ``<call id> = <result>``."""

    role: str
    summary: str


@dataclass(slots=True)
class ScriptedModel:
    """ScriptedModel.cs: answers each model call with the next turn, shared by every host."""

    turns: list[list[Output]]
    requests: list[list[SeenMessage]] = field(default_factory=list)
    paused: asyncio.Event = field(default_factory=asyncio.Event)

    def __init__(self, *turns: list[Output]) -> None:
        self.turns = list(turns)
        self.requests = []
        self.paused = asyncio.Event()


# The scripted tools and governor


type Tool = Callable[[ToolCallRequest], Awaitable[ToolOutcome]]


class ScriptedTools:
    """ScriptedTools.cs: each tool's behavior and how many times it ran."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._counts: dict[str, int] = {}

    def add(self, name: str, result: str | Tool = '{"ok":true}') -> ScriptedTools:
        if isinstance(result, str):
            value = json.loads(result)

            async def answer(_: ToolCallRequest) -> ToolOutcome:
                return ToolOutcome(value)

            self._tools[name] = answer
        else:
            self._tools[name] = result
        return self

    def count(self, name: str) -> int:
        return self._counts.get(name, 0)

    async def run(self, request: ToolCallRequest) -> ToolOutcome:
        self._counts[request.tool_name] = self.count(request.tool_name) + 1
        return await self._tools[request.tool_name](request)


class ScriptedGovernor:
    """ScriptedGovernor.cs: runs every call unless told otherwise, and keeps what it decided."""

    def __init__(
        self, tools: ScriptedTools, decisions: dict[str, ToolCallDecision] | None = None
    ) -> None:
        self.tools = tools
        self.decisions = decisions or {}
        self.decided: list[ToolCallRequest] = []

    async def decide(self, request: ToolCallRequest) -> ToolCallDecision:
        self.decided.append(request)
        return self.decisions.get(request.tool_name, ToolCallDecision("run"))

    async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
        return await self.tools.run(request)


# The run


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    sensitivity: Literal["read", "write", "critical"] = "read"
    requires_approval: bool = False


@dataclass(frozen=True, slots=True)
class Run:
    """RunExecution: the run's request and the stores it shares across hosts."""

    request: RunRequest
    sessions: SessionStore
    history: CanonicalHistory


class Host:
    """IRuntimeHost: a runtime and a model client of its own, sharing only the stores."""

    def __init__(self, runtime: AgentRuntime, client: object) -> None:
        self.runtime = runtime
        self.client = client

    def execute(self, run: Run, governor: ScriptedGovernor) -> AsyncIterator[AgentEvent]:
        return self.runtime.execute(
            run.request,
            self.client,  # type: ignore[arg-type]
            governor,
            run.sessions,
            run.history,
        )


@dataclass(frozen=True, slots=True)
class Rig:
    new_run: Callable[[str, Sequence[ToolSpec]], Awaitable[Run]]
    start_host: Callable[[ScriptedModel], Host]


async def _collect(host: Host, run: Run, governor: ScriptedGovernor) -> list[AgentEvent]:
    return [event async for event in host.execute(run, governor)]


async def execute(
    rig: Rig, model: ScriptedModel, run: Run, governor: ScriptedGovernor
) -> list[AgentEvent]:
    return await _collect(rig.start_host(model), run, governor)


def _with_approvals(run: Run, *approvals: ApprovalResponse) -> Run:
    request = run.request
    return Run(
        RunRequest(
            request.run_id,
            request.session_key,
            request.messages,
            request.tools,
            approvals=approvals,
        ),
        run.sessions,
        run.history,
    )


def _summary(part: object) -> str:
    if isinstance(part, TextPart):
        return part.text
    if isinstance(part, ReasoningPart):
        return f"reasoning {part.text}"
    if isinstance(part, ToolCallPart):
        return f"call {part.call_id} {part.tool_name}"
    if isinstance(part, ToolResultPart):
        return f"result {part.call_id} {json.dumps(part.result, separators=(',', ':'))}"
    return type(part).__name__


async def summaries(run: Run) -> list[str]:
    return [
        f"{message.role}: {' | '.join(_summary(part) for part in message.parts)}"
        for message in await run.history.load()
    ]


def _of[T](events: Sequence[object], kind: type[T]) -> list[T]:
    return [event for event in events if isinstance(event, kind)]


# Plain runs


async def a_plain_reply_streams_text_and_is_stored(rig: Rig) -> None:
    run = await rig.new_run("Say hello", ())
    model = ScriptedModel([TextOutput("Hel"), TextOutput("lo")])

    events = await execute(rig, model, run, ScriptedGovernor(ScriptedTools()))

    assert [delta.text for delta in _of(events, TextDelta)] == ["Hel", "lo"]
    assert events[-1] == RunFinished("completed")
    assert await summaries(run) == ["user: Say hello", "assistant: Hello"]


async def an_allowed_tool_runs_once_and_its_result_reaches_the_model(rig: Rig) -> None:
    run = await rig.new_run("Look it up", (ToolSpec("lookup"),))
    tools = ScriptedTools().add("lookup", '{"answer":42}')
    model = ScriptedModel([ToolCallOutput("c1", "lookup")], [TextOutput("It is 42")])

    events = await execute(rig, model, run, ScriptedGovernor(tools))

    assert tools.count("lookup") == 1
    assert [event.tool_name for event in _of(events, ToolCallRequested)] == ["lookup"]
    assert [event.is_error for event in _of(events, ToolCallFinished)] == [False]
    assert SeenMessage("tool", 'c1 = {"answer":42}') in model.requests[1]
    assert await summaries(run) == [
        "user: Look it up",
        "assistant: call c1 lookup",
        'tool: result c1 {"answer":42}',
        "assistant: It is 42",
    ]


async def a_refused_tool_never_runs_and_the_model_is_told_why(rig: Rig) -> None:
    run = await rig.new_run("Delete everything", (ToolSpec("delete_all", "critical"),))
    tools = ScriptedTools().add("delete_all")
    governor = ScriptedGovernor(
        tools, {"delete_all": ToolCallDecision("refuse", "No grant for delete_all.")}
    )
    model = ScriptedModel([ToolCallOutput("c1", "delete_all")], [TextOutput("I cannot.")])

    events = await execute(rig, model, run, governor)

    assert tools.count("delete_all") == 0
    assert [decided.tool_name for decided in governor.decided] == ["delete_all"]
    assert [event.is_error for event in _of(events, ToolCallFinished)] == [True]
    assert SeenMessage("tool", 'c1 = {"error":"No grant for delete_all."}') in model.requests[1]


async def arguments_the_gate_changed_are_what_the_tool_gets_and_what_is_stored(rig: Rig) -> None:
    run = await rig.new_run("Send it", (ToolSpec("send"),))
    received: list[str] = []

    async def send(request: ToolCallRequest) -> ToolOutcome:
        received.append(json.dumps(request.arguments))
        return ToolOutcome({"ok": True})

    governor = ScriptedGovernor(
        ScriptedTools().add("send", send),
        {"send": ToolCallDecision("run", arguments={"to": "[removed]"})},
    )
    model = ScriptedModel(
        [ToolCallOutput("c1", "send", '{"to":"sam@example.org"}')], [TextOutput("Sent.")]
    )

    events = await execute(rig, model, run, governor)

    assert len(received) == 1
    assert "[removed]" in received[0] and "sam@example.org" not in received[0]
    stored = await summaries(run)
    assert all("sam@example.org" not in line for line in stored)
    assert all("sam@example.org" not in event.arguments for event in _of(events, ToolCallRequested))


async def read_only_tools_requested_together_run_in_parallel(rig: Rig) -> None:
    run = await rig.new_run("Compare", (ToolSpec("left"), ToolSpec("right")))
    started = 0
    both = asyncio.Event()

    async def wait_for_both(_: ToolCallRequest) -> ToolOutcome:
        nonlocal started
        started += 1
        if started == 2:
            both.set()
        async with asyncio.timeout(PATIENCE):
            await both.wait()  # both read-only tools must be running at the same time
        return ToolOutcome({})

    tools = ScriptedTools().add("left", wait_for_both).add("right", wait_for_both)
    model = ScriptedModel(
        [ToolCallOutput("c1", "left"), ToolCallOutput("c2", "right")], [TextOutput("Same")]
    )

    events = await execute(rig, model, run, ScriptedGovernor(tools))

    finished = _of(events, ToolCallFinished)
    assert len(finished) == 2 and not any(event.is_error for event in finished)
    assert events[-1] == RunFinished("completed")


async def tools_that_write_run_in_the_order_the_model_asked_for_them(rig: Rig) -> None:
    run = await rig.new_run("Two steps", (ToolSpec("first", "write"), ToolSpec("second", "write")))
    order: list[str] = []

    async def first(_: ToolCallRequest) -> ToolOutcome:
        await asyncio.sleep(0.2)
        order.append("first")
        return ToolOutcome({})

    async def second(_: ToolCallRequest) -> ToolOutcome:
        order.append("second")
        return ToolOutcome({})

    tools = ScriptedTools().add("first", first).add("second", second)
    model = ScriptedModel(
        [ToolCallOutput("c1", "first"), ToolCallOutput("c2", "second")], [TextOutput("Done")]
    )

    await execute(rig, model, run, ScriptedGovernor(tools))

    assert order == ["first", "second"]


async def cancelling_mid_stream_stops_the_run_without_calling_the_model_again(rig: Rig) -> None:
    run = await rig.new_run("Write a long story", ())
    model = ScriptedModel([TextOutput("Once upon"), PauseOutput()])
    host = rig.start_host(model)
    events: list[AgentEvent] = []

    async def act() -> None:
        async for event in host.execute(run, ScriptedGovernor(ScriptedTools())):
            events.append(event)
            if isinstance(event, TextDelta):
                task.cancel()

    task = asyncio.ensure_future(act())
    try:
        async with asyncio.timeout(PATIENCE):
            await task
    except asyncio.CancelledError:
        pass
    else:
        raise AssertionError("The run was not cancelled.")
    assert task.cancelled()
    assert len(events) == 1 and isinstance(events[0], TextDelta)
    assert events[0].text == "Once upon"
    assert len(model.requests) == 1


# Approval


async def an_approval_request_survives_a_restart_and_the_tool_then_runs_exactly_once(
    rig: Rig,
) -> None:
    run = await rig.new_run(
        "Email the report", (ToolSpec("send_email", "write", requires_approval=True),)
    )
    tools = ScriptedTools().add("send_email", '{"sent":true}')
    model = ScriptedModel(
        [ToolCallOutput("c1", "send_email", '{"to":"team"}')], [TextOutput("Sent.")]
    )

    asked = await _collect(rig.start_host(model), run, ScriptedGovernor(tools))

    [request] = _of(asked, ApprovalRequested)
    assert asked[-1] == RunFinished("waiting")
    assert tools.count("send_email") == 0

    resumed = await _collect(
        rig.start_host(model),
        _with_approvals(run, ApprovalResponse(request.request_id, True)),
        ScriptedGovernor(tools),
    )

    assert tools.count("send_email") == 1
    assert resumed[-1] == RunFinished("completed")
    assert len(model.requests) == 2


async def a_denied_approval_never_runs_the_tool(rig: Rig) -> None:
    run = await rig.new_run(
        "Email the report", (ToolSpec("send_email", "write", requires_approval=True),)
    )
    tools = ScriptedTools().add("send_email")
    model = ScriptedModel([ToolCallOutput("c1", "send_email")], [TextOutput("Not sent.")])

    asked = await execute(rig, model, run, ScriptedGovernor(tools))
    [request] = _of(asked, ApprovalRequested)
    resumed = await execute(
        rig,
        model,
        _with_approvals(run, ApprovalResponse(request.request_id, False)),
        ScriptedGovernor(tools),
    )

    assert tools.count("send_email") == 0
    assert resumed[-1] == RunFinished("completed")
    assert any(
        message.role == "tool" and message.summary.startswith("c1 = ")
        for message in model.requests[1]
    )


async def an_approval_response_for_an_unknown_request_is_rejected_and_the_tool_never_runs(
    rig: Rig,
) -> None:
    run = await rig.new_run(
        "Email the report", (ToolSpec("send_email", "write", requires_approval=True),)
    )
    tools = ScriptedTools().add("send_email")
    model = ScriptedModel([ToolCallOutput("c1", "send_email")], [TextOutput("Not sent.")])

    asked = await execute(rig, model, run, ScriptedGovernor(tools))
    [request] = _of(asked, ApprovalRequested)
    unknown = _with_approvals(run, ApprovalResponse(f"not-{request.request_id}", True))
    try:
        await execute(rig, model, unknown, ScriptedGovernor(tools))
    except ValueError:
        pass
    else:
        raise AssertionError("An approval for an unknown request was taken.")

    assert tools.count("send_email") == 0
    assert len(model.requests) == 1


CHECKS: dict[str, Callable[[Rig], Awaitable[None]]] = {
    check.__name__: check
    for check in (
        a_plain_reply_streams_text_and_is_stored,
        an_allowed_tool_runs_once_and_its_result_reaches_the_model,
        a_refused_tool_never_runs_and_the_model_is_told_why,
        arguments_the_gate_changed_are_what_the_tool_gets_and_what_is_stored,
        read_only_tools_requested_together_run_in_parallel,
        tools_that_write_run_in_the_order_the_model_asked_for_them,
        cancelling_mid_stream_stops_the_run_without_calling_the_model_again,
        an_approval_request_survives_a_restart_and_the_tool_then_runs_exactly_once,
        a_denied_approval_never_runs_the_tool,
        an_approval_response_for_an_unknown_request_is_rejected_and_the_tool_never_runs,
    )
}


def tool_definitions(tools: Sequence[ToolSpec]) -> list[ToolDefinition]:
    return [
        ToolDefinition(
            f"tool-{tool.name}",
            tool.name,
            f"The {tool.name} tool.",
            {"type": "object", "properties": {}, "additionalProperties": True},
            requires_approval=tool.requires_approval,
            read_only=tool.sensitivity == "read",
        )
        for tool in tools
    ]


def first_request(run_id: str, key: SessionKey, text: str, tools: Sequence[ToolSpec]) -> RunRequest:
    return RunRequest(
        run_id, key, [CanonicalMessage("user", [TextPart(text)])], tool_definitions(tools)
    )
