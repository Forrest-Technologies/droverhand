"""What a bot's pointer and marks do over time. A canvas puts the pictures on the screen."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from PIL import Image

from drover.desktop_overlay.painting import (
    Drawn,
    Point,
    Pointer,
    Sprite,
    mark_sprites,
    pointer_sprite,
    ring_sprite,
)
from drover.desktop_overlay.place import Box

FLIGHT_SECONDS = 0.18
RING_SECONDS = 0.45
FADE_SECONDS = 0.3
# How long the pointer stays after a step, with the fade.
POINTER_SECONDS = 2.5
FRAME_SECONDS = 1 / 60
# How often to look whether something has to go.
REST_SECONDS = 0.1

_POINTER = "pointer"
_RING = "ring"


class Canvas(Protocol):
    """The windows of one system. Places are in its own units, as the screen driver gives them."""

    reduced_motion: bool

    def area(self, at: Point) -> Box:
        """The display at a place."""
        ...

    def scale(self, at: Point) -> tuple[float, float]:
        """How many pixels one unit of a place has there, and how many a design pixel takes."""
        ...

    def put(self, key: str, image: Image.Image, at: Point, scale: float) -> None: ...

    def move(self, key: str, at: Point) -> None: ...

    def fade(self, key: str, alpha: float) -> None: ...

    def drop(self, key: str) -> None: ...

    def hide(self, hidden: bool) -> None: ...

    def pump(self) -> None: ...


@dataclass(slots=True)
class _Up:
    until: float
    fades: float
    alpha: float = 1.0


@dataclass(slots=True)
class _Flight:
    start: Point
    stop: Point
    began: float


class Stage:
    def __init__(self, canvas: Canvas) -> None:
        self._canvas = canvas
        self._up: dict[str, _Up] = {}
        self._at: Point | None = None
        # From the tip of the pointer to the corner of its picture.
        self._corner: Point = (0, 0)
        self._drawn: tuple[str, Point, float] | None = None
        self._flight: _Flight | None = None
        self._marks: list[str] = []

    def take(self, message: Mapping[str, object], now: float) -> str | None:
        """Applies one message, and gives the answer that its sender waits for."""
        match message.get("do"):
            case "point":
                self._point(message, now)
            case "marks":
                self._show(message, now)
            case "clear":
                for key in list(self._up):
                    self._drop(key)
            case "hide":
                self._canvas.hide(True)
                self._canvas.pump()
                return f"hidden {message.get('id')}"
            case "unhide":
                self._canvas.hide(False)
        return None

    def tick(self, now: float) -> float | None:
        """Moves on to now. Gives the seconds until the next look, or None when nothing is up."""
        moving = self._fly(now)
        for key, up in list(self._up.items()):
            left = up.until - now
            if left <= 0:
                self._drop(key)
            elif left < up.fades and not self._canvas.reduced_motion:
                moving = True
                alpha = left / up.fades
                if abs(alpha - up.alpha) > 0.02:
                    up.alpha = alpha
                    self._canvas.fade(key, alpha)
        if not self._up:
            return None
        return FRAME_SECONDS if moving else REST_SECONDS

    def _point(self, message: Mapping[str, object], now: float) -> None:
        goal = _place(message.get("at"))
        text = str(message.get("text") or "")
        if goal is None:
            return
        pixels, unit = self._canvas.scale(goal)
        # Before the pointer, which then lies over it.
        if message.get("ring") is True and not self._canvas.reduced_motion:
            ring = ring_sprite((goal[0] * pixels, goal[1] * pixels), unit)
            self._put(_RING, ring, pixels, _Up(now + RING_SECONDS, RING_SECONDS))
        up = self._up.get(_POINTER)
        if up is None or self._drawn != (text, goal, pixels):
            area = _scaled(self._canvas.area(goal), pixels)
            tip = goal[0] * pixels, goal[1] * pixels
            sprite = pointer_sprite(Pointer(tip, text), area, unit)
            self._corner = (sprite.x - tip[0]) / pixels, (sprite.y - tip[1]) / pixels
            start = self._at if up is not None and self._at is not None else goal
            if self._canvas.reduced_motion or start == goal:
                self._flight, self._at = None, goal
            else:
                self._flight, self._at = _Flight(start, goal, now), start
            self._canvas.put(_POINTER, sprite.image, self._tip_to_corner(self._at), pixels)
            self._drawn = text, goal, pixels
        elif up.alpha < 1:
            self._canvas.fade(_POINTER, 1)
        self._up[_POINTER] = _Up(now + POINTER_SECONDS, FADE_SECONDS)

    def _show(self, message: Mapping[str, object], now: float) -> None:
        for key in self._marks:
            self._drop(key)
        self._marks.clear()
        marks, seconds = message.get("marks"), message.get("seconds")
        if not isinstance(marks, Sequence) or not isinstance(seconds, (int, float)):
            return
        for mark in marks:
            drawn = drawn_from(mark)
            if drawn is None:
                continue
            place = drawn.area.middle
            pixels, unit = self._canvas.scale(place)
            within = _scaled(self._canvas.area(place), pixels)
            there = Drawn(drawn.shape, _scaled(drawn.area, pixels), drawn.text, drawn.is_area)
            for sprite in mark_sprites(there, within, unit):
                key = f"mark{len(self._marks)}"
                self._marks.append(key)
                self._put(key, sprite, pixels, _Up(now + seconds, FADE_SECONDS))

    def _put(self, key: str, sprite: Sprite, pixels: float, up: _Up) -> None:
        self._canvas.put(key, sprite.image, (sprite.x / pixels, sprite.y / pixels), pixels)
        self._up[key] = up

    def _drop(self, key: str) -> None:
        if self._up.pop(key, None) is None:
            return
        self._canvas.drop(key)
        if key == _POINTER:
            self._at = self._drawn = self._flight = None

    def _fly(self, now: float) -> bool:
        flight = self._flight
        if flight is None:
            return False
        part = min(1.0, max(0.0, (now - flight.began) / FLIGHT_SECONDS))
        eased = 1 - (1 - part) ** 3
        self._at = (
            flight.start[0] + (flight.stop[0] - flight.start[0]) * eased,
            flight.start[1] + (flight.stop[1] - flight.start[1]) * eased,
        )
        self._canvas.move(_POINTER, self._tip_to_corner(self._at))
        if part >= 1:
            self._flight = None
        return self._flight is not None

    def _tip_to_corner(self, tip: Point) -> Point:
        return tip[0] + self._corner[0], tip[1] + self._corner[1]


def drawn_message(mark: Drawn) -> dict[str, object]:
    area = mark.area
    return {
        "shape": mark.shape,
        "area": [area.x, area.y, area.width, area.height],
        "text": mark.text,
        "isArea": mark.is_area,
    }


def drawn_from(message: object) -> Drawn | None:
    if not isinstance(message, Mapping):
        return None
    area, text = message.get("area"), message.get("text")
    if not isinstance(area, Sequence) or len(area) != 4:
        return None
    return Drawn(
        str(message.get("shape")),
        Box(*(float(side) for side in area)),
        text if isinstance(text, str) else None,
        message.get("isArea") is not False,
    )


def _place(value: object) -> Point | None:
    if not isinstance(value, Sequence) or len(value) != 2:
        return None
    return float(value[0]), float(value[1])


def _scaled(box: Box, by: float) -> Box:
    return Box(box.x * by, box.y * by, box.width * by, box.height * by)
