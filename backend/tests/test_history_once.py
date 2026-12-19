"""The model is given the conversation once, read from DroverHand's own messages.

The reference server loads a run's history only from the thread's rows
(PostgresChatHistoryProvider.ProvideChatHistoryAsync); the framework's session is opaque working
state and never a second copy of the conversation. The run's request already holds that
history, so a framework history kept in the session would be replayed in front of it: every
later run in a thread would send the conversation twice. A run that waited for a person resumes
from its rows alone: they hold the model's answer that asked, words and calls, as the reference
stores it when its model call returns (StoreChatHistoryAsync). Sessions an earlier version kept,
with the framework's history or with the answer that asked, are read without them and resume
once.
"""

import json
from collections.abc import Sequence

from agent_framework import Content, Message
from test_agents_runtime import _collect, _Governor, _request, _ScriptedChatClient, _tool

from drover.agents import (
    ApprovalRequested,
    ApprovalResponse,
    CanonicalMessage,
    MemoryCanonicalHistory,
    MemorySessionStore,
    RunFinished,
    TextPart,
    ToolOutcome,
)
from drover.agents.history import ToolCallPart, ToolResultPart
from drover.agents.runtime import AgentRuntime

_KEY = _request().session_key


def _seen(request: Sequence[Message]) -> list[tuple[str, list[str]]]:
    return [
        (
            message.role,
            [
                content.text or ""
                if content.type == "text"
                else f"{content.type} {content.call_id}"
                for content in message.contents
            ],
        )
        for message in request
    ]


def _user(text: str) -> CanonicalMessage:
    return CanonicalMessage("user", [TextPart(text)])


def _assistant(text: str) -> CanonicalMessage:
    return CanonicalMessage("assistant", [TextPart(text)])


async def test_each_later_run_is_given_the_conversation_once() -> None:
    sessions = MemorySessionStore()
    thread = [_user("One")]
    client = _ScriptedChatClient(
        [
            [Content.from_text("First.")],
            [Content.from_text("Second.")],
            [Content.from_text("Third.")],
        ]
    )

    for turn, (said, next_turn) in enumerate(
        (("First.", "Two"), ("Second.", "Three"), ("Third.", None))
    ):
        events = await _collect(
            AgentRuntime(), _request(messages=thread), client, _Governor(), sessions
        )
        assert events[-1] == RunFinished("completed")
        assert _seen(client.requests[turn]) == [
            (m.role, [p.text for p in m.parts if isinstance(p, TextPart)]) for m in thread
        ]
        thread = [*thread, _assistant(said), *([_user(next_turn)] if next_turn else [])]


async def test_a_kept_session_holds_no_copy_of_the_conversation() -> None:
    sessions = MemorySessionStore()
    client = _ScriptedChatClient([[Content.from_text("A private answer.")]])

    await _collect(
        AgentRuntime(),
        _request(messages=[_user("A private question")]),
        client,
        _Governor(),
        sessions,
    )

    kept = json.dumps(await sessions.load(_KEY))
    assert "private" not in kept


def _asked(run_id: str | None = "run-1") -> CanonicalMessage:
    """The answer that asked, as the worker keeps it when the run waits."""
    return CanonicalMessage(
        "assistant",
        [TextPart("Looking it up."), ToolCallPart("call-1", "lookup", {"query": "q"})],
        run_id=run_id,
    )


