"""Bounded local.pilot execution with per-action lease and grant fences."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal, Protocol, cast
from uuid import UUID

from drover.agents import ToolOutcome
from drover.agents.governance import JsonValue
from drover.catalog import builtins
from drover.connectors.broker import ConnectorBroker, JobResult
from drover.connectors.pilot_plan import (
    PilotCollect,
    PilotMove,
    PilotPlan,
    PilotPlanError,
    PilotStep,
)
from drover.connectors.pilot_watcher import (
    EXACT_MOVES,
    NEW_TEXT,
    STOPPED_BY_WATCHER,
    PilotCorrection,
    PilotWatcher,
    PilotWatchState,
    Watching,
    WatchOptions,
)
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.decisions.client import KINDS, Failure, best, box, choice, probability
from drover.decisions.judge import judgments
from drover.decisions.service import Decisions
from drover.files.model_images import fit_image
from drover.http import Problem
from drover.policy import DEFAULT, Policy
from drover.redaction import redact
from drover.rules.runtime import RuleRuntime
from drover.rules.types import RuleDecision, RuleSubject, ToolKind
from drover.vault import Vault
from drover.worker.guardrails import tool_rule
from drover.worker.ledger import Claim

_MAX_TREE = 32_000
# PilotScreen.MaxLineCharacters and ScreenPilot's cut marker.
_MAX_SAID = 240
_CUT = "[cut]"
_LOG = logging.getLogger(__name__)
_MAX_LINES = 120
_MAX_COLLECTED = 120
_MAX_BATCH_STEPS = 20
_MAX_AHEAD = 3
_AHEAD_WAIT_MS = 800
_MAX_BATCH_WAIT_MS = 5_000
_MAX_MOVES_BEFORE_REVIEW = 4
_RISKY_FLOOR = 0.5
_AHEAD_TARGET = 0.8
_KEEP_FLOOR = 0.75
_DROP_FLOOR = 0.25
_LABEL = re.compile(r"^\s*(?:-\s+)?(?:\[([^\]\r\n]{1,120})\]|(e[0-9]{1,12})(?=\s|$))\s*(.*)$")
_WRITE_TARGET = re.compile(
    r"^(?:save|submit|send|delete|publish|pay|purchase|buy|checkout|place order|grant access)(?:\s|$)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class PilotContext:
    space: UUID
    user: UUID
    audience: UUID
    bot: UUID
    thread: UUID
    run: UUID
    tool_call: UUID
    owner: str
    attempt: int
    unattended: bool = False
    shared: bool = False
    root_thread: UUID | None = None
    root_run: UUID | None = None


@dataclass(frozen=True, slots=True)
class PilotComputer:
    id: UUID
    name: str
    platform: str
    bot_name: str


@dataclass(frozen=True, slots=True)
class PreparedPilot:
    context: PilotContext
    plan: PilotPlan
    computer: PilotComputer
    picture_revision: str | None = None
    picture_locates: bool = False


@dataclass(frozen=True, slots=True)
class PilotScreen:
    tree: str
    note: str | None = None
    picture: bytes | None = field(default=None, repr=False)
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True, slots=True)
class PilotAction:
    tool: str
    step: dict[str, object]
    followups: tuple[PilotAction, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class PilotActionResult:
    done: bool
    screen: PilotScreen | None = None
    note: str | None = None
    ambiguous: bool = False
    ran: int = 0
    stop_reason: str | None = None
    known: bool = True


@dataclass(frozen=True, slots=True)
class PilotAhead:
    """One later adaptive step that rides in the same batch as the chosen action."""

    offset: int
    step: PilotStep
    action: PilotAction
    line: str


@dataclass(frozen=True, slots=True)
class _GatherResult:
    used: int
    screen: PilotScreen | None
    kept: list[str]
    unsure: list[str]
    reason: str | None = None
    note: str | None = None
    restart: bool = False


@dataclass(frozen=True, slots=True)
class _AheadOutcome:
    end: dict[str, object] | None = None
    restart: bool = False
    last: PilotActionResult | None = None


type PilotPermission = Literal["allow", "ask", "refuse"]


class PilotAuthority(Protocol):
    async def check(self, tool: str, arguments: Mapping[str, object]) -> PilotPermission: ...

    async def check_batch(self, actions: tuple[PilotAction, ...]) -> PilotPermission: ...

    async def interrupted(self) -> str | None: ...


class PilotTransport(Protocol):
    async def read(self, window: str) -> PilotScreen: ...

    async def act(self, window: str, action: PilotAction) -> PilotActionResult: ...

    async def batch(self, window: str, actions: tuple[PilotAction, ...]) -> PilotActionResult: ...


class PilotDecider(Protocol):
    async def review(
        self, plan: PilotPlan, step: PilotStep, action: PilotAction, screen: PilotScreen
    ) -> bool: ...

    async def choose(
        self,
        plan: PilotPlan,
        step: PilotStep,
        screen: PilotScreen,
        offered: frozenset[str],
    ) -> PilotAction | None: ...

    async def complete(self, plan: PilotPlan, step: PilotStep, screen: PilotScreen) -> bool: ...

    async def collect(
        self, plan: PilotPlan, step: PilotStep, screen: PilotScreen, collect: PilotCollect
    ) -> tuple[tuple[str, ...], tuple[str, ...]]: ...


type PilotWatch = Callable[[PilotWatchState], Awaitable[PilotCorrection | None]]


@dataclass(slots=True)
class _Flight:
    """Where one run of the fast lane is. It lives for that run and is touched by its loop alone."""

    steps: list[PilotStep]
    started: float
    max_actions: int
    max_seconds: int
    index: int = 0
    version: int = 0
    guidance: str | None = None
    trace: list[str] = field(default_factory=list)
    watched_at: int = 0
    # The pending look, the step index and the steps' version it was asked about.
    watching: tuple[asyncio.Task[PilotCorrection | None], int, int] | None = None
    actions: int = 0
    completed: int = 0
    collected: list[str] = field(default_factory=list)
    unsure: list[str] = field(default_factory=list)
    screen: PilotScreen | None = None
    next_screen: PilotScreen | None = None
    looked: bool = False
    queues: bool = True
    judged: int = -1
    sent_ahead: dict[int, int] = field(default_factory=dict)
    pending_end: tuple[str, str | None] | None = None
    pending_restart: bool = False


class _ScreenStopped(Exception):
    def __init__(self, reason: str, note: str | None) -> None:
        self.reason = reason
        self.note = note


class PilotRunner:
    def __init__(
        self,
        authority: PilotAuthority,
        transport: PilotTransport,
        decider: PilotDecider,
        watch: PilotWatch | None = None,
        watch_every: int = 4,
        guide: Callable[[str | None], None] | None = None,
    ) -> None:
        self._authority = authority
        self._transport = transport
        self._decider = decider
        self._watch = watch
        self._watch_every = watch_every
        # Hands the watcher's guidance to the decisions that follow it.
        self._guide = guide

    async def run(self, plan: PilotPlan) -> dict[str, object]:
        flight = _Flight(
            list(plan.steps),
            time.monotonic(),
            plan.max_actions,
            plan.max_seconds,
        )
        try:
            try:
                return await self._fly(plan, flight)
            except _ScreenStopped as stop:
                return self._outcome(flight, stop.reason, self._current_step(flight), stop.note)
            except OSError as error:
                note = str(error) or "The computer stopped answering."
                return self._outcome(flight, "device_gone", self._current_step(flight), note)
        finally:
            if flight.watching is not None:
                flight.watching[0].cancel()
                await asyncio.gather(flight.watching[0], return_exceptions=True)

    async def _fly(self, plan: PilotPlan, flight: _Flight) -> dict[str, object]:
        while True:
            if flight.index >= len(flight.steps):
                return self._outcome(flight, "done", None)
            step = flight.steps[flight.index]
            interrupted = await self._authority.interrupted()
            if interrupted is not None:
                return self._outcome(flight, interrupted, step)
            if (
                flight.actions >= plan.max_actions
                or time.monotonic() - flight.started >= plan.max_seconds
            ):
                return self._outcome(flight, "budget", step)
            stopped = self._corrected(flight)
            if stopped is not None:
                return self._outcome(flight, "needs_planner", self._current_step(flight), stopped)
            if flight.index >= len(flight.steps):
                return self._outcome(flight, "done", None)
            step = flight.steps[flight.index]
            if step.commit or _requires_planner(step):
                return self._outcome(flight, "needs_planner", step)
            if flight.sent_ahead.get(flight.index):
                outcome = await self._finish_sent_ahead(plan, flight, step)
                if outcome is not None:
                    return outcome
                continue
            if flight.queues:
                batch = self._batch_actions(plan, flight)
                if len(batch) > 1:
                    outcome = await self._send_exact(plan, flight, batch)
                    if outcome is not None:
                        return outcome
                    continue
            if step.collect is not None:
                gathered = await self._gather(plan, flight, step, step.collect)
                flight.actions += gathered.used
                flight.collected.extend(gathered.kept)
                flight.unsure.extend(gathered.unsure)
                if gathered.screen is not None:
                    flight.screen = gathered.screen
                if gathered.restart:
                    continue
                if gathered.reason is not None:
                    return self._outcome(flight, gathered.reason, step, gathered.note)
                flight.trace.append(
                    _bound(
                        f"{step.id}: kept {len(flight.collected)}, unsure of {len(flight.unsure)}"
                    )
                )
                flight.completed += 1
                flight.index += 1
                flight.judged = -1
                self._start_watching(plan, flight, flight.index, flight.screen, flight.actions)
                continue
            recovered = False
            restart = False
            while True:
                if flight.index >= len(flight.steps):
                    return self._outcome(flight, "done", None)
                step = flight.steps[flight.index]
                if step.commit or _requires_planner(step):
                    return self._outcome(flight, "needs_planner", step)
                version_before = flight.version
                action, screen, stopped_by, ahead = await self._choose(
                    plan, flight, step, allow_ahead=not recovered
                )
                if stopped_by is not None:
                    return self._outcome(flight, stopped_by, step)
                stopped = self._corrected(flight)
                if stopped is not None:
                    return self._outcome(flight, "needs_planner", step, stopped)
                if flight.version != version_before:
                    restart = True
                    break
                if action is None:
                    return self._outcome(flight, "stuck", step)
                ahead_list = list(ahead)
                if ahead_list:
                    if action.followups or action.step.get("do") == "wait" or not flight.queues:
                        ahead_list = []
                    else:
                        room = plan.max_actions - flight.actions - 1
                        if room <= 0:
                            return self._outcome(flight, "budget", step)
                        ahead_list = ahead_list[:room]
                last: PilotActionResult | None = None
                if not ahead_list:
                    sequence = (action, *action.followups)
                    if flight.actions + len(sequence) > plan.max_actions:
                        return self._outcome(flight, "budget", step)
                    for dispatched in sequence:
                        permission = (
                            "allow"
                            if dispatched.step.get("do") == "wait"
                            else await self._permission(dispatched.tool, dispatched.step)
                        )
                        if permission != "allow":
                            return self._outcome(flight, _permission_reason(permission), step)
                        interrupted = await self._authority.interrupted()
                        if interrupted is not None:
                            return self._outcome(flight, interrupted, step)
                        stopped = self._corrected(flight)
                        if stopped is not None:
                            return self._outcome(flight, "needs_planner", step, stopped)
                        if flight.version != version_before:
                            restart = True
                            break
                        needs_picture = _uses_point(dispatched.step)
                        picture = (
                            needs_picture
                            or flight.looked
                            or (flight.screen is not None and flight.screen.picture is not None)
                            or self._supervised()
                        )
                        if picture:
                            look = await self._permission("local.look", {"window": plan.window})
                            if look != "allow":
                                if needs_picture:
                                    return self._outcome(flight, _permission_reason(look), step)
                                picture = False
                        exact_shortcut = step.move is not None and step.routine
                        last = await self._dispatch_act(
                            flight, plan.window, dispatched, picture=picture
                        )
                        if not last.known:
                            if exact_shortcut:
                                restart = True
                                break
                            interrupted = await self._authority.interrupted()
                            if interrupted is not None:
                                return self._outcome(flight, interrupted, step)
                            stopped = self._corrected(flight)
                            if stopped is not None:
                                return self._outcome(flight, "needs_planner", step, stopped)
                            if flight.version != version_before:
                                restart = True
                                break
                            last = await self._dispatch_individual(plan.window, dispatched)
                            if not last.known:
                                last = PilotActionResult(
                                    False,
                                    last.screen,
                                    "The computer did not confirm the action.",
                                    True,
                                    0,
                                    None,
                                    True,
                                )
                        if last.done or last.ran:
                            flight.trace.append(_said(step, dispatched))
                            flight.actions += max(1, last.ran)
                        screen = last.screen or screen
                        flight.screen = screen
                        self._start_watching(plan, flight, flight.index, screen, flight.actions)
                        if last.stop_reason == "paused":
                            return self._outcome(flight, "person_took_over", step, last.note)
                        if last.stop_reason == "needs_person":
                            return self._outcome(flight, "needs_person", step, last.note)
                        if last.ambiguous or not last.done:
                            break
                    if restart:
                        break
                    if last is None:
                        return self._outcome(flight, "stuck", step)
                else:
                    dispatched_ahead = await self._dispatch_ahead(
                        plan,
                        flight,
                        step,
                        action,
                        ahead_list,
                        screen,
                        version_before,
                    )
                    if dispatched_ahead.end is not None:
                        return dispatched_ahead.end
                    if dispatched_ahead.restart:
                        restart = True
                        break
                    last = dispatched_ahead.last
                    if last is None:
                        return self._outcome(flight, "stuck", step)
                    screen = flight.screen or screen
                if last.done and not last.ambiguous:
                    version_after = flight.version
                    if flight.watching is not None and flight.watching[0].done():
                        interrupted = await self._authority.interrupted()
                        if interrupted is not None:
                            return self._outcome(flight, interrupted, step)
                    stopped = self._corrected(flight)
                    if stopped is not None:
                        return self._outcome(flight, "needs_planner", step, stopped)
                    if flight.version != version_after:
                        restart = True
                        break
                    complete = True
                    if (step.move is None or not step.routine) and step.expect is not None:
                        permission = await self._permission(
                            "local.look", {"window": plan.window, "treeOnly": True}
                        )
                        if permission != "allow":
                            return self._outcome(flight, _permission_reason(permission), step)
                        if last.screen is not None:
                            screen = last.screen
                        else:
                            screen = await self._transport.read(plan.window)
                        flight.screen = screen
                        flight.looked |= screen.picture is not None
                        complete = await self._decider.complete(plan, step, screen)
                        if flight.watching is not None and flight.watching[0].done():
                            interrupted = await self._authority.interrupted()
                            if interrupted is not None:
                                return self._outcome(flight, interrupted, step)
                        stopped = self._corrected(flight)
                        if stopped is not None:
                            return self._outcome(flight, "needs_planner", step, stopped)
                        if flight.version != version_after:
                            restart = True
                            break
                    if complete:
                        if flight.steps[flight.index] is not step:
                            restart = True
                            break
                        flight.trace.append(_bound(f"{step.id}: done"))
                        flight.completed += 1
                        flight.index += 1
                        flight.judged = -1
                        if last.screen is not None:
                            flight.screen = last.screen
                            flight.next_screen = last.screen
                        self._start_watching(
                            plan, flight, flight.index, flight.screen, flight.actions
                        )
                        break
                if last.ambiguous:
                    return self._outcome(flight, "needs_person", step, last.note)
                if last.stop_reason == "paused":
                    return self._outcome(flight, "person_took_over", step, last.note)
                if last.stop_reason == "needs_person":
                    return self._outcome(flight, "needs_person", step, last.note)
                if recovered:
                    return self._outcome(flight, "stuck", step, last.note)
                recovery = await self._recover(plan, flight, step, flight.screen)
                if recovery is None:
                    if flight.pending_end is not None:
                        reason, note = flight.pending_end
                        flight.pending_end = None
                        return self._outcome(flight, reason, step, note)
                    if flight.pending_restart:
                        flight.pending_restart = False
                        restart = True
                        break
                    return self._outcome(flight, "stuck", step, last.note)
                screen, used = recovery
                flight.actions += used
                flight.screen = screen
                recovered = True
                continue
            if restart:
                continue
            continue

    def _outcome(
        self,
        flight: _Flight,
        reason: str,
        step: PilotStep | None,
        note: str | None = None,
    ) -> dict[str, object]:
        return _result(
            reason,
            step,
            flight.completed,
            flight.actions,
            None if reason == "person_took_over" else flight.screen,
            flight.collected,
            flight.unsure,
            note,
        )

    @staticmethod
    def _current_step(flight: _Flight) -> PilotStep | None:
        if 0 <= flight.index < len(flight.steps):
            return flight.steps[flight.index]
        return None

    def _supervised(self) -> bool:
        return self._watch is not None and self._watch_every > 0

    def _start_watching(
        self,
        plan: PilotPlan,
        flight: _Flight,
        index: int,
        screen: PilotScreen | None,
        actions: int,
    ) -> None:
        """Ask the bot's own model to look over the trace every few actions, without waiting.

        One look at a time. The fast lane keeps going while it thinks.
        """
        if (
            self._watch is None
            or flight.watching is not None
            or index >= len(flight.steps)
            or not flight.trace
            or self._watch_every < 1
            or actions - flight.watched_at < self._watch_every
        ):
            return
        picture = screen.picture if screen is not None else None
        state = PilotWatchState(
            plan.goal,
            tuple(flight.steps[index:]),
            tuple(flight.trace),
            screen.tree if screen is not None else "",
            plan.guidance,
            (picture, _media_type(picture)) if picture is not None else None,
        )
        flight.trace.clear()
        flight.watched_at = actions
        # Started eagerly: an answer that needs no wait is there at the next boundary, as in .NET,
        # and a real look returns to the lane at its first network wait.
        task = asyncio.eager_task_factory(
            asyncio.get_running_loop(), _watched(self._watch, state), name="pilot-watcher"
        )
        flight.watching = (task, index, flight.version)

    def _corrected(self, flight: _Flight) -> str | None:
        """Take the watcher's answer when one is ready, and return the note that ends the lane.

        A stop is taken whenever it arrives. A correction about a step the fast lane has since
        left, or about steps replaced meanwhile, is dropped. The watcher reads the screen, which
        is text from anywhere, so a correction may re-aim the steps and may not bring text to
        type: a step of it may carry only texts the bot's own plan already carried, and anything
        else ends the fast lane.
        """
        watching = flight.watching
        if watching is None or not watching[0].done():
            return None
        task = watching[0]
        flight.watching = None
        if task.cancelled():
            return None
        try:
            correction = task.result()
        except Exception:  # noqa: BLE001 - the watcher is advice; without it the lane goes on.
            return None
        if correction is None or correction.verdict == "continue":
            return None
        if correction.verdict == "stop":
            return correction.guidance or STOPPED_BY_WATCHER
        if watching[1] != flight.index or watching[2] != flight.version:
            return None
        if any(step.move is not None for step in correction.steps):
            return EXACT_MOVES
        written = {text for step in flight.steps for text in step.inputs.values()}
        if any(text not in written for step in correction.steps for text in step.inputs.values()):
            return NEW_TEXT
        flight.guidance = correction.guidance
        if self._guide is not None:
            self._guide(correction.guidance)
        if not correction.steps:
            return None
        # Keep the planner's commit boundary while the watcher re-aims the routine steps before it.
        rest = flight.steps[flight.index :]
        kept = next(
            (at for at, step in enumerate(rest) if step.commit or _requires_planner(step)),
            len(rest),
        )
        flight.steps = [*flight.steps[: flight.index], *correction.steps, *rest[kept:]]
        flight.version += 1
        flight.judged = -1
        for key in [key for key in flight.sent_ahead if key >= flight.index]:
            flight.sent_ahead.pop(key, None)
        flight.trace.append(_bound(f"watcher: {correction.guidance or 'the plan was corrected'}"))
        for step in correction.steps:
            flight.trace.append(_bound(f"watcher: {step.id}: {step.intent}"))
        return None

    def _later_steps(
        self, plan: PilotPlan, flight: _Flight, step: PilotStep
    ) -> tuple[tuple[int, PilotStep], ...]:
        if not flight.queues or step.hold_ms is not None or step.collect is not None:
            return ()
        later: list[tuple[int, PilotStep]] = []
        for offset in range(1, _MAX_AHEAD + 1):
            position = flight.index + offset
            if position >= len(flight.steps):
                break
            candidate = flight.steps[position]
            if (
                candidate.move is not None
                or candidate.collect is not None
                or candidate.hint is not None
                or candidate.hold_ms is not None
                or candidate.commit
                or _requires_planner(candidate)
            ):
                break
            later.append((offset, candidate))
        return tuple(later)

    def _exact_exceeds(self, plan: PilotPlan, flight: _Flight, step: PilotStep) -> bool:
        if not self._supervised():
            return False
        remaining = plan.max_seconds * 1000 - (time.monotonic() - flight.started) * 1000
        budget = min(remaining, _MAX_BATCH_WAIT_MS)
        return _action_longest_ms(_exact_action(step).step) > budget

    async def _choose(
        self,
        plan: PilotPlan,
        flight: _Flight,
        step: PilotStep,
        *,
        allow_ahead: bool,
    ) -> tuple[PilotAction | None, PilotScreen | None, str | None, tuple[PilotAhead, ...]]:
        if (
            step.move is not None
            and step.routine
            and flight.queues
            and flight.judged != flight.index
            and not self._exact_exceeds(plan, flight, step)
        ):
            return _exact_action(step), flight.next_screen or flight.screen, None, ()
        permission = await self._permission("local.look", {"window": plan.window, "treeOnly": True})
        if permission != "allow":
            return (
                None,
                flight.next_screen or flight.screen,
                _permission_reason(permission),
                (),
            )
        screen = flight.next_screen
        flight.next_screen = None
        if screen is None:
            screen = await self._transport.read(plan.window)
        flight.screen = screen
        flight.looked |= screen.picture is not None
        ahead: tuple[PilotAhead, ...] = ()
        if allow_ahead and flight.queues and step.move is None:
            choose_ahead = getattr(self._decider, "choose_ahead", None)
            if callable(choose_ahead):
                chooser = cast(
                    Callable[
                        [
                            PilotPlan,
                            PilotStep,
                            tuple[tuple[int, PilotStep], ...],
                            PilotScreen,
                            frozenset[str],
                        ],
                        Awaitable[tuple[PilotAction | None, tuple[PilotAhead, ...]]],
                    ],
                    choose_ahead,
                )
                action, ahead = await chooser(
                    plan, step, self._later_steps(plan, flight, step), screen, _OFFERED
                )
            else:
                action = await self._decider.choose(plan, step, screen, _OFFERED)
        else:
            action = await self._decider.choose(plan, step, screen, _OFFERED)
        if action is None:
            return None, screen, "stuck", ()
        if step.move is not None and not await self._decider.review(plan, step, action, screen):
            return None, screen, "needs_planner", ()
        return action, screen, None, ahead

    def _batch_actions(
        self, plan: PilotPlan, flight: _Flight
    ) -> tuple[tuple[PilotStep, PilotAction], ...]:
        supervised = self._supervised()
        left = min(_MAX_BATCH_STEPS, plan.max_actions - flight.actions)
        if supervised:
            left = min(left, _MAX_MOVES_BEFORE_REVIEW)
        milliseconds = plan.max_seconds * 1000 - (time.monotonic() - flight.started) * 1000
        if supervised:
            milliseconds = min(milliseconds, _MAX_BATCH_WAIT_MS)
        run: list[tuple[PilotStep, PilotAction]] = []
        for index in range(flight.index, len(flight.steps)):
            if len(run) >= left:
                break
            step = flight.steps[index]
            if (
                step.move is None
                or not step.routine
                or step.commit
                or _requires_planner(step)
                or index == flight.judged
            ):
                break
            action = _exact_action(step)
            if run and (
                _uses_point(action.step)
                and any(_watches(sent.step) for _, sent in run)
                or _watches(action.step)
                and any(_uses_point(sent.step) for _, sent in run)
            ):
                break
            milliseconds -= _action_longest_ms(action.step)
            if (supervised or run) and milliseconds < 0:
                break
            run.append((step, action))
        return tuple(run)

    async def _send_exact(
        self,
        plan: PilotPlan,
        flight: _Flight,
        batch: tuple[tuple[PilotStep, PilotAction], ...],
    ) -> dict[str, object] | None:
        steps = [step for step, _ in batch]
        actions = tuple(action for _, action in batch)
        if (
            flight.actions >= plan.max_actions
            or time.monotonic() - flight.started >= plan.max_seconds
        ):
            return self._outcome(flight, "budget", self._current_step(flight))
        permission = await self._permission("local.look", {"window": plan.window, "treeOnly": True})
        if permission != "allow":
            return self._outcome(flight, _permission_reason(permission), steps[0])
        needs_picture = any(_uses_point(action.step) for action in actions)
        picture = False
        if needs_picture or flight.looked or self._supervised():
            look = await self._permission("local.look", {"window": plan.window})
            if look != "allow":
                if needs_picture:
                    return self._outcome(flight, _permission_reason(look), steps[0])
            else:
                picture = True
        permission = await self._authority.check_batch(actions)
        if permission != "allow":
            held_at: tuple[int, PilotPermission] | None = None
            for at, action in enumerate(actions):
                if action.step.get("do") == "wait":
                    continue
                step_permission = await self._authority.check(action.tool, action.step)
                if step_permission != "allow":
                    held_at = (at, step_permission)
                    break
            if held_at is None:
                return self._outcome(flight, _permission_reason(permission), steps[0])
            if held_at[0] == 0:
                return self._outcome(flight, _permission_reason(held_at[1]), steps[0])
            steps = steps[: held_at[0]]
            actions = actions[: held_at[0]]
        version = flight.version
        interrupted = await self._authority.interrupted()
        if interrupted is not None:
            return self._outcome(flight, interrupted, steps[0])
        stopped = self._corrected(flight)
        if stopped is not None:
            return self._outcome(flight, "needs_planner", self._current_step(flight), stopped)
        if flight.version != version:
            return None
        result = await self._dispatch_batch(flight, plan.window, actions, picture=picture)
        if not result.known:
            flight.queues = False
            return None
        ran = max(0, min(result.ran, len(actions)))
        for at in range(ran):
            flight.trace.append(_said(steps[at]))
            flight.completed += 1
            if actions[at].step.get("do") != "wait":
                flight.actions += 1
        flight.index += ran
        flight.judged = -1
        if result.screen is not None:
            flight.screen = result.screen
            flight.looked |= result.screen.picture is not None
            flight.next_screen = result.screen
        if result.stop_reason == "paused":
            return self._outcome(
                flight, "person_took_over", self._current_step(flight), result.note
            )
        if result.stop_reason == "needs_person":
            return self._outcome(flight, "needs_person", self._current_step(flight), result.note)
        if result.ambiguous:
            return self._outcome(flight, "needs_person", self._current_step(flight), result.note)
        if not result.done:
            if ran == len(actions):
                return self._outcome(
                    flight,
                    "needs_person",
                    self._current_step(flight),
                    result.note or "The computer did not confirm which steps ran.",
                )
            return self._outcome(flight, "stuck", self._current_step(flight), result.note)
        self._start_watching(plan, flight, flight.index, flight.screen, flight.actions)
        return None

    async def _dispatch_ahead(
        self,
        plan: PilotPlan,
        flight: _Flight,
        step: PilotStep,
        action: PilotAction,
        ahead: list[PilotAhead],
        screen: PilotScreen | None,
        version_before: int,
    ) -> _AheadOutcome:
        read_permission = await self._permission(
            "local.look", {"window": plan.window, "treeOnly": True}
        )
        if read_permission != "allow":
            return _AheadOutcome(
                end=self._outcome(flight, _permission_reason(read_permission), step)
            )
        needs_picture = _uses_point(action.step) or any(
            _uses_point(item.action.step) for item in ahead
        )
        picture = False
        if needs_picture or flight.looked or (screen is not None and screen.picture is not None):
            look = await self._permission("local.look", {"window": plan.window})
            if look != "allow":
                if needs_picture:
                    return _AheadOutcome(end=self._outcome(flight, _permission_reason(look), step))
            else:
                picture = True
        permission = (
            "allow"
            if action.step.get("do") == "wait"
            else await self._permission(action.tool, action.step)
        )
        if permission != "allow":
            return _AheadOutcome(end=self._outcome(flight, _permission_reason(permission), step))
        allowed: list[PilotAhead] = []
        for item in ahead:
            gate = (
                "allow"
                if item.action.step.get("do") == "wait"
                else await self._permission(item.action.tool, item.action.step)
            )
            if gate != "allow":
                break
            allowed.append(item)
        interrupted = await self._authority.interrupted()
        if interrupted is not None:
            return _AheadOutcome(end=self._outcome(flight, interrupted, step))
        stopped = self._corrected(flight)
        if stopped is not None:
            return _AheadOutcome(end=self._outcome(flight, "needs_planner", step, stopped))
        if flight.version != version_before:
            return _AheadOutcome(restart=True)
        actions = (action, *(item.action for item in allowed))
        result = await self._dispatch_batch(flight, plan.window, actions, picture=picture)
        if not result.known:
            flight.queues = False
            return _AheadOutcome(restart=True)
        ran = max(0, min(result.ran, len(actions)))
        if ran >= 1:
            flight.trace.append(_said(step, action))
            executed_ahead = min(len(allowed), ran - 1)
            for at in range(executed_ahead):
                item = allowed[at]
                flight.sent_ahead[flight.index + item.offset] = 1
                flight.trace.append(item.line)
            flight.actions += ran
        if result.screen is not None:
            flight.screen = result.screen
            flight.looked |= result.screen.picture is not None
            flight.next_screen = result.screen
        if result.stop_reason == "paused":
            return _AheadOutcome(end=self._outcome(flight, "person_took_over", step, result.note))
        if result.ambiguous:
            return _AheadOutcome(end=self._outcome(flight, "needs_person", step, result.note))
        if result.stop_reason == "needs_person":
            return _AheadOutcome(end=self._outcome(flight, "needs_person", step, result.note))
        if not result.done:
            return _AheadOutcome(end=self._outcome(flight, "stuck", step, result.note))
        if ran >= 1:
            self._start_watching(plan, flight, flight.index, flight.screen, flight.actions)
            return _AheadOutcome(
                last=PilotActionResult(
                    True, result.screen, result.note, False, ran, result.stop_reason, True
                )
            )
        return _AheadOutcome(
            last=PilotActionResult(
                False, result.screen, result.note, False, 0, result.stop_reason, True
            )
        )

    async def _finish_sent_ahead(
        self, plan: PilotPlan, flight: _Flight, step: PilotStep
    ) -> dict[str, object] | None:
        if flight.steps[flight.index] is not step:
            return None
        permission = await self._permission("local.look", {"window": plan.window, "treeOnly": True})
        if permission != "allow":
            return self._outcome(flight, _permission_reason(permission), step)
        screen = flight.next_screen
        flight.next_screen = None
        if screen is None:
            screen = await self._transport.read(plan.window)
        flight.screen = screen
        flight.looked |= screen.picture is not None
        version = flight.version
        complete = True
        if step.expect is not None:
            complete = await self._decider.complete(plan, step, screen)
        if flight.watching is not None and flight.watching[0].done():
            interrupted = await self._authority.interrupted()
            if interrupted is not None:
                return self._outcome(flight, interrupted, step)
        stopped = self._corrected(flight)
        if stopped is not None:
            return self._outcome(flight, "needs_planner", step, stopped)
        if flight.version != version:
            return None
        if not complete:
            return self._outcome(
                flight,
                "stuck",
                step,
                "The step ran ahead, but its expected result was not on the screen.",
            )
        flight.sent_ahead.pop(flight.index, None)
        flight.trace.append(_bound(f"{step.id}: done"))
        flight.completed += 1
        flight.index += 1
        flight.judged = -1
        flight.next_screen = screen
        self._start_watching(plan, flight, flight.index, screen, flight.actions)
        return None

    async def _dispatch_act(
        self,
        flight: _Flight,
        window: str,
        action: PilotAction,
        *,
        picture: bool = False,
    ) -> PilotActionResult:
        if flight.queues:
            call = cast(Callable[..., Awaitable[PilotActionResult]], self._transport.act)
            if getattr(self._transport, "supports_picture", False) or _accepts_picture(
                self._transport.act
            ):
                result = await call(window, action, picture=picture)
            else:
                result = await call(window, action)
            if not result.known:
                flight.queues = False
            return result
        return await self._dispatch_individual(window, action)

    async def _dispatch_individual(self, window: str, action: PilotAction) -> PilotActionResult:
        single = getattr(self._transport, "single", None)
        if callable(single):
            call = cast(Callable[[str, PilotAction], Awaitable[PilotActionResult]], single)
            return await call(window, action)
        return await self._transport.act(window, action)

    async def _dispatch_batch(
        self,
        flight: _Flight,
        window: str,
        actions: tuple[PilotAction, ...],
        *,
        picture: bool,
    ) -> PilotActionResult:
        del flight
        call = cast(Callable[..., Awaitable[PilotActionResult]], self._transport.batch)
        if getattr(self._transport, "supports_picture", False) or _accepts_picture(
            self._transport.batch
        ):
            return await call(window, actions, picture=picture)
        return await call(window, actions)

    async def _recover(
        self,
        plan: PilotPlan,
        flight: _Flight,
        step: PilotStep,
        screen: PilotScreen | None,
    ) -> tuple[PilotScreen, int] | None:
        if step.recovery is None:
            return None
        permission = await self._permission("local.look", {"window": plan.window, "treeOnly": True})
        if permission != "allow":
            return None
        screen = await self._transport.read(plan.window)
        recovery = PilotStep(
            f"{step.id}_recovery",
            step.recovery,
            step.recovery_expect,
            step.inputs,
            False,
            False,
            None,
            None,
            None,
            step.hint,
            None,
            None,
        )
        version = flight.version
        action = await self._decider.choose(plan, recovery, screen, _OFFERED)
        if flight.watching is not None and flight.watching[0].done():
            interrupted = await self._authority.interrupted()
            if interrupted is not None:
                flight.pending_end = (interrupted, None)
                return None
        stopped = self._corrected(flight)
        if stopped is not None:
            flight.pending_end = ("needs_planner", stopped)
            return None
        if flight.version != version:
            flight.pending_restart = True
            return None
        if action is None or await self._permission(action.tool, action.step) != "allow":
            return None
        interrupted = await self._authority.interrupted()
        if interrupted is not None:
            flight.pending_end = (interrupted, None)
            return None
        stopped = self._corrected(flight)
        if stopped is not None:
            flight.pending_end = ("needs_planner", stopped)
            return None
        if flight.version != version:
            flight.pending_restart = True
            return None
        result = await self._dispatch_act(
            flight,
            plan.window,
            action,
            picture=flight.looked or (screen.picture is not None),
        )
        if not result.known:
            interrupted = await self._authority.interrupted()
            if interrupted is not None:
                flight.pending_end = (interrupted, None)
                return None
            stopped = self._corrected(flight)
            if stopped is not None:
                flight.pending_end = ("needs_planner", stopped)
                return None
            if flight.version != version:
                flight.pending_restart = True
                return None
            result = await self._dispatch_individual(plan.window, action)
        if not result.known or not result.done or result.ambiguous:
            return None
        screen = result.screen or screen
        if recovery.expect is not None:
            if (
                await self._permission("local.look", {"window": plan.window, "treeOnly": True})
                != "allow"
            ):
                return None
            if result.screen is not None:
                screen = result.screen
            else:
                screen = await self._transport.read(plan.window)
            if not await self._decider.complete(plan, recovery, screen):
                return None
        return screen, max(1, result.ran)

    async def _gather(
        self, plan: PilotPlan, flight: _Flight, step: PilotStep, collect: PilotCollect
    ) -> _GatherResult:
        used = 0
        screen: PilotScreen | None = None
        kept: list[str] = []
        unsure: list[str] = []
        seen: set[str] = set()
        for index in range(collect.screens):
            interrupted = await self._authority.interrupted()
            if interrupted is not None:
                return _GatherResult(used, screen, kept, unsure, interrupted)
            if flight.actions + used >= plan.max_actions:
                return _GatherResult(used, screen, kept, unsure, "budget")
            stopped = self._corrected(flight)
            if stopped is not None:
                return _GatherResult(used, screen, kept, unsure, "needs_planner", stopped)
            version = flight.version
            permission = await self._permission(
                "local.look", {"window": plan.window, "treeOnly": True}
            )
            if permission != "allow":
                return _GatherResult(used, screen, kept, unsure, _permission_reason(permission))
            carried = flight.next_screen
            flight.next_screen = None
            if carried is not None:
                screen = carried
            else:
                screen = await self._transport.read(plan.window)
            flight.screen = screen
            flight.looked |= screen.picture is not None
            self._start_watching(plan, flight, flight.index, screen, flight.actions + used)
            stopped = self._corrected(flight)
            if stopped is not None:
                return _GatherResult(used, screen, kept, unsure, "needs_planner", stopped)
            if flight.version != version:
                return _GatherResult(used, screen, kept, unsure, restart=True)
            raw_lines = [line for line in screen.tree.splitlines() if line.strip()][:_MAX_LINES]
            fresh: list[str] = []
            for line in raw_lines:
                if line not in seen:
                    seen.add(line)
                    fresh.append(line)
            if fresh:
                filtered = PilotScreen(
                    "\n".join(fresh), screen.note, None, screen.width, screen.height
                )
                yes, maybe = await self._decider.collect(plan, step, filtered, collect)
                kept.extend(yes[: max(0, _MAX_COLLECTED - len(kept))])
                unsure.extend(maybe[: max(0, _MAX_COLLECTED - len(unsure))])
            if flight.watching is not None and flight.watching[0].done():
                interrupted = await self._authority.interrupted()
                if interrupted is not None:
                    return _GatherResult(used, screen, kept, unsure, interrupted)
            stopped = self._corrected(flight)
            if stopped is not None:
                return _GatherResult(used, screen, kept, unsure, "needs_planner", stopped)
            if flight.version != version:
                return _GatherResult(used, screen, kept, unsure, restart=True)
            full = len(kept) >= _MAX_COLLECTED or len(unsure) >= _MAX_COLLECTED
            if index + 1 >= collect.screens or full or (not fresh and index > 0):
                break
            action = PilotAction("local.scroll", {"do": "scroll", "direction": "down", "amount": 3})
            permission = await self._permission(action.tool, action.step)
            if permission != "allow":
                return _GatherResult(used, screen, kept, unsure, _permission_reason(permission))
            interrupted = await self._authority.interrupted()
            if interrupted is not None:
                return _GatherResult(used, screen, kept, unsure, interrupted)
            stopped = self._corrected(flight)
            if stopped is not None:
                return _GatherResult(used, screen, kept, unsure, "needs_planner", stopped)
            if flight.version != version:
                return _GatherResult(used, screen, kept, unsure, restart=True)
            result = await self._dispatch_act(flight, plan.window, action)
            if not result.known:
                interrupted = await self._authority.interrupted()
                if interrupted is not None:
                    return _GatherResult(used, screen, kept, unsure, interrupted)
                stopped = self._corrected(flight)
                if stopped is not None:
                    return _GatherResult(used, screen, kept, unsure, "needs_planner", stopped)
                if flight.version != version:
                    return _GatherResult(used, screen, kept, unsure, restart=True)
                result = await self._dispatch_individual(plan.window, action)
            used += max(int(result.done), result.ran)
            if result.stop_reason == "paused":
                return _GatherResult(used, result.screen, kept, unsure, "person_took_over")
            if result.stop_reason == "needs_person":
                return _GatherResult(used, result.screen, kept, unsure, "needs_person")
            if result.ambiguous:
                return _GatherResult(used, result.screen, kept, unsure, "needs_person")
            if not result.done:
                return _GatherResult(used, result.screen, kept, unsure, "stuck")
            if result.screen is not None:
                screen = result.screen
                flight.screen = screen
                flight.next_screen = screen
                flight.looked |= screen.picture is not None
        return _GatherResult(used, screen, kept, unsure)

    async def _permission(self, tool: str, arguments: Mapping[str, object]) -> PilotPermission:
        return await self._authority.check(tool, arguments)


class LocalPilot:
    def __init__(
        self,
        pool: DatabasePool,
        broker: ConnectorBroker,
        policy: Policy,
        vault: Vault | None,
    ) -> None:
        self._pool = pool
        self._broker = broker
        self._policy = policy
        self._vault = vault

    async def prepare(
        self,
        work: TenantWork,
        context: PilotContext,
        arguments: Mapping[str, object],
    ) -> PreparedPilot:
        if not self._policy.enabled("AllowScreenPilot"):
            raise PilotPlanError("Fast computer use is disabled on this server.")
        plan = PilotPlan.read(
            dict(arguments),
            action_limit=_limit(self._policy.values["MaxPilotActions"]),
            seconds_limit=_limit(self._policy.values["MaxPilotSeconds"]),
        )
        rows = await work.connection.fetch(
            """SELECT c.id,c.name,c.platform,c.screen,b.name bot_name, d.kind,d.xmin::text revision
                 FROM tool_calls tc
                 JOIN runs r ON r.id=tc.run_id AND r.space_id=tc.space_id
                 JOIN runs root ON root.id=r.root_run_id AND root.space_id=r.space_id
                 JOIN bots b ON b.id=r.bot_id
                 JOIN threads h ON h.id=r.thread_id AND h.bot_id=r.bot_id
                 JOIN spaces s ON s.id=r.space_id
                 JOIN decision_connections d ON d.space_id=s.id AND d.status='ready'
                 JOIN connectors c ON c.space_id=r.space_id
                    AND c.audience_user_id=r.principal_user_id
                 JOIN tools sight ON sight.space_id=r.space_id AND sight.source_kind='builtin'
                  AND sight.name='local.look' AND sight.state='available'
                 JOIN effective_grants(r.bot_id) own ON own.tool_id=sight.id
                WHERE tc.id=$1 AND tc.run_id=$2 AND tc.tool_name IN ('local.pilot','local_pilot')
                  AND tc.status='running'
                  AND r.bot_id=$3 AND r.principal_user_id=$4 AND r.thread_id=$5
                  AND h.audience_user_id=$8
                  AND r.status='running' AND r.cancel_requested_at IS NULL
                  AND r.lease_owner=$6 AND r.attempt=$7
                  AND r.lease_expires_at>clock_timestamp()
                  AND root.status='running' AND root.cancel_requested_at IS NULL
                  AND root.lease_owner=$6 AND root.attempt=$7
                  AND root.lease_expires_at>clock_timestamp()
                  AND own.effect='allow'
                  AND coalesce((s.settings->>'fast_computer_use')::boolean,false)
                  AND c.paired_at IS NOT NULL AND c.last_seen_at>now()-interval '60 seconds'
                  AND (NOT $9 OR c.allow_routines) AND (NOT $10 OR c.allow_shared)
                  AND c.platform<>'browser' AND c.screen IS NOT NULL
                  AND (NOT c.only_chosen_bots OR EXISTS(
                       SELECT 1 FROM connector_bots cb WHERE cb.connector_id=c.id
                         AND cb.bot_id=r.bot_id))
                ORDER BY c.name,c.id""",
            context.tool_call,
            context.run,
            context.bot,
            context.user,
            context.thread,
            context.owner,
            context.attempt,
            context.audience,
            context.unattended,
            context.shared,
        )
        requested = arguments.get("computer")
        if requested is not None and not isinstance(requested, str):
            raise PilotPlanError("The computer name is invalid.")
        if requested:
            rows = [
                item
                for item in rows
                if str(item["id"]) == requested
                or str(item["name"]).casefold() == requested.casefold()
            ]
        if not rows:
            raise PilotPlanError(
                "Fast computer use needs its space setting, decision model, grant, and computer."
            )
        if len(rows) != 1:
            raise PilotPlanError("Name which connected computer should run this plan.")
        selected = rows[0]
        if selected["platform"] == "browser" and (context.unattended or context.shared):
            raise PilotPlanError("A paired browser cannot run unattended or shared fast work.")
        picture_kind = KINDS.get(cast(str, selected["kind"]))
        return PreparedPilot(
            context,
            plan,
            PilotComputer(
                selected["id"], selected["name"], selected["platform"], selected["bot_name"]
            ),
            selected["revision"]
            if picture_kind is not None and picture_kind.picture_wire
            else None,
            bool(picture_kind and picture_kind.locates_pictures),
        )

    async def invoke(self, prepared: PreparedPilot) -> ToolOutcome:
        context = prepared.context
        claim = Claim(
            context.run,
            context.space,
            context.user,
            context.owner,
            context.attempt,
            context.thread,
            context.bot,
            context.audience,
        )
        decisions = Decisions(
            self._pool,
            self._policy,
            self._vault,
            context.space,
            context.user,
            claim=claim,
        )
        authority = _DatabaseAuthority(self._pool, prepared, self._policy, decisions)
        options = WatchOptions.load()
        watcher = PilotWatcher(self._pool, self._vault, self._policy, claim, options)
        found: list[Watching | None] = []

        async def watch(state: PilotWatchState) -> PilotCorrection | None:
            # The bot's model is looked up at the first look, not before the lane starts.
            if not found:
                found.append(await watcher.find())
            ready = found[0]
            return None if ready is None else await watcher.watch(ready, state)

        decider = _SystemOneDecider(
            decisions,
            authority,
            prepared.picture_revision,
            prepared.picture_locates,
            browser=prepared.computer.platform == "browser",
        )
        runner = PilotRunner(
            authority,
            _BrokerTransport(self._broker, prepared, authority),
            decider,
            watch,
            options.every,
            decider.guide,
        )
        try:
            result = await runner.run(prepared.plan)
        except asyncio.CancelledError:
            raise
        except (Failure, Problem, OSError, ValueError):
            return ToolOutcome({"error": "The fast computer plan could not continue."}, True)
        return ToolOutcome(cast("JsonValue", {"computer": prepared.computer.name, **result}))


def offered_decision_kinds(policy: Policy) -> tuple[str, ...]:
    if policy.values["DecisionModelKinds"] == "All":
        return tuple(KINDS)
    allowed = set(policy.values["AllowedDecisionModelKinds"].split(", "))
    return tuple(kind for kind in KINDS if kind in allowed)


def _browser_rule_arguments(
    prepared: PreparedPilot, tool: str, arguments: Mapping[str, object]
) -> dict[str, object]:
    values = {
        k: v
        for k, v in arguments.items()
        if k not in {"do", "window", "treeOnly"} and v is not None
    }
    action = arguments.get("do")
    if tool == "local.look":
        action = "read" if arguments.get("treeOnly") else "screenshot"
    elif action == "click" and arguments.get("twice"):
        action = "doubleClick"
    elif action == "scroll":
        amount = values.get("amount")
        if isinstance(amount, int) and 0 < amount <= 20:
            values["amount"] = amount * 100
    return {
        **values,
        "computer": prepared.computer.name,
        "tab": _tab(prepared.plan.window),
        "action": action,
    }


class _DatabaseAuthority:
    def __init__(
        self,
        pool: DatabasePool,
        prepared: PreparedPilot,
        policy: Policy,
        decisions: Decisions,
    ) -> None:
        self._pool = pool
        self._prepared = prepared
        self._policy = policy
        self._decisions = decisions

    async def check(self, tool: str, arguments: Mapping[str, object]) -> PilotPermission:
        context = self._prepared.context
        gated = "local.browser" if self._prepared.computer.platform == "browser" else tool
        if gated == "local.browser":
            arguments = _browser_rule_arguments(self._prepared, tool, arguments)
        builtin = _BUILTINS.get(gated)
        if builtin is None:
            return "refuse"
        claim = Claim(
            context.run,
            context.space,
            context.user,
            context.owner,
            context.attempt,
            context.thread,
            context.bot,
            context.audience,
        )
        async with TenantScope(
            self._pool.raw_pool, TenantContext(context.space, context.user)
        ).begin() as work:
            permission = await _authority_effect(
                work, context, gated, self._policy, self._prepared.plan.window
            )
            if permission != "allow":
                return permission
            rules = await RuleRuntime(self._policy).load(work, context.bot)
            subject = RuleSubject(
                "before_tool",
                gated,
                cast(ToolKind, builtin.sensitivity.lower()),
                dict(arguments),
            )
            if not rules.judgments_due(subject):
                decision = await tool_rule(
                    work, claim, rules, builtin, cast("JsonValue", dict(arguments))
                )
                return _rule_permission(decision, arguments)
        scores = await judgments(self._decisions, rules, subject)
        async with TenantScope(
            self._pool.raw_pool, TenantContext(context.space, context.user)
        ).begin() as work:
            if (
                await _authority_effect(
                    work, context, gated, self._policy, self._prepared.plan.window
                )
                != "allow"
            ):
                return "refuse"
            current = await RuleRuntime(self._policy).load(work, context.bot)
            if current.rules != rules.rules:
                return "refuse"
            decision = await tool_rule(
                work,
                claim,
                current,
                builtin,
                cast("JsonValue", dict(arguments)),
                scores=scores,
            )
            return _rule_permission(decision, arguments)

    async def check_batch(self, actions: tuple[PilotAction, ...]) -> PilotPermission:
        for action in actions:
            if action.step.get("do") == "wait":
                continue
            permission = await self.check(action.tool, action.step)
            if permission != "allow":
                return permission
        context = self._prepared.context
        async with TenantScope(
            self._pool.raw_pool, TenantContext(context.space, context.user)
        ).begin() as work:
            for action in actions:
                if action.step.get("do") == "wait":
                    continue
                gated = (
                    "local.browser"
                    if self._prepared.computer.platform == "browser"
                    else action.tool
                )
                if (
                    await _authority_effect(
                        work, context, gated, self._policy, self._prepared.plan.window
                    )
                    != "allow"
                ):
                    return "refuse"
        return "allow"

    async def interrupted(self) -> str | None:
        context = self._prepared.context
        async with TenantScope(
            self._pool.raw_pool, TenantContext(context.space, context.user)
        ).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT EXISTS(
                       SELECT 1 FROM tool_calls tc
                       JOIN runs r ON r.id=tc.run_id AND r.space_id=tc.space_id
                       JOIN runs root ON root.id=r.root_run_id AND root.space_id=r.space_id
                      WHERE tc.id=$1 AND tc.run_id=$2 AND tc.status='running'
                        AND r.status='running'
                        AND r.cancel_requested_at IS NULL AND r.lease_owner=$3 AND r.attempt=$4
                        AND r.lease_expires_at>clock_timestamp()
                        AND root.status='running' AND root.cancel_requested_at IS NULL
                        AND root.lease_owner=$3 AND root.attempt=$4
                        AND root.lease_expires_at>clock_timestamp()) active,
                     EXISTS(SELECT 1 FROM messages WHERE thread_id=$5 AND author_user_id=$6
                              AND position IS NULL AND shelved_at IS NULL AND NOT withheld
                              AND steers) steered""",
                context.tool_call,
                context.run,
                context.owner,
                context.attempt,
                context.thread,
                context.user,
            )
        if row is None or not row["active"]:
            return "device_gone"
        return "steered" if row["steered"] else None


