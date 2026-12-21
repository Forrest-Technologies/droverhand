import time
from collections.abc import Mapping
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from drover.connectors.broker import ConnectorBroker, JobResult
from drover.connectors.pilot import (
    PilotAction,
    PilotActionResult,
    PilotComputer,
    PilotContext,
    PilotPermission,
    PilotRunner,
    PilotScreen,
    PreparedPilot,
    _ahead_action,
    _authority_effect,
    _BrokerTransport,
    _browser_rule_arguments,
    _candidates,
    _exact_action,
    _Flight,
    _SystemOneDecider,
    _tree_names_candidate,
)
from drover.connectors.pilot_plan import PilotCollect, PilotPlan, PilotPlanError, PilotStep
from drover.connectors.pilot_watcher import PilotCorrection, PilotWatchState
from drover.data import TenantWork


class _Authority:
    def __init__(
        self,
        effects: Mapping[str, PilotPermission] | None = None,
        interruptions: list[str | None] | None = None,
    ) -> None:
        self.effects = effects or {}
        self.checked: list[str] = []
        self.batches = 0
        self.interruptions = interruptions or []

    async def check(self, tool: str, arguments: Mapping[str, object]) -> PilotPermission:
        del arguments
        self.checked.append(tool)
        return self.effects.get(tool, "allow")

    async def check_batch(self, actions: tuple[PilotAction, ...]) -> PilotPermission:
        self.batches += 1
        for action in actions:
            permission = await self.check(action.tool, action.step)
            if permission != "allow":
                return permission
        return "allow"

    async def interrupted(self) -> str | None:
        return self.interruptions.pop(0) if self.interruptions else None


class _Transport:
    def __init__(self) -> None:
        self.acted: list[PilotAction] = []
        self.batches: list[tuple[PilotAction, ...]] = []
        self.reads = 0
        self.screen = PilotScreen("[button-1] Continue\n[field-1] Name")

    async def read(self, window: str) -> PilotScreen:
        assert window == "window-1"
        self.reads += 1
        return self.screen

    async def act(self, window: str, action: PilotAction) -> PilotActionResult:
        assert window == "window-1"
        self.acted.append(action)
        return PilotActionResult(True, self.screen, ran=1)

    async def batch(self, window: str, actions: tuple[PilotAction, ...]) -> PilotActionResult:
        assert window == "window-1"
        self.batches.append(actions)
        self.acted.extend(actions)
        return PilotActionResult(True, self.screen, ran=len(actions))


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
                    "inputs": {"value": "password: hunter2"},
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


async def test_exact_batch_is_authorized_as_a_batch_before_one_dispatch() -> None:
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "move twice",
            "steps": [
                {"intent": "First", "do": "tap", "on": "One", "routine": True},
                {"intent": "Second", "do": "tap", "on": "Two", "routine": True},
            ],
        }
    )
    authority = _Authority()
    transport = _Transport()

    result = await PilotRunner(authority, transport, _Decider()).run(plan)

    assert result["reason"] == "done"
    assert result["actions"] == 2
    assert authority.batches == 1
    assert len(transport.acted) == 2


async def test_steering_stops_before_dispatch_and_watcher_can_return_control() -> None:
    steered_transport = _Transport()
    steered = await PilotRunner(
        _Authority(interruptions=["steered"]), steered_transport, _Decider()
    ).run(_plan())
    assert steered["reason"] == "steered"
    assert steered_transport.acted == []

    watched = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "two moves",
            "steps": [{"intent": str(index), "expect": "moved"} for index in range(2)],
        }
    )

    async def stop(state: PilotWatchState) -> PilotCorrection:
        del state
        return PilotCorrection("stop", "This is the wrong account.")

    stopped = await PilotRunner(
        _Authority(), _Transport(), _Decider(), watch=stop, watch_every=1
    ).run(watched)
    assert stopped["reason"] == "needs_planner"
    assert stopped["note"] == "This is the wrong account."
    assert stopped["actions"] == 1


class _RecoveryTransport(_Transport):
    def __init__(self) -> None:
        super().__init__()
        self.answers = [False, True, True]

    async def act(self, window: str, action: PilotAction) -> PilotActionResult:
        assert window == "window-1"
        self.acted.append(action)
        return PilotActionResult(self.answers.pop(0), self.screen, ran=1)


async def test_planned_recovery_runs_once_then_retries_original_step() -> None:
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "move ahead",
            "steps": [
                {
                    "intent": "Open the next view",
                    "do": "tap",
                    "on": "Continue",
                    "routine": True,
                    "recovery": "Close the overlay",
                }
            ],
        }
    )
    transport = _RecoveryTransport()

    result = await PilotRunner(_Authority(), transport, _Decider()).run(plan)

    assert result["reason"] == "done"
    assert result["actions"] == 3
    assert len(transport.acted) == 3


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
        assert len(values) == 10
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


class _FixtureBroker:
    def __init__(self) -> None:
        self.kind = ""
        self.request: object = None

    async def queue(
        self,
        space_id: UUID,
        user_id: UUID,
        connector_id: UUID,
        tool_call_id: UUID,
        kind: str,
        request: object,
        *,
        bot_id: UUID | None = None,
        unattended: bool = False,
        shared: bool = False,
    ) -> UUID:
        del space_id, user_id, connector_id, tool_call_id, bot_id, unattended, shared
        self.kind = kind
        self.request = request
        return uuid4()

    async def wait_result(
        self, space_id: UUID, user_id: UUID, job_id: UUID, *, timeout_seconds: float
    ) -> JobResult:
        del space_id, user_id, job_id, timeout_seconds
        steps = cast(dict[str, object], self.request)["steps"]
        return JobResult(
            {"ran": len(cast(list[object], steps)), "stop": "done", "tree": "[ok] Done"},
            False,
            False,
        )


