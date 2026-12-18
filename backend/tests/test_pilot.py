from collections.abc import Mapping
from typing import cast
from uuid import uuid4

from drover.connectors.pilot import (
    PilotAction,
    PilotActionResult,
    PilotContext,
    PilotPermission,
    PilotRunner,
    PilotScreen,
    _authority_effect,
    _candidates,
    _exact_action,
)
from drover.connectors.pilot_plan import PilotCollect, PilotPlan, PilotPlanError, PilotStep
from drover.data import TenantWork


class _Authority:
    def __init__(self, effects: Mapping[str, PilotPermission] | None = None) -> None:
        self.effects = effects or {}
        self.checked: list[str] = []

    async def check(self, tool: str, arguments: Mapping[str, object]) -> PilotPermission:
        del arguments
        self.checked.append(tool)
        return self.effects.get(tool, "allow")


class _Transport:
    def __init__(self) -> None:
        self.acted: list[PilotAction] = []
        self.screen = PilotScreen("[button-1] Continue\n[field-1] Name")

    async def read(self, window: str) -> PilotScreen:
        assert window == "window-1"
        return self.screen

    async def act(self, window: str, action: PilotAction) -> PilotActionResult:
        assert window == "window-1"
        self.acted.append(action)
        return PilotActionResult(True, self.screen)


class _Decider:
    def __init__(self, *, reviewed: bool = True, completed: bool = True) -> None:
        self.reviewed = reviewed
        self.completed = completed
        self.review_calls = 0

    async def review(
        self, plan: PilotPlan, step: PilotStep, action: PilotAction, screen: PilotScreen
    ) -> bool:
        del plan, step, action, screen
        self.review_calls += 1
        return self.reviewed

    async def choose(
        self,
        plan: PilotPlan,
        step: PilotStep,
        screen: PilotScreen,
        offered: frozenset[str],
    ) -> PilotAction | None:
        del plan, step, screen, offered
        return PilotAction("local.click", {"do": "tap", "element": "button-1"})

    async def complete(self, plan: PilotPlan, step: PilotStep, screen: PilotScreen) -> bool:
        del plan, step, screen
        return self.completed

    async def collect(
        self, plan: PilotPlan, step: PilotStep, screen: PilotScreen, collect: PilotCollect
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        del plan, step, screen, collect
        return ("kept",), ("unsure",)


def _plan(*, routine: bool = True, expect: str | None = None) -> PilotPlan:
    step: dict[str, object] = {
        "id": "s1",
        "intent": "Open the next view",
        "do": "tap",
        "on": "Continue",
        "routine": routine,
    }
    if expect is not None:
        step["expect"] = expect
    return PilotPlan.read({"window": "window-1", "goal": "Move ahead", "steps": [step]})


def test_pilot_plan_rejects_secrets_duplicate_ids_and_unbounded_moves() -> None:
    for arguments in (
        {
            "window": "w",
            "goal": "g",
            "steps": [
                {
                    "id": "s1",
                    "intent": "type",
                    "do": "type",
                    "on": "field",
                    "input": "value",
                    "inputs": {"value": "password hunter2"},
                }
            ],
        },
        {
            "window": "w",
            "goal": "g",
            "steps": [
                {"id": "same", "intent": "one", "do": "wait"},
                {"id": "same", "intent": "two", "do": "wait"},
            ],
        },
        {
            "window": "w",
            "goal": "g",
            "steps": [{"intent": "hold", "do": "hold", "x": 1, "y": 2, "ms": 30_001}],
        },
    ):
        try:
            PilotPlan.read(arguments)
        except PilotPlanError:
            pass
        else:
            raise AssertionError("unsafe pilot plan should be refused")


async def test_routine_exact_step_runs_under_fresh_grants_without_model_review() -> None:
    authority = _Authority()
    transport = _Transport()
    decider = _Decider()

    result = await PilotRunner(authority, transport, decider).run(_plan())

    assert result["reason"] == "done"
    assert [action.tool for action in transport.acted] == ["local.click"]
    assert authority.checked == ["local.click"]
    assert decider.review_calls == 0


async def test_nonroutine_and_ask_effect_stop_before_external_action() -> None:
    transport = _Transport()
    rejected = await PilotRunner(_Authority(), transport, _Decider(reviewed=False)).run(
        _plan(routine=False)
    )
    assert rejected["reason"] == "needs_planner"
    assert transport.acted == []

    asked_transport = _Transport()
    asked = await PilotRunner(_Authority({"local.click": "ask"}), asked_transport, _Decider()).run(
        _plan()
    )
    assert asked["reason"] == "needs_person"
    assert asked_transport.acted == []


async def test_commit_and_destructive_key_stop_before_read_or_action() -> None:
    for step in (
        {"intent": "Submit", "expect": "Sent", "commit": True},
        {"intent": "Press it", "do": "key", "keys": ["enter"], "routine": True},
    ):
        plan = PilotPlan.read({"window": "window-1", "goal": "finish", "steps": [step]})
        authority = _Authority()
        transport = _Transport()
        result = await PilotRunner(authority, transport, _Decider()).run(plan)
        assert result["reason"] == "needs_planner"
        assert authority.checked == []
        assert transport.acted == []


def test_adaptive_candidates_can_only_type_declared_input() -> None:
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "fill name",
            "steps": [
                {
                    "intent": "Fill the name",
                    "expect": "Name appears",
                    "inputs": {"name": "Ada"},
                }
            ],
        }
    )
    candidates = _candidates(
        PilotScreen("[field-1] Name"),
        plan.steps[0],
        frozenset({"local.click", "local.type"}),
    )
    typed = [candidate for candidate in candidates.values() if candidate.tool == "local.type"]
    assert typed
    assert {candidate.step["text"] for candidate in typed} == {"Ada"}


