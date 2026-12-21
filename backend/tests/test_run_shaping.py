"""The worker's part of tool listing, tool output and fitting, without a database.

Ported from ListedToolsTests.cs (which tools a run lists past its limit), RunSessionTests.cs
(tool.output limit and its note) and RunExecutor.cs (fit options from the model and the bot).
"""

import json
from typing import Any
from uuid import uuid4

import pytest

from drover.agents import ToolDefinition
from drover.worker import tools as worker_tools
from drover.worker.shaping import DIRECT_TOOL_LIMIT, fit_options, reasoning_effort, unlisted_tools


class _Connection:
    def __init__(self, recent: list[str], parts: str | None) -> None:
        self.recent = recent
        self.parts = parts
        self.queries = 0

    async def fetch(self, query: str, *args: object) -> list[dict[str, object]]:
        self.queries += 1
        return [{"tool_id": tool_id} for tool_id in self.recent]

    async def fetchval(self, query: str, *args: object) -> object:
        self.queries += 1
        return self.parts


class _Work:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection


class _Claim:
    space = uuid4()
    bot = uuid4()


def _server(index: int, description: str = "Does a thing.") -> ToolDefinition:
    return ToolDefinition(
        f"id-{index}", f"crm__tool_{index}", description, {"type": "object"}, defined_by_server=True
    )


async def test_a_run_within_the_limit_lists_every_tool_and_reads_nothing() -> None:
    connection = _Connection([], None)
    tools = [_server(i) for i in range(DIRECT_TOOL_LIMIT)]

    unlisted = await unlisted_tools(_Work(connection), _Claim(), tools, uuid4())  # type: ignore[arg-type]

    assert unlisted == frozenset()
    assert connection.queries == 0


async def test_past_the_limit_recent_tools_and_the_message_pick_what_stays_listed() -> None:
    tools = [
        ToolDefinition("id-time", "time_now", "The time.", {"type": "object"}),
        *(_server(i) for i in range(40)),
        _server(99, "Sends an invoice to a customer."),
    ]
    parts = json.dumps([{"type": "text", "text": "Please send the invoice"}])
    connection = _Connection(["id-7", "id-missing"], parts)

    unlisted = await unlisted_tools(_Work(connection), _Claim(), tools, uuid4())  # type: ignore[arg-type]

    listed = {tool.name for tool in tools} - unlisted
    assert "time_now" in listed
    assert {"crm__tool_7", "crm__tool_99"} <= listed
    assert len(listed) == DIRECT_TOOL_LIMIT
    assert len(unlisted) == len(tools) - DIRECT_TOOL_LIMIT
    assert connection.queries == 2


def test_fit_options_take_the_model_and_the_bot_settings() -> None:
    options = fit_options(
        uuid4(),
        {"contextSize": 64_000, "maxOutputSize": 8_000},
        '{"maxOutputTokens": 2000}',
        {"keepRecentMessages": 10},
    )

    assert (options.context_tokens, options.output_tokens, options.keep_recent) == (
        64_000,
        2_000,
        10,
    )
    fallback = fit_options(uuid4(), {"maxOutputSize": 8_000}, "{}", "{}")
    assert (fallback.context_tokens, fallback.output_tokens, fallback.keep_recent) == (
        None,
        8_000,
        6,
    )


async def test_a_commands_output_is_written_per_stream_up_to_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    written: list[tuple[str, dict[str, Any]]] = []

    async def append(work: object, claim: object, kind: str, data: dict[str, Any]) -> None:
        written.append((kind, data))

    monkeypatch.setattr(worker_tools, "append", append)
    monkeypatch.setattr(worker_tools, "MAX_TOOL_OUTPUT_CHARACTERS", 10)
    call = uuid4()

    await worker_tools._output(None, None, call, {"stdout": "12345678", "stderr": "abcdef"})  # type: ignore[arg-type]

    note = "\n[The rest of the output is not shown here: a call shows at most 10 characters.]\n"
    assert written == [
        ("tool.output", {"toolCallId": call, "stream": "stdout", "text": "12345678"}),
        ("tool.output", {"toolCallId": call, "stream": "stderr", "text": "ab" + note}),
    ]


async def test_output_that_reaches_the_limit_exactly_is_marked_and_nothing_follows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    written: list[dict[str, Any]] = []

    async def append(work: object, claim: object, kind: str, data: dict[str, Any]) -> None:
        written.append(data)

    monkeypatch.setattr(worker_tools, "append", append)
    monkeypatch.setattr(worker_tools, "MAX_TOOL_OUTPUT_CHARACTERS", 4)

    await worker_tools._output(None, None, uuid4(), {"stdout": "1234", "stderr": "more"})  # type: ignore[arg-type]
    await worker_tools._output(None, None, uuid4(), {"exit_code": 0})  # type: ignore[arg-type]
    await worker_tools._output(None, None, uuid4(), "not a command result")  # type: ignore[arg-type]

    assert [d["text"] for d in written] == [
        "1234\n[The rest of the output is not shown here: a call shows at most 4 characters.]\n"
    ]


@pytest.mark.parametrize(
    ("thread", "supported", "expected"),
    [
        (None, ["LOW", "high"], "low"),
        ("HIGH", ["low", "high"], "high"),
        ("", ["low"], None),
        ("high", ["low"], None),
        (None, ["high"], None),
        (None, [], None),
    ],
)
def test_effort_follows_the_selected_model(
    thread: str | None, supported: list[str], expected: str | None
) -> None:
    settings = json.dumps({"reasoning_effort": "Low"})
    assert reasoning_effort(thread, settings, {"reasoningEfforts": supported}) == expected