async def test_connector_queue_wire_matches_screen_and_browser_pilot_contracts() -> None:
    context = PilotContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker-1", 1
    )
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "two actions",
            "steps": [
                {"intent": "one", "do": "tap", "on": "One", "routine": True},
                {"intent": "two", "do": "wait", "ms": 10, "routine": True},
            ],
        }
    )
    actions = tuple(_exact_action(step) for step in plan.steps)
    fixture = _FixtureBroker()
    prepared = PreparedPilot(context, plan, PilotComputer(uuid4(), "Mac", "macos", "Helper"))
    result = await _BrokerTransport(cast(ConnectorBroker, fixture), prepared).batch(
        "window-1", actions
    )
    request = cast(dict[str, object], fixture.request)
    assert result.done and result.ran == 2
    assert fixture.kind == "screen_click"
    assert request["run"] == context.run.hex
    assert request["conversation"] == context.thread.hex
    assert request["window"] == "window-1"
    assert cast(list[dict[str, object]], request["steps"])[0]["do"] == "click"

    browser = _FixtureBroker()
    browser_prepared = PreparedPilot(
        context, plan, PilotComputer(uuid4(), "Browser", "browser", "Helper")
    )
    await _BrokerTransport(cast(ConnectorBroker, browser), browser_prepared).batch(
        "browser:9", actions
    )
    browser_request = cast(dict[str, object], browser.request)
    assert browser.kind == "browser"
    assert browser_request["action"] == "pilot"
    assert browser_request["tab"] == 9
    assert browser_request["botId"] == str(context.bot)


async def test_picture_requires_both_screen_permissions_and_unchanged_provider() -> None:
    from io import BytesIO

    import pytest
    from PIL import Image

    from drover.decisions.client import Failure

    buffer = BytesIO()
    Image.new("RGB", (30, 20), "green").save(buffer, format="PNG")
    image = buffer.getvalue()

    class Pictures(_FixtureBroker):
        async def wait_result(
            self, space_id: UUID, user_id: UUID, job_id: UUID, *, timeout_seconds: float
        ) -> JobResult:
            return JobResult(
                {"tree": "[next] Continue", "width": 30, "height": 20},
                False,
                False,
                picture=image,
            )

    class OnlyTree(_Authority):
        async def check(self, tool: str, arguments: Mapping[str, object]) -> PilotPermission:
            return "allow" if arguments.get("treeOnly") else "refuse"

    broker = Pictures()
    plan = _plan(routine=False)
    context = PilotContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "owner", 1
    )
    prepared = PreparedPilot(context, plan, PilotComputer(uuid4(), "Office", "linux", "Bot"), "1")
    gate = _Authority()
    transport = _BrokerTransport(cast(ConnectorBroker, broker), prepared, gate)
    picture = await transport.read(plan.window)
    assert picture.picture == image and "PNG" not in repr(picture)
    assert (picture.width, picture.height) == (30, 20)
    assert isinstance(broker.request, dict) and broker.request["treeOnly"] is False
    denied = _BrokerTransport(cast(ConnectorBroker, broker), prepared, OnlyTree())
    assert (await denied.read(plan.window)).picture is None
    assert broker.request["treeOnly"] is True
    decisions = AsyncMock()
    model = AsyncMock()
    decisions.ask_pilot.return_value = {}
    decisions.snapshot.return_value = ({"revision": "2"}, model)
    decider = _SystemOneDecider(decisions, gate, "1")
    with pytest.raises(Failure):
        await decider.complete(plan, plan.steps[0], picture)
    decisions.ask_pilot.assert_not_awaited()
    decisions.snapshot.return_value = ({"revision": "1"}, model)
    await decider.complete(plan, plan.steps[0], picture)
    assert decisions.ask_pilot.await_args.kwargs["picture"] == image
    gate.interruptions.append("steered")
    with pytest.raises(Failure):
        await decider.complete(plan, plan.steps[0], picture)
    decisions.ask_pilot.assert_awaited_once()


def _sight_answer(
    *,
    lost: float = 0.05,
    blocked: float = 0.05,
    risky: float = 0.1,
    seen: float = 0.95,
    verb: float = 0.95,
    selected: str = "click",
) -> dict[str, object]:
    return {
        "q1": {"type": "noul", "noul": lost},
        "q2": {"type": "noul", "noul": blocked},
        "q3": {"type": "noul", "noul": risky},
        "q4": {"type": "noul", "noul": seen},
        "q5": {
            "type": "box",
            "box": {"left": 0.2, "top": 0.3, "right": 0.4, "bottom": 0.5},
            "confidence": 0.9,
        },
        "q6": {
            "type": "choice",
            "probabilities": {selected: verb, "other": 1 - verb},
        },
    }


async def test_sight_chooses_bounded_click_only_after_tree_has_no_candidate() -> None:
    decisions = AsyncMock()
    model = AsyncMock()
    decisions.ask_pilot.return_value = _sight_answer()
    decisions.snapshot.return_value = ({"revision": "1"}, model)
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "advance",
            "steps": [{"intent": "Continue", "expect": "Next view"}],
        }
    )
    screen = PilotScreen("", picture=b"picture", width=100, height=200)

    action = await _SystemOneDecider(decisions, _Authority(), "1", True).choose(
        plan, plan.steps[0], screen, frozenset({"local.click", "local.scroll"})
    )

    assert action == PilotAction("local.click", {"do": "click", "x": 30, "y": 80, "button": "left"})
    assert decisions.ask_pilot.await_args.kwargs["picture"] == b"picture"


