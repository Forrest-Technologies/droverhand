"""Bounded local.pilot execution with per-action lease and grant fences."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable, Collection, Coroutine, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol, cast
from uuid import UUID

from drover.agents import ToolOutcome
from drover.agents.governance import JsonValue
from drover.catalog import builtins
from drover.connectors.broker import ConnectorBroker, JobResult
from drover.connectors.execution import NO_QUEUE
from drover.connectors.pilot_plan import (
    PilotCollect,
    PilotMove,
    PilotPlan,
    PilotPlanError,
    PilotStep,
)
from drover.connectors.pilot_screen import (
    CUT,
    NONE,
    LabelledScreen,
    PilotCandidate,
    label_screen,
    names_elements,
    reads_out,
    screen_words,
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
from drover.rules.runtime import RuleRuntime, RuleSet
from drover.rules.types import RuleDecision, RuleSubject, ToolKind
from drover.vault import Vault
from drover.worker.guardrails import call_refusal, tool_rule
from drover.worker.ledger import Claim

_MAX_TREE = 32_000
# As long as a job may take: a person may be asked on the computer itself, and a queue has its waits.
# A computer that does not take the job at all is given up on sooner, see ConnectorBroker.
_JOB_SECONDS = 100.0
# PilotScreen.MaxLineCharacters and ScreenPilot's cut marker.
_MAX_SAID = 240
_LOG = logging.getLogger(__name__)
_MAX_LINES = 120
_MAX_COLLECTED = 120
_MAX_BATCH_STEPS = 20
_MAX_AHEAD = 3
_AHEAD_WAIT_MS = 800
_MAX_BATCH_WAIT_MS = 5_000
_MAX_MOVES_BEFORE_REVIEW = 4
_MAX_STEP_ACTIONS = 12
_PRESSES = frozenset({"click", "type", "key", "touch"})
_MAX_REPEATS = 3
_WAIT_SLICE_SECONDS = 1.0
_MAX_GUESSES = 3
_MAX_RECENT = 8
_REREAD_SECONDS = 0.4
"""How long an unsure step waits, once, for a screen that is still changing."""
_POINT_SIDE = 1280
"""The picture an ordinary look brings back, which a plan's points are places in."""
_SIGHT_SIDE = 1024
_ANDROID_SETTLE_MS = 800
"""At most this long for a screen to change. The companion answers as soon as its words have."""
_ANDROID_SIGHT_SETTLE_MS = 400
"""A screen used by its picture may have no words to show that it changed, so it waits it all."""
_SETTLE_MS = 250

_DONE_FLOOR = 0.85
_TROUBLE_FLOOR = 0.7
_RISKY_FLOOR = 0.5
_TARGET_FLOOR = 0.6
_VERB_FLOOR = 0.5
_MARGIN = 0.15
_AHEAD_TARGET = 0.8
_SEEN_FLOOR = 0.8
_KEEP_EXACT = 0.8
_KEEP_FLOOR = 0.75
_DROP_FLOOR = 0.25
_GUESS_FLOOR = 0.35
_GUESS_MARGIN = 0.05
_GUESS_RISK = 0.25
_GATE_QUICK_SECONDS = 0.05
"""A gate that took longer asked someone, so a message may have come in meanwhile."""
_QUOTED = re.compile(r'"([^"\[\]]{2,118})"')
_WRITE_TARGET = re.compile(
    r"^(?:save|submit|send|delete|publish|pay|purchase|buy|checkout|place order|grant access)(?:\s|$)",
    re.IGNORECASE,
)
_LASTING = re.compile(
    r"\b(?:save|submit|send|delete|remove|erase|discard|clear|empty|trash|reset|wipe|uninstall|"
    r"install|publish|post|share|reply|call|pay|purchase|buy|order|check ?out|subscribe|"
    r"unsubscribe|donate|transfer|withdraw|book|grant|allow|accept|agree|approve|authori[sz]e|"
    r"confirm|block|report|archive|cancel|sign ?out|log ?out|deactivate|disable|close account)\b",
    re.IGNORECASE,
)
"""Words anywhere in a control's name that say its press may last. Such a control is only ever
pressed on a sure pick, for the step it belongs to, on a screen that was read first."""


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

    @property
    def claim(self) -> Claim:
        return Claim(
            self.run,
            self.space,
            self.user,
            self.owner,
            self.attempt,
            self.thread,
            self.bot,
            self.audience,
        )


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
    """One later step that rides in the same batch as the chosen action."""

    offset: int
    step: PilotStep
    action: PilotAction


@dataclass(frozen=True, slots=True)
class PilotAsk:
    """What one request asks about: this step, and those after it that it may send along."""

    step: PilotStep
    original: str | None = None
    """The step's own words, while its recovery is what is carried out."""
    later: tuple[PilotStep, ...] = ()
    recent: tuple[str, ...] = ()
    guess: bool = False
    """Whether the likeliest harmless move will do when no pick is sure."""


@dataclass(frozen=True, slots=True)
class PilotTick:
    """What one request settled. ``action`` is for the first step after the ``done`` ones."""

    done: int = 0
    action: PilotAction | None = None
    ahead: tuple[PilotAhead, ...] = ()
    guess: bool = False
    risky: bool = False
    trouble: str | None = None
    target: str = ""
    warned: bool = False
    """The step looked risky, whatever the next action is."""
    look: bool = False
    """The step after the done ones is to be looked at by its picture too."""

    @property
    def settled(self) -> bool:
        return bool(self.done or self.risky or self.action is not None and not self.guess)


@dataclass(frozen=True, slots=True)
class PilotRuled:
    """A rule that does not let a call go as it is, with the words that name it."""

    effect: Literal["ask", "refuse"]
    note: str


type PilotPermission = Literal["allow", "ask", "refuse"] | PilotRuled


class PilotAuthority(Protocol):
    async def check(
        self, requests: tuple[tuple[str, Mapping[str, object]], ...]
    ) -> tuple[PilotPermission, ...]:
        """What the tool gate says of each of these calls now, in their order.

        Ends the plan as ``_Ended`` when the run was stopped or steered by then.
        """
        ...

    async def interrupted(self) -> str | None: ...


class PilotTransport(Protocol):
    @property
    def point_side(self) -> int | None:
        """The longest side of the picture a plan's points are places in, if they are."""
        ...

    async def read(self, window: str, side: int | None) -> PilotScreen: ...

    async def batch(
        self, window: str, actions: tuple[PilotAction, ...], side: int | None
    ) -> PilotActionResult: ...

    async def single(self, window: str, action: PilotAction) -> PilotActionResult: ...


class PilotDecider(Protocol):
    sees: bool

    async def review(
        self, plan: PilotPlan, step: PilotStep, action: PilotAction, screen: PilotScreen
    ) -> bool: ...

    async def decide(self, plan: PilotPlan, ask: PilotAsk, screen: PilotScreen) -> PilotTick: ...

    async def collect(
        self, plan: PilotPlan, step: PilotStep, lines: tuple[str, ...], collect: PilotCollect
    ) -> tuple[tuple[str, ...], tuple[str, ...]]: ...


type PilotWatch = Callable[[PilotWatchState], Awaitable[PilotCorrection | None]]


@dataclass(slots=True)
class _Flight:
    """Where one run of the fast lane is. It lives for that run and is touched by its loop alone."""

    steps: list[PilotStep]
    started: float
    index: int = 0
    version: int = 0
    trace: list[str] = field(default_factory=list)
    recent: deque[str] = field(default_factory=lambda: deque(maxlen=_MAX_RECENT))
    watched_at: int = 0
    # The pending look, the step index and the steps' version it was asked about.
    watching: tuple[asyncio.Task[PilotCorrection | None], int, int] | None = None
    actions: int = 0
    completed: int = 0
    collected: list[str] = field(default_factory=list)
    unsure: list[str] = field(default_factory=list)
    decision_calls: int = 0
    decision_ms: float = 0

    screen: PilotScreen | None = None
    fresh: bool = False
    """Whether ``screen`` is still what the computer shows, so it need not be read again."""
    placed: bool = True
    """Whether the computer still holds the picture the plan's points were read from."""
    pictured: bool = False
    """Nothing on the screen has a name, so every read brings a picture."""
    blind: bool = False
    queues: bool = True

    # The step the decision model takes over, though the plan wrote it exactly.
    judged: int = -1
    sent_ahead: set[int] = field(default_factory=set)
    typed: dict[int, set[str]] = field(default_factory=dict)

    # Of the current step alone.
    step_actions: int = 0
    repeats: int = 0
    unconfirmed: bool = False
    """The step was carried out as written, and no later look has found it done yet."""
    last_signature: tuple[str, tuple[str, ...]] | None = None
    guesses: int = 0
    sight: bool = False
    waited: bool = False
    recovering: bool = False
    recovery_tried: bool = False

    @property
    def step(self) -> PilotStep:
        return self.steps[self.index]

    def take(self, screen: PilotScreen | None, side: int | None) -> None:
        """The computer's latest answer. Any read replaces the picture its points were placed by."""
        self.fresh = screen is not None
        self.placed = side == _POINT_SIDE and screen is not None
        self.screen = screen or self.screen

    def note(self, line: str) -> None:
        self.trace.append(_bound(line))
        self.recent.append(_bound(line))

    def complete(self, count: int) -> None:
        for step in self.steps[self.index : self.index + count]:
            self.trace.append(_bound(f"{step.id}: done"))
        if count:
            self.sent_ahead -= set(range(self.index, self.index + count))
            self.index += count
            self.completed += count
            self.new_step()

    def new_step(self) -> None:
        self.judged = -1
        self.step_actions = self.repeats = self.guesses = 0
        self.last_signature = None
        self.sight = self.waited = self.recovering = self.recovery_tried = False
        self.unconfirmed = False