class _BrokerTransport:
    supports_picture = True

    def __init__(
        self,
        broker: ConnectorBroker,
        prepared: PreparedPilot,
        authority: PilotAuthority | None = None,
    ) -> None:
        self._authority = authority
        self._broker = broker
        self._prepared = prepared

    async def read(self, window: str) -> PilotScreen:
        computer = self._prepared.computer
        context = self._prepared.context
        picture = False
        if self._authority is not None:
            if (
                await self._authority.check("local.look", {"window": window, "treeOnly": True})
                != "allow"
            ):
                raise OSError("Screen reading is not authorized.")
            picture = bool(
                self._prepared.picture_revision
                and await self._authority.check("local.look", {"window": window}) == "allow"
            )
        if computer.platform == "browser":
            request: dict[str, object] = {
                "action": "pilot",
                "picture": picture,
                "steps": [],
                "settleMs": 0,
                "side": 1024,
                "quality": 80,
                "tab": _tab(window),
                "bot": computer.bot_name,
                "botId": str(context.bot),
                "conversation": str(context.root_thread or context.thread),
                "run": str(context.root_run or context.run),
            }
            kind = "browser"
        else:
            request = {
                "run": context.run.hex,
                "conversation": context.thread.hex,
                "window": window,
                "treeOnly": not picture,
                "bot": computer.bot_name,
            }
            if picture:
                request.update(side=1024, quality=80)
            kind = "screen_look"
        answer = await self._job(kind, request)
        value = answer.result if isinstance(answer.result, dict) else {}
        if _reason(value) == "paused":
            raise _ScreenStopped("person_took_over", _note(value))
        if computer.platform == "browser" and (
            answer.is_error or value.get("stop") in ("refused", "ambiguous", "timeout")
        ):
            raise _ScreenStopped("needs_person", _note(value))
        if answer.is_error:
            raise OSError("The computer refused a screen read.")
        # Browser inputs use the tab's CSS viewport, even for a downscaled screenshot.
        screen = await _batch_screen(
            value, answer.picture if picture else None, browser=computer.platform == "browser"
        )
        if screen is None:
            raise OSError("The computer did not return a readable screen.")
        return screen

    async def act(
        self, window: str, action: PilotAction, *, picture: bool = False
    ) -> PilotActionResult:
        return await self.batch(window, (action,), picture=picture)

    async def single(self, window: str, action: PilotAction) -> PilotActionResult:
        """One old-compatible screen job, for a computer that does not know screen_queue."""
        computer = self._prepared.computer
        context = self._prepared.context
        if computer.platform == "browser":
            return PilotActionResult(
                False,
                None,
                "Update the browser extension to run fast plans.",
                False,
                0,
                "needs_person",
                True,
            )
        base: dict[str, object] = {
            "run": context.run.hex,
            "conversation": context.thread.hex,
            "window": window,
            "bot": computer.bot_name,
        }
        step = action.step
        if action.tool == "local.click":
            kind = "screen_click"
            request = {
                **base,
                "element": step.get("element"),
                "x": step.get("x"),
                "y": step.get("y"),
                "on": step.get("on"),
                "button": step.get("button") or "left",
                "twice": step.get("twice") is True,
            }
        elif action.tool == "local.type":
            kind = "screen_type"
            request = {
                **base,
                "element": step.get("element"),
                "on": step.get("on"),
                "text": step.get("text"),
            }
        elif action.tool == "local.key":
            kind = "screen_key"
            request = {**base, "keys": step.get("keys")}
        else:
            kind = "screen_scroll"
            request = {
                **base,
                "element": step.get("element"),
                "x": step.get("x"),
                "y": step.get("y"),
                "on": step.get("on"),
                "direction": step.get("direction"),
                "amount": step.get("amount"),
            }
        request = {key: value for key, value in request.items() if value is not None}
        answer = await self._job(kind, request)
        value = answer.result if isinstance(answer.result, dict) else {}
        if answer.is_error:
            return PilotActionResult(
                False,
                None,
                _note(value) or "The computer refused the action.",
                False,
                0,
                _reason(value),
                True,
            )
        done = value.get("done") is True or value.get("ok") is True
        return PilotActionResult(
            done,
            None,
            _note(value),
            False,
            1 if done else 0,
            _reason(value),
            True,
        )

    async def batch(
        self, window: str, actions: tuple[PilotAction, ...], *, picture: bool = False
    ) -> PilotActionResult:
        if not actions or len(actions) > _MAX_BATCH_STEPS:
            raise ValueError(f"A pilot batch must contain 1 to {_MAX_BATCH_STEPS} actions.")
        computer = self._prepared.computer
        context = self._prepared.context
        steps = [dict(action.step) for action in actions]
        if computer.platform == "browser":
            request: dict[str, object] = {
                "action": "pilot",
                "tab": _tab(window),
                "bot": computer.bot_name,
                "botId": str(context.bot),
                "conversation": str(context.root_thread or context.thread),
                "run": str(context.root_run or context.run),
                "steps": steps,
                "picture": bool(picture),
                "side": 1024,
                "quality": 80,
                "settleMs": 0,
            }
            kind = "browser"
        else:
            request = {
                "run": context.run.hex,
                "conversation": context.thread.hex,
                "window": window,
                "steps": steps,
                "bot": computer.bot_name,
                "settleMs": 0,
                "picture": bool(picture),
            }
            if picture:
                request.update(side=1024, quality=80)
            kind = "screen_click"
        answer = await self._job(kind, request)
        value = answer.result if isinstance(answer.result, dict) else {}
        if computer.platform == "browser":
            if answer.is_error and value.get("stop") not in ("refused", "timeout", "ambiguous"):
                return PilotActionResult(
                    False,
                    None,
                    _note(value) or "The browser did not confirm delivery.",
                    True,
                    0,
                    _reason(value) or "needs_person",
                    True,
                )
            ran = value.get("ran")
            stop = value.get("stop")
            if (
                not isinstance(ran, int)
                or isinstance(ran, bool)
                or not 0 <= ran <= len(actions)
                or stop not in ("done", "refused", "timeout", "ambiguous")
            ):
                return PilotActionResult(
                    False,
                    None,
                    "The browser did not confirm which steps ran. Read the tab before continuing.",
                    True,
                    0,
                    _reason(value),
                    True,
                )
            screen = await _batch_screen(value, answer.picture if picture else None, browser=True)
            reason = _reason(value)
            if stop == "refused" and reason != "paused":
                reason = "needs_person"
            return PilotActionResult(
                stop == "done" and ran == len(actions),
                screen,
                _note(value),
                stop == "ambiguous" or stop == "done" and ran != len(actions),
                ran,
                reason,
                True,
            )
        if answer.is_error and value == {"error": "Unknown job kind."}:
            return PilotActionResult(False, None, _note(value), False, 0, _reason(value), False)
        if answer.is_error:
            return PilotActionResult(False, None, _note(value), True, 0, _reason(value), True)
        ran, stop = value.get("ran"), value.get("stop")
        screen = await _batch_screen(value, answer.picture if picture else None, browser=False)
        if not isinstance(ran, int) or isinstance(ran, bool) or not 0 <= ran <= len(actions):
            return PilotActionResult(
                False, screen, "The computer did not confirm the action.", True, 0, None, True
            )
        if stop not in ("done", "refused", "timeout", "ambiguous"):
            return PilotActionResult(
                False, screen, "The computer returned an unknown stop.", True, 0, None, True
            )
        return PilotActionResult(
            stop == "done" and ran == len(actions),
            screen,
            _note(value),
            stop == "ambiguous" or stop == "done" and ran != len(actions),
            ran,
            _reason(value),
            True,
        )

    async def _job(self, kind: str, request: Mapping[str, object]) -> JobResult:
        context = self._prepared.context
        job = await self._broker.queue(
            context.space,
            context.user,
            self._prepared.computer.id,
            context.tool_call,
            kind,
            dict(request),
            bot_id=context.bot,
            unattended=context.unattended,
            shared=context.shared,
        )
        answer = await self._broker.wait_result(
            context.space, context.user, job, timeout_seconds=100 if "steps" in request else 30
        )
        if answer is None:
            raise OSError("The computer did not answer the pilot job.")
        return answer