async def test_named_tree_candidate_stays_on_tree_path() -> None:
    decisions = AsyncMock()
    model = AsyncMock()
    decisions.ask_pilot.return_value = {
        "q1": {
            "type": "choice",
            "probabilities": {"tap_0": 0.95, "scroll_down": 0.05},
        }
    }
    decisions.snapshot.return_value = ({"revision": "1"}, model)
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "advance",
            "steps": [{"intent": "Continue", "expect": "Next view"}],
        }
    )

    action = await _SystemOneDecider(decisions, _Authority(), "1", True).choose(
        plan,
        plan.steps[0],
        PilotScreen("[button-1] Continue", picture=b"picture", width=100, height=100),
        frozenset({"local.click", "local.scroll"}),
    )

    assert action == PilotAction(
        "local.click", {"do": "click", "element": "button-1", "button": "left"}
    )
    questions = decisions.ask_pilot.await_args.args[1]
    assert len(questions) == 1 and questions[0]["type"] == "choice"


async def test_uncertain_tree_pick_falls_back_to_sight() -> None:
    decisions = AsyncMock()
    model = AsyncMock()
    decisions.ask_pilot.side_effect = [
        {
            "q1": {
                "type": "choice",
                "probabilities": {"tap_0": 0.55, "scroll_down": 0.45},
            }
        },
        _sight_answer(),
    ]
    decisions.snapshot.return_value = ({"revision": "1"}, model)
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "advance",
            "steps": [{"intent": "Continue", "expect": "Next view"}],
        }
    )

    action = await _SystemOneDecider(decisions, _Authority(), "1", True).choose(
        plan,
        plan.steps[0],
        PilotScreen("[button-1] Continue", picture=b"picture", width=100, height=100),
        frozenset({"local.click", "local.scroll"}),
    )

    assert action == PilotAction("local.click", {"do": "click", "x": 30, "y": 40, "button": "left"})
    assert decisions.ask_pilot.await_count == 2


async def test_sight_refuses_risky_uncertain_or_low_confidence_clicks() -> None:
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "advance",
            "minimumConfidence": 0.9,
            "steps": [{"intent": "Continue", "expect": "Next view"}],
        }
    )
    screen = PilotScreen("", picture=b"picture", width=100, height=100)
    low_box = _sight_answer()
    cast(dict[str, object], low_box["q5"])["confidence"] = 0.89
    for answer in (
        _sight_answer(lost=0.7),
        _sight_answer(blocked=0.7),
        _sight_answer(risky=0.5),
        {**_sight_answer(), "q3": {"type": "noul", "noul": "unknown"}},
        _sight_answer(seen=0.89),
        _sight_answer(verb=0.89),
        low_box,
    ):
        decisions = AsyncMock()
        model = AsyncMock()
        decisions.ask_pilot.return_value = answer
        decisions.snapshot.return_value = ({"revision": "1"}, model)

        action = await _SystemOneDecider(decisions, _Authority(), "1", True).choose(
            plan, plan.steps[0], screen, frozenset({"local.click"})
        )

        assert action is None


async def test_sight_grid_fallback_requires_clear_cell_lead() -> None:
    decisions = AsyncMock()
    model = AsyncMock()
    answer = _sight_answer()
    answer["q5"] = {
        "type": "choice",
        "probabilities": {"B2": 0.95, "none": 0.05},
    }
    decisions.ask_pilot.return_value = answer
    decisions.snapshot.return_value = ({"revision": "1"}, model)
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "advance",
            "steps": [{"intent": "Continue", "expect": "Next view"}],
        }
    )

    action = await _SystemOneDecider(decisions, _Authority(), "1").choose(
        plan,
        plan.steps[0],
        PilotScreen("", picture=b"picture", width=600, height=300),
        frozenset({"local.click"}),
    )

    assert action == PilotAction(
        "local.click", {"do": "click", "x": 150, "y": 75, "button": "left"}
    )


async def test_sight_typing_rechecks_steering_between_focus_and_text() -> None:
    decisions = AsyncMock()
    model = AsyncMock()
    answer = _sight_answer(selected="type")
    answer["q7"] = {
        "type": "choice",
        "probabilities": {"name": 0.95, "none": 0.05},
    }
    decisions.ask_pilot.return_value = answer
    decisions.snapshot.return_value = ({"revision": "1"}, model)
    authority = _Authority(interruptions=[None, None, None, "steered"])
    transport = _Transport()
    transport.screen = PilotScreen("", picture=b"picture", width=100, height=100)
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "fill the form",
            "steps": [
                {
                    "intent": "Type the name",
                    "expect": "Name appears",
                    "inputs": {"name": "Ada"},
                }
            ],
        }
    )

    result = await PilotRunner(
        authority,
        transport,
        _SystemOneDecider(decisions, authority, "1", True),
    ).run(plan)

    assert result["reason"] == "steered"
    assert len(transport.acted) == 1
    assert transport.acted[0].step["do"] == "click"
    assert "Ada" not in str(transport.acted)


