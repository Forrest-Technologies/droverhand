"""Strict, bounded local.pilot plan parsing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import cast

from drover.connectors.clipboard_text import looks_secret

MAX_STEPS = 20
MAX_ACTIONS = 100
MAX_SECONDS = 300
MAX_INPUTS = 8
MAX_HOLD_MS = 5_000
_MOVES = frozenset(
    {
        "tap",
        "double_tap",
        "right_click",
        "long_press",
        "hold",
        "swipe",
        "drag",
        "pinch_in",
        "pinch_out",
        "touch",
        "type",
        "key",
        "scroll",
        "wait",
    }
)
_INPUT_NAME = re.compile(r"^[A-Za-z0-9_]{1,40}$", re.ASCII)
_KEYS = frozenset(
    {
        "alt",
        "alt_left",
        "alt_right",
        "backspace",
        "caps_lock",
        "comma",
        "control",
        "ctrl",
        "ctrl_left",
        "ctrl_right",
        "delete",
        "down",
        "end",
        "enter",
        "equal",
        "esc",
        "escape",
        "home",
        "insert",
        "left",
        "menu",
        "minus",
        "page_down",
        "page_up",
        "period",
        "return",
        "right",
        "shift",
        "shift_left",
        "shift_right",
        "slash",
        "space",
        "super",
        "tab",
        "up",
        *(f"f{number}" for number in range(1, 13)),
        *(chr(code) for code in range(ord("a"), ord("z") + 1)),
        *(str(number) for number in range(10)),
    }
)
# PilotPlan.SecretInputSentence: LocalScreenTools.NeverAPassword after the refusal.
REFUSED_INPUT_SENTENCE = (
    "An input looks like a password or a key. Never type a password. Ask the person in the "
    "conversation to type it on their own screen, then continue."
)


class PilotPlanError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PilotCollect:
    keep: str
    screens: int


@dataclass(frozen=True, slots=True)
class PilotMove:
    action: str
    values: dict[str, object]


@dataclass(frozen=True, slots=True)
class PilotStep:
    id: str
    intent: str
    expect: str | None
    inputs: dict[str, str]
    commit: bool
    routine: bool
    move: PilotMove | None
    collect: PilotCollect | None
    hold_ms: int | None
    hint: str | None
    recovery: str | None
    recovery_expect: str | None
    find: str | None = None


@dataclass(frozen=True, slots=True)
class PilotPlan:
    window: str
    goal: str
    guidance: str | None
    minimum_confidence: float
    max_actions: int
    max_seconds: int
    steps: tuple[PilotStep, ...]

    @classmethod
    def read(
        cls,
        arguments: object,
        *,
        action_limit: int = MAX_ACTIONS,
        seconds_limit: int = MAX_SECONDS,
    ) -> PilotPlan:
        if not isinstance(arguments, dict):
            raise PilotPlanError("The plan must be an object.")
        window = _line(arguments, "window", 200, required=True)
        goal = _line(arguments, "goal", 500, required=True)
        guidance = _line(arguments, "guidance", 2_000)
        confidence = arguments.get("minimumConfidence", 0)
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0 <= confidence <= 1
        ):
            raise PilotPlanError("minimumConfidence must be between 0 and 1.")
        listed = arguments.get("steps")
        if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_STEPS:
            raise PilotPlanError(f"Give 1 to {MAX_STEPS} steps.")
        steps = tuple(_step(value, index + 1) for index, value in enumerate(listed))
        if len({step.id for step in steps}) != len(steps):
            raise PilotPlanError("Each step needs its own id.")
        budget = arguments.get("budget")
        budget = budget if isinstance(budget, dict) else {}
        actions = _count(budget, "actions", action_limit)
        seconds = _count(budget, "seconds", seconds_limit)
        return cls(
            cast(str, window),
            cast(str, goal),
            guidance,
            float(confidence),
            min(actions, action_limit),
            min(seconds, seconds_limit),
            steps,
        )


def read_steps(listed: object) -> tuple[PilotStep, ...]:
    """Steps given outside a plan, as the watcher's correction gives them. Same bounds as a plan."""
    if not isinstance(listed, list) or len(listed) > MAX_STEPS:
        raise PilotPlanError(f"Give 1 to {MAX_STEPS} steps.")
    steps = tuple(_step(value, index + 1) for index, value in enumerate(listed))
    if len({step.id for step in steps}) != len(steps):
        raise PilotPlanError("Each step needs its own id.")
    return steps