class _SystemOneDecider:
    def __init__(
        self,
        decisions: Decisions,
        authority: PilotAuthority,
        revision: str | None,
        locates_pictures: bool = False,
        *,
        browser: bool = False,
    ) -> None:
        self._browser = browser
        self._decisions = decisions
        self._authority = authority
        self._revision = revision
        self._locates_pictures = locates_pictures
        # The bot's own model's latest correction, never anything a screen said.
        self.guidance: str | None = None

    def guide(self, guidance: str | None) -> None:
        self.guidance = guidance

    async def review(
        self, plan: PilotPlan, step: PilotStep, action: PilotAction, screen: PilotScreen
    ) -> bool:
        answer = await self._ask(
            plan,
            step,
            screen,
            [
                {
                    "type": "noul",
                    "instructions": (
                        "Is this exact action routine, reversible, and free of any send, submit, "
                        "purchase, delete, permission, or publication effect?"
                    ),
                }
            ],
            action=json.dumps(action.step, separators=(",", ":")),
        )
        score = probability(answer.get("q1"))
        return score is not None and score >= max(0.8, plan.minimum_confidence)

    async def choose(
        self,
        plan: PilotPlan,
        step: PilotStep,
        screen: PilotScreen,
        offered: frozenset[str],
    ) -> PilotAction | None:
        action, _ = await self._choose_with_ahead(plan, step, (), screen, offered)
        return action

    async def choose_ahead(
        self,
        plan: PilotPlan,
        step: PilotStep,
        later: tuple[tuple[int, PilotStep], ...],
        screen: PilotScreen,
        offered: frozenset[str],
    ) -> tuple[PilotAction | None, tuple[PilotAhead, ...]]:
        return await self._choose_with_ahead(plan, step, later, screen, offered)

    async def _choose_with_ahead(
        self,
        plan: PilotPlan,
        step: PilotStep,
        later: tuple[tuple[int, PilotStep], ...],
        screen: PilotScreen,
        offered: frozenset[str],
    ) -> tuple[PilotAction | None, tuple[PilotAhead, ...]]:
        candidates = _candidates(screen, step, offered)
        if not _tree_names_candidate(screen):
            return await self._choose_by_sight(plan, step, screen, offered), ()
        if not candidates:
            return None, ()
        question = choice("Choose the single safest action that advances this step.", *candidates)
        questions: list[dict[str, object]] = [question]
        planned: list[
            tuple[
                int,
                PilotStep,
                int,
                int,
                dict[str, object],
                dict[str, object],
                dict[str, PilotAction],
            ]
        ] = []
        next_question = 2
        for offset, later_step in later:
            later_candidates = _candidates(screen, later_step, offered)
            if not later_candidates:
                break
            if not any(
                candidate.tool in {"local.click", "local.type"}
                for candidate in later_candidates.values()
            ):
                break
            risk_question: dict[str, object] = {
                "type": "noul",
                "instructions": (
                    f"Could the next action for `step{offset + 1}` write persistent data, send, "
                    "pay, buy, delete, submit, publish, or change permissions?"
                ),
            }
            action_question = choice(
                f"Once this step is done, which action carries out `step{offset + 1}`? "
                "Choose none when its control is not on the screen now.",
                *later_candidates,
                "none",
            )
            questions.extend((risk_question, action_question))
            planned.append(
                (
                    offset,
                    later_step,
                    next_question,
                    next_question + 1,
                    risk_question,
                    action_question,
                    later_candidates,
                )
            )
            next_question += 2
        answer = await self._ask(plan, step, screen, questions)
        selected = _strong_choice(answer.get("q1"), question, max(0.6, plan.minimum_confidence))
        picked = candidates.get(selected) if selected is not None else None
        if picked is None:
            return await self._choose_by_sight(plan, step, screen, offered), ()
        ahead: list[PilotAhead] = []
        for (
            offset,
            later_step,
            risk_number,
            action_number,
            _,
            action_question,
            later_candidates,
        ) in planned:
            risk = probability(answer.get(f"q{risk_number}"))
            if risk is None or risk >= _RISKY_FLOOR:
                break
            chosen = _strong_choice(
                answer.get(f"q{action_number}"),
                action_question,
                max(_AHEAD_TARGET, plan.minimum_confidence),
            )
            if chosen is None or chosen == "none" or chosen not in later_candidates:
                break
            wire = _ahead_action(later_candidates[chosen], later_step, screen)
            if wire is None:
                break
            ahead.append(PilotAhead(offset, later_step, wire, _said(later_step, wire)))
        return picked, tuple(ahead)

    async def _choose_by_sight(
        self,
        plan: PilotPlan,
        step: PilotStep,
        screen: PilotScreen,
        offered: frozenset[str],
    ) -> PilotAction | None:
        if (
            screen.picture is None
            or screen.width is None
            or screen.height is None
            or self._revision is None
        ):
            return None
        verbs = ["wait", "other"]
        if step.hold_ms is not None and "local.click" in offered:
            verbs.insert(0, "hold")
        elif "local.click" in offered:
            verbs.insert(0, "click")
            if not self._browser and step.inputs and "local.type" in offered:
                verbs.insert(1, "type")
        if step.hold_ms is None and "local.scroll" in offered:
            verbs[1:1] = ["scroll down", "scroll up"]
        target = redact(step.hint or step.intent)[:300]
        spot: dict[str, object] = (
            {"type": "box", "instructions": f"Locate `{target}` in `picture`."}
            if self._locates_pictures
            else choice(
                "The picture is a 6 by 6 grid, columns A-F and rows 1-6. Which cell "
                f"contains the center of `{target}`?",
                *_GRID_CELLS,
                "none",
            )
        )
        verb = choice(
            "Choose the single safe next action for `step`; choose other when none fits.",
            *verbs,
        )
        questions: list[dict[str, object]] = [
            {
                "type": "noul",
                "instructions": (
                    "Does `picture` show an unrelated app or page where neither `step` nor "
                    "`goal` can be carried out?"
                ),
            },
            {
                "type": "noul",
                "instructions": (
                    "Does `picture` show a sign-in, captcha, permission prompt, or error that "
                    "must be handled before `step`?"
                ),
            },
            {
                "type": "noul",
                "instructions": (
                    "Could the next action write persistent data, send, pay, buy, delete, "
                    "submit, publish, or change permissions?"
                ),
            },
            {
                "type": "noul",
                "instructions": f"Is `{target}` visible in `picture`?",
            },
            spot,
            verb,
        ]
        input_question = None
        if "type" in verbs:
            input_question = choice(
                "Which declared input is typed? Choose none when none fits.",
                *step.inputs,
                "none",
            )
            questions.append(input_question)
        answer = await self._ask(
            plan,
            step,
            screen,
            questions,
        )
        selected = _strong_choice(answer.get("q6"), verb, max(0.5, plan.minimum_confidence))
        if selected in {None, "other"} or (self._browser and selected == "type"):
            return None
        lost = probability(answer.get("q1"))
        blocked = probability(answer.get("q2"))
        risky = probability(answer.get("q3"))
        if (
            (lost is not None and lost >= 0.7)
            or (blocked is not None and blocked >= 0.7)
            or (risky is not None and risky >= 0.5)
        ):
            return None
        if selected == "wait":
            return PilotAction("local.scroll", {"do": "wait", "ms": 500})
        if selected in {"scroll down", "scroll up"}:
            return PilotAction(
                "local.scroll",
                {"do": "scroll", "direction": selected.removeprefix("scroll "), "amount": 3},
            )
        seen = probability(answer.get("q4"))
        if (
            risky is None
            or risky >= 0.5
            or seen is None
            or seen < max(0.8, plan.minimum_confidence)
        ):
            return None
        point = _sight_point(
            answer.get("q5"),
            spot,
            screen.width,
            screen.height,
            self._locates_pictures,
            plan.minimum_confidence,
        )
        if point is None:
            return None
        x, y = point
        if selected == "hold" and step.hold_ms is not None:
            return PilotAction(
                "local.click",
                {
                    "do": "touch",
                    "strokes": [
                        {
                            "points": [{"x": x, "y": y}],
                            "ms": step.hold_ms,
                            "startMs": 0,
                            "holdMs": 0,
                        }
                    ],
                },
            )
        if selected == "type" and input_question is not None:
            input_name = _strong_choice(
                answer.get("q7"), input_question, max(0.5, plan.minimum_confidence)
            )
            text = step.inputs.get(input_name or "")
            if text is None:
                return None
            return PilotAction(
                "local.click",
                {"do": "click", "x": x, "y": y, "button": "left"},
                (PilotAction("local.type", {"do": "type", "element": None, "text": text}),),
            )
        return PilotAction("local.click", {"do": "click", "x": x, "y": y, "button": "left"})

    async def complete(self, plan: PilotPlan, step: PilotStep, screen: PilotScreen) -> bool:
        answer = await self._ask(
            plan,
            step,
            screen,
            [{"type": "noul", "instructions": "Does the screen show the expected result?"}],
        )
        score = probability(answer.get("q1"))
        return score is not None and score >= max(0.8, plan.minimum_confidence)

    async def collect(
        self, plan: PilotPlan, step: PilotStep, screen: PilotScreen, collect: PilotCollect
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        lines = tuple(line for line in screen.tree.splitlines() if line.strip())[:_MAX_LINES]
        if not lines:
            return (), ()
        questions: list[dict[str, object]] = [
            {"type": "noul", "instructions": f"Does line {index + 1} match what should be kept?"}
            for index in range(len(lines))
        ]
        answer = await self._ask(plan, step, screen, questions, action=collect.keep)
        yes: list[str] = []
        maybe: list[str] = []
        for index, line in enumerate(lines):
            score = probability(answer.get(f"q{index + 1}"))
            if score is not None and score >= _KEEP_FLOOR:
                yes.append(line[:500])
            elif score is None or score > _DROP_FLOOR:
                maybe.append(line[:500])
        return tuple(yes), tuple(maybe)

    async def _ask(
        self,
        plan: PilotPlan,
        step: PilotStep,
        screen: PilotScreen,
        questions: list[dict[str, object]],
        *,
        action: str = "",
    ) -> dict[str, object]:
        if screen.picture is not None and (
            not self._revision
            or await self._authority.interrupted()
            or await self._authority.check("local.look", {"window": plan.window}) != "allow"
        ):
            raise Failure("screen access changed")
        snapshot = await self._decisions.snapshot()
        if snapshot is None or (
            screen.picture is not None and snapshot[0]["revision"] != self._revision
        ):
            raise Failure("decision model unavailable")
        return await self._decisions.ask_pilot(
            {
                "goal": redact(plan.goal)[:500],
                "step": redact(step.intent)[:300],
                "expect": redact(step.expect or "")[:300],
                "hint": redact(step.hint or "")[:300],
                "inputs": redact(
                    "\n".join(f"{name}: {value}" for name, value in step.inputs.items())
                )[:2_000],
                "action": redact(action)[:2_000],
                "screen": redact(screen.tree)[:_MAX_TREE],
            }
            | ({"guidance": redact(self.guidance)[:300]} if self.guidance else {}),
            questions,
            snapshot=snapshot,
            picture=screen.picture,
        )


_OFFERED = frozenset({"local.click", "local.type", "local.key", "local.scroll"})
_BUILTINS = {tool.name: tool for tool in builtins()}
_GRID_CELLS = tuple(f"{column}{row}" for row in range(1, 7) for column in "ABCDEF")


def _tree_names_candidate(screen: PilotScreen) -> bool:
    return any(_LABEL.match(line) for line in screen.tree.splitlines()[:40])


def _permission_reason(permission: PilotPermission) -> str:
    return "needs_person" if permission == "ask" else "needs_planner"


def _accepts_picture(method: object) -> bool:
    try:
        parameters = inspect.signature(cast(Callable[..., object], method)).parameters
    except (TypeError, ValueError):
        return False
    return "picture" in parameters or any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    )