async def test_sight_action_still_obeys_action_permission_before_dispatch() -> None:
    decisions = AsyncMock()
    model = AsyncMock()
    decisions.ask_pilot.return_value = _sight_answer()
    decisions.snapshot.return_value = ({"revision": "1"}, model)
    authority = _Authority({"local.click": "ask"})
    transport = _Transport()
    transport.screen = PilotScreen("", picture=b"picture", width=100, height=100)
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "advance",
            "steps": [{"intent": "Continue", "expect": "Next view"}],
        }
    )

    result = await PilotRunner(
        authority,
        transport,
        _SystemOneDecider(decisions, authority, "1", True),
    ).run(plan)

    assert result["reason"] == "needs_person"
    assert transport.acted == []
    assert authority.checked[-1] == "local.click"


def _exact_steps(
    count: int, *, extra: Mapping[str, object] | None = None
) -> list[dict[str, object]]:
    return [
        {
            "intent": f"Tap {index}",
            "do": "tap",
            "on": f"Control {index}",
            "routine": True,
            **dict(extra or {}),
        }
        for index in range(count)
    ]


async def test_supervised_exact_batches_are_bounded_and_respect_the_watch_interval() -> None:
    async def watch(state: PilotWatchState) -> PilotCorrection | None:
        del state
        return PilotCorrection("continue", None)

    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "tap six",
            "steps": [
                {
                    "intent": f"Tap {index}",
                    "do": "tap",
                    "x": 10 + index,
                    "y": 20,
                    "routine": True,
                }
                for index in range(6)
            ],
        }
    )
    transport = _Transport()
    result = await PilotRunner(_Authority(), transport, _Decider(), watch, 1).run(plan)

    assert result["reason"] == "done"
    assert result["actions"] == 6
    assert [len(batch) for batch in transport.batches] == [4, 2]


async def test_supervised_exact_batches_bound_declared_wait_time() -> None:
    async def watch(state: PilotWatchState) -> PilotCorrection | None:
        del state
        return PilotCorrection("continue", None)

    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "tap with waits",
            "steps": _exact_steps(6, extra={"waitMs": 2_000}),
        }
    )
    transport = _Transport()
    result = await PilotRunner(_Authority(), transport, _Decider(), watch, 1).run(plan)

    assert result["reason"] == "done"
    assert transport.batches
    assert all(len(batch) <= 2 for batch in transport.batches)
    assert result["actions"] == 6


async def test_a_supervised_exact_step_with_a_long_wait_goes_to_the_decision_path() -> None:
    async def watch(state: PilotWatchState) -> PilotCorrection | None:
        del state
        return PilotCorrection("continue", None)

    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "hold details",
            "steps": [
                {
                    "intent": "Open Details",
                    "do": "tap",
                    "on": "Details",
                    "waitMs": 30_000,
                    "routine": True,
                }
            ],
        }
    )
    transport = _Transport()
    result = await PilotRunner(_Authority(), transport, _Decider(reviewed=False), watch, 1).run(
        plan
    )

    assert result["reason"] == "needs_planner"
    assert transport.batches == []
    assert transport.acted == []


async def test_unsupervised_exact_batch_uses_twenty_moves_and_plan_limits_are_strict() -> None:
    import pytest

    for bad in (0, 21, 24, 25):
        with pytest.raises(PilotPlanError):
            PilotPlan.read({"window": "window-1", "goal": "bad", "steps": _exact_steps(bad)})
    plan = PilotPlan.read({"window": "window-1", "goal": "twenty", "steps": _exact_steps(20)})
    transport = _Transport()
    result = await PilotRunner(_Authority(), transport, _Decider()).run(plan)
    assert result["reason"] == "done"
    assert result["actions"] == 20
    assert [len(batch) for batch in transport.batches] == [20]

    context = PilotContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker-1", 1
    )
    prepared = PreparedPilot(context, plan, PilotComputer(uuid4(), "Mac", "macos", "Helper"))
    action = _exact_action(plan.steps[0])
    for size in (0, 21, 24, 25):
        with pytest.raises(ValueError):
            await _BrokerTransport(cast(ConnectorBroker, _FixtureBroker()), prepared).batch(
                "window-1", (action,) * size
            )
    accepted = await _BrokerTransport(cast(ConnectorBroker, _FixtureBroker()), prepared).batch(
        "window-1", (action,) * 20
    )
    assert accepted.done and accepted.ran == 20


class _GateAuthority(_Authority):
    def __init__(self, held: str) -> None:
        super().__init__()
        self.held = held

    async def check(self, tool: str, arguments: Mapping[str, object]) -> PilotPermission:
        self.checked.append(tool)
        return "refuse" if arguments.get("on") == self.held else "allow"

    async def check_batch(self, actions: tuple[PilotAction, ...]) -> PilotPermission:
        self.batches += 1
        for action in actions:
            if action.step.get("do") == "wait":
                continue
            if await self.check(action.tool, action.step) != "allow":
                return "refuse"
        return "allow"


async def test_a_batch_gate_stops_at_the_held_step_and_sends_the_allowed_prefix() -> None:
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "two taps",
            "steps": [
                {"intent": "One", "do": "tap", "on": "One", "routine": True},
                {"intent": "Two", "do": "tap", "on": "Two", "routine": True},
            ],
        }
    )
    authority = _GateAuthority("Two")
    transport = _Transport()
    result = await PilotRunner(authority, transport, _Decider()).run(plan)

    assert result["reason"] == "needs_planner"
    assert result["step"] == "s2"
    assert result["stepsDone"] == 1
    assert result["actions"] == 1
    assert [len(batch) for batch in transport.batches] == [1]
    assert [action.step.get("on") for action in transport.acted] == ["One"]


class _PartialTransport(_Transport):
    def __init__(self, result: PilotActionResult) -> None:
        super().__init__()
        self.result = result

    async def batch(self, window: str, actions: tuple[PilotAction, ...]) -> PilotActionResult:
        assert window == "window-1"
        self.batches.append(actions)
        self.acted.extend(actions[: self.result.ran])
        return self.result


