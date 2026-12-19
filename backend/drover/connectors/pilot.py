"""Bounded local.pilot execution with per-action lease and grant fences."""

from __future__ import annotations

import asyncio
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
from drover.policy import Policy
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
_LABEL = re.compile(r"^\s*\[([^\]\r\n]{1,120})\]\s*(.*)$")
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
    version: int = 0
    guidance: str | None = None
    trace: list[str] = field(default_factory=list)
    watched_at: int = 0
    # The pending look, the step index and the steps' version it was asked about.
    watching: tuple[asyncio.Task[PilotCorrection | None], int, int] | None = None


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
        flight = _Flight(list(plan.steps))
        try:
            return await self._fly(plan, flight)
        finally:
            if flight.watching is not None:
                flight.watching[0].cancel()
                await asyncio.gather(flight.watching[0], return_exceptions=True)

    async def _fly(self, plan: PilotPlan, flight: _Flight) -> dict[str, object]:
        started = time.monotonic()
        actions = 0
        completed = 0
        collected: list[str] = []
        unsure: list[str] = []
        screen: PilotScreen | None = None
        index = 0
        while index < len(flight.steps):
            step = flight.steps[index]
            action: PilotAction | None
            interrupted = await self._authority.interrupted()
            if interrupted is not None:
                return _result(interrupted, step, completed, actions, screen, collected, unsure)
            if actions >= plan.max_actions or time.monotonic() - started >= plan.max_seconds:
                return _result("budget", step, completed, actions, screen, collected, unsure)
            stopped = self._corrected(flight, index, boundary=True)
            if stopped is not None:
                return _result(
                    "needs_planner", step, completed, actions, screen, collected, unsure, stopped
                )
            step = flight.steps[index]
            if step.commit or _requires_planner(step):
                return _result("needs_planner", step, completed, actions, screen, collected, unsure)
            batch = _batch(flight.steps, index, plan.max_actions - actions)
            if len(batch) > 1:
                permission = await self._authority.check_batch(batch)
                if permission != "allow":
                    reason = "needs_person" if permission == "ask" else "needs_planner"
                    return _result(reason, step, completed, actions, screen, collected, unsure)
                interrupted = await self._authority.interrupted()
                if interrupted is not None:
                    return _result(interrupted, step, completed, actions, screen, collected, unsure)
                stopped = self._corrected(flight, index, boundary=False)
                if stopped is not None:
                    return _result(
                        "needs_planner",
                        step,
                        completed,
                        actions,
                        screen,
                        collected,
                        unsure,
                        stopped,
                    )
                result = await self._transport.batch(plan.window, batch)
                ran = min(result.ran, len(batch))
                for done in flight.steps[index : index + ran]:
                    flight.trace.append(_said(done))
                actions += ran
                completed += ran
                index += ran
                screen = result.screen or screen
                if result.stop_reason == "paused":
                    return _result(
                        "person_took_over",
                        flight.steps[index] if index < len(flight.steps) else None,
                        completed,
                        actions,
                        screen,
                        collected,
                        unsure,
                    )
                if result.ambiguous or not result.done:
                    return _result(
                        "needs_person" if result.ambiguous else "stuck",
                        flight.steps[index] if index < len(flight.steps) else None,
                        completed,
                        actions,
                        screen,
                        collected,
                        unsure,
                    )
                self._start_watching(plan, flight, index, screen, actions)
                continue
            if step.collect is not None:
                outcome = await self._gather(plan, step, step.collect, actions)
                actions += outcome[0]
                screen = outcome[1]
                collected.extend(outcome[2])
                unsure.extend(outcome[3])
                if outcome[4] is not None:
                    return _result(outcome[4], step, completed, actions, screen, collected, unsure)
                flight.trace.append(
                    _bound(f"{step.id}: kept {len(collected)}, unsure of {len(unsure)}")
                )
                completed += 1
                index += 1
                self._start_watching(plan, flight, index, screen, actions)
                continue
            recovered = False
            while True:
                action, screen, stopped_by = await self._choose(plan, step, screen)
                if stopped_by is not None:
                    return _result(stopped_by, step, completed, actions, screen, collected, unsure)
                if action is None:
                    return _result("stuck", step, completed, actions, screen, collected, unsure)
                sequence = (action, *action.followups)
                if actions + len(sequence) > plan.max_actions:
                    return _result("budget", step, completed, actions, screen, collected, unsure)
                last_result: PilotActionResult | None = None
                for dispatched in sequence:
                    permission = (
                        "allow"
                        if dispatched.step.get("do") == "wait"
                        else await self._permission(dispatched.tool, dispatched.step)
                    )
                    if permission != "allow":
                        reason = "needs_person" if permission == "ask" else "needs_planner"
                        return _result(reason, step, completed, actions, screen, collected, unsure)
                    interrupted = await self._authority.interrupted()
                    if interrupted is not None:
                        return _result(
                            interrupted, step, completed, actions, screen, collected, unsure
                        )
                    stopped = self._corrected(flight, index, boundary=False)
                    if stopped is not None:
                        return _result(
                            "needs_planner",
                            step,
                            completed,
                            actions,
                            screen,
                            collected,
                            unsure,
                            stopped,
                        )
                    last_result = await self._transport.act(plan.window, dispatched)
                    flight.trace.append(_said(step, dispatched))
                    actions += max(1, last_result.ran)
                    screen = last_result.screen or screen
                    self._start_watching(plan, flight, index, screen, actions)
                    if last_result.stop_reason == "paused":
                        return _result(
                            "person_took_over",
                            step,
                            completed,
                            actions,
                            screen,
                            collected,
                            unsure,
                        )
                    if last_result.ambiguous or not last_result.done:
                        break
                if last_result is None:
                    return _result("stuck", step, completed, actions, screen, collected, unsure)
                # The step was acted on and not yet checked: a boundary where the watcher may re-aim it.
                version = flight.version
                stopped = self._corrected(flight, index, boundary=True)
                if stopped is not None:
                    return _result(
                        "needs_planner",
                        step,
                        completed,
                        actions,
                        screen,
                        collected,
                        unsure,
                        stopped,
                    )
                if flight.version != version:
                    break
                result = last_result
                complete = result.done and not result.ambiguous
                if complete and step.expect is not None:
                    permission = await self._permission("local.look", {"window": plan.window})
                    if permission != "allow":
                        return _result(
                            "needs_person", step, completed, actions, screen, collected, unsure
                        )
                    screen = await self._transport.read(plan.window)
                    complete = await self._decider.complete(plan, step, screen)
                if complete:
                    break
                if result.ambiguous:
                    return _result(
                        "needs_person", step, completed, actions, screen, collected, unsure
                    )
                if recovered:
                    return _result("stuck", step, completed, actions, screen, collected, unsure)
                recovery = await self._recover(plan, step, screen)
                if recovery is None:
                    return _result("stuck", step, completed, actions, screen, collected, unsure)
                screen, used = recovery
                actions += used
                recovered = True
            if flight.steps[index] is not step:
                # The watcher replaced the steps from this one on: the new ones run next.
                continue
            flight.trace.append(_bound(f"{step.id}: done"))
            completed += 1
            index += 1
            self._start_watching(plan, flight, index, screen, actions)
        return _result("done", None, completed, actions, screen, collected, unsure)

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

    def _corrected(self, flight: _Flight, index: int, *, boundary: bool) -> str | None:
        """Take the watcher's answer when one is ready, and return the note that ends the lane.

        A stop is taken whenever it arrives. A correction is taken only at a step boundary; one
        about a step the fast lane has since left, or about steps replaced meanwhile, is dropped.
        The watcher reads the screen, which is text from anywhere, so a correction may re-aim the
        steps and may not bring text to type: a step of it may carry only texts the bot's own plan
        already carried, and anything else ends the fast lane.
        """
        watching = flight.watching
        if watching is None or not watching[0].done():
            return None
        correction = watching[0].result()
        if correction is None or correction.verdict == "continue":
            flight.watching = None
            return None
        if correction.verdict == "stop":
            flight.watching = None
            return correction.guidance or STOPPED_BY_WATCHER
        if not boundary:
            return None
        flight.watching = None
        if watching[1] != index or watching[2] != flight.version:
            return None
        if any(step.move is not None for step in correction.steps):
            return EXACT_MOVES
        written = {text for step in flight.steps for text in step.inputs.values()}
        if any(text not in written for step in correction.steps for text in step.inputs.values()):
            return NEW_TEXT
        flight.guidance = correction.guidance
        if self._guide is not None:
            self._guide(correction.guidance)
        flight.trace.append(_bound(f"watcher: {correction.guidance or 'the plan was corrected'}"))
        if not correction.steps:
            return None
        # Keep the planner's commit boundary while the watcher re-aims the routine steps before it.
        rest = flight.steps[index:]
        kept = next(
            (at for at, step in enumerate(rest) if step.commit or _requires_planner(step)),
            len(rest),
        )
        flight.steps = [*flight.steps[:index], *correction.steps, *rest[kept:]]
        flight.version += 1
        for step in correction.steps:
            flight.trace.append(_bound(f"watcher: {step.id}: {step.intent}"))
        return None

    async def _choose(
        self, plan: PilotPlan, step: PilotStep, screen: PilotScreen | None
    ) -> tuple[PilotAction | None, PilotScreen | None, str | None]:
        if step.move is not None and step.routine:
            return _exact_action(step), screen, None
        permission = await self._permission("local.look", {"window": plan.window})
        if permission != "allow":
            return None, screen, "needs_person" if permission == "ask" else "needs_planner"
        screen = await self._transport.read(plan.window)
        action = (
            _exact_action(step)
            if step.move is not None
            else await self._decider.choose(plan, step, screen, _OFFERED)
        )
        if action is None:
            return None, screen, "stuck"
        if step.move is not None and not await self._decider.review(plan, step, action, screen):
            return None, screen, "needs_planner"
        return action, screen, None

    async def _recover(
        self, plan: PilotPlan, step: PilotStep, screen: PilotScreen | None
    ) -> tuple[PilotScreen, int] | None:
        if step.recovery is None:
            return None
        permission = await self._permission("local.look", {"window": plan.window})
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
        action = await self._decider.choose(plan, recovery, screen, _OFFERED)
        if action is None or await self._permission(action.tool, action.step) != "allow":
            return None
        if await self._authority.interrupted() is not None:
            return None
        result = await self._transport.act(plan.window, action)
        if not result.done or result.ambiguous:
            return None
        screen = result.screen or screen
        if recovery.expect is not None:
            if await self._permission("local.look", {"window": plan.window}) != "allow":
                return None
            screen = await self._transport.read(plan.window)
            if not await self._decider.complete(plan, recovery, screen):
                return None
        return screen, max(1, result.ran)

    async def _gather(
        self, plan: PilotPlan, step: PilotStep, collect: PilotCollect, actions: int
    ) -> tuple[int, PilotScreen | None, list[str], list[str], str | None]:
        used = 0
        screen: PilotScreen | None = None
        kept: list[str] = []
        unsure: list[str] = []
        for index in range(collect.screens):
            interrupted = await self._authority.interrupted()
            if interrupted is not None:
                return used, screen, kept, unsure, interrupted
            if actions + used >= plan.max_actions:
                return used, screen, kept, unsure, "budget"
            if await self._permission("local.look", {"window": plan.window}) != "allow":
                return used, screen, kept, unsure, "needs_person"
            screen = await self._transport.read(plan.window)
            yes, maybe = await self._decider.collect(plan, step, screen, collect)
            kept.extend(yes[: _MAX_COLLECTED - len(kept)])
            unsure.extend(maybe[: _MAX_COLLECTED - len(unsure)])
            if index + 1 == collect.screens:
                break
            action = PilotAction("local.scroll", {"do": "scroll", "direction": "down", "amount": 3})
            permission = await self._permission(action.tool, action.step)
            if permission != "allow":
                return (
                    used,
                    screen,
                    kept,
                    unsure,
                    ("needs_person" if permission == "ask" else "needs_planner"),
                )
            result = await self._transport.act(plan.window, action)
            used += max(1, result.ran)
            if result.stop_reason == "paused":
                return used, result.screen, kept, unsure, "person_took_over"
            if not result.done or result.ambiguous:
                return used, result.screen, kept, unsure, "stuck"
        return used, screen, kept, unsure, None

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
                WHERE tc.id=$1 AND tc.run_id=$2 AND tc.tool_name='local.pilot'
                  AND tc.status='running' AND tc.cleared_at IS NULL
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
                  AND (c.platform='browser' OR c.screen IS NOT NULL)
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
            permission = await _authority_effect(work, context, gated)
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
            if await _authority_effect(work, context, gated) != "allow":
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
                if await _authority_effect(work, context, gated) != "allow":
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
                        AND tc.cleared_at IS NULL AND r.status='running'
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
                "conversation": str(context.thread),
                "run": str(context.run),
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
        if answer.is_error:
            raise OSError("The computer refused a screen read.")
        tree = value.get("tree")
        frame = None
        if picture and answer.picture:
            fitted = await fit_image(answer.picture)
            if fitted and fitted[1] in {"image/png", "image/jpeg"}:
                frame = fitted[0]
        if not isinstance(tree, str) and frame is None:
            raise OSError("The computer did not return a readable screen.")
        width = value.get("width")
        height = value.get("height")
        dimensions = (
            (width, height)
            if isinstance(width, int)
            and not isinstance(width, bool)
            and isinstance(height, int)
            and not isinstance(height, bool)
            and width > 0
            and height > 0
            else (None, None)
        )
        return PilotScreen(
            tree[:_MAX_TREE] if isinstance(tree, str) else "",
            _note(value),
            frame,
            *dimensions,
        )

    async def act(self, window: str, action: PilotAction) -> PilotActionResult:
        return await self.batch(window, (action,))

    async def batch(self, window: str, actions: tuple[PilotAction, ...]) -> PilotActionResult:
        if not actions or len(actions) > 20:
            raise ValueError("A pilot batch must contain 1 to 20 actions.")
        computer = self._prepared.computer
        context = self._prepared.context
        steps = [dict(action.step) for action in actions]
        if computer.platform == "browser":
            request: dict[str, object] = {
                "action": "pilot",
                "tab": _tab(window),
                "bot": computer.bot_name,
                "botId": str(context.bot),
                "conversation": str(context.thread),
                "run": str(context.run),
                "steps": steps,
                "picture": False,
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
                "picture": False,
            }
            kind = "screen_click"
        answer = await self._job(kind, request)
        value = answer.result if isinstance(answer.result, dict) else {}
        if answer.is_error:
            return PilotActionResult(False, note=_note(value), stop_reason=_reason(value))
        ran, stop = value.get("ran"), value.get("stop")
        tree = value.get("tree")
        screen = PilotScreen(tree[:_MAX_TREE], _note(value)) if isinstance(tree, str) else None
        if not isinstance(ran, int) or isinstance(ran, bool) or not 0 <= ran <= len(actions):
            return PilotActionResult(
                False, screen, "The computer did not confirm the action.", True
            )
        if stop not in {"done", "refused", "timeout", "ambiguous"}:
            return PilotActionResult(False, screen, "The computer returned an unknown stop.", True)
        return PilotActionResult(
            stop == "done" and ran == len(actions),
            screen,
            _note(value),
            stop == "ambiguous" or stop == "done" and ran != len(actions),
            ran,
            _reason(value),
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
            context.space, context.user, job, timeout_seconds=30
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
    ) -> None:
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
        candidates = _candidates(screen, step, offered)
        if not _tree_names_candidate(screen):
            return await self._choose_by_sight(plan, step, screen, offered)
        if not candidates:
            return None
        question = choice("Choose the single safest action that advances this step.", *candidates)
        answer = await self._ask(plan, step, screen, [question])
        selected = _strong_choice(answer.get("q1"), question, max(0.6, plan.minimum_confidence))
        picked = candidates.get(selected) if selected is not None else None
        return picked or await self._choose_by_sight(plan, step, screen, offered)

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
            if step.inputs and "local.type" in offered:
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
        if selected in {None, "other"}:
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
            if score is not None and score >= max(0.8, plan.minimum_confidence):
                yes.append(line[:500])
            elif score is None or score >= 0.4:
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


