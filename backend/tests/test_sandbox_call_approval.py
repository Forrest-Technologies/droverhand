"""The sandbox bridge reads a person's approval as ToolCallLedger.WasApprovedByAPerson does.

A call whose grant asks runs on a person's approval only: someone decided it, and not with a no
(decided_by_user_id). A call a rule check cleared has no person's decision and never counts as
one, while a call that runs on its grant alone needs only to be running.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from test_sandbox_execution_postgres import ScriptedProvider

from drover.catalog import Builtin
from drover.policy import DEFAULT
from drover.sandboxes.execution import SandboxCallStamp, _authorized
from drover.sandboxes.tools import sandbox_tools


def _tool() -> Builtin:
    return {t.name: t for t in sandbox_tools(ScriptedProvider(), DEFAULT)}["sandbox.run"]


def _row(**changes: object) -> dict[str, object]:
    tool = _tool()
    row: dict[str, object] = {
        "name": tool.name,
        "definition_hash": tool.definitionHash,
        "state": "available",
        "effect": "ask",
        "reviewed": True,
        "reviewed_definition": None,
        "sandbox_policy": "standard",
        "requires_call_approval": False,
        "tainted": False,
        "call_status": "approved",
        "approval_request_id": "request-1",
        "decided_at": datetime.now(UTC),
        "decided_by_user_id": uuid4(),
    }
    return row | changes


def _stamp(*, approved: bool) -> SandboxCallStamp:
    tool = _tool()
    return SandboxCallStamp(
        uuid4(),
        uuid4(),
        tool.name,
        tool.definitionHash,
        {"command": "true"},
        approved,
    )


def test_a_call_a_person_approved_runs_on_that_approval() -> None:
    assert _authorized(_row(), _stamp(approved=True), _tool())


def test_a_decision_no_person_made_is_not_a_persons_approval() -> None:
    row = _row(decided_by_user_id=None)
    assert not _authorized(row, _stamp(approved=True), _tool())


def test_a_call_that_runs_on_its_grant_needs_only_to_be_running() -> None:
    """A call a rule check cleared runs on its grant: the bridge is told it is not approved,
    and its row is running whatever cleared_at says."""
    row = _row(
        effect="allow",
        call_status="running",
        approval_request_id=None,
        decided_at=None,
        decided_by_user_id=None,
    )
    assert _authorized(row, _stamp(approved=False), _tool())
    assert not _authorized(row | {"effect": "ask"}, _stamp(approved=False), _tool())
