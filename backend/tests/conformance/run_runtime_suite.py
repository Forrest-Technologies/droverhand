"""What a run must do when the model, the tools, a person and a restart act on it, ported from the
scenarios of tests/Drover.Adapters.Conformance/Agents/AgentRuntimeConformance.cs that the Python
port keeps in drover/worker rather than behind ``drover.agents.AgentRuntime`` (see
agent_runtime_suite.py, which holds the other ten): the reply rule, a kill and its recovery, a
held call cleared without a person, a call id a later run reuses, and delegation.

"Kill" always means a new host (a new ``Runtime`` and ``Runner``, sharing only the database, the
model's script and the tools), never a retry inside one host: the first host's run is stopped at
the kill point, as a worker that stops leaves it, and the next host claims it again.

How the .NET protocol maps here, so a reader can follow one to the other:

- ``IAgentRuntime.Execute(run, governor)`` is one host claiming the queued run and running it until
  it finishes or waits (``Runner.run_one`` over ``Runtime.execute``). The events are the run's log
  (``run_events``) as clients read it: ``TextDelta`` is ``message.delta``, ``ToolCallFinished`` is
  ``tool.completed``, ``ApprovalRequested`` is ``tool.approval_requested`` and
  ``RunFinished(Completed|Waiting)`` is ``run.completed`` / ``run.waiting``.
- The model is scripted at the provider boundary: the rig serves its turns as a provider would.
  ``model.requests`` holds what each model call was sent, without the run's instructions (system
  messages), so a request holds what the .NET ScriptedModel sees. A tool message reads
  ``<call id> = <the result text the provider is sent>``.
- The tools are scripted at the tool server boundary: the rig serves them as a tool server would,
  and the grant decides who may call them (``ToolSpec``: ``read`` is a tool that only reads,
  ``requires_approval`` a grant that asks a person). A tool that only reads is a built-in one
  (only those may run again after a kill, RunTool.MayRunAgain), so the rig serves it as the
  built-in web reader's fetch; every other tool is a tool server's.
- ``IRunGovernor`` has no seam in Python: grants, rules and the person's answer are the
  governor. Each ``ScriptedGovernor`` setting is the configuration that has the same effect:
  ``ReplyRule`` is a reply rule (``rig.rule_replies``), a ``Refuse`` decision is a withdrawn grant
  (``rig.withdraw``), ``Run with { Arguments }`` is a rule that redacts the arguments
  (``rig.redact_arguments``), ``ClearsHeldCalls`` is a planning pass that may still act on its
  grants (``rig.clear_held_calls``), ``ChildReport`` is the child bot's own reply, and a
  ``DelegationRefusal`` is a spent delegation budget (``rig.spend_delegations``).
- ``governor.Decided`` / ``RuledReplies`` / ``Delegations`` / ``ChildrenRun`` / ``Completions``
  are read from what they leave: the rule's effect on the whole reply, the call's row, the child
  run's row and the run's ``delegation.*`` events.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

PATIENCE = 30
INTERRUPTED = '"interrupted, outcome unknown"'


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


class ScriptedModel:
    """ScriptedModel.cs: answers each model call with the next turn, shared by every host."""

    def __init__(self, *turns: list[Output]) -> None:
        self.turns = list(turns)
        self.requests: list[list[SeenMessage]] = []
        self.paused = asyncio.Event()


# The scripted tools


type Tool = Callable[[dict[str, Any]], Awaitable[Any]]


class ScriptedTools:
    """ScriptedTools.cs: each tool's behavior, what it was given and how many times it ran."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self.received: dict[str, list[dict[str, Any]]] = {}
        self.paused = asyncio.Event()

    def add(self, name: str, result: str | Tool = '{"ok":true}') -> ScriptedTools:
        if isinstance(result, str):
            value = json.loads(result)

            async def answer(_: dict[str, Any]) -> Any:
                return value

            self._tools[name] = answer
        else:
            self._tools[name] = result
        return self

    def add_pausing(self, name: str) -> ScriptedTools:
        """The tool starts and never returns, as a call a kill cuts off."""

        async def pause(_: dict[str, Any]) -> Any:
            self.paused.set()
            await asyncio.Event().wait()

        return self.add(name, pause)

    def add_pausing_once(self, name: str, result: str = '{"ok":true}') -> ScriptedTools:
        """The first call never returns; every later one answers ``result``."""
        value = json.loads(result)

        async def pause_once(_: dict[str, Any]) -> Any:
            if self.count(name) == 1:
                self.paused.set()
                await asyncio.Event().wait()
            return value

        return self.add(name, pause_once)

    def count(self, name: str) -> int:
        return len(self.received.get(name, ()))

    def names(self) -> list[str]:
        return list(self._tools)

    async def run(self, name: str, arguments: dict[str, Any]) -> Any:
        self.received.setdefault(name, []).append(arguments)
        return await self._tools[name](arguments)