async def _authority_effect(work: TenantWork, context: PilotContext, tool: str) -> PilotPermission:
    effect = await work.connection.fetchval(
        """SELECT target.effect FROM tool_calls tc
             JOIN runs r ON r.id=tc.run_id AND r.space_id=tc.space_id
             JOIN runs root ON root.id=r.root_run_id AND root.space_id=r.space_id
             JOIN spaces s ON s.id=r.space_id
             JOIN decision_connections d ON d.space_id=s.id AND d.status='ready'
             JOIN tools action ON action.space_id=r.space_id AND action.name=$8
                 AND action.state='available'
             JOIN effective_grants(r.bot_id) target ON target.tool_id=action.id
             JOIN tools sight ON sight.space_id=r.space_id AND sight.source_kind='builtin'
                  AND sight.name='local.look' AND sight.state='available'
                 JOIN effective_grants(r.bot_id) own ON own.tool_id=sight.id
            WHERE tc.id=$1 AND tc.run_id=$2 AND tc.status='running'
              AND tc.cleared_at IS NULL AND tc.tool_name='local.pilot'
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
    for step in steps[index : index + min(remaining, 20)]:
        if (
            step.move is None
            or not step.routine
            or step.expect is not None
            or step.commit
            or _requires_planner(step)
        ):
            break
        actions.append(_exact_action(step))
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
            labels.append((match.group(1), match.group(2)[:120]))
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
    values = action.step if action is not None else _wire_move(step.move) if step.move else {}
    done = values.get("do") or (action.tool if action is not None else "")
    target = step.move.values.get("on") if step.move is not None else None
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
