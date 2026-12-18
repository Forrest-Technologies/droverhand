from collections.abc import Mapping
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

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
    _authority_effect,
    _BrokerTransport,
    _candidates,
    _exact_action,
    _SystemOneDecider,
)
from drover.connectors.pilot_plan import PilotCollect, PilotPlan, PilotPlanError, PilotStep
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
        self.screen = PilotScreen("[button-1] Continue\n[field-1] Name")

    async def read(self, window: str) -> PilotScreen:
        assert window == "window-1"
        return self.screen

    async def act(self, window: str, action: PilotAction) -> PilotActionResult:
        assert window == "window-1"
        self.acted.append(action)
        return PilotActionResult(True, self.screen, ran=1)

    async def batch(self, window: str, actions: tuple[PilotAction, ...]) -> PilotActionResult:
        assert window == "window-1"
        self.acted.extend(actions)
        return PilotActionResult(True, self.screen, ran=len(actions))


class _Decider:
    def __init__(
        self, *, reviewed: bool = True, completed: bool = True, watching: bool = True
    ) -> None:
        self.reviewed = reviewed
        self.completed = completed
        self.watching = watching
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

    async def watch(
        self, plan: PilotPlan, step: PilotStep, screen: PilotScreen, actions: int
    ) -> bool:
        del plan, step, screen, actions
        return self.watching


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
            "goal": "four moves",
            "steps": [
                {"intent": str(index), "do": "tap", "on": str(index), "routine": True}
                for index in range(4)
            ],
        }
    )
    stopped = await PilotRunner(_Authority(), _Transport(), _Decider(watching=False)).run(watched)
    assert stopped["reason"] == "needs_planner"
    assert stopped["actions"] == 4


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