# The run


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    sensitivity: Literal["read", "write", "critical"] = "read"
    requires_approval: bool = False


@dataclass(frozen=True, slots=True)
class Run:
    """RunExecution: the run, and the thread it is a turn of."""

    run: str
    thread: str


@dataclass(frozen=True, slots=True)
class ToolCallRow:
    """A ``tool_calls`` row, as ReadToolCalls returns it."""

    status: str
    is_error: bool
    cleared: bool
    decided_by_person: bool
    arguments: str


@dataclass(frozen=True, slots=True)
class ChildRow:
    """A delegation's child run and the call that began it."""

    parent_run: str
    parent_call: str
    bot: str
    task: str
    status: str


type Event = tuple[str, dict[str, Any]]


class Rig(Protocol):
    removed: str
    """What a reply rule leaves where it removed words."""

    async def new_run(self, text: str, tools: Sequence[ToolSpec]) -> Run: ...

    async def continue_thread(self, previous: Run, text: str) -> Run: ...

    async def execute(self, model: ScriptedModel, tools: ScriptedTools, run: Run) -> list[Event]:
        """A new host claims the run and runs it until it finishes or waits."""

    async def kill(
        self, model: ScriptedModel, kill_point: asyncio.Event, run: Run, tools: ScriptedTools
    ) -> None:
        """Runs on a new host until ``kill_point`` is reached, then stops that host there."""

    async def decide(self, run: Run, call_id: str, *, approved: bool) -> None: ...

    async def rule_replies(self, word: str) -> None: ...

    async def redact_arguments(self, tool: str) -> None: ...

    async def withdraw(self, tool: str) -> None: ...

    async def clear_held_calls(self, run: Run) -> None: ...

    async def delegating_run(self, text: str, child_reply: str) -> tuple[Run, str]: ...

    async def spend_delegations(self) -> None: ...

    async def read_messages(self, run: Run) -> list[str]: ...

    async def read_tool_calls(self, run: Run) -> list[ToolCallRow]: ...

    async def read_children(self, run: Run) -> list[ChildRow]: ...


def _of(events: Sequence[Event], kind: str) -> list[dict[str, Any]]:
    return [data for found, data in events if found == kind]


def _finished(events: Sequence[Event]) -> str:
    """RunFinished's outcome: the kind of the run's last ``run.*`` event."""
    ends = [kind for kind, _ in events if kind in {"run.completed", "run.waiting", "run.failed"}]
    assert ends, f"The run did not finish: {[kind for kind, _ in events]}"
    return ends[-1].removeprefix("run.")


def _tool_messages(request: Sequence[SeenMessage]) -> list[SeenMessage]:
    return [message for message in request if message.role == "tool"]


async def _execute(rig: Rig, model: ScriptedModel, run: Run, tools: ScriptedTools) -> list[Event]:
    return await rig.execute(model, tools, run)


# Plain runs


async def a_reply_the_governor_rules_on_leaves_the_runtime_only_as_ruled(rig: Rig) -> None:
    run = await rig.new_run("Say the word", ())
    model = ScriptedModel([TextOutput("The word is tange"), TextOutput("rine.")])
    await rig.rule_replies("tangerine")

    events = await _execute(rig, model, run, ScriptedTools())

    # The rule sees the whole reply, however the stream split it: a rule on the whole word
    # removed it, though no piece of the stream held it.
    deltas = [data["text"] for data in _of(events, "message.delta")]
    assert all("tange" not in delta for delta in deltas)
    assert "".join(deltas) == f"The word is {rig.removed}."
    assert await rig.read_messages(run) == [
        "user: Say the word",
        f"assistant: The word is {rig.removed}.",
    ]