async def test_a_resumed_approval_is_given_its_rows_and_the_answer_that_asked_once() -> None:
    sessions = MemorySessionStore()
    asking = _ScriptedChatClient(
        [
            [
                Content.from_text("Looking it up."),
                Content.from_function_call("call-1", "lookup", arguments={"query": "q"}),
            ]
        ]
    )
    asked = await _collect(
        AgentRuntime(),
        _request(tools=[_tool(requires_approval=True)], messages=[_user("Work")]),
        asking,
        _Governor(),
        sessions,
    )
    approval = next(event for event in asked if isinstance(event, ApprovalRequested))
    assert asked[-1] == RunFinished("waiting")
    # The session keeps no copy of the answer: the rows hold it.
    kept = json.dumps(await sessions.load(_KEY))
    assert "Looking it up." not in kept
    assert "drover_held_turn" not in kept

    resuming = _ScriptedChatClient([[Content.from_text("Found it.")]])
    governor = _Governor(outcomes={"lookup": ToolOutcome({"answer": 42})})
    resumed = await _collect(
        AgentRuntime(),
        _request(
            tools=[_tool(requires_approval=True)],
            approvals=[ApprovalResponse(approval.request_id, True)],
            messages=[_user("Work"), _asked()],
        ),
        resuming,
        governor,
        sessions,
    )

    assert resumed[-1] == RunFinished("completed")
    assert len(governor.invoked) == 1
    assert _seen(resuming.requests[0]) == [
        ("user", ["Work"]),
        ("assistant", ["Looking it up.", "function_call call-1"]),
        ("tool", ["function_result call-1"]),
    ]

    # The next run is given its rows alone: the answer that asked is not kept past its resume.
    later = _ScriptedChatClient([[Content.from_text("Again.")]])
    rows = [
        _user("Work"),
        _asked(),
        CanonicalMessage("tool", [ToolResultPart("call-1", {"answer": 42}, False)], run_id="run-1"),
        _assistant("Found it."),
        _user("More"),
    ]
    await _collect(AgentRuntime(), _request(messages=rows), later, _Governor(), sessions)
    assert _seen(later.requests[0]) == [
        ("user", ["Work"]),
        ("assistant", ["Looking it up.", "function_call call-1"]),
        ("tool", ["function_result call-1"]),
        ("assistant", ["Found it."]),
        ("user", ["More"]),
    ]


async def test_a_resumed_run_whose_rows_hold_the_call_is_given_the_rows_alone() -> None:
    """A resumed run stopped mid-call starts again from the session it waited with; its rows,
    which already hold the call, tell the answer."""
    sessions = MemorySessionStore()
    history = MemoryCanonicalHistory()
    asking = _ScriptedChatClient(
        [[Content.from_function_call("call-1", "lookup", arguments={"query": "q"})]]
    )
    asked = await _collect(
        AgentRuntime(),
        _request(tools=[_tool(requires_approval=True)], messages=[_user("Work")]),
        asking,
        _Governor(),
        sessions,
        history,
    )
    approval = next(event for event in asked if isinstance(event, ApprovalRequested))
    stored = [replace_run(message) for message in history.messages]

    resuming = _ScriptedChatClient([[Content.from_text("Done.")]])
    await _collect(
        AgentRuntime(),
        _request(
            tools=[_tool(requires_approval=True)],
            approvals=[ApprovalResponse(approval.request_id, True)],
            messages=[_user("Work"), *stored],
        ),
        resuming,
        _Governor(),
        sessions,
    )

    calls = [
        content.call_id
        for message in resuming.requests[0]
        for content in message.contents
        if content.type == "function_call"
    ]
    assert calls == ["call-1"]


def replace_run(message: CanonicalMessage) -> CanonicalMessage:
    return CanonicalMessage(message.role, message.parts, message.message_id, run_id="run-1")


async def test_a_session_kept_with_the_frameworks_history_is_read_without_it() -> None:
    sessions = MemorySessionStore()
    await sessions.save(_KEY, _legacy([_user_message("Old"), _text_message("Old answer.")]))
    client = _ScriptedChatClient([[Content.from_text("New answer.")]])

    events = await _collect(
        AgentRuntime(),
        _request(messages=[_user("Old"), _assistant("Old answer."), _user("New")]),
        client,
        _Governor(),
        sessions,
    )

    assert events[-1] == RunFinished("completed")
    assert _seen(client.requests[0]) == [
        ("user", ["Old"]),
        ("assistant", ["Old answer."]),
        ("user", ["New"]),
    ]
    kept = await sessions.load(_KEY)
    assert kept is not None
    assert "in_memory" not in kept["state"]  # type: ignore[operator]


