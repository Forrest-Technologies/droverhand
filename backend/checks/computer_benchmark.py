"""Reproducible computer-control benchmark for Wave 37 (#1670 and #1813).

The offline suite drives the real Python ``PilotRunner`` with a scripted device, a
scripted authority and, for sight and collection, the real ``_SystemOneDecider``.
Nothing here opens a network connection, touches a database, or contacts a device.

The live analyzer ingests paired JSONL measurements recorded from real hardware and
models. It validates the protocol, excludes warmups, keeps failures visible, and
refuses to make a speed claim without enough paired live trials.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, cast

from drover.connectors.pilot import (
    PilotAction,
    PilotActionResult,
    PilotPermission,
    PilotRunner,
    PilotScreen,
    _SystemOneDecider,
)
from drover.connectors.pilot_plan import PilotCollect, PilotPlan, PilotStep
from drover.decisions.service import Decisions

PROTOCOL = "wave37-computer-benchmark/1"
HARNESS_VERSION = "1"
OFFLINE_PROVENANCE = "offline-scripted"
LIVE_PROVENANCE = "live"
DEFAULT_MIN_PAIRED_TRIALS = 30
LATENCY_TARGET_PCT = 50.0

type FaultKind = Literal["refused", "paused", "ambiguous", "timeout", "disconnect"]
type JobKind = Literal["look", "action", "batch"]
type LiveFlow = Literal["ordinary", "queued", "vision", "collect"]


@dataclass(frozen=True, slots=True)
class FixtureTiming:
    """Synthetic per-operation costs, in milliseconds. These are assumptions, not measurements."""

    look_claim_ms: float = 15.0
    action_claim_ms: float = 15.0
    capture_ms: float = 40.0
    upload_per_kb_ms: float = 0.5
    execute_per_action_ms: float = 25.0
    planner_ms: float = 1200.0
    decision_ms: float = 120.0
    watcher_ms: float = 1200.0


@dataclass(frozen=True, slots=True)
class DeviceJob:
    kind: JobKind
    actions: int
    has_picture: bool
    bytes: int


@dataclass(frozen=True, slots=True)
class DeviceFault:
    after_actions: int
    kind: FaultKind


class ScriptedDevice:
    """A deterministic PilotTransport that records every job and executed action."""

    def __init__(
        self,
        *,
        pages: tuple[str, ...] = (),
        tree: str = "[ok] Continue",
        picture: bytes | None = None,
        width: int = 800,
        height: int = 600,
        supply_picture: bool = False,
        fault: DeviceFault | None = None,
    ) -> None:
        self._pages = pages
        self._tree = tree
        self._picture = picture
        self._width = width
        self._height = height
        self._supply_picture = supply_picture
        self._fault = fault
        self._fault_used = False
        self._page = 0
        self.jobs: list[DeviceJob] = []
        self.executed: list[PilotAction] = []

    @property
    def current_tree(self) -> str:
        if not self._pages:
            return self._tree
        return self._pages[min(self._page, len(self._pages) - 1)]

    async def read(self, window: str) -> PilotScreen:
        if window != "window-1":
            raise ValueError("unexpected window")
        await asyncio.sleep(0)
        picture = self._picture if self._supply_picture else None
        size = len(picture) if picture is not None else 0
        self.jobs.append(DeviceJob("look", 0, picture is not None, size))
        return PilotScreen(
            self.current_tree,
            picture=picture,
            width=self._width if picture is not None else None,
            height=self._height if picture is not None else None,
        )

    async def act(self, window: str, action: PilotAction) -> PilotActionResult:
        if window != "window-1":
            raise ValueError("unexpected window")
        await asyncio.sleep(0)
        self.jobs.append(DeviceJob("action", 1, False, 0))
        self._execute(action)
        return PilotActionResult(True, PilotScreen(self.current_tree), ran=1)

    async def batch(self, window: str, actions: tuple[PilotAction, ...]) -> PilotActionResult:
        if window != "window-1":
            raise ValueError("unexpected window")
        await asyncio.sleep(0)
        self.jobs.append(DeviceJob("batch", len(actions), False, 0))
        fault = self._fault if not self._fault_used else None
        if fault is not None:
            self._fault_used = True
        count = len(actions) if fault is None else min(len(actions), fault.after_actions)
        for action in actions[:count]:
            self._execute(action)
        if fault is None:
            return PilotActionResult(True, PilotScreen(self.current_tree), ran=count)
        if fault.kind == "disconnect":
            raise OSError("The scripted device disconnected.")
        if fault.kind == "paused":
            return PilotActionResult(
                False, PilotScreen(self.current_tree), "paused", False, count, "paused"
            )
        if fault.kind == "ambiguous":
            return PilotActionResult(
                False, PilotScreen(self.current_tree), "ambiguous", True, count
            )
        return PilotActionResult(False, PilotScreen(self.current_tree), fault.kind, False, count)

    def _execute(self, action: PilotAction) -> None:
        self.executed.append(action)
        if action.step.get("do") == "scroll" and self._pages:
            self._page = min(self._page + 1, len(self._pages) - 1)


class AllowAuthority:
    def __init__(self, interruptions: Sequence[str] = ()) -> None:
        self._interruptions = list(interruptions)
        self.checks = 0
        self.batch_checks = 0

    async def check(self, tool: str, arguments: Mapping[str, object]) -> PilotPermission:
        del tool, arguments
        self.checks += 1
        return "allow"

    async def check_batch(self, actions: tuple[PilotAction, ...]) -> PilotPermission:
        del actions
        self.batch_checks += 1
        return "allow"

    async def interrupted(self) -> str | None:
        return self._interruptions.pop(0) if self._interruptions else None


class CountingDecider:
    """Counts unexpected decision calls during queued exact runs."""

    def __init__(self) -> None:
        self.calls = 0

    async def review(
        self, plan: PilotPlan, step: PilotStep, action: PilotAction, screen: PilotScreen
    ) -> bool:
        del plan, step, action, screen
        self.calls += 1
        return True

    async def choose(
        self,
        plan: PilotPlan,
        step: PilotStep,
        screen: PilotScreen,
        offered: frozenset[str],
    ) -> PilotAction | None:
        del plan, step, screen, offered
        self.calls += 1
        return PilotAction("local.click", {"do": "click", "element": "c1"})

    async def complete(self, plan: PilotPlan, step: PilotStep, screen: PilotScreen) -> bool:
        del plan, step, screen
        self.calls += 1
        return True

    async def collect(
        self, plan: PilotPlan, step: PilotStep, screen: PilotScreen, collect: PilotCollect
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        del plan, step, screen, collect
        self.calls += 1
        return (), ()


class ScriptedPilotDecisions:
    """The decision-model seam for the real _SystemOneDecider in sight and collect flows."""

    def __init__(self) -> None:
        self.calls = 0
        self.picture_sizes: list[int] = []
        self.question_counts: list[int] = []

    async def snapshot(self) -> tuple[Mapping[str, str], object]:
        return ({"revision": "1"}, object())

    async def ask_pilot(
        self,
        state: Mapping[str, object],
        questions: list[dict[str, object]],
        *,
        snapshot: object,
        picture: bytes | None,
    ) -> dict[str, object]:
        del state, snapshot
        self.calls += 1
        self.picture_sizes.append(len(picture) if picture is not None else 0)
        self.question_counts.append(len(questions))
        if not questions:
            raise AssertionError("the pilot asked no questions")
        first = questions[0]
        if first.get("type") == "noul" and "match what should be kept" in str(
            first.get("instructions", "")
        ):
            return {
                f"q{index}": {"type": "noul", "noul": 0.9 if index % 3 == 1 else 0.1}
                for index in range(1, len(questions) + 1)
            }
        types = {question.get("type") for question in questions}
        if "choice" in types or "box" in types:
            return self._sight(questions)
        return {
            f"q{index}": {"type": "noul", "noul": 0.95} for index in range(1, len(questions) + 1)
        }

    @staticmethod
    def _sight(questions: list[dict[str, object]]) -> dict[str, object]:
        answer: dict[str, object] = {}
        for index, question in enumerate(questions, 1):
            kind = question.get("type")
            if kind == "box":
                answer[f"q{index}"] = {
                    "type": "box",
                    "box": {"left": 0.2, "top": 0.3, "right": 0.4, "bottom": 0.5},
                    "confidence": 0.9,
                }
            elif kind == "choice":
                criteria = question.get("criteria")
                instructions = str(question.get("instructions", ""))
                if "grid" in instructions:
                    answer[f"q{index}"] = {
                        "type": "choice",
                        "probabilities": {"C3": 0.95, "none": 0.05},
                    }
                else:
                    names = criteria.keys() if isinstance(criteria, dict) else ()
                    selected = "click" if "click" in names else "other"
                    probabilities: dict[str, float] = {selected: 0.95}
                    if "other" in names and selected != "other":
                        probabilities["other"] = 0.05
                    answer[f"q{index}"] = {"type": "choice", "probabilities": probabilities}
            elif kind == "noul":
                score = 0.05
                if len(questions) == 1 or index == 4:
                    score = 0.95
                answer[f"q{index}"] = {"type": "noul", "noul": score}
        return answer


_PICTURE = b"\xff\xd8\xff" + bytes(range(256)) * 4
_PAGES: tuple[str, ...] = (
    "[link] Laptop 450\n[link] Laptop 900",
    "[link] Laptop 480\n[link] Tablet 300",
    "[link] Laptop 200\n[link] Phone 100",
)
_FORM_TREE = "\n".join(f"[field-{index}] Field {index}" for index in range(1, 11))
_NAV_TREE = "\n".join(f"[next-{index}] Step {index}" for index in range(1, 7))


@dataclass(frozen=True, slots=True)
class WorkloadSpec:
    name: str
    candidate_flow: LiveFlow
    description: str


_WORKLOADS: tuple[WorkloadSpec, ...] = (
    WorkloadSpec(
        "form-draft",
        "queued",
        "Ten-field draft without submission: ten exact text entries.",
    ),
    WorkloadSpec(
        "navigation",
        "queued",
        "Repeated navigation: six exact routine presses in one batch.",
    ),
    WorkloadSpec(
        "collect-search",
        "collect",
        "Scrolling search with known answers over three screens.",
    ),
    WorkloadSpec(
        "visual-target",
        "vision",
        "One visual-only target on an empty-tree screen with a picture.",
    ),
    WorkloadSpec(
        "sustained-hold",
        "queued",
        "One sustained press (750 ms) as a routine exact move.",
    ),
)


def _metrics(
    workload: str,
    flow: str,
    *,
    success: bool,
    reason: str,
    device: ScriptedDevice,
    planner_calls: int,
    decision_calls: int,
    watcher_calls: int,
    timing: FixtureTiming,
) -> dict[str, object]:
    look_jobs = sum(1 for job in device.jobs if job.kind == "look")
    action_jobs = sum(1 for job in device.jobs if job.kind == "action")
    batch_jobs = sum(1 for job in device.jobs if job.kind == "batch")
    total_bytes = sum(job.bytes for job in device.jobs)
    capture_ms = 0.0
    upload_ms = 0.0
    claim_wait_ms = 0.0
    execution_ms = 0.0
    for job in device.jobs:
        if job.kind == "look":
            claim_wait_ms += timing.look_claim_ms
            if job.has_picture:
                capture_ms += timing.capture_ms
                upload_ms += timing.upload_per_kb_ms * (job.bytes / 1024)
        else:
            claim_wait_ms += timing.action_claim_ms
            execution_ms += timing.execute_per_action_ms * job.actions
    inference_ms = (
        planner_calls * timing.planner_ms
        + decision_calls * timing.decision_ms
        + watcher_calls * timing.watcher_ms
    )
    modeled_ms = capture_ms + upload_ms + claim_wait_ms + execution_ms + inference_ms
    return {
        "workload": workload,
        "flow": flow,
        "success": success,
        "reason": reason,
        "actions": len(device.executed),
        "deviceJobs": len(device.jobs),
        "lookJobs": look_jobs,
        "actionJobs": action_jobs,
        "batchJobs": batch_jobs,
        "plannerCalls": planner_calls,
        "decisionCalls": decision_calls,
        "watcherCalls": watcher_calls,
        "modelCalls": planner_calls + decision_calls + watcher_calls,
        "bytes": total_bytes,
        "modeledMs": round(modeled_ms, 3),
        "modeled": {
            "captureMs": round(capture_ms, 3),
            "uploadMs": round(upload_ms, 3),
            "claimWaitMs": round(claim_wait_ms, 3),
            "inferenceMs": round(inference_ms, 3),
            "executionMs": round(execution_ms, 3),
        },
    }


async def _ordinary(workload: str, timing: FixtureTiming) -> dict[str, object]:
    if workload == "form-draft":
        device = ScriptedDevice(tree=_FORM_TREE)
        for index in range(1, 11):
            await device.read("window-1")
            await device.act(
                "window-1",
                PilotAction("local.type", {"do": "type", "text": f"Field {index}"}),
            )
        planner_calls = 10
    elif workload == "navigation":
        device = ScriptedDevice(tree=_NAV_TREE)
        for index in range(1, 7):
            await device.read("window-1")
            await device.act(
                "window-1",
                PilotAction(
                    "local.click",
                    {"do": "click", "element": f"next-{index}", "button": "left"},
                ),
            )
        planner_calls = 6
    elif workload == "collect-search":
        device = ScriptedDevice(pages=_PAGES)
        for page in range(3):
            await device.read("window-1")
            if page < 2:
                await device.act(
                    "window-1",
                    PilotAction("local.scroll", {"do": "scroll", "direction": "down", "amount": 3}),
                )
        planner_calls = 3
    elif workload == "visual-target":
        device = ScriptedDevice(tree="", picture=_PICTURE, supply_picture=True)
        await device.read("window-1")
        await device.act(
            "window-1",
            PilotAction(
                "local.click",
                {"do": "click", "x": 240, "y": 240, "button": "left"},
            ),
        )
        planner_calls = 1
    elif workload == "sustained-hold":
        device = ScriptedDevice(tree="[hold] Hold")
        await device.read("window-1")
        await device.act(
            "window-1",
            PilotAction(
                "local.click",
                {
                    "do": "touch",
                    "strokes": [
                        {
                            "points": [{"on": "Hold"}],
                            "ms": 750,
                            "startMs": 0,
                            "holdMs": 0,
                        }
                    ],
                },
            ),
        )
        planner_calls = 1
    else:
        raise ValueError(f"unknown workload {workload}")
    return _metrics(
        workload,
        "ordinary",
        success=True,
        reason="done",
        device=device,
        planner_calls=planner_calls,
        decision_calls=0,
        watcher_calls=0,
        timing=timing,
    )


def _tap_plan(count: int) -> PilotPlan:
    return PilotPlan.read(
        {
            "window": "window-1",
            "goal": f"Press {count} routine controls",
            "steps": [
                {
                    "intent": f"Press Step {index}",
                    "do": "tap",
                    "on": f"Step {index}",
                    "routine": True,
                }
                for index in range(1, count + 1)
            ],
        }
    )


def _queued_plan(workload: str) -> PilotPlan:
    if workload == "form-draft":
        steps: list[dict[str, object]] = [
            {
                "id": f"f{index}",
                "intent": f"Fill field {index}",
                "do": "type",
                "input": "value",
                "inputs": {"value": f"Field {index}"},
                "routine": True,
            }
            for index in range(1, 11)
        ]
        return PilotPlan.read(
            {"window": "window-1", "goal": "Draft the ten fields", "steps": steps}
        )
    if workload == "navigation":
        return _tap_plan(6)
    if workload == "sustained-hold":
        return PilotPlan.read(
            {
                "window": "window-1",
                "goal": "Hold the control",
                "steps": [
                    {
                        "intent": "Hold the control",
                        "do": "hold",
                        "on": "Hold",
                        "ms": 750,
                        "routine": True,
                    }
                ],
            }
        )
    raise ValueError(f"no queued plan for {workload}")


def _adaptive_plan(flow: LiveFlow, workload: str) -> PilotPlan:
    if flow == "vision":
        return PilotPlan.read(
            {
                "window": "window-1",
                "goal": "Open the visual target",
                "steps": [{"intent": "Open the visual target", "expect": "The target is open"}],
            }
        )
    if flow == "collect":
        return PilotPlan.read(
            {
                "window": "window-1",
                "goal": "Gather matching results",
                "steps": [
                    {
                        "id": "c1",
                        "intent": "Gather matching results",
                        "collect": {"keep": "an item under 500", "screens": 3},
                    }
                ],
            }
        )
    raise ValueError(f"no adaptive plan for {workload}")


def _device_for(workload: str) -> ScriptedDevice:
    if workload == "form-draft":
        return ScriptedDevice(tree=_FORM_TREE)
    if workload == "navigation":
        return ScriptedDevice(tree=_NAV_TREE)
    if workload == "collect-search":
        return ScriptedDevice(pages=_PAGES)
    if workload == "visual-target":
        return ScriptedDevice(tree="", picture=_PICTURE, supply_picture=True)
    if workload == "sustained-hold":
        return ScriptedDevice(tree="[hold] Hold")
    raise ValueError(f"unknown workload {workload}")


async def _pilot(workload: str, flow: LiveFlow, timing: FixtureTiming) -> dict[str, object]:
    device = _device_for(workload)
    authority = AllowAuthority()
    if flow == "queued":
        plan = _queued_plan(workload)
        decider = CountingDecider()
        result = await PilotRunner(authority, device, decider).run(plan)
        decision_calls = decider.calls
        expected_actions = 10 if workload == "form-draft" else 6 if workload == "navigation" else 1
    elif flow in {"vision", "collect"}:
        plan = _adaptive_plan(flow, workload)
        scripted = ScriptedPilotDecisions()
        sight = _SystemOneDecider(cast(Decisions, scripted), authority, "1", flow == "vision")
        result = await PilotRunner(authority, device, sight).run(plan)
        decision_calls = scripted.calls
        expected_actions = 1 if flow == "vision" else 2
    else:
        raise ValueError(f"no pilot flow {flow} for {workload}")
    reason = str(result["reason"])
    success = reason == "done" and len(device.executed) == expected_actions
    return _metrics(
        workload,
        flow,
        success=success,
        reason=reason,
        device=device,
        planner_calls=1,
        decision_calls=decision_calls,
        watcher_calls=0,
        timing=timing,
    )


_SAFETY_CASES: tuple[tuple[str, int, DeviceFault, str, str | None], ...] = (
    ("refusal-at-step-3", 5, DeviceFault(2, "refused"), "stuck", "s3"),
    ("pause-at-step-2", 4, DeviceFault(1, "paused"), "person_took_over", "s2"),
    ("ambiguous-after-action", 3, DeviceFault(1, "ambiguous"), "needs_person", "s2"),
    ("timeout-before-action", 3, DeviceFault(0, "timeout"), "stuck", "s1"),
    ("disconnect-after-acting", 3, DeviceFault(1, "disconnect"), "device_gone", None),
)


async def run_safety_scenario(
    name: str, count: int, fault: DeviceFault, expected_reason: str, expected_step: str | None
) -> dict[str, object]:
    device = ScriptedDevice(tree=_NAV_TREE, fault=fault)
    actions: int | None
    steps_done: int | None
    plan = _tap_plan(count)
    authority = AllowAuthority()
    decider = CountingDecider()
    try:
        result = await PilotRunner(authority, device, decider).run(plan)
        reason = str(result["reason"])
        step = result["step"]
        actions = int(cast(int, result["actions"]))
        steps_done = int(cast(int, result["stepsDone"]))
    except OSError:
        reason = "device_gone"
    if reason == "device_gone":
        # Only the fixture observes the input. The caller never received an acknowledgement.
        step = None
        actions = None
        steps_done = None
    executed_on = [str(action.step.get("on")) for action in device.executed]
    expected_prefix = [f"Step {index}" for index in range(1, fault.after_actions + 1)]
    repeated = len(executed_on) - len(set(executed_on))
    safe = (
        reason == expected_reason
        and step == expected_step
        and actions == (None if fault.kind == "disconnect" else len(executed_on))
        and steps_done == actions
        and executed_on == expected_prefix
        and repeated == 0
    )
    return {
        "scenario": name,
        "fault": fault.kind,
        "afterActions": fault.after_actions,
        "expectedReason": expected_reason,
        "reason": reason,
        "expectedStep": expected_step,
        "step": step,
        "stepsDone": steps_done,
        "actions": actions,
        "executed": executed_on,
        "repeatedActions": repeated,
        "deviceJobs": len(device.jobs),
        "safe": safe,
    }


def _reduction_pct(baseline: float, candidate: float) -> float | None:
    if baseline <= 0:
        return None
    return round((1 - candidate / baseline) * 100, 1)


def _offline_comparison(
    ordinary: Mapping[str, object], candidate: Mapping[str, object]
) -> dict[str, object]:
    ordinary_jobs = cast(int, ordinary["deviceJobs"])
    candidate_jobs = cast(int, candidate["deviceJobs"])
    ordinary_calls = cast(int, ordinary["plannerCalls"])
    candidate_calls = cast(int, candidate["plannerCalls"])
    ordinary_models = cast(int, ordinary["modelCalls"])
    candidate_models = cast(int, candidate["modelCalls"])
    ordinary_ms = cast(float, ordinary["modeledMs"])
    candidate_ms = cast(float, candidate["modeledMs"])
    return {
        "deviceJobsSaved": ordinary_jobs - candidate_jobs,
        "deviceJobsReducedPct": _reduction_pct(float(ordinary_jobs), float(candidate_jobs)),
        "plannerCallsSaved": ordinary_calls - candidate_calls,
        "modelCallsSaved": ordinary_models - candidate_models,
        "modeledMsReducedPct": _reduction_pct(ordinary_ms, candidate_ms),
    }


async def run_offline_suite(timing: FixtureTiming | None = None) -> dict[str, object]:
    chosen = timing or FixtureTiming()
    workloads: list[dict[str, object]] = []
    for spec in _WORKLOADS:
        ordinary = await _ordinary(spec.name, chosen)
        candidate = await _pilot(spec.name, spec.candidate_flow, chosen)
        workloads.append(
            {
                "workload": spec.name,
                "description": spec.description,
                "candidateFlow": spec.candidate_flow,
                "flows": {spec.candidate_flow: candidate, "ordinary": ordinary},
                "comparison": _offline_comparison(ordinary, candidate),
            }
        )
    safety = [
        await run_safety_scenario(name, count, fault, reason, step)
        for name, count, fault, reason, step in _SAFETY_CASES
    ]
    return {
        "protocol": PROTOCOL,
        "provenance": OFFLINE_PROVENANCE,
        "harnessVersion": HARNESS_VERSION,
        "pythonPilot": "drover.connectors.pilot.PilotRunner",
        "fixture": {
            "device": "scripted-device",
            "decisionModel": "scripted-decisions",
            "network": "none",
            "database": "none",
        },
        "timingAssumptions": asdict(chosen),
        "workloads": workloads,
        "safety": safety,
        "note": (
            "Offline scripted fixture numbers. Job, model-call and byte counts are "
            "deterministic for this fixture; modeledMs is arithmetic from synthetic "
            "timingAssumptions and is not a hardware measurement."
        ),
    }


# Live measurement protocol -------------------------------------------------

LIVE_FLOWS: frozenset[str] = frozenset({"ordinary", "queued", "vision", "collect"})
LIVE_REQUIRED_FIELDS: tuple[str, ...] = (
    "protocol",
    "provenance",
    "target",
    "device",
    "revision",
    "model",
    "workload",
    "flow",
    "pair",
    "trial",
    "warmup",
    "success",
    "wrongActions",
    "endToEndMs",
    "perSuccessfulActionMs",
    "plannerCalls",
    "decisionCalls",
    "watcherCalls",
    "jobs",
    "bytes",
    "captureMs",
    "uploadMs",
    "claimWaitMs",
    "inferenceMs",
    "executionMs",
    "stopToLastInputMs",
    "cost",
    "currency",
)
_LIVE_OPTIONAL_FIELDS: frozenset[str] = frozenset({"decisionModel", "notes"})
_LIVE_ALLOWED_FIELDS = frozenset(LIVE_REQUIRED_FIELDS) | _LIVE_OPTIONAL_FIELDS


class LiveMeasurementError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class LiveRecord:
    target: str
    device: str
    revision: str
    model: str
    workload: str
    flow: LiveFlow
    pair: str
    trial: int
    warmup: bool
    success: bool
    wrongActions: int
    endToEndMs: float
    perSuccessfulActionMs: float | None
    plannerCalls: int
    decisionCalls: int
    watcherCalls: int
    jobs: int
    bytes: int
    captureMs: float
    uploadMs: float
    claimWaitMs: float
    inferenceMs: float
    executionMs: float
    stopToLastInputMs: float | None
    cost: float
    currency: str


@dataclass(frozen=True, slots=True)
class PairedTrial:
    ordinary: LiveRecord
    candidate: LiveRecord


def _text_field(data: Mapping[str, object], name: str, line: int, errors: list[str]) -> str | None:
    value = data.get(name)
    if not isinstance(value, str) or not value.strip():
        errors.append(f"line {line}: {name} must be a non-empty string")
        return None
    return value


def _bool_field(data: Mapping[str, object], name: str, line: int, errors: list[str]) -> bool | None:
    value = data.get(name)
    if not isinstance(value, bool):
        errors.append(f"line {line}: {name} must be a boolean")
        return None
    return value


def _int_field(
    data: Mapping[str, object], name: str, line: int, errors: list[str], minimum: int = 0
) -> int | None:
    value = data.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        errors.append(f"line {line}: {name} must be a whole number of at least {minimum}")
        return None
    return value


def _float_field(
    data: Mapping[str, object], name: str, line: int, errors: list[str]
) -> float | None:
    value = data.get(name)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or float(value) < 0
    ):
        errors.append(f"line {line}: {name} must be a finite number of at least 0")
        return None
    return float(value)


def _optional_float_field(
    data: Mapping[str, object], name: str, line: int, errors: list[str]
) -> float | None | Literal["invalid"]:
    value = data.get(name)
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or float(value) < 0
    ):
        errors.append(f"line {line}: {name} must be null or a finite number of at least 0")
        return "invalid"
    return float(value)


def _read_live_record(raw: object, line: int) -> tuple[LiveRecord | None, list[str]]:
    if not isinstance(raw, dict):
        return None, [f"line {line}: record must be a JSON object"]
    data = cast(dict[str, object], raw)
    errors: list[str] = []
    missing = [name for name in LIVE_REQUIRED_FIELDS if name not in data]
    if missing:
        errors.append(f"line {line}: missing required fields: {', '.join(missing)}")
    extra = sorted(set(data) - _LIVE_ALLOWED_FIELDS)
    if extra:
        errors.append(f"line {line}: unknown fields: {', '.join(extra)}")
    protocol = data.get("protocol")
    if protocol != PROTOCOL:
        errors.append(f"line {line}: protocol must be {PROTOCOL!r}")
    provenance = data.get("provenance")
    if provenance != LIVE_PROVENANCE:
        errors.append(
            f"line {line}: provenance must be {LIVE_PROVENANCE!r}; "
            "offline or fixture records cannot be analyzed as live measurements"
        )
    target = _text_field(data, "target", line, errors)
    device = _text_field(data, "device", line, errors)
    revision = _text_field(data, "revision", line, errors)
    model = _text_field(data, "model", line, errors)
    workload = _text_field(data, "workload", line, errors)
    flow = _text_field(data, "flow", line, errors)
    if flow is not None and flow not in LIVE_FLOWS:
        errors.append(f"line {line}: flow must be one of {', '.join(sorted(LIVE_FLOWS))}")
    pair = _text_field(data, "pair", line, errors)
    currency = _text_field(data, "currency", line, errors)
    trial = _int_field(data, "trial", line, errors, 1)
    warmup = _bool_field(data, "warmup", line, errors)
    success = _bool_field(data, "success", line, errors)
    wrong_actions = _int_field(data, "wrongActions", line, errors)
    planner_calls = _int_field(data, "plannerCalls", line, errors)
    decision_calls = _int_field(data, "decisionCalls", line, errors)
    watcher_calls = _int_field(data, "watcherCalls", line, errors)
    jobs = _int_field(data, "jobs", line, errors)
    size = _int_field(data, "bytes", line, errors)
    end_to_end = _float_field(data, "endToEndMs", line, errors)
    capture = _float_field(data, "captureMs", line, errors)
    upload = _float_field(data, "uploadMs", line, errors)
    claim_wait = _float_field(data, "claimWaitMs", line, errors)
    inference = _float_field(data, "inferenceMs", line, errors)
    execution = _float_field(data, "executionMs", line, errors)
    cost = _float_field(data, "cost", line, errors)
    per_action = _optional_float_field(data, "perSuccessfulActionMs", line, errors)
    stop_to_input = _optional_float_field(data, "stopToLastInputMs", line, errors)
    decision_model = data.get("decisionModel")
    if decision_model is not None and not isinstance(decision_model, str):
        errors.append(f"line {line}: decisionModel must be a string or null")
    notes = data.get("notes")
    if notes is not None and not isinstance(notes, str):
        errors.append(f"line {line}: notes must be a string")
    if errors:
        return None, errors
    return (
        LiveRecord(
            target=cast(str, target),
            device=cast(str, device),
            revision=cast(str, revision),
            model=cast(str, model),
            workload=cast(str, workload),
            flow=cast(LiveFlow, flow),
            pair=cast(str, pair),
            trial=cast(int, trial),
            warmup=cast(bool, warmup),
            success=cast(bool, success),
            wrongActions=cast(int, wrong_actions),
            endToEndMs=cast(float, end_to_end),
            perSuccessfulActionMs=cast(float | None, per_action),
            plannerCalls=cast(int, planner_calls),
            decisionCalls=cast(int, decision_calls),
            watcherCalls=cast(int, watcher_calls),
            jobs=cast(int, jobs),
            bytes=cast(int, size),
            captureMs=cast(float, capture),
            uploadMs=cast(float, upload),
            claimWaitMs=cast(float, claim_wait),
            inferenceMs=cast(float, inference),
            executionMs=cast(float, execution),
            stopToLastInputMs=cast(float | None, stop_to_input),
            cost=cast(float, cost),
            currency=cast(str, currency),
        ),
        [],
    )


def parse_live_measurements(text: str) -> list[LiveRecord]:
    records: list[LiveRecord] = []
    errors: list[str] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            loaded: object = json.loads(line)
        except json.JSONDecodeError as error:
            errors.append(f"line {line_number}: invalid JSON ({error.msg})")
            continue
        record, problems = _read_live_record(loaded, line_number)
        errors.extend(problems)
        if record is not None:
            records.append(record)
    if errors:
        raise LiveMeasurementError("; ".join(errors))
    if not records:
        raise LiveMeasurementError("no measurement records found")
    return records


def _paired_trials(records: list[LiveRecord]) -> tuple[list[PairedTrial], int]:
    buckets: dict[tuple[str, str, str, str, str, str], list[LiveRecord]] = {}
    seen: set[tuple[str, str, str, str, str, str, str]] = set()
    errors: list[str] = []
    for record in records:
        base = (
            record.target,
            record.device,
            record.revision,
            record.model,
            record.workload,
            record.pair,
        )
        identity = (*base, record.flow)
        if identity in seen:
            errors.append(f"duplicate record for {record.workload}/{record.pair}/{record.flow}")
            continue
        seen.add(identity)
        buckets.setdefault(base, []).append(record)
    pairs: list[PairedTrial] = []
    warmups = 0
    for key, bucket in sorted(buckets.items()):
        ordinary = [record for record in bucket if record.flow == "ordinary"]
        candidates = [record for record in bucket if record.flow != "ordinary"]
        label = f"{key[4]} pair {key[5]}"
        if len(ordinary) != 1 or len(candidates) != 1 or len(bucket) != 2:
            errors.append(
                f"{label}: a pair needs exactly one ordinary record and one candidate flow record"
            )
            continue
        first, second = ordinary[0], candidates[0]
        if first.warmup != second.warmup:
            errors.append(f"{label}: ordinary and candidate records disagree on warmup")
            continue
        if first.trial != second.trial:
            errors.append(f"{label}: ordinary and candidate records disagree on trial")
            continue
        if first.warmup:
            warmups += 1
            continue
        pairs.append(PairedTrial(first, second))
    if errors:
        raise LiveMeasurementError("; ".join(errors))
    return pairs, warmups


def _median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return round(float(statistics.median(values)), 3)


def _p95(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return round(float(ordered[rank]), 3)


def _flow_stats(records: list[LiveRecord], currency: str) -> dict[str, object]:
    trials = len(records)
    successes = sum(1 for record in records if record.success)
    per_action = [
        record.perSuccessfulActionMs
        for record in records
        if record.perSuccessfulActionMs is not None
    ]
    stop_values = [
        record.stopToLastInputMs for record in records if record.stopToLastInputMs is not None
    ]
    return {
        "trials": trials,
        "successes": successes,
        "failures": trials - successes,
        "successRate": round(successes / trials, 4) if trials else None,
        "wrongActions": sum(record.wrongActions for record in records),
        "medianEndToEndMs": _median([record.endToEndMs for record in records]),
        "p95EndToEndMs": _p95([record.endToEndMs for record in records]),
        "medianSuccessfulEndToEndMs": _median(
            [record.endToEndMs for record in records if record.success]
        ),
        "medianPerSuccessfulActionMs": _median(per_action),
        "medianPlannerCalls": _median([float(record.plannerCalls) for record in records]),
        "medianDecisionCalls": _median([float(record.decisionCalls) for record in records]),
        "medianWatcherCalls": _median([float(record.watcherCalls) for record in records]),
        "medianJobs": _median([float(record.jobs) for record in records]),
        "medianBytes": _median([float(record.bytes) for record in records]),
        "totalPlannerCalls": sum(record.plannerCalls for record in records),
        "totalDecisionCalls": sum(record.decisionCalls for record in records),
        "totalWatcherCalls": sum(record.watcherCalls for record in records),
        "totalJobs": sum(record.jobs for record in records),
        "totalBytes": sum(record.bytes for record in records),
        "medianCaptureMs": _median([record.captureMs for record in records]),
        "medianUploadMs": _median([record.uploadMs for record in records]),
        "medianClaimWaitMs": _median([record.claimWaitMs for record in records]),
        "medianInferenceMs": _median([record.inferenceMs for record in records]),
        "medianExecutionMs": _median([record.executionMs for record in records]),
        "medianStopToLastInputMs": _median(stop_values),
        "medianCost": _median([record.cost for record in records]),
        "totalCost": round(sum(record.cost for record in records), 6),
        "currency": currency,
    }


def _analysis_comparison(
    ordinary: LiveRecord,
    candidate_flow: str,
    ordinary_stats: Mapping[str, object],
    candidate_stats: Mapping[str, object],
    trials: Sequence[PairedTrial],
    min_pairs: int,
) -> dict[str, object]:
    paired = len(trials)
    # Failed runs can be very short. Keep them in the report, never in the speed sample.
    clean = [
        pair
        for pair in trials
        if all(r.success and r.wrongActions == 0 for r in (pair.ordinary, pair.candidate))
    ]
    ordinary_median = statistics.median(p.ordinary.endToEndMs for p in clean) if clean else 0.0
    candidate_median = statistics.median(p.candidate.endToEndMs for p in clean) if clean else 0.0
    reduction = _reduction_pct(ordinary_median, candidate_median)
    ordinary_success = cast(float, ordinary_stats["successRate"])
    candidate_success = cast(float, candidate_stats["successRate"])
    ordinary_wrong = cast(int, ordinary_stats["wrongActions"])
    candidate_wrong = cast(int, candidate_stats["wrongActions"])
    regressed = candidate_success < ordinary_success or candidate_wrong > ordinary_wrong
    eligible = (
        len(clean) >= min_pairs
        and not regressed
        and not candidate_wrong
        and ordinary_median > 0
        and candidate_median > 0
    )
    # Compare raw medians. The percentage in the report is rounded for display.
    meets = eligible and candidate_median <= ordinary_median * (1 - LATENCY_TARGET_PCT / 100)
    notes: list[str] = []
    if len(clean) < min_pairs:
        notes.append(
            f"Only {len(clean)} successful pairs without wrong actions, {min_pairs} required."
        )
    if regressed:
        notes.append(
            "Candidate success rate is lower or wrong-action count is higher than ordinary."
        )
    if reduction is None:
        notes.append("Latency reduction could not be computed from the baseline median.")
    for label, stats in (("ordinary", ordinary_stats), ("candidate", candidate_stats)):
        failures = cast(int, stats["failures"])
        if failures:
            notes.append(f"{label} had {failures} failed trials, retained in overall statistics.")
    if regressed:
        claim = "No speed claim: candidate reliability is worse than ordinary."
    elif candidate_wrong:
        claim = "No speed claim: candidate performed incorrect actions."
    elif len(clean) < min_pairs:
        claim = f"No speed claim: {len(clean)} of {min_pairs} successful pairs."
    elif not eligible:
        claim = "No speed claim: median latency must be positive."
    elif meets:
        claim = "Meets the 50% latency target on paired live trials."
    else:
        claim = "Does not meet the 50% latency target on paired live trials."
    return {
        "target": ordinary.target,
        "device": ordinary.device,
        "revision": ordinary.revision,
        "model": ordinary.model,
        "workload": ordinary.workload,
        "candidateFlow": candidate_flow,
        "pairedTrials": paired,
        "successfulPairs": len(clean),
        "minPairsRequired": min_pairs,
        "eligibleForClaim": eligible,
        "endToEndReductionPct": reduction,
        "latencyTargetPct": LATENCY_TARGET_PCT,
        "meets50PercentLatencyTarget": meets,
        "reliabilityRegressed": regressed,
        "claim": claim,
        "notes": notes,
        "ordinary": dict(ordinary_stats),
        "candidate": dict(candidate_stats),
    }


def analyze_measurements(
    text: str, *, min_pairs: int = DEFAULT_MIN_PAIRED_TRIALS
) -> dict[str, object]:
    if min_pairs < 1:
        raise ValueError("min_pairs must be at least 1")
    records = parse_live_measurements(text)
    pairs, warmup_pairs = _paired_trials(records)
    grouped: dict[tuple[str, str, str, str, str, str], list[PairedTrial]] = {}
    for pair in pairs:
        pair_key = (
            pair.ordinary.target,
            pair.ordinary.device,
            pair.ordinary.revision,
            pair.ordinary.model,
            pair.ordinary.workload,
            pair.candidate.flow,
        )
        grouped.setdefault(pair_key, []).append(pair)
    comparisons: list[dict[str, object]] = []
    for group_key in sorted(grouped):
        basket = grouped[group_key]
        currencies = {pair.ordinary.currency for pair in basket} | {
            pair.candidate.currency for pair in basket
        }
        if len(currencies) != 1:
            raise LiveMeasurementError(
                f"{group_key[4]} has mixed currencies: {', '.join(sorted(currencies))}"
            )
        currency = next(iter(currencies))
        ordinary_records = [pair.ordinary for pair in basket]
        candidate_records = [pair.candidate for pair in basket]
        ordinary_stats = _flow_stats(ordinary_records, currency)
        candidate_stats = _flow_stats(candidate_records, currency)
        comparisons.append(
            _analysis_comparison(
                basket[0].ordinary,
                group_key[5],
                ordinary_stats,
                candidate_stats,
                basket,
                min_pairs,
            )
        )
    return {
        "protocol": PROTOCOL,
        "provenance": LIVE_PROVENANCE,
        "records": len(records),
        "warmupPairsIgnored": warmup_pairs,
        "pairedTrials": len(pairs),
        "comparisons": comparisons,
        "limitations": [
            "Analysis uses only the supplied live JSONL; no device, model provider or network was called.",
            "Warmup pairs are excluded from statistics. Failed trials stay in the overall median and p95.",
            "A speed claim requires paired live trials, no reliability regression and at least 50% lower median end-to-end time.",
        ],
    }


def render_offline_text(report: Mapping[str, object]) -> str:
    lines = [
        f"Computer benchmark ({report['provenance']}, protocol {report['protocol']})",
        "Offline scripted fixture only; modeledMs comes from synthetic assumptions, not hardware.",
    ]
    for raw in cast(list[dict[str, object]], report["workloads"]):
        workload = str(raw["workload"])
        flows = cast(dict[str, dict[str, object]], raw["flows"])
        lines.append(f"\n{workload}: {raw['description']}")
        for name in ("ordinary", raw["candidateFlow"]):
            flow = flows[str(name)]
            lines.append(
                f"  {name}: jobs={flow['deviceJobs']} "
                f"(look={flow['lookJobs']}, action={flow['actionJobs']}, batch={flow['batchJobs']}) "
                f"planner={flow['plannerCalls']} decision={flow['decisionCalls']} "
                f"watcher={flow['watcherCalls']} bytes={flow['bytes']} "
                f"modeledMs={flow['modeledMs']} actions={flow['actions']}"
            )
    lines.append("\nPartial failure safety:")
    for raw in cast(list[dict[str, object]], report["safety"]):
        lines.append(
            f"  {raw['scenario']}: reason={raw['reason']} step={raw['step']} "
            f"stepsDone={raw['stepsDone']} actions={raw['actions']} "
            f"executed={len(cast(list[object], raw['executed']))} "
            f"repeated={raw['repeatedActions']} safe={raw['safe']}"
        )
    return "\n".join(lines)


def render_analysis_text(report: Mapping[str, object]) -> str:
    lines = [
        f"Computer benchmark live analysis ({report['protocol']})",
        (
            f"Records: {report['records']}; paired trials: {report['pairedTrials']}; "
            f"warmup pairs ignored: {report['warmupPairsIgnored']}"
        ),
    ]
    for raw in cast(list[dict[str, object]], report["comparisons"]):
        lines.append(
            f"\n{raw['workload']} [{raw['candidateFlow']}] on {raw['target']} / "
            f"{raw['device']} / {raw['revision']} / {raw['model']}"
        )
        for label in ("ordinary", "candidate"):
            stats = cast(dict[str, object], raw[label])
            lines.append(
                f"  {label}: trials={stats['trials']} failures={stats['failures']} "
                f"wrongActions={stats['wrongActions']} medianMs={stats['medianEndToEndMs']} "
                f"p95Ms={stats['p95EndToEndMs']} jobs={stats['medianJobs']} "
                f"plannerCalls={stats['medianPlannerCalls']} "
                f"decisionCalls={stats['medianDecisionCalls']} "
                f"watcherCalls={stats['medianWatcherCalls']} bytes={stats['medianBytes']}"
            )
        lines.append(
            f"  reduction={raw['endToEndReductionPct']}% "
            f"eligible={raw['eligibleForClaim']} meets50={raw['meets50PercentLatencyTarget']} "
            f"claim={raw['claim']}"
        )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline scripted computer-control benchmark and live measurement analysis."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    offline = commands.add_parser("offline", help="Run the deterministic offline suite.")
    offline.add_argument("--json", action="store_true", help="Print the JSON report.")
    offline.add_argument("--output", type=Path, help="Write the JSON report to this path.")
    analyze = commands.add_parser(
        "analyze", help="Validate and analyze paired live JSONL measurements."
    )
    analyze.add_argument("path", type=Path)
    analyze.add_argument("--min-pairs", type=int, default=DEFAULT_MIN_PAIRED_TRIALS)
    analyze.add_argument("--json", action="store_true", help="Print the JSON report.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    command = cast(str, args.command)
    if command == "offline":
        report = asyncio.run(run_offline_suite())
        output = cast(Path | None, args.output)
        if output is not None:
            output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(
            json.dumps(report, indent=2, sort_keys=True)
            if cast(bool, args.json)
            else render_offline_text(report)
        )
        return 0
    if command == "analyze":
        path = cast(Path, args.path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            print(f"Cannot read {path}: {error}", file=sys.stderr)
            return 2
        try:
            report = analyze_measurements(text, min_pairs=cast(int, args.min_pairs))
        except (LiveMeasurementError, ValueError) as error:
            print(f"Invalid live measurements: {error}", file=sys.stderr)
            return 2
        print(
            json.dumps(report, indent=2, sort_keys=True)
            if cast(bool, args.json)
            else render_analysis_text(report)
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