# Approval


async def an_approved_tool_cut_off_by_a_kill_is_reported_interrupted_not_rejected(
    rig: Rig,
) -> None:
    run = await rig.new_run(
        "Email the report", (ToolSpec("send_email", "write", requires_approval=True),)
    )
    tools = ScriptedTools().add_pausing("send_email")
    model = ScriptedModel(
        [ToolCallOutput("c1", "send_email")], [TextOutput("It may have been sent.")]
    )

    asked = await _execute(rig, model, run, tools)
    assert len(_of(asked, "tool.approval_requested")) == 1
    await rig.decide(run, "c1", approved=True)
    await rig.kill(model, tools.paused, run, tools)

    events = await _execute(rig, model, run, tools)

    assert _finished(events) == "completed"
    assert tools.count("send_email") == 1
    assert len(model.requests) == 2
    assert _tool_messages(model.requests[1]) == [SeenMessage("tool", f"c1 = {INTERRUPTED}")]
    assert [row.status for row in await rig.read_tool_calls(run)] == ["interrupted"]
    assert f"tool: result c1 {INTERRUPTED}" in await rig.read_messages(run)


async def a_wrapped_call_cleared_without_a_person_runs_exactly_once(rig: Rig) -> None:
    run = await rig.new_run(
        "Send the note", (ToolSpec("send_note", "write", requires_approval=True),)
    )
    tools = ScriptedTools().add("send_note", '{"ok":true}')
    model = ScriptedModel(
        [ToolCallOutput("c1", "send_note", '{"to":"sam"}')], [TextOutput("Sent.")]
    )
    await rig.clear_held_calls(run)

    events = await _execute(rig, model, run, tools)

    assert tools.count("send_note") == 1
    assert not _of(events, "tool.approval_requested"), "a cleared call writes no approval event"
    assert [data["isError"] for data in _of(events, "tool.completed")] == [False]
    assert _finished(events) == "completed"
    assert len(model.requests) == 2, (
        "the tool's turn is followed by one more model call, and none is repeated"
    )
    [row] = await rig.read_tool_calls(run)
    assert row.status == "completed"
    assert row.cleared
    assert not row.decided_by_person


# Kill and recover


async def history_saved_per_service_call_lets_a_killed_run_continue_without_repeating_a_finished_model_call(
    rig: Rig,
) -> None:
    run = await rig.new_run("What is the answer?", (ToolSpec("lookup"),))
    tools = ScriptedTools().add("lookup", '{"answer":42}')
    model = ScriptedModel([ToolCallOutput("c1", "lookup")], [PauseOutput()], [TextOutput("42")])

    await rig.kill(model, model.paused, run, tools)
    events = await _execute(rig, model, run, tools)

    assert _finished(events) == "completed"
    assert len(model.requests) == 3
    assert sum(1 for request in model.requests if len(request) == 1) == 1, (
        "the first model call finished and is never repeated"
    )
    assert SeenMessage("tool", 'c1 = {"answer":42}') in model.requests[2]
    assert tools.count("lookup") == 1
    assert await rig.read_messages(run) == [
        "user: What is the answer?",
        "assistant: call c1 lookup",
        'tool: result c1 {"answer":42}',
        "assistant: 42",
    ]


async def a_tool_call_cut_off_by_a_kill_is_reported_interrupted_and_not_repeated(
    rig: Rig,
) -> None:
    run = await rig.new_run("Write the file", (ToolSpec("write_file", "write"),))
    tools = ScriptedTools().add_pausing("write_file")
    model = ScriptedModel(
        [ToolCallOutput("c1", "write_file")], [TextOutput("It may not have been written.")]
    )

    await rig.kill(model, tools.paused, run, tools)
    events = await _execute(rig, model, run, tools)

    assert _finished(events) == "completed"
    assert tools.count("write_file") == 1
    assert SeenMessage("tool", f"c1 = {INTERRUPTED}") in model.requests[1]
    assert [row.status for row in await rig.read_tool_calls(run)] == ["interrupted"]


