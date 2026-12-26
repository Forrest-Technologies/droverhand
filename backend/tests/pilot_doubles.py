"""Scripted stand-ins for the fast lane's gate, computer and decision model."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping

from drover.connectors.pilot import (
    PilotAction,
    PilotActionResult,
    PilotAsk,
    PilotPermission,
    PilotScreen,
    PilotTick,
    _Ended,
)
from drover.connectors.pilot_plan import PilotCollect, PilotPlan, PilotStep

type Gate = Callable[[str, Mapping[str, object]], PilotPermission]


class Authority:
    """Answers each call with ``gate`` and keeps what it was asked, one entry a request."""

    def __init__(
        self, gate: Gate | None = None, interruptions: list[str | None] | None = None
    ) -> None:
        self.gate = gate or (lambda tool, arguments: "allow")
        self.asked: list[tuple[tuple[str, Mapping[str, object]], ...]] = []
        self.interruptions = interruptions or []

    @property
    def checked(self) -> list[str]:
        """The tools other than reading that were asked about."""
        return [tool for request in self.asked for tool, _ in request if tool != "local.look"]

    async def check(
        self, requests: tuple[tuple[str, Mapping[str, object]], ...]
    ) -> tuple[PilotPermission, ...]:
        self.asked.append(requests)
        if (interrupted := await self.interrupted()) is not None:
            raise _Ended(interrupted)
        return tuple(self.gate(tool, arguments) for tool, arguments in requests)

    async def interrupted(self) -> str | None:
        return self.interruptions.pop(0) if self.interruptions else None


class Computer:
    """A computer that does everything it is sent. ``screen`` is what it shows afterwards."""

    point_side: int | None = 1280

    def __init__(self, tree: str = "[button-1] Continue\n[field-1] Name") -> None:
        self.screen = PilotScreen(tree)
        self.reads: list[int | None] = []
        self.batches: list[tuple[PilotAction, ...]] = []
        self.sides: list[int | None] = []
        self.singles: list[PilotAction] = []

    @property
    def acted(self) -> list[PilotAction]:
        return [action for batch in self.batches for action in batch] + self.singles

    async def read(self, window: str, side: int | None) -> PilotScreen:
        self.reads.append(side)
        return self.screen

    async def batch(
        self, window: str, actions: tuple[PilotAction, ...], side: int | None
    ) -> PilotActionResult:
        self.batches.append(actions)
        self.sides.append(side)
        return PilotActionResult(True, self.screen, ran=len(actions))

    async def single(self, window: str, action: PilotAction) -> PilotActionResult:
        self.singles.append(action)
        return PilotActionResult(True, None, ran=1)


class Decider:
    """Picks ``choose`` for a step until something was sent for it, then asks ``complete``."""

    sees = False

    def __init__(self, *, reviewed: bool = True, completed: bool = True) -> None:
        self.reviewed = reviewed
        self.completed = completed
        self.reviews = 0
        self.asks: list[PilotAsk] = []
        self._chosen: set[str] = set()

    async def review(
        self, plan: PilotPlan, step: PilotStep, action: PilotAction, screen: PilotScreen
    ) -> bool:
        self.reviews += 1
        return self.reviewed

    async def decide(self, plan: PilotPlan, ask: PilotAsk, screen: PilotScreen) -> PilotTick:
        self.asks.append(ask)
        if ask.step.id in self._chosen and await self.complete(plan, ask.step, screen):
            return PilotTick(1)
        self._chosen.add(ask.step.id)
        return PilotTick(action=await self.choose(plan, ask.step, screen))

    async def choose(
        self, plan: PilotPlan, step: PilotStep, screen: PilotScreen
    ) -> PilotAction | None:
        return PilotAction("local.click", {"do": "click", "element": "button-1", "for": step.id})

    async def complete(self, plan: PilotPlan, step: PilotStep, screen: PilotScreen) -> bool:
        return self.completed

    async def collect(
        self, plan: PilotPlan, step: PilotStep, lines: tuple[str, ...], collect: PilotCollect
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return ("kept",), ("unsure",)


type Question = dict[str, object]
type Judge = Callable[[dict[str, str], dict[str, Question], bytes | None], Mapping[str, object]]

_NAMES = (
    (r"already true: `expect(\d*)`", "done"),
    (r"neither `step` nor `goal`", "lost"),
    (r"must be dealt with before", "blocked"),
    (r"Could the next action for `step(\d*)`", "risky"),
    (r"is acted on next to carry out `step(\d*)`", "target"),
    (r"next single action that carries out `step(\d*)`", "verb"),
    (r"typed next to carry out `step(\d*)`", "input"),
    (r"`find` visible", "seen"),
    (r"`find` in `picture`|holds the middle of `find`", "spot"),
    (r"exact action routine", "routine"),
    (r"line `(k\d+)` of `lines`", ""),
)


def named(questions: list[Question]) -> dict[str, Question]:
    """The questions of one request under the names the pilot asks them by."""
    result: dict[str, Question] = {}
    for question in questions:
        for pattern, name in _NAMES:
            if found := re.search(pattern, str(question["instructions"])):
                result[name + "".join(found.groups(""))] = question
                break
        else:
            raise AssertionError(f"an unknown question: {question['instructions']}")
    return result


class Decisions:
    """The space's decision connection, answered by ``judge`` with plain numbers and names."""

    def __init__(self, judge: Judge, *, revision: str = "1") -> None:
        self.judge = judge
        self.revision = revision
        self.requests: list[tuple[dict[str, str], dict[str, Question]]] = []
        self.pictures: list[bytes | None] = []

    async def snapshot(self) -> tuple[dict[str, str], object]:
        return {"revision": self.revision}, object()

    async def ask_pilot(
        self,
        state: dict[str, str],
        questions: list[Question],
        *,
        snapshot: object,
        picture: bytes | None,
    ) -> dict[str, object]:
        asked = named(questions)
        self.requests.append((state, asked))
        self.pictures.append(picture)
        answers = self.judge(state, asked, picture)
        return {f"q{at}": _wire(answers.get(name)) for at, name in enumerate(asked, 1)}


def _wire(answer: object) -> object:
    if isinstance(answer, float):
        return {"type": "noul", "noul": answer}
    if isinstance(answer, str):
        return {"type": "choice", "probabilities": {answer: 0.95}}
    if isinstance(answer, tuple):
        left, top, right, bottom, confidence = answer
        edges = {"left": left, "top": top, "right": right, "bottom": bottom}
        return {"type": "box", "box": edges, "confidence": confidence}
    if isinstance(answer, dict):
        return {"type": "choice", "probabilities": answer}
    return answer


CALM: dict[str, object] = {"lost": 0.05, "blocked": 0.05, "risky": 0.05, "done": 0.05}
"""Nothing in the way, nothing risky, nothing done yet."""
