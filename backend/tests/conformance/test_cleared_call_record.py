"""When the worker records a rule check's clear, on the run-runtime suite's own rig.

ToolCallLedger.Clear (src/Drover.Agents/Governance/ToolCallLedger.cs) writes ClearedAt when the
gate lets a held call go on with no person, before ToolCallLedger.Claim starts it, so the row of
a call a rule check cleared says so from its start, and no later write moves it. It never names a
person (ToolCallLedger.WasApprovedByAPerson), and a reader of a running call asks only that it is
running: the tool server is reached once, for the arguments the row holds.
"""

from __future__ import annotations

from uuid import UUID

import asyncpg
import pytest

pytest.register_assert_rewrite("run_runtime_suite")

from run_runtime_suite import (
    ScriptedModel,
    ScriptedTools,
    TextOutput,
    ToolCallOutput,
    ToolSpec,
    _execute,
    _finished,
)
from test_run_runtime_conformance import _worker

from drover.agents.history import _tool_call_id
from drover.data import DatabasePool


async def test_a_cleared_call_records_its_clear_before_it_starts(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _worker(database, app_pool, monkeypatch) as rig:
        run = await rig.new_run(
            "Send the note", (ToolSpec("send_note", "write", requires_approval=True),)
        )
        tools = ScriptedTools().add("send_note", '{"ok":true}')
        model = ScriptedModel(
            [ToolCallOutput("c1", "send_note", '{"to":"sam"}')], [TextOutput("Sent.")]
        )
        await rig.clear_held_calls(run)

        events = await _execute(rig, model, run, tools)

        assert _finished(events) == "completed"
        assert tools.count("send_note") == 1
        row = await database.fetchrow(
            "SELECT * FROM tool_calls WHERE id=$1", _tool_call_id(UUID(run.run), "c1")
        )
        assert row is not None
        assert (row["status"], row["decided_by_user_id"]) == ("completed", None)
        assert row["cleared_at"] is not None
        assert row["started_at"] is not None
        assert row["cleared_at"] <= row["started_at"] < row["finished_at"]