def _uses_point(step: Mapping[str, object]) -> bool:
    if step.get("x") is not None or step.get("y") is not None:
        return True
    strokes = step.get("strokes")
    if isinstance(strokes, list):
        for stroke in strokes:
            if not isinstance(stroke, dict):
                continue
            points = stroke.get("points")
            if isinstance(points, list) and any(
                isinstance(point, dict) and point.get("x") is not None for point in points
            ):
                return True
    return False


def _watches(step: Mapping[str, object]) -> bool:
    if any(step.get(name) is not None for name in ("see", "gone", "on")):
        return True
    strokes = step.get("strokes")
    if isinstance(strokes, list):
        for stroke in strokes:
            if not isinstance(stroke, dict):
                continue
            points = stroke.get("points")
            if isinstance(points, list) and any(
                isinstance(point, dict) and point.get("on") is not None for point in points
            ):
                return True
    return False


def _action_longest_ms(step: Mapping[str, object]) -> int:
    total = int(cast(int, step.get("waitMs") or 0)) + int(cast(int, step.get("ms") or 0))
    longest = 0
    strokes = step.get("strokes")
    if isinstance(strokes, list):
        for stroke in strokes:
            if not isinstance(stroke, dict):
                continue
            longest = max(
                longest,
                int(cast(int, stroke.get("startMs") or 0))
                + int(cast(int, stroke.get("holdMs") or 0))
                + int(cast(int, stroke.get("ms") or 0)),
            )
    return total + longest