async def _drop(tasks: Iterable[asyncio.Task[Any]]) -> None:
    """Cancel tasks nobody waits for any more, and see them end before what they use is closed."""
    tasks = list(tasks)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def _both[A, B](first: Coroutine[Any, Any, A], second: Coroutine[Any, Any, B]) -> tuple[A, B]:
    """Both answers. When one fails, the other does not outlive it."""
    one, two = asyncio.create_task(first), asyncio.create_task(second)
    try:
        return await asyncio.gather(one, two)
    except BaseException:
        await _drop((one, two))
        raise


class _Ended(Exception):
    """The fast lane ends here, for one of the reasons the result names."""

    def __init__(self, reason: str, note: str | None = None) -> None:
        super().__init__(reason)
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
        flight = _Flight(list(plan.steps), time.monotonic())
        try:
            while flight.index < len(flight.steps):
                await self._advance(plan, flight)
            return self._outcome(flight, "done")
        except _Ended as end:
            return self._outcome(flight, end.reason, end.note)
        except Failure as failure:
            return self._outcome(flight, "stuck", failure.message)
        except OSError as error:
            return self._outcome(
                flight, "device_gone", str(error) or "The computer stopped answering."
            )
        finally:
            if flight.watching is not None:
                flight.watching[0].cancel()
                await asyncio.gather(flight.watching[0], return_exceptions=True)

    async def _advance(self, plan: PilotPlan, flight: _Flight) -> None:
        """One turn of the loop: a batch of exact steps, one judged step, or one collecting step."""
        if _seconds_left(plan, flight) <= 0:
            raise _Ended("budget")
        self._take_correction(flight)
        step = flight.step
        if step.commit or _requires_planner(step):
            raise _Ended("needs_planner")
        if step.collect is not None:
            await self._gather(plan, flight, step, step.collect)
        elif step.move is None or flight.judged == flight.index:
            await self._tick(plan, flight)
        elif not flight.queues and not _fits_one_job(_exact_action(step)):
            # A computer without the queue cannot look for the words an exact step names.
            flight.judged = flight.index
        elif flight.actions >= plan.max_actions:
            raise _Ended("budget")
        elif batch := self._batch_actions(plan, flight):
            await self._send_exact(plan, flight, batch)
        elif self._supervised() and _action_longest_ms(_exact_action(step).step) > (
            _MAX_BATCH_WAIT_MS
        ):
            # The watcher could not stop a wait this long, so nothing sends it unseen.
            if step.move.action == "wait" and not _watches(_exact_action(step).step):
                await self._wait_out(plan, flight, step)
            else:
                flight.judged = flight.index
        elif step.routine:
            raise _Ended("budget")
        else:
            await self._review_exact(plan, flight, step)

    def _outcome(self, flight: _Flight, reason: str, note: str | None = None) -> dict[str, object]:
        step = flight.step if flight.index < len(flight.steps) else None
        screen = None if reason == "person_took_over" else flight.screen
        return {
            "reason": reason,
            "step": step.id if step is not None else None,
            "stepsDone": flight.completed,
            "actions": flight.actions,
            "collected": flight.collected or None,
            "unsure": flight.unsure or None,
            "screen": screen.tree if screen is not None else None,
            "note": note if note is not None else screen.note if screen is not None else None,
            "elapsedMs": round((time.monotonic() - flight.started) * 1000),
            "decisionCalls": flight.decision_calls,
            "decisionMs": round(flight.decision_ms),
        }

    # Exact steps -----------------------------------------------------------------------------

    def _supervised(self) -> bool:
        return self._watch is not None and self._watch_every > 0

    def _batch_actions(
        self, plan: PilotPlan, flight: _Flight
    ) -> tuple[tuple[PilotStep, PilotAction], ...]:
        """The routine exact steps from here on that may go to the computer together."""
        supervised = self._supervised()
        left = min(_MAX_BATCH_STEPS, plan.max_actions - flight.actions)
        milliseconds = _seconds_left(plan, flight) * 1000
        if supervised:
            left = min(left, _MAX_MOVES_BEFORE_REVIEW)
            milliseconds = min(milliseconds, _MAX_BATCH_WAIT_MS)
        if not flight.queues:
            left = min(left, 1)
        run: list[tuple[PilotStep, PilotAction]] = []
        for step in flight.steps[flight.index : flight.index + max(0, left)]:
            if step.move is None or not step.routine or step.commit or _requires_planner(step):
                break
            action = _exact_action(step)
            if (
                _uses_point(action.step)
                and any(_watches(sent.step) for _, sent in run)
                or _watches(action.step)
                and any(_uses_point(sent.step) for _, sent in run)
            ):
                break
            longest = _action_longest_ms(action.step)
            milliseconds -= longest
            # The first one waits no longer than the plan has left, which `_send` sees to.
            if milliseconds < 0 and (run or supervised and longest > _MAX_BATCH_WAIT_MS):
                break
            run.append((step, action))
        return tuple(run)

    async def _send_exact(
        self,
        plan: PilotPlan,
        flight: _Flight,
        batch: tuple[tuple[PilotStep, PilotAction], ...],
        *,
        confirm: bool = False,
    ) -> None:
        """Send the steps as they are written. The computer's own count says which are done."""
        actions = tuple(action for _, action in batch)
        side = None
        if self._transport.point_side is not None and any(_uses_point(a.step) for a in actions):
            if not flight.placed:
                # The plan's points are places in a picture of this size, and the pilot's own reads
                # have replaced it since. Take it again, or the points land somewhere else.
                await self._read(plan, flight, self._transport.point_side)
            if any(
                step.move is not None and _uses_point(_exact_action(step).step)
                for step in flight.steps[flight.index + len(batch) :]
            ):
                side = self._transport.point_side
        sent = await self._send(plan, flight, actions, side)
        if sent is None:
            return
        result, count = sent
        ran = max(0, min(result.ran, count))
        for step, _ in batch[:ran]:
            flight.note(_said(step))
        if ran and confirm:
            flight.judged = flight.index
            flight.step_actions += 1
            flight.unconfirmed = True
            if (written := actions[0].step.get("text")) is not None:
                flight.typed.setdefault(flight.index, set()).add(str(written))
        else:
            flight.complete(ran)
        _stop_if_held(result)
        if not result.done:
            if ran == count:
                raise _Ended(
                    "needs_person",
                    result.note or "The computer did not confirm which steps ran.",
                )
            flight.judged = flight.index
            flight.recent.append(_bound(f"{flight.step.id}: not done: {result.note or 'refused'}"))
        self._start_watching(plan, flight)

    async def _wait_out(self, plan: PilotPlan, flight: _Flight, step: PilotStep) -> None:
        """Wait here for as long as the step says, a second at a time, so that it can be stopped."""
        version = flight.version
        until = time.monotonic() + _motion_ms(_exact_action(step).step) / 1000
        while (left := until - time.monotonic()) > 0:
            if (interrupted := await self._authority.interrupted()) is not None:
                raise _Ended(interrupted)
            self._take_correction(flight)
            if flight.version != version:
                return
            if (seconds := _seconds_left(plan, flight)) <= 0:
                raise _Ended("budget")
            await asyncio.sleep(min(left, seconds, _WAIT_SLICE_SECONDS))
        flight.fresh = False
        flight.note(_said(step))
        flight.complete(1)

    async def _review_exact(self, plan: PilotPlan, flight: _Flight, step: PilotStep) -> None:
        """An exact step nobody vouched for: ask once whether it is routine, then send it as it is."""
        action = _exact_action(step)
        version = flight.version
        if _uses_point(action.step):
            # A read would drop the picture the point is placed by.
            screen = flight.screen or PilotScreen("")
        else:
            screen = await self._see(plan, flight, words_only=True)
        if not await self._timed(flight, self._decider.review(plan, step, action, screen)):
            raise _Ended("needs_planner")
        self._take_correction(flight)
        if flight.version == version:
            await self._send_exact(
                plan, flight, ((step, action),), confirm=not step.routine and bool(step.expect)
            )

    # Judged steps ----------------------------------------------------------------------------

    async def _tick(self, plan: PilotPlan, flight: _Flight) -> None:
        """One request about one screen: what is done, and what to do next. Then do it."""
        if flight.step_actions >= _MAX_STEP_ACTIONS:
            raise _Ended("stuck", "The step took too many actions.")
        version = flight.version
        step = flight.step
        if step.expect is None and _hand_drawn(step):
            # Nothing on a screen shows such a gesture done, and the decision model draws none.
            raise _Ended("stuck", "The computer could not make this gesture.")
        screen = await self._see(plan, flight)
        ask = PilotAsk(
            _recovery_of(step) if flight.recovering else step,
            step.intent if flight.recovering else None,
            () if flight.recovering else self._later_steps(flight),
            tuple(flight.recent),
            guess=flight.guesses < _MAX_GUESSES
            and (screen.picture is not None or not self._may_look(flight)),
        )
        tick = await self._timed(flight, self._decider.decide(plan, ask, screen))
        self._take_correction(flight)
        if flight.version != version:
            return
        if tick.done and flight.recovering:
            flight.recovering = False
            return
        flight.complete(tick.done)
        flight.sight = flight.sight or tick.look
        self._start_watching(plan, flight)
        if flight.index >= len(flight.steps):
            return
        if flight.index in flight.sent_ahead:
            # It was sent with an earlier step. Give it a moment before anything is done twice.
            flight.sent_ahead.discard(flight.index)
            await self._wait(flight)
            return
        if tick.risky:
            raise _Ended("needs_planner")
        if tick.action is None:
            if not tick.done:
                await self._unsure(flight, tick.trouble)
            return
        await self._act(plan, flight, tick, screen)

    async def _act(
        self, plan: PilotPlan, flight: _Flight, tick: PilotTick, screen: PilotScreen
    ) -> None:
        action = cast(PilotAction, tick.action)
        signature = (json.dumps(action.step, sort_keys=True), tuple(screen_words(screen.tree)))
        flight.repeats = flight.repeats + 1 if signature == flight.last_signature else 1
        flight.last_signature = signature
        typed = flight.typed.setdefault(flight.index, set())
        texts = {
            str(item.step["text"]) for item in (action, *action.followups) if "text" in item.step
        }

        def typed_before(tree: str) -> bool:
            shown = " ".join(tree.split())
            # A screen that reads nothing out cannot show that the text is missing. A long text is
            # cut on the screen, and its line breaks are drawn as spaces.
            return any(
                " ".join(text.split())[:60] in shown or not reads_out(tree)
                for text in texts & typed
            )

        if flight.repeats >= _MAX_REPEATS or typed_before(screen.tree):
            await self._unsure(flight, "The same action changed nothing.")
            return
        pressed = flight.repeats > 1 or flight.unconfirmed
        if pressed and not flight.waited and action.step.get("do") in _PRESSES:
            # The screen has not answered the last press yet. Look again before pressing twice.
            flight.repeats -= 1
            flight.unconfirmed = False
            await self._wait(flight)
            return
        room = plan.max_actions - flight.actions
        if room < 1 + len(action.followups):
            raise _Ended("budget")
        at, step = flight.index, flight.step
        ahead: list[PilotAhead] = []
        # What only leads up to an exact step leaves it to be done before any step after it.
        carried = step.expect is not None or _carries_out(action, step)
        for item in tick.ahead[: min(room - 1, _MAX_AHEAD)] if carried else ():
            if at + item.offset in flight.sent_ahead or not flight.queues:
                break
            ahead.append(item)
        # A screen with names is confirmed by its words even when this action needed a picture.
        side = _SIGHT_SIDE if flight.pictured and self._may_look(flight) else None
        for sequence in ((action, *(item.action for item in ahead)), *action.followups):
            actions = sequence if isinstance(sequence, tuple) else (sequence,)
            if "text" in actions[0].step and typed_before(cast(PilotScreen, flight.screen).tree):
                await self._unsure(flight, "The same text is there already.")
                return
            sent = await self._send(plan, flight, actions, side)
            if sent is None:
                return
            result, _ = sent
            flight.step_actions += 1
            if result.ran:
                flight.note(f"{_said(step, actions[0])}{tick.target}")
                flight.waited = flight.sight = False
                flight.guesses += tick.guess
                if (written := actions[0].step.get("text")) is not None:
                    typed.add(str(written))
                for item in ahead[: result.ran - 1]:
                    flight.sent_ahead.add(at + item.offset)
                    flight.note(_said(item.step, item.action))
                    if (written := item.action.step.get("text")) is not None:
                        flight.typed.setdefault(at + item.offset, set()).add(str(written))
            _stop_if_held(result)
            if not result.ran:
                # Nothing was done, so the step is asked about again with the screen there is now.
                flight.recent.append(_bound(f"{step.id}: not done: {result.note or 'refused'}"))
                return
        if flight.recovering:
            flight.recovering = step.recovery_expect is not None
        elif step.expect is None and _carries_out((action, *action.followups)[-1], step):
            flight.complete(1)
        self._start_watching(plan, flight)

    async def _unsure(self, flight: _Flight, trouble: str | None) -> None:
        """No pick was good enough: look at a picture, wait once, take the plan's other route, end."""
        if trouble is None and self._may_look(flight) and not flight.sight:
            flight.sight = True
        elif not flight.waited:
            await self._wait(flight)
        elif flight.step.recovery is not None and not flight.recovery_tried:
            flight.recovering = flight.recovery_tried = True
            flight.waited = flight.sight = False
        else:
            raise _Ended("stuck", trouble)

    @staticmethod
    async def _wait(flight: _Flight) -> None:
        flight.waited = True
        flight.fresh = False
        await asyncio.sleep(_REREAD_SECONDS)

    def _later_steps(self, flight: _Flight) -> tuple[PilotStep, ...]:
        """The steps after this one the same request asks about."""
        if not flight.queues or _hold_ms(flight.step) is not None:
            return ()
        later: list[PilotStep] = []
        # Steps already sent are only confirmed, so as many new ones as ever are asked about.
        sent = sum(at > flight.index for at in flight.sent_ahead)
        for step in flight.steps[flight.index + 1 : flight.index + 1 + sent + _MAX_AHEAD]:
            if (
                step.move is not None
                or step.collect is not None
                or step.hint is not None
                or step.hold_ms is not None
                or step.commit
            ):
                break
            later.append(step)
        return tuple(later)

    # Collecting steps ------------------------------------------------------------------------

    async def _gather(
        self, plan: PilotPlan, flight: _Flight, step: PilotStep, collect: PilotCollect
    ) -> None:
        """Scroll through the list while the lines already read are judged."""
        if len(flight.collected) + len(flight.unsure) >= _MAX_COLLECTED:
            flight.note(f"{step.id}: the result is full")
            flight.complete(1)
            return

        async def judge(lines: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
            try:
                return await self._timed(flight, self._decider.collect(plan, step, lines, collect))
            except Failure:
                return (), lines

        judging: list[tuple[int, asyncio.Task[tuple[tuple[str, ...], tuple[str, ...]]]]] = []

        async def enough() -> bool:
            """Whether what was read fills the result, so that one more scroll is for nothing."""

            def most() -> int:
                return (
                    sum(
                        sum(map(len, task.result())) if task.done() else lines
                        for lines, task in judging
                    )
                    + len(flight.collected)
                    + len(flight.unsure)
                )

            # Only when the lines still being judged could fill it is there something to wait for.
            for _, task in judging:
                if most() < _MAX_COLLECTED:
                    return False
                await task
            return most() >= _MAX_COLLECTED

        ended: Exception | None = None
        finished = False
        try:
            finished = await self._scan(
                plan,
                flight,
                collect,
                lambda lines: judging.append((len(lines), asyncio.create_task(judge(lines)))),
                enough,
            )
        except (_Ended, OSError) as end:
            ended = end
        except BaseException:
            await _drop(task for _, task in judging)
            raise
        try:
            judged = await asyncio.gather(*(task for _, task in judging))
        except BaseException:
            await _drop(task for _, task in judging)
            raise
        for kept, unsure in judged:
            for lines, into in ((kept, flight.collected), (unsure, flight.unsure)):
                into.extend(lines[: _MAX_COLLECTED - len(flight.collected) - len(flight.unsure)])
        if ended is not None:
            raise ended
        if finished:
            flight.note(f"{step.id}: kept {len(flight.collected)}, unsure of {len(flight.unsure)}")
            flight.complete(1)
            self._start_watching(plan, flight)

    async def _scan(
        self,
        plan: PilotPlan,
        flight: _Flight,
        collect: PilotCollect,
        judge: Callable[[tuple[str, ...]], None],
        enough: Callable[[], Awaitable[bool]],
    ) -> bool:
        """Hand over each screen's new lines. False when the watcher replaced the steps."""
        seen: set[str] = set()
        # An earlier collecting step, or one the watcher replaced, may have read this list too.
        kept = {*flight.collected, *flight.unsure}
        for number in range(1, collect.screens + 1):
            screen = await self._see(plan, flight, words_only=True)
            fresh = [line for line in dict.fromkeys(screen_words(screen.tree)) if line not in seen][
                :_MAX_LINES
            ]
            seen.update(fresh)
            if asked := tuple(line for line in fresh if line not in kept):
                judge(asked)
            if number == collect.screens or not fresh and number > 1 or await enough():
                return True
            if flight.actions >= plan.max_actions or _seconds_left(plan, flight) <= 0:
                raise _Ended("budget")
            queued = flight.queues
            sent = await self._send(plan, flight, (_SCROLL_DOWN,), None)
            if sent is None and queued and not flight.queues:
                sent = await self._send(plan, flight, (_SCROLL_DOWN,), None)
            if sent is None:
                return False
            result, _ = sent
            _stop_if_held(result)
            if not result.done:
                raise _Ended("stuck", result.note)
        return True

    # The computer ----------------------------------------------------------------------------

    async def _see(
        self, plan: PilotPlan, flight: _Flight, *, words_only: bool = False
    ) -> PilotScreen:
        """The screen as it is now, read again only when the last answer did not bring it."""
        side = None if words_only else self._sight_side(flight)
        screen = flight.screen
        if screen is None or not flight.fresh or side is not None and screen.picture is None:
            screen = await self._read(plan, flight, side)
            if side is not None and screen.picture is None:
                flight.blind = True
        if words_only or names_elements(screen.tree):
            flight.pictured = False
        elif not flight.pictured and self._may_look(flight):
            # Nothing on this screen has a name, so it can only be used by what it looks like.
            flight.pictured = True
            return await self._see(plan, flight)
        return screen

    def _may_look(self, flight: _Flight) -> bool:
        return self._decider.sees and not flight.blind

    def _sight_side(self, flight: _Flight) -> int | None:
        wanted = (flight.sight or flight.pictured) and self._may_look(flight)
        return _SIGHT_SIDE if wanted else None

    async def _read(self, plan: PilotPlan, flight: _Flight, side: int | None) -> PilotScreen:
        looks = _looks(plan.window, side)
        tree, *picture = await self._permissions(looks)
        if tree != "allow":
            raise _not_allowed(looks[0][0], tree)
        if any(permission != "allow" for permission in picture):
            if side == self._transport.point_side:
                raise _not_allowed(looks[-1][0], picture[0])
            flight.blind, side = True, None
        flight.take(await self._transport.read(plan.window, side), side)
        return cast(PilotScreen, flight.screen)

    async def _permissions(
        self, requests: tuple[tuple[str, Mapping[str, object]], ...]
    ) -> tuple[PilotPermission, ...]:
        """Ask the tool gate, and at the same time whether the run was stopped or steered."""
        started = time.monotonic()
        permissions = await self._authority.check(requests)
        if time.monotonic() - started > _GATE_QUICK_SECONDS and (
            interrupted := await self._authority.interrupted()
        ):
            raise _Ended(interrupted)
        return permissions

    async def _send(
        self,
        plan: PilotPlan,
        flight: _Flight,
        actions: tuple[PilotAction, ...],
        side: int | None,
    ) -> tuple[PilotActionResult, int] | None:
        """Gate the actions and send those allowed as one job: what came back, and how many went.

        None when nothing was sent, because the watcher replaced the steps or the computer does not
        know the queue. The loop then starts again from what is true now.
        """
        version = flight.version
        # Shortened before the gate is asked, so what it answers for is what is sent.
        actions = _in_time(actions, _seconds_left(plan, flight) * 1000, shorten=True)
        if not actions:
            raise _Ended("budget")
        looks = _looks(plan.window, side)
        gated = [action for action in actions if action.step.get("do") != "wait"]
        permissions = await self._permissions(
            (*looks, *((action.tool, action.step) for action in gated))
        )
        for (tool, _), permission in zip(looks, permissions, strict=False):
            if permission != "allow":
                raise _not_allowed(tool, permission)
        allowed = len(actions)
        for action, permission in zip(gated, permissions[len(looks) :], strict=True):
            if permission != "allow":
                allowed = next(at for at, item in enumerate(actions) if item is action)
                if allowed == 0:
                    raise _not_allowed(action.tool, permission)
                break
        self._take_correction(flight)
        if flight.version != version:
            return None
        left = _seconds_left(plan, flight) * 1000
        if left <= 0:
            raise _Ended("budget")
        # The wait was cut to what was left before the gate was asked, which took a moment too.
        left += _GATE_QUICK_SECONDS * 1000
        sending = _in_time(actions[:allowed], left)
        if not sending:
            raise _Ended("budget")
        if flight.queues:
            result = await self._transport.batch(plan.window, sending, side)
            if not result.known:
                flight.queues = False
                return None
        else:
            sending = sending[:1]
            result = await self._transport.single(plan.window, sending[0])
        flight.actions += sum(
            1 for action in sending[: result.ran] if action.step.get("do") != "wait"
        )
        flight.take(result.screen, side)
        return result, len(sending)

    @staticmethod
    async def _timed[T](flight: _Flight, answer: Awaitable[T]) -> T:
        started = time.monotonic()
        flight.decision_calls += 1
        try:
            return await answer
        finally:
            flight.decision_ms += (time.monotonic() - started) * 1000

    # The watcher -----------------------------------------------------------------------------

    def _start_watching(
        self,
        plan: PilotPlan,
        flight: _Flight,
    ) -> None:
        """Ask the bot's own model to look over the trace every few actions, without waiting.

        One look at a time. The fast lane keeps going while it thinks.
        """
        if (
            self._watch is None
            or flight.watching is not None
            or flight.index >= len(flight.steps)
            or not flight.trace
            or self._watch_every < 1
            or flight.actions - flight.watched_at < self._watch_every
        ):
            return
        screen = flight.screen
        picture = screen.picture if screen is not None else None
        state = PilotWatchState(
            plan.goal,
            tuple(flight.steps[flight.index :]),
            tuple(flight.trace),
            screen.tree if screen is not None else "",
            plan.guidance,
            (picture, _media_type(picture)) if picture is not None else None,
        )
        flight.trace.clear()
        flight.watched_at = flight.actions
        # Started eagerly: an answer that needs no wait is there at the next boundary, as in .NET,
        # and a real look returns to the lane at its first network wait.
        task = asyncio.eager_task_factory(
            asyncio.get_running_loop(), _watched(self._watch, state), name="pilot-watcher"
        )
        flight.watching = (task, flight.index, flight.version)

    def _take_correction(self, flight: _Flight) -> None:
        """Take the watcher's answer when one is ready. It may end the lane or replace the steps.

        A stop is taken whenever it arrives. A correction about a step the fast lane has since
        left, or about steps replaced meanwhile, is dropped. The watcher reads the screen, which
        is text from anywhere, so a correction may re-aim the steps and may not bring text to
        type: a step of it may carry only texts the bot's own plan already carried, and anything
        else ends the fast lane.
        """
        watching = flight.watching
        if watching is None or not watching[0].done():
            return
        task = watching[0]
        flight.watching = None
        if task.cancelled():
            return
        try:
            correction = task.result()
        except Exception:  # noqa: BLE001 - the watcher is advice; without it the lane goes on.
            return
        if correction is None or correction.verdict == "continue":
            return
        if correction.verdict == "stop":
            raise _Ended("needs_planner", correction.guidance or STOPPED_BY_WATCHER)
        if watching[1] != flight.index or watching[2] != flight.version:
            return
        if any(step.move is not None for step in correction.steps):
            raise _Ended("needs_planner", EXACT_MOVES)
        written = {text for step in flight.steps for text in step.inputs.values()}
        if any(text not in written for step in correction.steps for text in step.inputs.values()):
            raise _Ended("needs_planner", NEW_TEXT)
        if self._guide is not None:
            self._guide(correction.guidance)
        if not correction.steps:
            return
        # Keep the planner's commit boundary while the watcher re-aims the routine steps before it.
        rest = flight.steps[flight.index :]
        kept = next(
            (at for at, step in enumerate(rest) if step.commit or _requires_planner(step)),
            len(rest),
        )
        flight.steps = [*flight.steps[: flight.index], *correction.steps, *rest[kept:]]
        flight.version += 1
        flight.new_step()
        flight.sent_ahead.clear()
        flight.typed.clear()
        flight.trace.append(_bound(f"watcher: {correction.guidance or 'the plan was corrected'}"))
        for step in correction.steps:
            flight.trace.append(_bound(f"watcher: {step.id}: {step.intent}"))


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
        claim = context.claim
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
            prepared.picture_revision,
            prepared.picture_locates,
            platform=prepared.computer.platform,
        )
        runner = PilotRunner(
            authority,
            _BrokerTransport(self._broker, prepared),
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
        finally:
            await decisions.close()
        return ToolOutcome(cast("JsonValue", {"computer": prepared.computer.name, **result}))


def offered_decision_kinds(policy: Policy) -> tuple[str, ...]:
    if policy.values["DecisionModelKinds"] == "All":
        return tuple(KINDS)
    allowed = set(policy.values["AllowedDecisionModelKinds"].split(", "))
    return tuple(kind for kind in KINDS if kind in allowed)


def _rule_arguments(prepared: PreparedPilot, step: Mapping[str, object]) -> dict[str, object]:
    """The arguments the screen tool's own call would have, so that a rule on it reads the same.

    A touch is asked as a click where its first finger starts, and its strokes are added.
    """
    values = {
        name: value
        for name, value in step.items()
        if name not in {"do", "twice"} and value is not None
    }
    if step.get("twice"):
        values["double"] = True
    strokes = step.get("strokes")
    if isinstance(strokes, list) and strokes and isinstance(strokes[0], dict):
        points = strokes[0].get("points")
        if isinstance(points, list) and points and isinstance(points[0], dict):
            values.update(
                (name, points[0][name])
                for name in ("element", "on", "x", "y")
                if points[0].get(name) is not None
            )
    return {**values, "window": prepared.plan.window, "computer": prepared.computer.name}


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


@dataclass(frozen=True, slots=True)
class _GatedCall:
    tool: str
    arguments: dict[str, object]
    subject: RuleSubject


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

    async def check(
        self, requests: tuple[tuple[str, Mapping[str, object]], ...]
    ) -> tuple[PilotPermission, ...]:
        """Ask the gate about every call at once, in one transaction.

        A judged rule asks a model, and no transaction stays open across that. The grants and the
        rules are read again after it, and rules changed meanwhile refuse everything.
        """
        calls = tuple(self._call(tool, arguments) for tool, arguments in requests)
        async with self._scope().begin() as work:
            effects = await self._effects(work, calls)
            rules = await RuleRuntime(self._policy).load(work, self._prepared.context.bot)
            due = [
                call
                for call, effect in zip(calls, effects, strict=True)
                if effect == "allow" and rules.judgments_due(call.subject)
            ]
            if not due:
                ruled = await self._ruled(work, rules, calls, effects, {})
                await self._go_on(work)
                return ruled
        judged = await asyncio.gather(
            *(judgments(self._decisions, rules, call.subject) for call in due)
        )
        scores = {id(call): score for call, score in zip(due, judged, strict=True)}
        async with self._scope().begin() as work:
            current = await RuleRuntime(self._policy).load(work, self._prepared.context.bot)
            if current.rules != rules.rules:
                await self._go_on(work)
                return tuple("refuse" for _ in calls)
            effects = await self._effects(work, calls)
            ruled = await self._ruled(work, current, calls, effects, scores)
            await self._go_on(work)
            return ruled

    def _scope(self) -> TenantScope:
        context = self._prepared.context
        return TenantScope(self._pool.raw_pool, TenantContext(context.space, context.user))

    def _call(self, tool: str, arguments: Mapping[str, object]) -> _GatedCall:
        if self._prepared.computer.platform == "browser":
            arguments = _browser_rule_arguments(self._prepared, tool, arguments)
            tool = "local.browser"
        else:
            arguments = _rule_arguments(self._prepared, arguments)
        builtin = _BUILTINS[tool]
        return _GatedCall(
            tool,
            dict(arguments),
            RuleSubject(
                "before_tool", tool, cast(ToolKind, builtin.sensitivity.lower()), dict(arguments)
            ),
        )

    async def _effects(
        self, work: TenantWork, calls: tuple[_GatedCall, ...]
    ) -> tuple[PilotPermission, ...]:
        """Each call's live grant, all read at once."""
        effects = await _authority_effects(
            work,
            self._prepared.context,
            {call.tool for call in calls},
            self._policy,
            self._prepared.plan.window,
        )
        return tuple(effects[call.tool] for call in calls)

    async def _ruled(
        self,
        work: TenantWork,
        rules: RuleSet,
        calls: tuple[_GatedCall, ...],
        effects: tuple[PilotPermission, ...],
        scores: Mapping[int, dict[UUID, float | None]],
    ) -> tuple[PilotPermission, ...]:
        answers: list[PilotPermission] = []
        for call, effect in zip(calls, effects, strict=True):
            if effect != "allow":
                answers.append(effect)
                continue
            decision = await tool_rule(
                work,
                self._prepared.context.claim,
                rules,
                _BUILTINS[call.tool],
                cast("JsonValue", call.arguments),
                scores=scores.get(id(call)),
            )
            answers.append(_rule_permission(decision, call.arguments))
        return tuple(answers)

    async def interrupted(self) -> str | None:
        async with self._scope().begin() as work:
            return await self._interrupted(work)

    async def _go_on(self, work: TenantWork) -> None:
        if (interrupted := await self._interrupted(work)) is not None:
            raise _Ended(interrupted)

    async def _interrupted(self, work: TenantWork) -> str | None:
        context = self._prepared.context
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
    def __init__(self, broker: ConnectorBroker, prepared: PreparedPilot) -> None:
        self._broker = broker
        self._prepared = prepared
        # A browser's points are CSS pixels, which no picture replaces.
        self.point_side = None if prepared.computer.platform == "browser" else _POINT_SIDE

    async def read(self, window: str, side: int | None = None) -> PilotScreen:
        computer = self._prepared.computer
        context = self._prepared.context
        picture = side is not None
        if computer.platform == "browser":
            request: dict[str, object] = {
                "action": "pilot",
                "picture": picture,
                "steps": [],
                "settleMs": 0,
                "side": side or _SIGHT_SIDE,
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
                request.update(side=side, quality=80)
            kind = "screen_look"
        answer = await self._job(kind, request)
        value = answer.result if isinstance(answer.result, dict) else {}
        if _reason(value) == "paused":
            raise _Ended("person_took_over", _note(value))
        if computer.platform == "browser" and (
            answer.is_error or value.get("stop") in ("refused", "ambiguous", "timeout")
        ):
            raise _Ended("needs_person", _note(value))
        if answer.is_error and _reason(value) == "no_tree":
            return PilotScreen("")
        if answer.is_error:
            raise _Ended(
                "needs_person" if _reason(value) == "needs_person" else "stuck",
                _note(value) or "The computer refused a screen read.",
            )
        # Browser inputs use the tab's CSS viewport, even for a downscaled screenshot.
        screen = await _batch_screen(
            value, answer.picture if picture else None, browser=computer.platform == "browser"
        )
        if screen is None:
            raise OSError("The computer did not return a readable screen.")
        return screen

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
        if step.get("do") == "wait":
            await asyncio.sleep(int(cast(int, step.get("ms") or 0)) / 1000)
            return PilotActionResult(True, ran=1)
        if step.get("do") == "touch":
            note = "Update DroverHand on this computer to hold, swipe or draw in a fast plan."
            return PilotActionResult(False, note=note, stop_reason="needs_person")
        if action.tool == "local.click":
            kind = "screen_click"
            request = {
                **base,
                "element": step.get("element"),
                "x": step.get("x"),
                "y": step.get("y"),
                "on": step.get("on"),
                "button": step.get("button") or "left",
                "double": step.get("twice") is True,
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
        done = value.get("done") is True or value.get("ok") is True
        refused = answer.is_error and _note(value) or value.get("done") is False
        if answer.is_error or not done and not refused:
            return PilotActionResult(
                False,
                None,
                _note(value) or "The computer did not confirm the action.",
                # Only words of its own say that the computer did nothing. Silence may be a press.
                not refused,
                0,
                _reason(value),
                True,
            )
        if done:
            # An ordinary job answers at once, and the next read is of the screen it changed.
            await asyncio.sleep(_SETTLE_MS / 1000)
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
        self, window: str, actions: tuple[PilotAction, ...], side: int | None = None
    ) -> PilotActionResult:
        if not actions or len(actions) > _MAX_BATCH_STEPS:
            raise ValueError(f"A pilot batch must contain 1 to {_MAX_BATCH_STEPS} actions.")
        computer = self._prepared.computer
        context = self._prepared.context
        steps = [dict(action.step) for action in actions]
        picture = side is not None
        if computer.platform == "browser":
            request: dict[str, object] = {
                "action": "pilot",
                "tab": _tab(window),
                "bot": computer.bot_name,
                "botId": str(context.bot),
                "conversation": str(context.root_thread or context.thread),
                "run": str(context.root_run or context.run),
                "steps": steps,
                "picture": picture,
                "side": side or _SIGHT_SIDE,
                "quality": 80,
                # With no settleMs the add-on watches the page and reads it once it has answered.
            }
            kind = "browser"
        else:
            request = {
                "run": context.run.hex,
                "conversation": context.thread.hex,
                "window": window,
                "steps": steps,
                "bot": computer.bot_name,
                "settleMs": self._settle_ms(actions[-1], side),
                "picture": picture,
            }
            if picture:
                request.update(side=side, quality=80)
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
        if answer.is_error and value.get("error") in NO_QUEUE:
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
            # `ambiguous` is a step whose words fit two controls: it was not done, so it is judged.
            stop == "done" and ran != len(actions),
            ran,
            _reason(value),
            True,
        )

    def _settle_ms(self, last: PilotAction, side: int | None) -> int:
        """How long the screen may take to answer the last action before it is read."""
        if last.step.get("do") in ("touch", "wait"):
            return 0
        if self._prepared.computer.platform != "android":
            return _SETTLE_MS
        return _ANDROID_SETTLE_MS if side is None else _ANDROID_SIGHT_SETTLE_MS

    async def _job(self, kind: str, request: Mapping[str, object]) -> JobResult:
        context = self._prepared.context
        try:
            answer = await self._broker.ask(
                context.space,
                context.user,
                self._prepared.computer.id,
                context.tool_call,
                kind,
                # Each step is also shown to the person in the conversation, see ConnectorExecution.
                {**request, "frame": True},
                bot_id=context.bot,
                unattended=context.unattended,
                shared=context.shared,
                timeout_seconds=_JOB_SECONDS,
            )
        except Problem as error:
            # The computer went away, or stopped being this bot's to use, between two steps.
            raise OSError(error.title or "This computer can no longer be used.") from error
        if answer is None:
            raise OSError("The computer did not answer the pilot job.")
        return answer


_WRITES = "write persistent data, send, pay, buy, delete, submit, publish or change permissions"
_LOST = (
    "Is {where} a place from which neither `step` nor `goal` can be carried out, such as another "
    "app or an unrelated page?"
)
_BLOCKED = (
    "Does {where} show something that must be dealt with before `step`, such as a sign-in form, a "
    "captcha, a permission prompt or an error message?"
)


class _SystemOneDecider:
    """Asks the space's decision model, and turns its probabilities into at most one next move.

    The plan is the bot's words and the screen is data in the request's state. A question never
    holds a word of the screen: an element is named by its label of this read.
    """

    def __init__(
        self,
        decisions: Decisions,
        revision: str | None,
        locates_pictures: bool = False,
        *,
        platform: str = "",
    ) -> None:
        self._decisions = decisions
        self._revision = revision
        self._locates_pictures = locates_pictures
        self._platform = platform
        self.sees = revision is not None
        # The bot's own model's latest correction, never anything a screen said.
        self.guidance: str | None = None

    def guide(self, guidance: str | None) -> None:
        self.guidance = guidance

    async def review(
        self, plan: PilotPlan, step: PilotStep, action: PilotAction, screen: PilotScreen
    ) -> bool:
        answers = await self._ask(
            {
                **self._state(plan, PilotAsk(step)),
                "action": redact(json.dumps(action.step, separators=(",", ":")))[:2_000],
                "screen": redact(label_screen(screen.tree).text),
            },
            {
                "routine": _yes_no(
                    "Is this exact action routine, reversible, and free of any send, submit, "
                    "purchase, delete, permission, or publication effect?"
                )
            },
        )
        score = probability(answers.get("routine"))
        return score is not None and score >= max(_KEEP_EXACT, plan.minimum_confidence)

    async def decide(self, plan: PilotPlan, ask: PilotAsk, screen: PilotScreen) -> PilotTick:
        labelled = label_screen(screen.tree)
        looks = screen.picture is not None and bool(screen.width and screen.height)
        if not labelled.candidates:
            return await self._by_sight(plan, ask, screen) if looks else PilotTick()
        if not looks:
            return await self._by_tree(plan, ask, labelled)
        # The words were not enough, so both are asked at once and the surer one is used.
        tree, sight = await _both(
            self._by_tree(plan, ask, labelled), self._by_sight(plan, ask, screen)
        )
        if tree.done:
            # The picture was asked about the step that is done. The next one gets its own look.
            unsafe = tree.action is not None and (sight.warned or sight.trouble is not None)
            return PilotTick(tree.done, look=True) if unsafe else tree
        if sight.done:
            return sight
        # Either look may see what the other missed, so its warning counts before any pick.
        if tree.risky or sight.risky:
            return PilotTick(risky=True)
        if tree.trouble or sight.trouble:
            return PilotTick(trouble=tree.trouble or sight.trouble)
        chosen = sight if sight.settled and not tree.settled else tree
        if (
            sight.warned
            and chosen.action is not None
            and chosen.action.step.get("do") not in ("scroll", "wait")
        ):
            return PilotTick(risky=True)
        return chosen

    async def _by_tree(self, plan: PilotPlan, ask: PilotAsk, screen: LabelledScreen) -> PilotTick:
        state = {**self._state(plan, ask), "screen": redact(screen.text)}
        questions = {
            "lost": _yes_no(_LOST.format(where="`screen`")),
            "blocked": _yes_no(_BLOCKED.format(where="`screen`")),
        }
        steps = (ask.step, *ask.later)
        labels = [candidate.label for candidate in screen.candidates]
        for number, step in enumerate(steps, 1):
            n = "" if number == 1 else str(number)
            if number > 1:
                state[f"step{n}"] = redact(step.intent)[:300]
                state[f"expect{n}"] = redact(step.expect or "")[:300]
                if step.inputs:
                    state[f"inputs{n}"] = _inputs(step)
            if step.expect:
                questions[f"done{n}"] = _yes_no(
                    f"Using `screen`, is this already true: `expect{n}`?"
                )
            questions[f"risky{n}"] = _yes_no(
                f"Could the next action for `step{n}` using `screen` {_WRITES}?"
            )
            questions[f"target{n}"] = choice(
                "Which element of `screen`, named by the label in square brackets at the start of "
                f"its line, is acted on next to carry out `step{n}`? Answer none when its control "
                "is not on `screen` now.",
                *labels,
                NONE,
            )
            questions[f"verb{n}"] = choice(
                f"What is the next single action that carries out `step{n}` on `screen`? `recent` "
                "lists what was just done. Answer other when it is none of these.",
                *self._verbs(step),
            )
            if step.inputs:
                questions[f"input{n}"] = _input_question(step, n)
        answers = await self._ask(state, questions)

        minimum = plan.minimum_confidence
        done = 0
        while done < len(steps) and steps[done].expect:
            score = probability(answers.get(f"done{'' if done == 0 else done + 1}"))
            if score is None or score < max(_DONE_FLOOR, minimum):
                break
            done += 1
        if done == len(steps):
            return PilotTick(done)
        trouble = _trouble(answers)
        if trouble is not None:
            return PilotTick(done, trouble=None if done else trouble)

        def pick(at: int, target: float, verb: float, margin: float = _MARGIN) -> _Pick | None:
            n = "" if at == 0 else str(at + 1)
            return self._pick(steps[at], n, screen, answers, questions, target, verb, margin)

        risk = probability(answers.get(f"risky{'' if done == 0 else done + 1}"))
        chosen = pick(done, max(_TARGET_FLOOR, minimum), max(_VERB_FLOOR, minimum))
        harmless = chosen is not None and chosen.verb in _HARMLESS
        if not harmless and (chosen is not None if risk is None else risk >= _RISKY_FLOOR):
            return PilotTick(done, risky=True)
        if chosen is not None:
            ahead: list[PilotAhead] = []
            if chosen.verb in ("click", "type"):
                for at in range(done + 1, len(steps)):
                    n = str(at + 1)
                    later_risk = probability(answers.get(f"risky{n}"))
                    later_done = probability(answers.get(f"done{n}"))
                    later = pick(at, max(_AHEAD_TARGET, minimum), max(_VERB_FLOOR, minimum))
                    action = None if later is None else _ahead_action(later, screen)
                    if (
                        action is None
                        or later_risk is None
                        or later_risk >= _RISKY_FLOOR
                        or later_done is not None
                        and later_done >= _DONE_FLOOR
                    ):
                        break
                    ahead.append(PilotAhead(at - done, steps[at], action))
            return PilotTick(done, chosen.action, tuple(ahead), target=chosen.words)
        if ask.guess and not minimum and risk is not None and risk < _GUESS_RISK:
            guess = pick(done, _GUESS_FLOOR, _GUESS_FLOOR, _GUESS_MARGIN)
            if (
                guess is not None
                and guess.verb in ("click", *_HARMLESS)
                and (guess.candidate is None or not _may_last(guess.candidate))
            ):
                return PilotTick(done, guess.action, guess=True, target=guess.words)
        return PilotTick(done)

    async def _by_sight(self, plan: PilotPlan, ask: PilotAsk, screen: PilotScreen) -> PilotTick:
        step = ask.step
        state = self._state(plan, ask)
        state["find"] = redact(step.find or step.hint or step.intent)[:300]
        spot: dict[str, object] = (
            {"type": "box", "instructions": "`find` in `picture`"}
            if self._locates_pictures
            else choice(
                "`picture` is divided into a grid of 6 columns, lettered A to F from the left, and "
                "6 rows, numbered 1 to 6 from the top. Which cell holds the middle of `find`? "
                "Answer none when it is not in the picture.",
                *_GRID_CELLS,
                NONE,
            )
        )
        # A browser types into a named element only, and a picture names none.
        verbs = [
            verb
            for verb in self._verbs(step)
            if not (self._platform == "browser" and verb == "type")
        ]
        questions = {
            "lost": _yes_no(_LOST.format(where="`picture`")),
            "blocked": _yes_no(_BLOCKED.format(where="`picture`")),
            "risky": _yes_no(f"Could the next action for `step` on `picture` {_WRITES}?"),
            "seen": _yes_no("Is `find` visible in `picture`?"),
            "spot": spot,
            "verb": choice(
                "What is the next single action that carries out `step` on `picture`? `recent` "
                "lists what was just done. Answer other when it is none of these.",
                *verbs,
            ),
        }
        if step.expect:
            questions["done"] = _yes_no(
                "Looking only at `picture`, is this already true: `expect`?"
            )
        if "type" in verbs:
            questions["input"] = _input_question(step, "")
        answers = await self._ask(state, questions, screen.picture)
        risk = probability(answers.get("risky"))
        return replace(
            self._sight_tick(plan, step, screen, answers, questions),
            warned=risk is not None and risk >= _RISKY_FLOOR,
        )

    def _sight_tick(
        self,
        plan: PilotPlan,
        step: PilotStep,
        screen: PilotScreen,
        answers: Mapping[str, object],
        questions: Mapping[str, dict[str, object]],
    ) -> PilotTick:
        minimum = plan.minimum_confidence
        done = probability(answers.get("done"))
        if done is not None and done >= max(_DONE_FLOOR, minimum):
            # What is in the way of a step that is done is in the way of the next one.
            trouble = _trouble(answers)
            return PilotTick(1, trouble=trouble, look=trouble is not None)
        trouble = _trouble(answers)
        if trouble is not None:
            return PilotTick(trouble=trouble)
        verb = _strong_choice(answers.get("verb"), questions["verb"], max(_VERB_FLOOR, minimum))
        risk = probability(answers.get("risky"))
        if verb is None or verb == "other":
            return PilotTick(risky=risk is not None and risk >= _RISKY_FLOOR)
        if verb not in _HARMLESS and (risk is None or risk >= _RISKY_FLOOR):
            return PilotTick(risky=True)
        if verb not in _POINTED:
            return PilotTick(action=_plain_action(verb))
        seen = probability(answers.get("seen"))
        point = _sight_point(
            answers.get("spot"),
            questions["spot"],
            cast(int, screen.width),
            cast(int, screen.height),
            self._locates_pictures,
            minimum,
        )
        if seen is None or seen < max(_SEEN_FLOOR, minimum) or point is None:
            return PilotTick()
        place: dict[str, object] = {"x": point[0], "y": point[1]}
        if verb == "hold":
            return PilotTick(action=_hold_action(place, cast(int, _hold_ms(step))))
        click = {"do": "click", **place, **_click_kind(step)}
        if verb == "click":
            return PilotTick(action=PilotAction("local.click", click))
        text = _input_text(step, answers.get("input"), questions["input"], minimum)
        if text is None:
            return PilotTick()
        typing = PilotAction("local.type", {"do": "type", "element": None, "text": text})
        return PilotTick(action=PilotAction("local.click", click, (typing,)))

    async def collect(
        self, plan: PilotPlan, step: PilotStep, lines: tuple[str, ...], collect: PilotCollect
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """The lines to keep, and those the bot is left to judge."""
        answers = await self._ask(
            {
                **self._state(plan, PilotAsk(step)),
                "keep": redact(collect.keep)[:300],
                "lines": redact("\n".join(f"k{at}: {line}" for at, line in enumerate(lines, 1))),
            },
            {
                f"k{at}": _yes_no(f"Is the line `k{at}` of `lines` something that matches `keep`?")
                for at in range(1, len(lines) + 1)
            },
        )
        yes: list[str] = []
        maybe: list[str] = []
        for at, line in enumerate(lines, 1):
            score = probability(answers.get(f"k{at}"))
            if score is not None and score >= _KEEP_FLOOR:
                yes.append(line)
            elif score is None or score > _DROP_FLOOR:
                maybe.append(line)
        return tuple(yes), tuple(maybe)

    def _verbs(self, step: PilotStep) -> tuple[str, ...]:
        if _hold_ms(step) is not None:
            return ("hold", "wait", "other")
        return (
            "click",
            *(("type",) if step.inputs else ()),
            "press enter",
            "scroll down",
            "scroll up",
            *(("go back",) if self._platform == "android" else ()),
            "wait",
            "other",
        )

    @staticmethod
    def _pick(
        step: PilotStep,
        n: str,
        screen: LabelledScreen,
        answers: Mapping[str, object],
        questions: Mapping[str, dict[str, object]],
        target: float,
        verb: float,
        margin: float,
    ) -> _Pick | None:
        name = _strong_choice(answers.get(f"verb{n}"), questions[f"verb{n}"], verb, margin)
        if name is None or name == "other":
            return None
        if name not in _POINTED:
            return _Pick(name, _plain_action(name))
        label = _strong_choice(answers.get(f"target{n}"), questions[f"target{n}"], target, margin)
        candidate = screen.find(label)
        if candidate is None:
            return None
        place: dict[str, object] = {"element": candidate.element}
        if name == "hold":
            return _Pick(name, _hold_action(place, cast(int, _hold_ms(step))), candidate)
        if name == "click":
            click = PilotAction("local.click", {"do": "click", **place, **_click_kind(step)})
            return _Pick(name, click, candidate)
        text = _input_text(step, answers.get(f"input{n}"), questions[f"input{n}"], verb)
        if text is None:
            return None
        return _Pick(
            name, PilotAction("local.type", {"do": "type", **place, "text": text}), candidate
        )

    def _state(self, plan: PilotPlan, ask: PilotAsk) -> dict[str, str]:
        """What every request holds: the plan's own words, and what was just done."""
        step = ask.step
        state = {
            "goal": redact(plan.goal)[:500],
            "step": redact(step.intent)[:300],
            "expect": redact(step.expect or "")[:300],
        }
        optional = {
            "original_step": redact(ask.original or "")[:300],
            "plan_guidance": redact(plan.guidance or "")[:2_000],
            "guidance": redact(self.guidance or "")[:300],
            "hint": redact(step.hint or "")[:300],
            "inputs": _inputs(step),
            "recent": redact("\n".join(ask.recent))[:2_000],
        }
        return state | {name: text for name, text in optional.items() if text}

    async def _ask(
        self,
        state: dict[str, str],
        questions: Mapping[str, dict[str, object]],
        picture: bytes | None = None,
    ) -> dict[str, object]:
        for last in (False, True):
            snapshot = await self._decisions.snapshot()
            if snapshot is None or (
                picture is not None and snapshot[0]["revision"] != self._revision
            ):
                raise Failure("decision model unavailable")
            try:
                answers = await self._decisions.ask_pilot(
                    state, list(questions.values()), snapshot=snapshot, picture=picture
                )
            except Failure as failure:
                if last or failure.kind not in ("unreachable", "retry_later"):
                    raise
                continue
            return {name: answers.get(f"q{at}") for at, name in enumerate(questions, 1)}
        raise AssertionError("unreachable")


@dataclass(frozen=True, slots=True)
class _Pick:
    verb: str
    action: PilotAction
    candidate: PilotCandidate | None = None

    @property
    def words(self) -> str:
        return f' "{self.candidate.line}"' if self.candidate is not None else ""


_HARMLESS = frozenset({"scroll down", "scroll up", "wait"})
_POINTED = frozenset({"click", "type", "hold"})
_GRID_CELLS = tuple(f"{column}{row}" for row in range(1, 7) for column in "ABCDEF")
_SCROLL_DOWN = PilotAction("local.scroll", {"do": "scroll", "direction": "down", "amount": 3})


def _yes_no(text: str) -> dict[str, object]:
    return {"type": "noul", "instructions": text}


def _input_question(step: PilotStep, n: str) -> dict[str, object]:
    return choice(
        f"Which entry of `inputs{n}` is typed next to carry out `step{n}`? Answer none when none is.",
        *step.inputs,
        NONE,
    )


def _inputs(step: PilotStep) -> str:
    return redact("\n".join(f"{name}: {value}" for name, value in step.inputs.items()))[:2_000]


def _input_text(
    step: PilotStep, answer: object, question: dict[str, object], minimum: float
) -> str | None:
    name = _strong_choice(answer, question, max(_VERB_FLOOR, minimum))
    return None if name is None else step.inputs.get(name)


def _trouble(answers: Mapping[str, object]) -> str | None:
    for name, words in (
        ("lost", "The screen is not where the step can be carried out."),
        ("blocked", "Something on the screen has to be dealt with first."),
    ):
        score = probability(answers.get(name))
        if score is not None and score >= _TROUBLE_FLOOR:
            return words
    return None


def _plain_action(verb: str) -> PilotAction:
    if verb == "wait":
        return PilotAction("local.scroll", {"do": "wait", "ms": 500})
    if verb == "press enter":
        return PilotAction("local.key", {"do": "key", "keys": ["enter"]})
    if verb == "go back":
        return PilotAction("local.key", {"do": "key", "keys": ["escape"]})
    return PilotAction(
        "local.scroll",
        {"do": "scroll", "direction": verb.removeprefix("scroll "), "amount": 3},
    )


def _hold_action(place: dict[str, object], milliseconds: int) -> PilotAction:
    stroke = {"points": [place], "ms": milliseconds, "startMs": 0, "holdMs": 0}
    return PilotAction("local.click", {"do": "touch", "strokes": [stroke]})


def _hold_ms(step: PilotStep) -> int | None:
    if step.move is not None and step.move.action in {"hold", "long_press"}:
        return int(cast(int, step.move.values.get("ms", 650)))
    return step.hold_ms


def _exact_name(candidate: PilotCandidate) -> str | None:
    """The control's kind and whole quoted name, which no longer or shorter name matches."""
    quoted = _QUOTED.search(candidate.line)
    if quoted is None or candidate.line.count('"') != 2:
        return None
    name = candidate.line[: quoted.end()]
    return name if len(name) <= 120 and CUT not in name else None


def _may_last(candidate: PilotCandidate) -> bool:
    """Whether the name says that a press may last, or says nothing at all."""
    return _exact_name(candidate) is None or bool(_LASTING.search(candidate.line))


def _ahead_action(pick: _Pick, screen: LabelledScreen) -> PilotAction | None:
    """A later step's pick by its name, since its element id may not outlive the step before it."""
    if pick.candidate is None or pick.verb == "hold" or _may_last(pick.candidate):
        return None
    name = cast(str, _exact_name(pick.candidate))
    if sum(1 for item in screen.candidates if name.casefold() in item.line.casefold()) != 1:
        return None
    step = {key: value for key, value in pick.action.step.items() if key != "element"}
    return PilotAction(pick.action.tool, {**step, "on": name, "waitMs": _AHEAD_WAIT_MS})


def _recovery_of(step: PilotStep) -> PilotStep:
    return replace(
        step,
        id=f"{step.id}_recovery",
        intent=cast(str, step.recovery),
        expect=step.recovery_expect,
        move=None,
        hint=None,
        find=None,
        hold_ms=None,
    )


def _looks(window: str, side: int | None) -> tuple[tuple[str, Mapping[str, object]], ...]:
    """The reads to ask the gate for: the window's text, and its picture when one is taken."""
    tree = ("local.look", {"window": window, "treeOnly": True})
    return (tree,) if side is None else (tree, ("local.look", {"window": window}))


def _seconds_left(plan: PilotPlan, flight: _Flight) -> float:
    return plan.max_seconds - (time.monotonic() - flight.started)


def _stop_if_held(result: PilotActionResult) -> None:
    if result.stop_reason == "paused":
        raise _Ended("person_took_over", result.note)
    if result.ambiguous or result.stop_reason == "needs_person":
        raise _Ended("needs_person", result.note)


def _click_kind(step: PilotStep) -> dict[str, object]:
    """The click an exact step asked for, or an ordinary one."""
    kind = step.move.action if step.move is not None else ""
    click: dict[str, object] = {"button": "right" if kind == "right_click" else "left"}
    return {**click, "twice": True} if kind == "double_tap" else click


def _hand_drawn(step: PilotStep) -> bool:
    move = step.move
    if move is None:
        return False
    return move.action in {"drag", "pinch_in", "pinch_out", "touch"} or (
        move.action == "swipe" and move.values.get("direction") is None
    )


_OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}


_KEY_NAMES = {"esc": "escape", "return": "enter", "control": "ctrl"}


def _keys(step: Mapping[str, object]) -> list[str]:
    names = [str(key).casefold() for key in cast(list[object], step.get("keys") or [])]
    return [_KEY_NAMES.get(name, name) for name in names]


def _carries_out(action: PilotAction, step: PilotStep) -> bool:
    """Whether a judged action did what the exact step said, and not only led up to it."""
    asked, did = _exact_action(step).step, action.step
    if _hand_drawn(step):
        return False
    if step.move is not None and step.move.action == "swipe":
        # A finger that moves up scrolls the page down.
        way = _OPPOSITE[cast(str, step.move.values["direction"])]
        return did.get("do") == "scroll" and did.get("direction") == way
    if (asked.get("button") or "left") != (did.get("button") or "left"):
        return False
    return (
        bool(asked.get("twice")) == bool(did.get("twice"))
        and all(asked.get(name) == did.get(name) for name in ("do", "text", "direction"))
        and _keys(asked) == _keys(did)
    )


def _fits_one_job(action: PilotAction) -> bool:
    """Whether a computer without the queue can do this exact action by its ordinary job."""
    return action.step.get("do") != "touch" and not _watches(action.step)


_BUILTINS = {tool.name: tool for tool in builtins()}


def _not_allowed(tool: str, permission: PilotPermission) -> _Ended:
    """The end of a plan whose next call the tool gate holds or refuses, and why it does."""
    if isinstance(permission, PilotRuled):
        effect, note = permission.effect, permission.note
    elif permission == "ask":
        effect, note = "ask", f"A person must approve each {tool} of this bot."
    else:
        effect, note = "refuse", f"This bot may not use {tool} now."
    return _Ended("needs_person" if effect == "ask" else "needs_planner", note)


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


def _in_time(
    actions: tuple[PilotAction, ...], left: float, *, shorten: bool = False
) -> tuple[PilotAction, ...]:
    """The actions that end within ``left`` milliseconds. The first may be left less to wait in."""
    fitting: list[PilotAction] = []
    for action in actions:
        room = left - _motion_ms(action.step)
        wait = int(cast(int, action.step.get("waitMs") or 0))
        if room <= 0 or wait > room and (fitting or not shorten):
            break
        if wait > room:
            wait = int(room)
            action = replace(action, step={**action.step, "waitMs": wait})
        left = room - wait
        fitting.append(action)
    return tuple(fitting)


def _action_longest_ms(step: Mapping[str, object]) -> int:
    return int(cast(int, step.get("waitMs") or 0)) + _motion_ms(step)


def _motion_ms(step: Mapping[str, object]) -> int:
    """How long the action itself takes, without what it may wait for first."""
    total = int(cast(int, step.get("ms") or 0))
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


async def _authority_effects(
    work: TenantWork,
    context: PilotContext,
    tools: Collection[str],
    policy: Policy = DEFAULT,
    window: str = "",
) -> dict[str, PilotPermission]:
    """The live grant of each of these tools. One without a row is refused."""
    effects: dict[str, PilotPermission] = dict.fromkeys(tools, "refuse")
    if not policy.enabled("AllowScreenPilot"):
        return effects
    if "local.browser" in effects and (
        context.unattended
        or context.shared
        or context.audience != context.user
        or not policy.enabled("AllowLocalScreen")
        or not policy.enabled("AllowLocalConnectors")
    ):
        return effects
    rows = await work.connection.fetch(
        """SELECT action.name,target.effect FROM tool_calls tc
             JOIN runs r ON r.id=tc.run_id AND r.space_id=tc.space_id
             JOIN runs root ON root.id=r.root_run_id AND root.space_id=r.space_id
             JOIN threads h ON h.id=root.thread_id AND h.space_id=r.space_id
             JOIN spaces s ON s.id=r.space_id
             JOIN decision_connections d ON d.space_id=s.id AND d.status='ready'
             JOIN tools action ON action.space_id=r.space_id AND action.name=ANY($8::text[]) AND action.source_kind='builtin'
                 AND action.state='available'
             JOIN effective_grants(r.bot_id) target ON target.tool_id=action.id
             JOIN tools sight ON sight.space_id=r.space_id AND sight.source_kind='builtin'
                  AND sight.name=CASE WHEN action.name='local.browser' THEN 'local.browser' ELSE 'local.look' END AND sight.state='available'
                 JOIN effective_grants(r.bot_id) own ON own.tool_id=sight.id
            WHERE tc.id=$1 AND tc.run_id=$2 AND tc.status='running'
              AND d.kind=ANY($9::text[])
              AND ((action.name='local.browser' AND tc.tool_name IN ('local.browser','local_browser')
                    AND tc.arguments->>'action'='pilot' AND tc.arguments->>'tab'=$10
                    AND root.trigger='message' AND h.audience_user_id=r.principal_user_id
                    AND r.principal_user_id=root.principal_user_id)
                   OR (action.name<>'local.browser' AND tc.tool_name IN ('local.pilot','local_pilot')))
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
        list(effects),
        list(offered_decision_kinds(policy)),
        window,
    )
    for row in rows:
        if row["effect"] in ("allow", "ask"):
            effects[row["name"]] = cast(PilotPermission, row["effect"])
    return effects


def _rule_permission(
    decision: RuleDecision | None, arguments: Mapping[str, object]
) -> PilotPermission:
    if decision is None:
        return "allow"
    if decision.effect == "ask":
        return PilotRuled(
            "ask", f'The rule "{decision.rule_name}" asks a person first: {decision.why}.'
        )
    if decision.effect == "redact":
        if decision.redacted_json == dict(arguments):
            return "allow"
        return PilotRuled(
            "refuse", f'The rule "{decision.rule_name}" would change this action: {decision.why}.'
        )
    return PilotRuled("refuse", call_refusal(decision))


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
    if isinstance(target, str):
        done = f"{done} {target}" if '"' in target else f'{done} "{target}"'
    return _bound(f"{step.id}: {done}")


def _bound(text: str) -> str:
    said = redact(text)
    return said if len(said) <= _MAX_SAID else f"{said[: _MAX_SAID - len(CUT)]}{CUT}"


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