def test_exact_moves_are_translated_to_bounded_connector_queue_steps() -> None:
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "hold then type",
            "steps": [
                {
                    "intent": "Hold the control",
                    "do": "hold",
                    "on": "Move",
                    "ms": 750,
                    "routine": True,
                },
                {
                    "intent": "Type the name",
                    "do": "type",
                    "input": "name",
                    "inputs": {"name": "Ada"},
                    "routine": True,
                },
            ],
        }
    )

    hold = _exact_action(plan.steps[0]).step
    typed = _exact_action(plan.steps[1]).step
    assert hold["do"] == "touch"
    assert cast(list[dict[str, object]], hold["strokes"])[0]["ms"] == 750
    assert typed == {"do": "type", "on": None, "text": "Ada"}


def test_adaptive_hold_candidates_always_release_within_declared_duration() -> None:
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "move safely",
            "steps": [
                {
                    "intent": "Hold the movement control",
                    "expect": "The avatar moved",
                    "holdMs": 750,
                }
            ],
        }
    )
    candidates = _candidates(
        PilotScreen("[left] Move left"), plan.steps[0], frozenset({"local.click"})
    )

    held = candidates["hold_0"].step
    stroke = cast(list[dict[str, object]], held["strokes"])[0]
    assert stroke["ms"] == 750
    assert candidates["wait_released"].step == {"do": "wait", "ms": 750}


class _AuthorityConnection:
    def __init__(self, effect: object) -> None:
        self.effect = effect

    async def fetchval(self, query: str, *values: object) -> object:
        assert "root.lease_owner=$6" in query
        assert "root.cancel_requested_at IS NULL" in query
        assert "fast_computer_use" in query
        assert len(values) == 8
        assert values[5:7] == ("worker-1", 3)
        return self.effect


class _AuthorityWork:
    def __init__(self, effect: object) -> None:
        self.connection = _AuthorityConnection(effect)


async def test_action_authority_fails_closed_on_reassignment_or_cancellation() -> None:
    context = PilotContext(
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        "worker-1",
        3,
    )
    assert (
        await _authority_effect(cast(TenantWork, _AuthorityWork("allow")), context, "local.click")
        == "allow"
    )
    assert (
        await _authority_effect(cast(TenantWork, _AuthorityWork(None)), context, "local.click")
        == "refuse"
    )