async def test_a_run_that_waited_under_the_frameworks_history_resumes_once() -> None:
    sessions = MemorySessionStore()
    asking = _ScriptedChatClient(
        [
            [
                Content.from_text("Looking it up."),
                Content.from_function_call("call-1", "lookup", arguments={"query": "q"}),
            ]
        ]
    )
    asked = await _collect(
        AgentRuntime(),
        _request(tools=[_tool(requires_approval=True)], messages=[_user("Work")]),
        asking,
        _Governor(),
        sessions,
    )
    approval = next(event for event in asked if isinstance(event, ApprovalRequested))
    # The session as the earlier version kept it: the framework's history held the run's
    # request and the answer that asked, and nothing else held the answer.
    current = await sessions.load(_KEY)
    assert current is not None
    state = current["state"]
    assert isinstance(state, dict)
    state["in_memory"] = {"messages": [_user_message("Work").to_dict(), *_asking_turn()]}
    await sessions.save(_KEY, json.loads(json.dumps(current, default=_dict)))

    resuming = _ScriptedChatClient([[Content.from_text("Found it.")]])
    governor = _Governor()
    resumed = await _collect(
        AgentRuntime(),
        _request(
            tools=[_tool(requires_approval=True)],
            approvals=[ApprovalResponse(approval.request_id, True)],
            messages=[_user("Work")],
        ),
        resuming,
        governor,
        sessions,
    )

    assert resumed[-1] == RunFinished("completed")
    assert len(governor.invoked) == 1
    assert _seen(resuming.requests[0]) == [
        ("user", ["Work"]),
        ("assistant", ["Looking it up.", "function_call call-1"]),
        ("tool", ["function_result call-1"]),
    ]


async def test_a_run_that_waited_with_the_answer_in_its_session_resumes_once() -> None:
    """A session a run waited with under the version that kept the answer that asked in the
    session, because the rows did not: it is given after the rows, once, and taken from it."""
    sessions = MemorySessionStore()
    asked = await _collect(
        AgentRuntime(),
        _request(tools=[_tool(requires_approval=True)], messages=[_user("Work")]),
        _ScriptedChatClient(
            [
                [
                    Content.from_text("Looking it up."),
                    Content.from_function_call("call-1", "lookup", arguments={"query": "q"}),
                ]
            ]
        ),
        _Governor(),
        sessions,
    )
    approval = next(event for event in asked if isinstance(event, ApprovalRequested))
    current = await sessions.load(_KEY)
    assert current is not None
    state = current["state"]
    assert isinstance(state, dict)
    state["drover_held_turn"] = _asking_turn()
    await sessions.save(_KEY, json.loads(json.dumps(current, default=_dict)))

    resuming = _ScriptedChatClient([[Content.from_text("Found it.")]])
    approved = _request(
        tools=[_tool(requires_approval=True)],
        approvals=[ApprovalResponse(approval.request_id, True)],
        messages=[_user("Work")],
    )
    resumed = await _collect(AgentRuntime(), approved, resuming, _Governor(), sessions)

    assert resumed[-1] == RunFinished("completed")
    assert _seen(resuming.requests[0]) == [
        ("user", ["Work"]),
        ("assistant", ["Looking it up.", "function_call call-1"]),
        ("tool", ["function_result call-1"]),
    ]
    assert "drover_held_turn" not in json.dumps(await sessions.load(_KEY))


def _asking_turn() -> list[dict[str, object]]:
    return [
        Message(
            role="assistant",
            contents=[
                Content.from_text("Looking it up."),
                Content.from_function_call("call-1", "lookup", arguments={"query": "q"}),
            ],
        ).to_dict()
    ]


def _dict(value: object) -> object:
    to_dict = getattr(value, "to_dict", None)
    if to_dict is None:
        raise TypeError(type(value).__name__)
    return to_dict()


def _user_message(text: str) -> Message:
    return Message(role="user", contents=[Content.from_text(text)])


def _text_message(text: str) -> Message:
    return Message(role="assistant", contents=[Content.from_text(text)])


def _legacy(messages: Sequence[Message]) -> dict[str, object]:
    return {
        "type": "session",
        "session_id": "s-1",
        "service_session_id": None,
        "state": {"in_memory": {"messages": [message.to_dict() for message in messages]}},
    }