class _ScreenRecordingDecider(_Decider):
    def __init__(self) -> None:
        super().__init__()
        self.screens: list[PilotScreen] = []

    async def choose(
        self, plan: PilotPlan, step: PilotStep, screen: PilotScreen, offered: frozenset[str]
    ) -> PilotAction | None:
        self.screens.append(screen)
        return await super().choose(plan, step, screen, offered)


async def test_partial_batch_timeout_stops_after_the_confirmed_prefix() -> None:
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "two taps",
            "steps": [
                {"intent": "One", "do": "tap", "on": "One", "routine": True},
                {"intent": "Two", "do": "tap", "on": "Two", "routine": True},
            ],
        }
    )
    transport = _PartialTransport(
        PilotActionResult(
            False,
            PilotScreen("[button-9] Retry"),
            "The second wait timed out.",
            False,
            1,
            None,
            True,
        )
    )
    decider = _ScreenRecordingDecider()
    result = await PilotRunner(_Authority(), transport, decider).run(plan)

    assert result["reason"] == "stuck"
    assert result["stepsDone"] == 1
    assert result["actions"] == 1
    assert transport.reads == 0
    assert decider.screens == []


async def test_pause_and_ambiguous_batch_results_preserve_the_executed_prefix() -> None:
    cases = (
        ("paused", "person_took_over"),
        ("ambiguous", "needs_person"),
    )
    for reason, expected in cases:
        plan = PilotPlan.read(
            {
                "window": "window-1",
                "goal": "two taps",
                "steps": [
                    {"intent": "One", "do": "tap", "on": "One", "routine": True},
                    {"intent": "Two", "do": "tap", "on": "Two", "routine": True},
                ],
            }
        )
        transport = _PartialTransport(
            PilotActionResult(
                False,
                PilotScreen("[button-9] Retry"),
                "Stopped.",
                reason == "ambiguous",
                1,
                reason if reason == "paused" else None,
                True,
            )
        )
        result = await PilotRunner(_Authority(), transport, _Decider()).run(plan)
        assert result["reason"] == expected
        assert result["stepsDone"] == 1
        assert result["actions"] == 1
        assert result["step"] == "s2"


class _OldPeerTransport(_Transport):
    def __init__(self) -> None:
        super().__init__()
        self.batch_calls = 0

    async def batch(self, window: str, actions: tuple[PilotAction, ...]) -> PilotActionResult:
        assert window == "window-1"
        self.batch_calls += 1
        return PilotActionResult(False, known=False)


async def test_an_old_peer_falls_back_to_individual_actions_without_repeating_the_queue() -> None:
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "two taps",
            "steps": [
                {"intent": "One", "do": "tap", "on": "One", "routine": True},
                {"intent": "Two", "do": "tap", "on": "Two", "routine": True},
            ],
        }
    )
    transport = _OldPeerTransport()
    result = await PilotRunner(_Authority(), transport, _Decider()).run(plan)

    assert result["reason"] == "done"
    assert result["actions"] == 2
    assert transport.batch_calls == 1
    assert [action.step.get("element") for action in transport.acted] == [
        "button-1",
        "button-1",
    ]


async def test_batch_picture_and_screen_are_ready_for_reuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import drover.connectors.pilot as pilot_module
    from drover.connectors.broker import JobResult

    async def fit(content: bytes, **_: object) -> tuple[bytes, str, int, int]:
        return b"fitted:" + content, "image/jpeg", 10, 10

    monkeypatch.setattr(pilot_module, "fit_image", fit)

    class Pictures(_FixtureBroker):
        def __init__(self) -> None:
            super().__init__()
            self.requests: list[dict[str, object]] = []

        async def queue(
            self,
            space_id: UUID,
            user_id: UUID,
            connector_id: UUID,
            tool_call_id: UUID,
            kind: str,
            request: object,
            *,
            bot_id: UUID | None = None,
            unattended: bool = False,
            shared: bool = False,
        ) -> UUID:
            assert isinstance(request, dict)
            self.requests.append(request)
            return await super().queue(
                space_id,
                user_id,
                connector_id,
                tool_call_id,
                kind,
                request,
                bot_id=bot_id,
                unattended=unattended,
                shared=shared,
            )

        async def wait_result(
            self, space_id: UUID, user_id: UUID, job_id: UUID, *, timeout_seconds: float
        ) -> JobResult:
            del space_id, user_id, job_id, timeout_seconds
            return JobResult(
                {"ran": 1, "stop": "done", "tree": "[ok]", "width": 480, "height": 320},
                False,
                False,
                picture=b"picture",
            )

    context = PilotContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker-1", 1
    )
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "tap",
            "steps": [{"intent": "tap", "do": "tap", "on": "One", "routine": True}],
        }
    )
    actions = (_exact_action(plan.steps[0]),)
    broker = Pictures()
    prepared = PreparedPilot(context, plan, PilotComputer(uuid4(), "Mac", "macos", "Helper"))
    transport = _BrokerTransport(cast(ConnectorBroker, broker), prepared)
    result = await transport.batch("window-1", actions, picture=True)
    assert result.screen is not None
    assert result.screen.picture == b"fitted:picture"
    assert (result.screen.width, result.screen.height) == (480, 320)
    assert broker.requests[-1]["picture"] is True
    assert broker.requests[-1]["side"] == 1024 and broker.requests[-1]["quality"] == 80
    await transport.batch("window-1", actions)
    assert broker.requests[-1]["picture"] is False
    assert "side" not in broker.requests[-1]