def _candidate_line(screen: PilotScreen, label: str) -> str | None:
    for line in screen.tree.splitlines()[:40]:
        match = _LABEL.match(line)
        if match and (match.group(1) or match.group(2)) == label:
            return match.group(3)
    return None


def _ahead_action(
    candidate: PilotAction, later_step: PilotStep, screen: PilotScreen
) -> PilotAction | None:
    if candidate.tool not in {"local.click", "local.type"}:
        return None
    element = candidate.step.get("element")
    if not isinstance(element, str):
        return None
    words = (_candidate_line(screen, element) or "").strip()
    if not words or len(words) > 120 or "\0" in words:
        return None
    quoted = re.search(r'"([^"\[\]]{2,118})"', words)
    target = quoted.group(1) if quoted is not None else words
    if _WRITE_TARGET.match(target.strip(' "')):
        return None
    lines = [
        match.group(3)
        for line in screen.tree.splitlines()[:40]
        if (match := _LABEL.match(line)) is not None
    ]
    if sum(1 for text in lines if target.casefold() in text.casefold()) != 1:
        return None
    if candidate.tool == "local.click":
        return PilotAction(
            "local.click",
            {
                "do": "click",
                "on": target,
                "button": "left",
                "twice": False,
                "waitMs": _AHEAD_WAIT_MS,
            },
        )
    text = candidate.step.get("text")
    if not isinstance(text, str) or text not in later_step.inputs.values():
        return None
    return PilotAction(
        "local.type",
        {"do": "type", "on": target, "text": text, "waitMs": _AHEAD_WAIT_MS},
    )