async def a_cut_off_call_that_runs_again_gets_the_arguments_the_gate_left(rig: Rig) -> None:
    run = await rig.new_run("Look it up", (ToolSpec("lookup", "read"),))
    tools = ScriptedTools().add_pausing_once("lookup")
    model = ScriptedModel(
        [ToolCallOutput("c1", "lookup", '{"to":"sam@example.org"}')], [TextOutput("Done")]
    )
    await rig.redact_arguments("lookup")

    await rig.kill(model, tools.paused, run, tools)
    await _execute(rig, model, run, tools)

    received = [json.dumps(arguments) for arguments in tools.received["lookup"]]
    assert len(received) == 2
    assert all("sam@example.org" not in arguments for arguments in received)


async def a_read_only_tool_call_cut_off_by_a_kill_runs_again_and_its_result_reaches_the_model(
    rig: Rig,
) -> None:
    run = await rig.new_run("Look it up", (ToolSpec("lookup", "read"),))
    tools = ScriptedTools().add_pausing_once("lookup", '{"answer":42}')
    model = ScriptedModel([ToolCallOutput("c1", "lookup")], [TextOutput("It is 42")])

    await rig.kill(model, tools.paused, run, tools)
    events = await _execute(rig, model, run, tools)

    assert _finished(events) == "completed"
    assert tools.count("lookup") == 2, "a tool that only reads is safe to run again"
    assert len(model.requests) == 2, (
        "the model call that asked for the tool finished and is not repeated"
    )
    assert SeenMessage("tool", 'c1 = {"answer":42}') in model.requests[1]
    assert [row.status for row in await rig.read_tool_calls(run)] == ["completed"]
    assert await rig.read_messages(run) == [
        "user: Look it up",
        "assistant: call c1 lookup",
        'tool: result c1 {"answer":42}',
        "assistant: It is 42",
    ]


async def a_cut_off_read_only_call_the_bot_may_no_longer_make_is_reported_interrupted(
    rig: Rig,
) -> None:
    run = await rig.new_run("Look it up", (ToolSpec("lookup", "read"),))
    tools = ScriptedTools().add_pausing_once("lookup")
    model = ScriptedModel(
        [ToolCallOutput("c1", "lookup")], [TextOutput("I could not finish looking.")]
    )

    await rig.kill(model, tools.paused, run, tools)
    # The grant is checked again before the tool runs again (governor.Decided in .NET).
    await rig.withdraw("lookup")
    await _execute(rig, model, run, tools)

    assert tools.count("lookup") == 1
    assert SeenMessage("tool", f"c1 = {INTERRUPTED}") in model.requests[1]
    assert [row.status for row in await rig.read_tool_calls(run)] == ["interrupted"]


async def a_call_id_reused_by_a_later_run_is_repaired_from_that_runs_own_row(rig: Rig) -> None:
    first = await rig.new_run("Count once", (ToolSpec("count"),))
    counted = 0

    async def count(_: dict[str, Any]) -> Any:
        nonlocal counted
        counted += 1
        return {"n": counted}

    tools = ScriptedTools().add("count", count)
    model = ScriptedModel(
        [ToolCallOutput("c1", "count")],
        [TextOutput("One")],
        [ToolCallOutput("c1", "count")],
        [PauseOutput()],
        [TextOutput("Two")],
    )

    await _execute(rig, model, first, tools)
    second = await rig.continue_thread(first, "Count again")
    await rig.kill(model, model.paused, second, tools)
    await _execute(rig, model, second, tools)

    assert tools.count("count") == 2
    assert [message.summary for message in _tool_messages(model.requests[-1])] == [
        'c1 = {"n":1}',
        'c1 = {"n":2}',
    ]


# Delegation