async def test_an_adaptive_batch_reuses_the_screen_without_another_read() -> None:
    async def watch(state: PilotWatchState) -> PilotCorrection | None:
        del state
        return PilotCorrection("continue", None)

    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "two steps",
            "steps": [
                {"intent": "One", "expect": "Done one"},
                {"intent": "Two", "expect": "Done two"},
            ],
        }
    )
    transport = _Transport()
    result = await PilotRunner(_Authority(), transport, _Decider()).run(plan)
    assert result["reason"] == "done"
    assert transport.reads == 1


async def test_watcher_gets_the_picture_a_batch_returned() -> None:
    seen: list[PilotWatchState] = []

    async def watch(state: PilotWatchState) -> PilotCorrection | None:
        seen.append(state)
        return None

    class PictureTransport(_Transport):
        async def act(self, window: str, action: PilotAction) -> PilotActionResult:
            assert window == "window-1"
            self.acted.append(action)
            return PilotActionResult(
                True, PilotScreen("[button-1] Continue", picture=b"\x89PNG"), ran=1
            )

    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "one step",
            "steps": [{"intent": "One", "expect": "Done"}],
        }
    )
    result = await PilotRunner(_Authority(), PictureTransport(), _Decider(), watch, 1).run(plan)
    assert result["reason"] == "done"
    assert seen and seen[0].picture == (b"\x89PNG", "image/png")


def test_plan_refuses_a_move_mixing_a_point_and_a_watched_word() -> None:
    import pytest

    with pytest.raises(PilotPlanError):
        PilotPlan.read(
            {
                "window": "window-1",
                "goal": "bad",
                "steps": [{"intent": "Mixed", "do": "tap", "x": 1, "y": 2, "see": "Go"}],
            }
        )


async def test_confident_lookahead_batches_following_visible_low_risk_steps() -> None:
    decisions = AsyncMock()
    model = AsyncMock()
    decisions.snapshot.return_value = ({"revision": "1"}, model)
    decisions.ask_pilot.side_effect = [
        {
            "q1": {"type": "choice", "probabilities": {"type_name_0": 0.95}},
            "q2": {"type": "noul", "noul": 0.05},
            "q3": {"type": "choice", "probabilities": {"type_city_1": 0.95}},
            "q4": {"type": "noul", "noul": 0.05},
            "q5": {"type": "choice", "probabilities": {"tap_2": 0.95}},
        },
        {"q1": {"type": "noul", "noul": 0.99}},
        {"q1": {"type": "noul", "noul": 0.99}},
        {"q1": {"type": "noul", "noul": 0.99}},
    ]
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "fill the form",
            "steps": [
                {
                    "intent": "Fill in the name",
                    "expect": "The name is filled",
                    "inputs": {"name": "Ada"},
                },
                {
                    "intent": "Fill in the city",
                    "expect": "The city is filled",
                    "inputs": {"city": "Paris"},
                },
                {"intent": "Go on", "expect": "The next page shows"},
            ],
        }
    )
    transport = _Transport()
    transport.screen = PilotScreen("[field-1] Name\n[field-2] City\n[button-1] Next")
    authority = _Authority()
    result = await PilotRunner(
        authority, transport, _SystemOneDecider(decisions, authority, "1", True)
    ).run(plan)

    assert result["reason"] == "done"
    assert result["stepsDone"] == 3
    assert result["actions"] == 3
    assert transport.reads == 1
    assert decisions.ask_pilot.await_count == 4
    questions = decisions.ask_pilot.await_args_list[0].args[1]
    assert [question["type"] for question in questions] == [
        "choice",
        "noul",
        "choice",
        "noul",
        "choice",
    ]
    assert len(transport.batches) == 1
    assert [action.step for action in transport.batches[0]] == [
        {"do": "type", "element": "field-1", "text": "Ada"},
        {"do": "type", "on": "City", "text": "Paris", "waitMs": 800},
        {
            "do": "click",
            "on": "Next",
            "button": "left",
            "twice": False,
            "waitMs": 800,
        },
    ]


async def test_a_risky_or_ambiguous_later_step_is_not_sent_ahead() -> None:
    decisions = AsyncMock()
    model = AsyncMock()
    decisions.snapshot.return_value = ({"revision": "1"}, model)
    decisions.ask_pilot.return_value = {
        "q1": {"type": "choice", "probabilities": {"type_name_0": 0.95}},
        "q2": {"type": "noul", "noul": 0.9},
        "q3": {"type": "choice", "probabilities": {"type_city_1": 0.95}},
    }
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "fill the form",
            "steps": [
                {
                    "intent": "Fill in the name",
                    "expect": "The name is filled",
                    "inputs": {"name": "Ada"},
                },
                {
                    "intent": "Pay",
                    "expect": "Paid",
                    "inputs": {"city": "Paris"},
                },
            ],
        }
    )
    screen = PilotScreen("[field-1] Name\n[field-2] City")
    action, ahead = await _SystemOneDecider(decisions, _Authority(), "1", True).choose_ahead(
        plan,
        plan.steps[0],
        ((1, plan.steps[1]),),
        screen,
        frozenset({"local.click", "local.type", "local.scroll"}),
    )
    assert action is not None and action.step["element"] == "field-1"
    assert ahead == ()