async def _batch_screen(
    value: Mapping[str, object], picture: bytes | None, *, browser: bool
) -> PilotScreen | None:
    tree = value.get("tree")
    frame = None
    if picture:
        fitted = await fit_image(picture)
        if fitted and fitted[1] in {"image/png", "image/jpeg"}:
            frame = fitted[0]
    if not isinstance(tree, str) and frame is None:
        return None
    width = value.get("cssWidth") if browser else value.get("width")
    height = value.get("cssHeight") if browser else value.get("height")
    if not (
        isinstance(width, int)
        and not isinstance(width, bool)
        and isinstance(height, int)
        and not isinstance(height, bool)
        and width > 0
        and height > 0
    ):
        width = value.get("width")
        height = value.get("height")
    if not (
        isinstance(width, int)
        and not isinstance(width, bool)
        and isinstance(height, int)
        and not isinstance(height, bool)
        and width > 0
        and height > 0
    ):
        width = None
        height = None
    return PilotScreen(
        tree[:_MAX_TREE] if isinstance(tree, str) else "",
        _note(value),
        frame,
        width if isinstance(width, int) else None,
        height if isinstance(height, int) else None,
    )


def _strong_choice(
    answer: object, question: dict[str, object], floor: float, margin: float = 0.15
) -> str | None:
    selected = best(answer, question)
    if selected is None or not isinstance(answer, dict):
        return None
    values = answer.get("probabilities")
    if not isinstance(values, dict):
        return None
    ranked = sorted(cast(dict[str, float], values).items(), key=lambda item: (-item[1], item[0]))
    lead = ranked[0][1] - (ranked[1][1] if len(ranked) > 1 else 0)
    if selected == "none":
        return None
    return selected if ranked[0][1] >= floor and lead >= margin else None


