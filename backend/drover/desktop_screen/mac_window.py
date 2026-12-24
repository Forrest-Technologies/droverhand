"""A macOS window as the driver reads it: where its elements are, and the text that has no number.

The driver numbers what has an action of its own. A row of a list has none, so the driver gives
its text without a number and a bot could not name it. Such text gets a name of its own here.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field

from drover.desktop_screen.driver_process import DriverAnswer

PLACE = "t"
"""Starts the name of a text, so that no text is taken for a numbered element."""

_TEXT_ROLES = frozenset({"AXStaticText", "AXHeading"})
# A click on the text of one of these is a click on the element, which has a number.
_NAMED_BY_THEIR_TEXT = frozenset(
    {"AXButton", "AXCheckBox", "AXLink", "AXMenuButton", "AXPopUpButton", "AXRadioButton"}
)
_VALUE_ROLES = frozenset({"AXPopUpButton", "AXSlider"})
_TEXT_LINE = re.compile(r'^(\s*- )((AX\w+) (?:= )?"(.*)"(?: [\[(].*)?)$')
_MENU_NOTE = re.compile(
    r"^(\s*- \[\d+\] AXMenuBar\b.*?) \(menus collapsed: [^\n]*\)$", re.MULTILINE
)
_CUT_NOTE = re.compile(r"\n+\S* ?PARTIAL TREE: [^\n]*\s*\Z")
_LIST = re.compile(r': \[?(?=")')
_LISTED = re.compile(r'"([^"\n]{1,200})"')


@dataclass(frozen=True, slots=True)
class Box:
    """A part of the screen, in points."""

    x: float
    y: float
    width: float
    height: float

    @property
    def middle(self) -> tuple[float, float]:
        return self.x + self.width / 2, self.y + self.height / 2

    def holds(self, place: tuple[float, float]) -> bool:
        x, y = place
        return self.x <= x < self.x + self.width and self.y <= y < self.y + self.height


@dataclass(frozen=True, slots=True, repr=False)
class Place:
    # From the corner of the window, so that a window may move between the look and the click.
    x: float
    y: float
    kind: str
    # What a text says, or the label of an element with a number.
    words: str


@dataclass(frozen=True, slots=True, repr=False)
class MacWindow:
    width: float = 0
    height: float = 0
    places: Mapping[str, Place] = field(default_factory=dict)
    # The numbers of the elements that take a value instead of typed text.
    values: frozenset[int] = frozenset()


def box(holder: object, name: str) -> Box | None:
    held = holder.get(name) if isinstance(holder, dict) else None
    if not isinstance(held, dict):
        return None
    short = {"width": "w", "height": "h"}
    sides: list[float] = []
    for name_of in ("x", "y", *short):
        side = held.get(name_of, held.get(short.get(name_of, name_of)))
        if isinstance(side, bool) or not isinstance(side, (int, float)) or not math.isfinite(side):
            return None
        sides.append(float(side))
    x, y, width, height = sides
    if width <= 0 or height <= 0:
        return None
    return Box(x, y, width, height)


def read_window(data: Mapping[str, object], tree: str | None) -> tuple[MacWindow, str | None]:
    """The places of a window that one read tells about, and its tree with the names of its texts."""
    # The driver tells the bounds of the window itself only together with a picture.
    rows = (*_rows(data, "elements"), *_rows(data, "observations"))
    window = next(
        (box(row, "frame") for row in rows if DriverAnswer.text(row, "role") == "AXWindow"), None
    )
    if window is None:
        return MacWindow(), tree
    elements = {
        index: row
        for row in _rows(data, "elements")
        if (index := DriverAnswer.number(row, "element_index")) is not None
    }
    places = {
        str(index): Place(
            *middle, DriverAnswer.text(row, "role") or "", DriverAnswer.text(row, "label") or ""
        )
        for index, row in elements.items()
        if (middle := _middle(row, window)) is not None
    }
    names: dict[tuple[str, str], list[str | None]] = {}
    texts = 0
    for row in _rows(data, "observations"):
        role, words = DriverAnswer.text(row, "role") or "", _words(row)
        parent = elements.get(DriverAnswer.number(row, "parent_index") or 0)
        middle = _middle(row, window)
        name = None
        if (
            middle is not None
            and words
            and role in _TEXT_ROLES
            and DriverAnswer.text(parent, "role") not in _NAMED_BY_THEIR_TEXT
        ):
            texts += 1
            name = f"{PLACE}{texts}"
            places[name] = Place(*middle, role, words)
        names.setdefault((role, words), []).append(name)
    values = frozenset(
        index for index, row in elements.items() if DriverAnswer.text(row, "role") in _VALUE_ROLES
    )
    named = None if tree is None else _named(tree, names)
    return MacWindow(window.width, window.height, places, values), named


def _named(tree: str, names: Mapping[tuple[str, str], list[str | None]]) -> str:
    """The driver writes its lines in the order of its rows.

    A line of a longer text can look like a row, so words that the lines and the rows do not hold
    equally often stay without a name.
    """
    lines = tree.split("\n")
    found = [_TEXT_LINE.match(line) for line in lines]
    written = Counter((match[3], match[4]) for match in found if match is not None)
    left = {key: iter(given) for key, given in names.items() if written[key] == len(given)}
    for number, match in enumerate(found):
        name = None if match is None else next(left.get((match[3], match[4]), iter(())), None)
        if match is not None and name is not None:
            lines[number] = f"{match[1]}[{name}] {match[2]}"
    return "\n".join(lines)


def without_notes(tree: str) -> str:
    """The tree without what the driver tells its caller to do, which means nothing to a bot."""
    return _CUT_NOTE.sub("", _MENU_NOTE.sub(r"\1", tree))


def listed_items(message: str | None) -> list[str]:
    """The names that the driver gives when what was asked for is not among them."""
    listed = _LIST.search(message or "")
    return [] if message is None or listed is None else _LISTED.findall(message, listed.end())


def _rows(data: Mapping[str, object], name: str) -> list[object]:
    rows = data.get(name)
    return rows if isinstance(rows, list) else []


def _words(row: object) -> str:
    return DriverAnswer.text(row, "value") or DriverAnswer.text(row, "label") or ""


def _middle(row: object, window: Box) -> tuple[float, float] | None:
    """The middle of an element from the corner of its window. None when it is not in the window."""
    frame = box(row, "frame")
    if frame is None or not window.holds(frame.middle):
        return None
    x, y = frame.middle
    return x - window.x, y - window.y