def test_lookahead_is_limited_to_three_steps_and_stops_at_planner_boundaries() -> None:
    plain = [{"intent": f"Step {index}", "expect": f"Done {index}"} for index in range(1, 6)]
    plan = PilotPlan.read({"window": "window-1", "goal": "five", "steps": plain})
    flight = _Flight(list(plan.steps), time.monotonic(), plan.max_actions, plan.max_seconds)
    runner = PilotRunner(_Authority(), _Transport(), _Decider())
    later = runner._later_steps(plan, flight, plan.steps[0])
    assert [step.id for _, step in later] == ["s2", "s3", "s4"]

    for blocked in (
        {"hint": "wait"},
        {"commit": True},
        {"do": "tap", "on": "Go", "routine": True},
        {"collect": {"keep": "fits"}},
        {"holdMs": 500},
    ):
        steps = [*plain[:3], {"intent": "Blocked", "expect": "Stopped", **blocked}]
        plan = PilotPlan.read({"window": "window-1", "goal": "four", "steps": steps})
        flight = _Flight(list(plan.steps), time.monotonic(), plan.max_actions, plan.max_seconds)
        assert runner._later_steps(plan, flight, plan.steps[0]) == (
            (1, plan.steps[1]),
            (2, plan.steps[2]),
        )


async def test_collect_uses_documented_keep_and_drop_thresholds() -> None:
    decisions = AsyncMock()
    model = AsyncMock()
    decisions.snapshot.return_value = ({"revision": "1"}, model)
    decisions.ask_pilot.return_value = {
        "q1": {"type": "noul", "noul": 0.75},
        "q2": {"type": "noul", "noul": 0.25},
        "q3": {"type": "noul", "noul": 0.5},
        "q4": {"type": "noul", "noul": 0.24},
    }
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "collect",
            "steps": [{"intent": "Gather", "collect": {"keep": "fits", "screens": 1}}],
        }
    )
    kept, unsure = await _SystemOneDecider(decisions, _Authority(), "1", True).collect(
        plan,
        plan.steps[0],
        PilotScreen("one\ntwo\nthree\nfour\nfive"),
        cast(PilotCollect, plan.steps[0].collect),
    )
    assert kept == ("one",)
    assert unsure == ("three", "five")


async def test_collect_reuses_the_screen_a_scroll_batch_returned_and_dedupes_lines() -> None:
    class CollectTransport(_Transport):
        def __init__(self) -> None:
            super().__init__()
            self.screen = PilotScreen("alpha")
            self.scroll_screens = [PilotScreen("alpha\nbeta")]

        async def act(self, window: str, action: PilotAction) -> PilotActionResult:
            assert window == "window-1"
            self.acted.append(action)
            return PilotActionResult(True, self.scroll_screens.pop(0), ran=1)

    class CollectDecider(_Decider):
        def __init__(self) -> None:
            super().__init__()
            self.trees: list[str] = []

        async def collect(
            self, plan: PilotPlan, step: PilotStep, screen: PilotScreen, collect: PilotCollect
        ) -> tuple[tuple[str, ...], tuple[str, ...]]:
            self.trees.append(screen.tree)
            return tuple(screen.tree.splitlines()), ()

    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "collect",
            "steps": [{"intent": "Gather", "collect": {"keep": "fits", "screens": 2}}],
        }
    )
    transport = CollectTransport()
    decider = CollectDecider()
    result = await PilotRunner(_Authority(), transport, decider).run(plan)
    assert result["reason"] == "done"
    assert result["actions"] == 1
    assert result["collected"] == ["alpha", "beta"]
    assert transport.reads == 1
    assert decider.trees == ["alpha", "beta"]


class _ReplyPeer:
    def __init__(self, result: JobResult) -> None:
        self.result = result
        self.calls: list[tuple[str, object]] = []

    async def queue(
        self,
        space: UUID,
        user: UUID,
        connector: UUID,
        call: UUID,
        kind: str,
        request: object,
        **options: object,
    ) -> UUID:
        del space, user, connector, call, options
        self.calls.append((ConnectorBroker._wire_kind(kind, request), request))
        return uuid4()

    async def wait_result(
        self, space: UUID, user: UUID, job: UUID, *, timeout_seconds: float
    ) -> JobResult:
        del space, user, job
        self.timeout = timeout_seconds
        return self.result


async def test_only_explicit_unsupported_queue_allows_screen_fallback() -> None:
    context = PilotContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker-1", 1
    )
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "tap",
            "steps": [{"intent": "tap", "do": "tap", "on": "One", "routine": True}],
        }
    )
    actions = (_exact_action(plan.steps[0]),)
    screen = PreparedPilot(context, plan, PilotComputer(uuid4(), "Phone", "android", "Helper"))
    for reply in (
        JobResult({"error": "Unknown job kind."}, True, False),
        JobResult({"done": True}, False, False),
    ):
        peer = _ReplyPeer(reply)
        result = await _BrokerTransport(cast(ConnectorBroker, peer), screen).batch(
            "window-1", actions
        )
        assert result.known is (not reply.is_error)
        assert result.ambiguous is result.known
        assert result.ran == 0 and not result.done
        assert len(peer.calls) == 1
    browser = PreparedPilot(context, plan, PilotComputer(uuid4(), "Browser", "browser", "Helper"))
    peer = _ReplyPeer(JobResult({"done": True}, False, False))
    result = await _BrokerTransport(cast(ConnectorBroker, peer), browser).batch(
        "browser:7", actions
    )
    assert result.known is True and result.ambiguous is True
    error_peer = _ReplyPeer(JobResult({"error": "Old extension."}, True, False))
    failed = await _BrokerTransport(cast(ConnectorBroker, error_peer), browser).batch(
        "browser:7", actions
    )
    assert failed.known is True and not failed.done