async def a_delegate_call_is_begun_run_and_completed_through_the_governor_and_its_result_is_the_tool_result(
    rig: Rig,
) -> None:
    run, bot = await rig.delegating_run("Ask the helper", "Done below.")
    model = ScriptedModel(
        [ToolCallOutput("d1", "delegate", json.dumps({"bot_id": bot, "task": "Do the work."}))],
        [TextOutput("Thanks.")],
    )

    events = await _execute(rig, model, run, ScriptedTools())

    # The gate decides the call like any other; the run then begins, runs and completes the child.
    [child] = await rig.read_children(run)
    assert (child.parent_run, child.parent_call, child.bot, child.task) == (
        run.run,
        "d1",
        bot,
        "Do the work.",
    )
    assert child.status == "completed"
    assert len(_of(events, "delegation.started")) == 1
    assert [data["outcome"] for data in _of(events, "delegation.completed")] == ["completed"]
    assert SeenMessage("tool", 'd1 = "Done below."') in model.requests[1]
    assert [row.status for row in await rig.read_tool_calls(run)] == ["completed"]


async def a_refused_delegation_runs_no_child_and_the_refusal_is_the_tool_result(rig: Rig) -> None:
    run, bot = await rig.delegating_run("Ask the helper", "Done below.")
    await rig.spend_delegations()
    model = ScriptedModel(
        [ToolCallOutput("d1", "delegate", json.dumps({"bot_id": bot, "task": "Spend."}))],
        [TextOutput("I cannot.")],
    )

    events = await _execute(rig, model, run, ScriptedTools())

    assert await rig.read_children(run) == []
    assert not _of(events, "delegation.completed")
    [seen] = _tool_messages(model.requests[1])
    assert seen.summary.startswith("d1 = ")
    refusal = json.loads(seen.summary.removeprefix("d1 = "))
    assert refusal["reason"] == "budget_exceeded" and refusal["error"]
    assert [(row.status, row.is_error) for row in await rig.read_tool_calls(run)] == [
        ("failed", True)
    ]


CHECKS: dict[str, Callable[[Rig], Awaitable[None]]] = {
    check.__name__: check
    for check in (
        a_reply_the_governor_rules_on_leaves_the_runtime_only_as_ruled,
        an_approved_tool_cut_off_by_a_kill_is_reported_interrupted_not_rejected,
        a_wrapped_call_cleared_without_a_person_runs_exactly_once,
        history_saved_per_service_call_lets_a_killed_run_continue_without_repeating_a_finished_model_call,
        a_tool_call_cut_off_by_a_kill_is_reported_interrupted_and_not_repeated,
        a_cut_off_call_that_runs_again_gets_the_arguments_the_gate_left,
        a_read_only_tool_call_cut_off_by_a_kill_runs_again_and_its_result_reaches_the_model,
        a_cut_off_read_only_call_the_bot_may_no_longer_make_is_reported_interrupted,
        a_call_id_reused_by_a_later_run_is_repaired_from_that_runs_own_row,
        a_delegate_call_is_begun_run_and_completed_through_the_governor_and_its_result_is_the_tool_result,
        a_refused_delegation_runs_no_child_and_the_refusal_is_the_tool_result,
    )
}

# Each .NET scenario by the line it starts on in AgentRuntimeConformance.cs.
REFERENCE: dict[str, int] = {
    "a_reply_the_governor_rules_on_leaves_the_runtime_only_as_ruled": 69,
    "an_approved_tool_cut_off_by_a_kill_is_reported_interrupted_not_rejected": 249,
    "a_wrapped_call_cleared_without_a_person_runs_exactly_once": 271,
    "history_saved_per_service_call_lets_a_killed_run_continue_without_repeating_a_finished_model_call": 297,
    "a_tool_call_cut_off_by_a_kill_is_reported_interrupted_and_not_repeated": 321,
    "a_cut_off_call_that_runs_again_gets_the_arguments_the_gate_left": 339,
    "a_read_only_tool_call_cut_off_by_a_kill_runs_again_and_its_result_reaches_the_model": 370,
    "a_cut_off_read_only_call_the_bot_may_no_longer_make_is_reported_interrupted": 392,
    "a_call_id_reused_by_a_later_run_is_repaired_from_that_runs_own_row": 412,
    "a_delegate_call_is_begun_run_and_completed_through_the_governor_and_its_result_is_the_tool_result": 442,
    "a_refused_delegation_runs_no_child_and_the_refusal_is_the_tool_result": 461,
}