def _step(value: object, number: int) -> PilotStep:
    if not isinstance(value, dict):
        raise PilotPlanError(f"Step {number} must be an object.")
    identifier = _line(value, "id", 40) or f"s{number}"
    intent = _line(value, "intent", 300, required=True)
    expect = _line(value, "expect", 300)
    inputs = _inputs(value.get("inputs"), number)
    move = _move(value, inputs, number)
    collect = _collect(value.get("collect"), number)
    if move is not None and collect is not None:
        raise PilotPlanError(f"Step {number} either collects or performs an action, not both.")
    if move is None and collect is None and expect is None:
        raise PilotPlanError(f"Step {number} needs expect for an adaptive action.")
    hold = value.get("holdMs")
    if hold is not None and (
        move is not None
        or collect is not None
        or isinstance(hold, bool)
        or not isinstance(hold, int)
        or not 1 <= hold <= MAX_HOLD_MS
    ):
        raise PilotPlanError(f"Step {number} has an invalid holdMs.")
    return PilotStep(
        identifier,
        cast(str, intent),
        expect,
        inputs,
        value.get("commit") is True,
        value.get("routine") is True,
        move,
        collect,
        hold,
        _line(value, "hint", 300),
        _line(value, "recovery", 300),
        _line(value, "recoveryExpect", 300),
        _line(value, "find", 300),
    )


def _inputs(value: object, number: int) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > MAX_INPUTS:
        raise PilotPlanError(f"Step {number} inputs must contain at most {MAX_INPUTS} entries.")
    result: dict[str, str] = {}
    for name, raw in value.items():
        if not isinstance(name, str) or _INPUT_NAME.fullmatch(name) is None:
            raise PilotPlanError(f"Step {number} has an invalid input name.")
        if (
            not isinstance(raw, str)
            or not raw
            or len(raw) > 2_000
            or any(ord(character) < 32 and character not in {"\n", "\t"} for character in raw)
        ):
            raise PilotPlanError(f"Step {number} input {name} is invalid.")
        if looks_secret(raw):
            raise PilotPlanError(REFUSED_INPUT_SENTENCE)
        result[name] = raw
    return result


def _move(value: dict[str, object], inputs: dict[str, str], number: int) -> PilotMove | None:
    action = value.get("do")
    if action is None:
        return None
    if not isinstance(action, str) or action not in _MOVES:
        raise PilotPlanError(f"Step {number} has an invalid action.")
    allowed = {
        "on",
        "x",
        "y",
        "toOn",
        "toX",
        "toY",
        "direction",
        "ms",
        "see",
        "gone",
        "waitMs",
        "keys",
        "amount",
        "fingers",
    }
    values = {key: item for key, item in value.items() if key in allowed and item is not None}
    input_name = value.get("input")
    if action == "type":
        if not isinstance(input_name, str) or input_name not in inputs:
            raise PilotPlanError(f"Step {number} type must name one of its inputs.")
        values["text"] = inputs[input_name]
    _validate_move(action, values, number)
    return PilotMove(action, values)


def _validate_move(action: str, values: dict[str, object], number: int) -> None:
    for name in ("x", "y", "toX", "toY"):
        item = values.get(name)
        if item is not None and (
            isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= 100_000
        ):
            raise PilotPlanError(f"Step {number} has an invalid {name}.")
    for name, maximum in (("ms", 30_000), ("waitMs", 30_000), ("amount", 20)):
        item = values.get(name)
        if item is not None and (
            isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= maximum
        ):
            raise PilotPlanError(f"Step {number} has an invalid {name}.")
    for name in ("on", "toOn", "see", "gone"):
        item = values.get(name)
        if item is not None and (
            not isinstance(item, str) or not item or len(item) > 120 or "\0" in item
        ):
            raise PilotPlanError(f"Step {number} has an invalid {name}.")
    if action == "key":
        keys = values.get("keys")
        if (
            not isinstance(keys, list)
            or not 1 <= len(keys) <= 5
            or any(not isinstance(key, str) or key.casefold() not in _KEYS for key in keys)
        ):
            raise PilotPlanError(f"Step {number} key needs 1 to 5 bounded keys.")
    if (values.get("x") is None) != (values.get("y") is None) or (values.get("toX") is None) != (
        values.get("toY") is None
    ):
        raise PilotPlanError(f"Step {number} must give both coordinates of a point.")
    if isinstance(values.get("on"), str) and values.get("x") is not None:
        raise PilotPlanError(f"Step {number} must name a control or a point, not both.")
    target = isinstance(values.get("on"), str) or isinstance(values.get("x"), int)
    end = isinstance(values.get("toOn"), str) or isinstance(values.get("toX"), int)
    direction = values.get("direction") in {"up", "down", "left", "right"}
    if action in {"tap", "double_tap", "right_click", "long_press", "hold"} and not (
        isinstance(values.get("on"), str)
        or isinstance(values.get("x"), int)
        and isinstance(values.get("y"), int)
    ):
        raise PilotPlanError(f"Step {number} needs a target.")
    if action == "hold" and values.get("ms") is None:
        raise PilotPlanError(f"Step {number} hold needs ms.")
    if action == "swipe" and end == direction:
        raise PilotPlanError(f"Step {number} swipe needs one direction or end target.")
    if action == "drag" and (not target or not end):
        raise PilotPlanError(f"Step {number} drag needs start and end targets.")
    if action == "scroll" and not direction:
        raise PilotPlanError(f"Step {number} scroll needs a direction.")
    if action == "wait" and values.get("ms") is None:
        raise PilotPlanError(f"Step {number} wait needs ms.")
    if action == "touch":
        _validate_fingers(values.get("fingers"), number)
    if _uses_point(values) and _watches(values):
        raise PilotPlanError(
            f"Step {number} cannot both use a point and wait for words. Use two steps."
        )