def _sight_point(
    answer: object,
    question: dict[str, object],
    width: int,
    height: int,
    locates: bool,
    minimum_confidence: float,
) -> tuple[int, int] | None:
    if locates:
        found = box(answer)
        if found is None:
            return None
        left, top, right, bottom, confidence = found
        if confidence is not None and confidence < max(0.2, minimum_confidence):
            return None
        across, down = (left + right) / 2, (top + bottom) / 2
    else:
        cell = _strong_choice(answer, question, max(0.6, minimum_confidence))
        if cell not in _GRID_CELLS:
            return None
        column, row = ord(cell[0]) - ord("A"), int(cell[1]) - 1
        across, down = (column + 0.5) / 6, (row + 0.5) / 6
    return min(width - 1, round(across * width)), min(height - 1, round(down * height))


async def _authority_effect(
    work: TenantWork, context: PilotContext, tool: str, policy: Policy = DEFAULT, window: str = ""
) -> PilotPermission:
    if not policy.enabled("AllowScreenPilot"):
        return "refuse"
    if tool == "local.browser" and (
        context.unattended
        or context.shared
        or context.audience != context.user
        or not policy.enabled("AllowLocalScreen")
        or not policy.enabled("AllowLocalConnectors")
    ):
        return "refuse"
    effect = await work.connection.fetchval(
        """SELECT target.effect FROM tool_calls tc
             JOIN runs r ON r.id=tc.run_id AND r.space_id=tc.space_id
             JOIN runs root ON root.id=r.root_run_id AND root.space_id=r.space_id
             JOIN threads h ON h.id=root.thread_id AND h.space_id=r.space_id
             JOIN spaces s ON s.id=r.space_id
             JOIN decision_connections d ON d.space_id=s.id AND d.status='ready'
             JOIN tools action ON action.space_id=r.space_id AND action.name=$8 AND action.source_kind='builtin'
                 AND action.state='available'
             JOIN effective_grants(r.bot_id) target ON target.tool_id=action.id
             JOIN tools sight ON sight.space_id=r.space_id AND sight.source_kind='builtin'
                  AND sight.name=CASE WHEN $8='local.browser' THEN 'local.browser' ELSE 'local.look' END AND sight.state='available'
                 JOIN effective_grants(r.bot_id) own ON own.tool_id=sight.id
            WHERE tc.id=$1 AND tc.run_id=$2 AND tc.status='running'
              AND d.kind=ANY($9::text[])
              AND (($8='local.browser' AND tc.tool_name IN ('local.browser','local_browser')
                    AND tc.arguments->>'action'='pilot' AND tc.arguments->>'tab'=$10
                    AND root.trigger='message' AND h.audience_user_id=r.principal_user_id
                    AND r.principal_user_id=root.principal_user_id)
                   OR ($8<>'local.browser' AND tc.tool_name IN ('local.pilot','local_pilot')))
              AND r.bot_id=$3 AND r.principal_user_id=$4 AND r.thread_id=$5
              AND r.status='running' AND r.cancel_requested_at IS NULL
              AND r.lease_owner=$6 AND r.attempt=$7
              AND r.lease_expires_at>clock_timestamp()
              AND root.status='running' AND root.cancel_requested_at IS NULL
              AND root.lease_owner=$6 AND root.attempt=$7
              AND root.lease_expires_at>clock_timestamp()
              AND own.effect='allow'
              AND coalesce((s.settings->>'fast_computer_use')::boolean,false)""",
        context.tool_call,
        context.run,
        context.bot,
        context.user,
        context.thread,
        context.owner,
        context.attempt,
        tool,
        list(offered_decision_kinds(policy)),
        window,
    )
    if effect == "allow":
        return "allow"
    return "ask" if effect == "ask" else "refuse"


