"""Browser-only local_browser(action=pilot) schema, validation and dispatch guards."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest

from drover.catalog import builtins
from drover.connectors.broker import browser_request_valid, connector_job_allowed
from drover.connectors.consent import scope_of
from drover.connectors.execution import ConnectorCall, ConnectorExecution
from drover.connectors.pilot import PilotContext, offered_decision_kinds
from drover.connectors.pilot_plan import PilotPlanError
from drover.policy import Policy
from drover.worker.browser_pilot import (
    BROWSER_MOVES,
    browser_plan_schema,
    browser_schema_for,
    is_browser_pilot,
    prepare_browser_pilot,
    read_browser_plan,
)


def _builtin(name: str) -> dict[str, object]:
    tool = next(item for item in builtins() if item.name == name)
    return tool.inputSchema


def _plan_arguments() -> dict[str, object]:
    return {
        "action": "pilot",
        "tab": 42,
        "plan": {
            "goal": "Review the sample results",
            "steps": [
                {"intent": "Expand filters", "do": "tap", "on": "Filters", "routine": True},
                {
                    "intent": "Read the results",
                    "collect": {"keep": "An available item", "screens": 3},
                },
            ],
        },
    }


def test_browser_provider_schema_adds_pilot_and_computer_names_only_when_ready() -> None:
    base = _builtin("local.browser")
    pilot = _builtin("local.pilot")
    schema = browser_schema_for(base, ("Mobile15", "Other"), pilot, fast_ready=True)
    properties = cast(dict[str, Any], schema["properties"])
    assert properties["computer"]["enum"] == ["Mobile15", "Other"]
    assert "pilot" in properties["action"]["enum"]
    plan = properties["plan"]
    plan_properties = plan["properties"]
    assert "window" not in plan_properties and "computer" not in plan_properties
    assert plan["required"] == ["goal", "steps"]
    assert plan["additionalProperties"] is False
    step = plan_properties["steps"]["items"]["properties"]
    for removed in ("holdMs", "toOn", "toX", "toY", "fingers"):
        assert removed not in step
    assert step["do"]["enum"] == list(BROWSER_MOVES)
    # The shared catalog schema and the pilot schema stay unchanged.
    base_properties = cast(dict[str, Any], base["properties"])
    assert "pilot" not in base_properties["action"]["enum"]
    assert "enum" not in base_properties["computer"]
    assert "plan" not in base_properties
    assert "window" in cast(dict[str, Any], pilot["properties"])

    not_ready = browser_schema_for(base, ("Mobile15",), pilot, fast_ready=False)
    not_ready_properties = cast(dict[str, Any], not_ready["properties"])
    assert "pilot" not in not_ready_properties["action"]["enum"]
    assert "plan" not in not_ready_properties
    assert not_ready_properties["computer"]["enum"] == ["Mobile15"]
    text_only = browser_schema_for(
        base, ("Mobile15", "Mobile15"), pilot, fast_ready=True, vision=False
    )
    text_properties = cast(dict[str, Any], text_only["properties"])
    assert text_properties["computer"]["enum"] == ["Mobile15"]
    assert "screenshot" not in text_properties["action"]["enum"]
    assert "read" in text_properties["action"]["enum"]
    assert "question" not in text_properties
    assert "screenshot" in properties["action"]["enum"]


def test_browser_plan_schema_is_a_copy() -> None:
    pilot = _builtin("local.pilot")
    schema = browser_plan_schema(pilot)
    step = cast(dict[str, Any], schema["properties"])["steps"]["items"]["properties"]
    assert step["do"]["enum"] == list(BROWSER_MOVES)
    original_step = cast(dict[str, Any], pilot["properties"])["steps"]["items"]["properties"]
    assert "fingers" in original_step and "holdMs" in original_step


def test_browser_plan_uses_tab_as_window_and_bounds_the_plan() -> None:
    policy = Policy.resolve("self_hosted")
    arguments = _plan_arguments()
    assert is_browser_pilot(arguments)
    assert not is_browser_pilot({"action": "read", "tab": 42})
    plan = read_browser_plan(arguments, policy)
    assert plan.window == "42"
    assert plan.goal == "Review the sample results"
    assert len(plan.steps) == 2
    assert plan.steps[0].move is not None
    assert plan.steps[1].collect is not None
    assert plan.steps[1].collect.screens == 3


@pytest.mark.parametrize(
    "arguments",
    [
        {"action": "pilot", "tab": 1},
        {
            "action": "pilot",
            "tab": 0,
            "plan": {"goal": "g", "steps": [{"intent": "i", "expect": "e"}]},
        },
        {
            "action": "pilot",
            "tab": True,
            "plan": {"goal": "g", "steps": [{"intent": "i", "expect": "e"}]},
        },
        {
            "action": "pilot",
            "tab": "1",
            "plan": {"goal": "g", "steps": [{"intent": "i", "expect": "e"}]},
        },
        {
            "action": "pilot",
            "tab": 1,
            "plan": {"window": "other", "goal": "g", "steps": [{"intent": "i", "expect": "e"}]},
        },
        {
            "action": "pilot",
            "tab": 1,
            "plan": {"computer": "x", "goal": "g", "steps": [{"intent": "i", "expect": "e"}]},
        },
        {
            "action": "pilot",
            "tab": 1,
            "plan": {"goal": "g", "steps": [{"intent": "Touch", "do": "touch", "fingers": []}]},
        },
        {
            "action": "pilot",
            "tab": 1,
            "plan": {
                "goal": "g",
                "steps": [{"intent": "Hold", "do": "hold", "on": "x", "ms": 100}],
            },
        },
        {
            "action": "pilot",
            "tab": 1,
            "plan": {
                "goal": "g",
                "steps": [{"intent": "Swipe", "do": "swipe", "direction": "down"}],
            },
        },
        {
            "action": "pilot",
            "tab": 1,
            "plan": {"goal": "g", "steps": [{"intent": "Tap", "do": "tap", "routine": True}]},
        },
        {
            "action": "pilot",
            "tab": 1,
            "plan": {
                "goal": "g",
                "steps": [
                    {"intent": "Type", "do": "type", "input": "name", "inputs": {"name": "Ada"}}
                ],
            },
        },
        {
            "action": "pilot",
            "tab": 1,
            "plan": {"goal": "g", "steps": [{"intent": "Hold", "holdMs": 500, "expect": "x"}]},
        },
        {
            "action": "pilot",
            "tab": 1,
            "plan": {
                "goal": "g",
                "steps": [
                    {
                        "intent": "Type",
                        "do": "type",
                        "on": "Name",
                        "input": "pw",
                        "inputs": {"pw": "password: hunter2"},
                    }
                ],
            },
        },
        {
            "action": "pilot",
            "tab": 1,
            "plan": {
                "goal": "g",
                "steps": [{"intent": "Tap", "do": "tap", "on": "Go", "toX": 2}],
            },
        },
    ],
)
def test_browser_plan_rejects_unsupported_or_unbounded_requests(
    arguments: dict[str, object],
) -> None:
    with pytest.raises(PilotPlanError):
        read_browser_plan(arguments, Policy.resolve("self_hosted"))


def test_browser_plan_accepts_all_supported_browser_moves() -> None:
    steps: list[dict[str, object]] = [
        {"intent": "Tap", "do": "tap", "on": "Go", "routine": True},
        {"intent": "Double", "do": "double_tap", "on": "Row", "routine": True},
        {"intent": "Right", "do": "right_click", "x": 10, "y": 20, "routine": True},
        {"intent": "Scroll", "do": "scroll", "direction": "down", "amount": 2, "routine": True},
        {"intent": "Wait", "do": "wait", "ms": 100, "routine": True},
        {"intent": "Type", "do": "type", "on": "Name", "input": "name", "routine": True},
        {"intent": "Key", "do": "key", "keys": ["enter"], "routine": True},
    ]
    steps[5]["inputs"] = {"name": "Ada"}
    plan = read_browser_plan(
        {"action": "pilot", "tab": 7, "plan": {"goal": "g", "steps": steps}},
        Policy.resolve("self_hosted"),
    )
    assert [step.move.action if step.move else None for step in plan.steps] == [
        "tap",
        "double_tap",
        "right_click",
        "scroll",
        "wait",
        "type",
        "key",
    ]


def test_offered_decision_kinds_follow_policy() -> None:
    assert "typesafe" in offered_decision_kinds(Policy.resolve("self_hosted"))
    restricted = Policy.resolve(
        "self_hosted",
        {
            "DecisionModelKinds": "OperatorList",
            "AllowedDecisionModelKinds": "typesafe",
        },
    )
    assert offered_decision_kinds(restricted) == ("typesafe",)


def test_browser_request_validation_refuses_raw_plans_and_touch_steps() -> None:
    assert browser_request_valid({"action": "read", "tab": 1, "find": "Name"})
    assert browser_request_valid({"action": "pilot", "tab": 1, "steps": []})
    assert browser_request_valid(
        {
            "action": "pilot",
            "tab": 1,
            "steps": [{"do": "click", "on": "Go"}, {"do": "wait", "ms": 100}],
        }
    )
    for invalid in (
        {"action": "pilot", "tab": 1, "steps": [], "plan": {"goal": "g", "steps": []}},
        {"action": "pilot", "tab": 0, "steps": []},
        {"action": "pilot", "tab": 1},
        {"action": "pilot", "tab": 1, "steps": [], "goal": "g"},
        {"action": "pilot", "tab": 1, "steps": [{"do": "touch"}]},
        {"action": "pilot", "tab": 1, "steps": [{"do": "click", "ms": 5}]},
        {"action": "read", "tab": 1, "plan": {"goal": "g"}},
        {"action": "read", "tab": 1, "steps": []},
    ):
        assert not browser_request_valid(invalid)


def test_browser_jobs_must_be_attended_private_and_steps_only() -> None:
    connector = {
        "paired_at": SimpleNamespace(),
        "last_seen_at": datetime.now(UTC),
        "allow_routines": True,
        "allow_shared": True,
        "platform": "browser",
    }
    request: dict[str, object] = {"action": "pilot", "tab": 1, "steps": []}
    job = {
        "kind": "browser",
        "request": request,
        "unattended": False,
        "shared": False,
    }
    assert connector_job_allowed(cast(Any, connector), cast(Any, job))
    assert not connector_job_allowed(cast(Any, connector), cast(Any, {**job, "unattended": True}))
    assert not connector_job_allowed(cast(Any, connector), cast(Any, {**job, "shared": True}))
    assert not connector_job_allowed(
        cast(Any, connector),
        cast(Any, {**job, "request": {**request, "plan": {"goal": "g"}}}),
    )
    assert not connector_job_allowed(cast(Any, {**connector, "platform": "macos"}), cast(Any, job))


async def test_execution_never_sends_a_raw_browser_plan_to_a_connector() -> None:
    execution = ConnectorExecution(cast(Any, None), cast(Any, None))
    call = ConnectorCall(
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        "local.browser",
        _plan_arguments(),
    )
    outcome = await execution.execute(call)
    assert outcome.is_error and not execution.answered
    with pytest.raises(ValueError, match="raw browser plan"):
        ConnectorExecution._request(
            ConnectorCall(
                uuid4(),
                uuid4(),
                uuid4(),
                uuid4(),
                uuid4(),
                uuid4(),
                uuid4(),
                "local.browser",
                {"action": "read", "tab": 1, "plan": {"goal": "g"}},
            ),
            cast(Any, SimpleNamespace(bot_name="Helper")),
        )
    normal = ConnectorExecution._request(
        ConnectorCall(
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            "local.browser",
            {"action": "read", "tab": 1},
        ),
        cast(Any, SimpleNamespace(bot_name="Helper")),
    )
    assert "plan" not in normal and normal["bot"] == "Helper"
    from dataclasses import replace

    root, thread = uuid4(), uuid4()
    delegated = replace(call, arguments={"action": "tabs"}, root_run=root, root_thread=thread)
    payload = ConnectorExecution._request(delegated, cast(Any, SimpleNamespace(bot_name="Helper")))
    assert payload["conversation"] == str(thread) and payload["run"] == str(root)
    assert payload["botId"] == str(call.bot_id)


def test_browser_tool_scope_is_screen_and_browser_only() -> None:
    assert scope_of("local.browser") == "screen"
    assert scope_of("local_browser") == "screen"


async def test_prepare_browser_pilot_checks_policy_attendance_and_plan_before_database() -> None:
    class _Work:
        class _Connection:
            async def fetch(self, *args: object, **kwargs: object) -> object:
                raise AssertionError("database must not be reached")

        connection = _Connection()

    context = PilotContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker", 1
    )
    disabled = Policy.resolve("self_hosted", {"AllowScreenPilot": "false"})
    with pytest.raises(PilotPlanError, match="disabled"):
        await prepare_browser_pilot(cast(Any, _Work()), context, _plan_arguments(), disabled)
    with pytest.raises(PilotPlanError, match="unattended"):
        await prepare_browser_pilot(
            cast(Any, _Work()),
            PilotContext(
                context.space,
                context.user,
                context.audience,
                context.bot,
                context.thread,
                context.run,
                context.tool_call,
                context.owner,
                context.attempt,
                unattended=True,
            ),
            _plan_arguments(),
            Policy.resolve("self_hosted"),
        )
    invalid = _plan_arguments()
    invalid["plan"] = {"goal": "g", "steps": [{"intent": "Touch", "do": "touch"}]}
    with pytest.raises(PilotPlanError, match="supported browser action"):
        await prepare_browser_pilot(
            cast(Any, _Work()), context, invalid, Policy.resolve("self_hosted")
        )


def test_browser_commands_validate_targets_and_reject_identity_overrides() -> None:
    from drover.connectors.browser import valid_command

    for args in (
        {"action": "tabs"},
        {"action": "open", "url": "https://example.test"},
        {"action": "type", "tab": 1, "element": "e1", "text": "laptops"},
        {"action": "click", "tab": 1, "x": 0, "y": 50},
        {"action": "key", "tab": 1, "keys": ["Enter"]},
        {"action": "read", "tab": 1, "offset": 10},
    ):
        assert valid_command(args)
    for invalid in (
        {"action": "open", "url": "file:///sample"},
        {"action": "navigate", "url": "https://user@example.test", "tab": 1},
        {"action": "unknown", "tab": 1},
        {"action": "read"},
        {"action": "click", "tab": 1, "x": 0},
        {"action": "drag", "tab": 1, "element": "e1"},
        {"action": "handoff", "tab": 1, "find": "Address", "text": "sample"},
        {"action": "scroll", "tab": 1, "direction": "down", "amount": 10001},
        {"action": "tabs", "botId": "other"},
        {"action": "tabs", "steps": []},
    ):
        assert not valid_command(invalid)