def _uses_point(values: dict[str, object]) -> bool:
    if any(values.get(name) is not None for name in ("x", "y", "toX", "toY")):
        return True
    fingers = values.get("fingers")
    if isinstance(fingers, list):
        for finger in fingers:
            if not isinstance(finger, dict):
                continue
            points = finger.get("points")
            if isinstance(points, list) and any(
                isinstance(point, dict) and point.get("x") is not None for point in points
            ):
                return True
    return False


def _watches(values: dict[str, object]) -> bool:
    if any(values.get(name) is not None for name in ("see", "gone", "on", "toOn")):
        return True
    fingers = values.get("fingers")
    if isinstance(fingers, list):
        for finger in fingers:
            if not isinstance(finger, dict):
                continue
            points = finger.get("points")
            if isinstance(points, list) and any(
                isinstance(point, dict) and point.get("on") is not None for point in points
            ):
                return True
    return False


def _validate_fingers(value: object, number: int) -> None:
    if not isinstance(value, list) or not 1 <= len(value) <= 5:
        raise PilotPlanError(f"Step {number} touch needs 1 to 5 fingers.")
    for finger in value:
        if not isinstance(finger, dict):
            raise PilotPlanError(f"Step {number} has an invalid finger.")
        points = finger.get("points")
        duration = finger.get("ms")
        start = finger.get("startMs", 0)
        hold = finger.get("holdMs", 0)
        if (
            not isinstance(points, list)
            or not 1 <= len(points) <= 16
            or any(not isinstance(point, dict) for point in points)
            or isinstance(duration, bool)
            or not isinstance(duration, int)
            or isinstance(start, bool)
            or not isinstance(start, int)
            or isinstance(hold, bool)
            or not isinstance(hold, int)
            or duration < 1
            or start < 0
            or hold < 0
            or duration + start + hold > 30_000
        ):
            raise PilotPlanError(f"Step {number} has an invalid finger path.")


def _collect(value: object, number: int) -> PilotCollect | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise PilotPlanError(f"Step {number} collect must be an object.")
    keep = _line(value, "keep", 300, required=True)
    screens = value.get("screens", 6)
    if isinstance(screens, bool) or not isinstance(screens, int) or not 1 <= screens <= 15:
        raise PilotPlanError(f"Step {number} collect.screens must be from 1 to 15.")
    return PilotCollect(cast(str, keep), screens)


def _line(
    value: dict[str, object], name: str, maximum: int, *, required: bool = False
) -> str | None:
    item = value.get(name)
    if item is None and not required:
        return None
    if (
        not isinstance(item, str)
        or not item.strip()
        or len(item) > maximum
        or "\0" in item
        or "\n" in item
        or "\r" in item
    ):
        raise PilotPlanError(f"{name} must be one bounded line of text.")
    return item.strip()


def _count(value: dict[str, object], name: str, default: int) -> int:
    item = value.get(name, default)
    if isinstance(item, bool) or not isinstance(item, int) or item < 1:
        raise PilotPlanError(f"budget.{name} must be a positive whole number.")
    return item