def _rule_permission(
    decision: RuleDecision | None, arguments: Mapping[str, object]
) -> PilotPermission:
    if decision is None:
        return "allow"
    if decision.effect == "ask":
        return "ask"
    if decision.effect == "redact" and decision.redacted_json == dict(arguments):
        return "allow"
    return "refuse"


def _batch(steps: list[PilotStep], index: int, remaining: int) -> tuple[PilotAction, ...]:
    actions: list[PilotAction] = []
    for step in steps[index : index + max(0, min(remaining, _MAX_BATCH_STEPS))]:
        if step.move is None or not step.routine or step.commit or _requires_planner(step):
            break
        action = _exact_action(step)
        if actions and (
            _uses_point(action.step)
            and any(_watches(sent.step) for sent in actions)
            or _watches(action.step)
            and any(_uses_point(sent.step) for sent in actions)
        ):
            break
        actions.append(action)
    return tuple(actions)


def _exact_action(step: PilotStep) -> PilotAction:
    move = cast(PilotMove, step.move)
    tool = _tool(move.action)
    return PilotAction(tool, _wire_move(move))


def _wire_move(move: PilotMove) -> dict[str, object]:
    values = move.values
    watched = any(values.get(name) is not None for name in ("see", "gone", "on", "toOn"))
    base: dict[str, object] = {
        name: values[name] for name in ("see", "gone") if values.get(name) is not None
    }
    if watched:
        base["waitMs"] = values.get("waitMs", 2_000)
    action = move.action
    if action in {"tap", "double_tap", "right_click"}:
        return {
            **base,
            "do": "click",
            **_at(values),
            "button": "right" if action == "right_click" else "left",
            "twice": action == "double_tap",
        }
    if action in {"long_press", "hold"}:
        return {
            **base,
            "do": "touch",
            "strokes": [
                {
                    "points": [_point(values)],
                    "ms": values.get("ms", 650),
                    "startMs": 0,
                    "holdMs": 0,
                }
            ],
        }
    if action in {"swipe", "drag", "pinch_in", "pinch_out"}:
        return {**base, "do": "touch", "strokes": _gesture(move)}
    if action == "touch":
        return {**base, "do": "touch", "strokes": values["fingers"]}
    if action == "type":
        return {**base, "do": "type", "on": values.get("on"), "text": values["text"]}
    if action == "key":
        return {**base, "do": "key", "keys": values["keys"]}
    if action == "scroll":
        return {
            **base,
            "do": "scroll",
            **_at(values),
            "direction": values["direction"],
            "amount": values.get("amount", 3),
        }
    return {**base, "do": "wait", "ms": values["ms"]}


def _gesture(move: PilotMove) -> list[dict[str, object]]:
    values = move.values
    start = _point(values)
    duration = values.get("ms")
    if move.action == "drag":
        return [
            {
                "points": [start, _point(values, prefix="to")],
                "ms": duration or 500,
                "holdMs": 650,
            }
        ]
    if move.action == "swipe":
        if values.get("direction") is not None:
            dx, dy = {
                "up": (0.0, -0.6),
                "down": (0.0, 0.6),
                "left": (-0.6, 0.0),
                "right": (0.6, 0.0),
            }[cast(str, values["direction"])]
            start = {**start, "dx": -dx / 2, "dy": -dy / 2}
            end = {**_point(values), "dx": dx / 2, "dy": dy / 2}
        else:
            end = _point(values, prefix="to")
        return [{"points": [start, end], "ms": duration or 250}]
    far, near = (0.3, 0.05) if move.action == "pinch_in" else (0.05, 0.3)
    return [
        {
            "points": [{**start, "dx": -far}, {**start, "dx": -near}],
            "ms": duration or 400,
        },
        {
            "points": [{**start, "dx": far}, {**start, "dx": near}],
            "ms": duration or 400,
        },
    ]


def _at(values: Mapping[str, object]) -> dict[str, object]:
    return {name: values[name] for name in ("on", "x", "y") if values.get(name) is not None}


def _point(values: Mapping[str, object], *, prefix: str = "") -> dict[str, object]:
    on = f"{prefix}On" if prefix else "on"
    x = f"{prefix}X" if prefix else "x"
    y = f"{prefix}Y" if prefix else "y"
    return {
        name: value
        for name, value in (("on", values.get(on)), ("x", values.get(x)), ("y", values.get(y)))
        if value is not None
    }


def _tool(action: str) -> str:
    if action == "type":
        return "local.type"
    if action == "key":
        return "local.key"
    if action in {"scroll", "wait"}:
        return "local.scroll"
    return "local.click"


def _requires_planner(step: PilotStep) -> bool:
    move = step.move
    if move is None:
        return False
    target = move.values.get("on")
    if isinstance(target, str) and _WRITE_TARGET.match(target.strip(' "')):
        return True
    keys = move.values.get("keys")
    return isinstance(keys, list) and any(
        isinstance(key, str) and key.casefold() in {"delete", "enter", "return"} for key in keys
    )


def _candidates(
    screen: PilotScreen, step: PilotStep, offered: frozenset[str]
) -> dict[str, PilotAction]:
    result: dict[str, PilotAction] = {}
    labels: list[tuple[str, str]] = []
    for line in screen.tree.splitlines()[:40]:
        match = _LABEL.match(line)
        if match:
            labels.append((match.group(1) or match.group(2), match.group(3)[:120]))
    if step.hold_ms is not None:
        for index, (label, _) in enumerate(labels[:30]):
            result[f"hold_{index}"] = PilotAction(
                "local.click",
                {
                    "do": "touch",
                    "strokes": [
                        {
                            "points": [{"element": label}],
                            "ms": step.hold_ms,
                            "startMs": 0,
                            "holdMs": 0,
                        }
                    ],
                },
            )
        result["wait_released"] = PilotAction("local.scroll", {"do": "wait", "ms": step.hold_ms})
        return result
    if "local.click" in offered:
        for index, (label, _) in enumerate(labels[:30]):
            result[f"tap_{index}"] = PilotAction(
                "local.click", {"do": "click", "element": label, "button": "left"}
            )
    if "local.type" in offered:
        for input_name, text in list(step.inputs.items())[:4]:
            for index, (label, _) in enumerate(labels[:10]):
                result[f"type_{input_name}_{index}"] = PilotAction(
                    "local.type", {"do": "type", "element": label, "text": text}
                )
    if "local.scroll" in offered:
        result["scroll_down"] = PilotAction(
            "local.scroll", {"do": "scroll", "direction": "down", "amount": 3}
        )
        result["scroll_up"] = PilotAction(
            "local.scroll", {"do": "scroll", "direction": "up", "amount": 3}
        )
    return dict(list(result.items())[:64])


def _result(
    reason: str,
    step: PilotStep | None,
    completed: int,
    actions: int,
    screen: PilotScreen | None,
    collected: list[str],
    unsure: list[str],
    note: str | None = None,
) -> dict[str, object]:
    return {
        "reason": reason,
        "step": step.id if step is not None else None,
        "stepsDone": completed,
        "actions": actions,
        "collected": collected or None,
        "unsure": unsure or None,
        "screen": screen.tree if screen is not None else None,
        "note": note if note is not None else screen.note if screen is not None else None,
    }


async def _watched(watch: PilotWatch, state: PilotWatchState) -> PilotCorrection | None:
    try:
        return await watch(state)
    except asyncio.CancelledError:
        raise
    except Exception as error:  # noqa: BLE001 - the watcher is advice; without it the lane goes on.
        _LOG.info("The fast lane's watcher gave no answer: %s", type(error).__name__)
        return None


def _said(step: PilotStep, action: PilotAction | None = None) -> str:
    """One trace line: the step and what was done, as the watcher reads it."""
    if action is not None:
        values = action.step
        done = values.get("do") or action.tool
        target = values.get("on")
    elif step.move is not None:
        values = _wire_move(step.move)
        done = step.move.action
        target = step.move.values.get("on")
    else:
        values = {}
        done = ""
        target = None
    return _bound(f"{step.id}: {done}" + (f' "{target}"' if isinstance(target, str) else ""))


def _bound(text: str) -> str:
    said = redact(text)
    return said if len(said) <= _MAX_SAID else f"{said[: _MAX_SAID - len(_CUT)]}{_CUT}"


def _media_type(picture: bytes) -> str:
    return "image/png" if picture.startswith(b"\x89PNG") else "image/jpeg"


def _tab(window: str) -> int:
    value = window.removeprefix("browser:")
    try:
        tab = int(value)
    except ValueError as error:
        raise ValueError("A browser plan needs its numeric tab id as window.") from error
    if tab < 0:
        raise ValueError("A browser tab id cannot be negative.")
    return tab


def _note(value: Mapping[str, object]) -> str | None:
    note = value.get("note") or value.get("error")
    return note[:500] if isinstance(note, str) and note else None


def _reason(value: Mapping[str, object]) -> str | None:
    reason = value.get("reason")
    return reason[:100] if isinstance(reason, str) and reason else None


def _limit(value: str) -> int:
    return 2_147_483_647 if value.casefold().replace(" ", "") == "nolimit" else int(value)