async def test_a_disconnect_after_acting_reports_the_prefix_as_device_gone() -> None:
    class DisconnectTransport(_Transport):
        def __init__(self) -> None:
            super().__init__()
            self.acts = 0

        async def act(self, window: str, action: PilotAction) -> PilotActionResult:
            assert window == "window-1"
            self.acts += 1
            if self.acts == 2:
                raise OSError("The computer did not answer the pilot job.")
            self.acted.append(action)
            return PilotActionResult(True, self.screen, ran=1)

    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "three steps",
            "steps": [
                {"intent": "One", "expect": "Done one"},
                {"intent": "Two", "expect": "Done two"},
                {"intent": "Three", "expect": "Done three"},
            ],
        }
    )
    transport = DisconnectTransport()
    result = await PilotRunner(_Authority(), transport, _Decider()).run(plan)
    assert result["reason"] == "device_gone"
    assert result["stepsDone"] == 1
    assert result["actions"] == 1
    assert result["step"] == "s2"
    assert result["note"] == "The computer did not answer the pilot job."
    assert len(transport.acted) == 1


async def test_old_peer_single_action_uses_the_ordinary_screen_job_shape() -> None:
    context = PilotContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker-1", 1
    )
    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "tap",
            "steps": [{"intent": "tap", "do": "tap", "on": "One", "routine": True}],
        }
    )
    prepared = PreparedPilot(context, plan, PilotComputer(uuid4(), "Phone", "android", "Helper"))
    peer = _ReplyPeer(JobResult({"done": True}, False, False))
    action = _exact_action(plan.steps[0])
    result = await _BrokerTransport(cast(ConnectorBroker, peer), prepared).single(
        "window-1", action
    )
    assert result.done and result.known
    [(kind, payload)] = peer.calls
    assert kind == "screen_click"
    assert isinstance(payload, dict)
    assert "steps" not in payload and payload["window"] == "window-1"
    assert payload["on"] == "One"


@pytest.mark.parametrize(("label", "element"), [("e12", "e12"), ("- [3]", "3"), ("[e19]", "e19")])
def test_peer_tree_targets_are_visible_to_planning_and_rules(label: str, element: str) -> None:
    plan = PilotPlan.read(
        {
            "window": "7",
            "goal": "Inspect",
            "steps": [{"intent": "Select reply", "expect": "Editor appears"}],
        }
    )
    screen = PilotScreen(f'{label} Button "Reply" at 10,20')
    assert _tree_names_candidate(screen)
    step = plan.steps[0]
    candidate = _candidates(screen, step, frozenset({"local.click"}))["tap_0"]
    assert candidate.step["element"] == element
    ahead = _ahead_action(candidate, step, screen)
    assert ahead and ahead.step["on"] == "Reply"
    context = PilotContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker", 1
    )
    prepared = PreparedPilot(context, plan, PilotComputer(uuid4(), "Browser", "browser", "Bot"))
    args = _browser_rule_arguments(prepared, candidate.tool, candidate.step)
    assert args["element"] == element and args["action"] == "click" and args["tab"] == 7


async def test_browser_sight_cannot_focus_then_type_without_an_element() -> None:
    plan = PilotPlan.read(
        {
            "window": "7",
            "goal": "Fill",
            "steps": [{"intent": "Type name", "expect": "Name appears", "inputs": {"name": "Ada"}}],
        }
    )
    decisions = AsyncMock()
    decisions.snapshot.return_value = ({"revision": "1"}, AsyncMock())
    decisions.ask_pilot.return_value = _sight_answer(selected="type")
    authority = _Authority()
    decider = _SystemOneDecider(decisions, authority, "1", True, browser=True)
    screen = PilotScreen("", picture=b"picture", width=100, height=100)
    assert (
        await decider.choose(plan, plan.steps[0], screen, frozenset({"local.type", "local.click"}))
        is None
    )


async def test_browser_paused_error_preserves_prefix_and_queue_deadline() -> None:
    context = PilotContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker", 1
    )
    plan = PilotPlan.read(
        {
            "window": "7",
            "goal": "Move",
            "steps": [
                {"intent": "First", "do": "tap", "on": "One", "routine": True},
                {"intent": "Second", "do": "tap", "on": "Two", "routine": True},
            ],
        }
    )
    prepared = PreparedPilot(context, plan, PilotComputer(uuid4(), "Browser", "browser", "Bot"))
    peer = _ReplyPeer(JobResult({"ran": 1, "stop": "refused", "reason": "paused"}, True, False))
    result = await PilotRunner(
        _Authority(), _BrokerTransport(cast(ConnectorBroker, peer), prepared), _Decider()
    ).run(plan)
    assert result["reason"] == "person_took_over" and result["stepsDone"] == 1
    assert result["screen"] is None
    assert len(peer.calls) == 1 and peer.timeout > 90


async def test_tree_only_adaptive_step_survives_screenshot_denial() -> None:
    class TreeAuthority(_Authority):
        async def check(self, tool: str, arguments: Mapping[str, object]) -> PilotPermission:
            if tool == "local.look" and not arguments.get("treeOnly"):
                return "refuse"
            return "allow"

    plan = PilotPlan.read(
        {
            "window": "window-1",
            "goal": "Inspect",
            "steps": [{"intent": "Select reply", "expect": "Editor appears"}],
        }
    )
    transport = _Transport()
    result = await PilotRunner(TreeAuthority(), transport, _Decider()).run(plan)
    assert result["reason"] == "done"
    assert len(transport.acted) == 1
