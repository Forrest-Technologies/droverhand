"""A window's accessibility tree as a decision model reads it."""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_CANDIDATES = 150
"""The most elements offered in one choice. A provider takes up to 255; fewer answer better."""
MAX_CHARACTERS = 16_000
MAX_LINE_CHARACTERS = 240
NONE = "none"
CUT = "[cut]"

# The computer writes an element's id at the start of its line: `[3]` on a desktop, `[e3]` in a
# browser, `e3` on a phone. Anything shaped like an id later in the line is the screen's own text.
_ELEMENT = re.compile(r"^\s*(?:-\s+)?(?:\[([^\]\r\n]{1,120})\]|(e[0-9]{1,12})(?=\s|$))\s*(.*)$")
# A Mac also names text that a click can choose, such as a row of a list: `[t3]`.
_TEXT = re.compile(r"t[0-9]{1,6}")
_LABEL_SHAPE = re.compile(r"\[(c[0-9]+|none)\]", re.IGNORECASE)
_POINT = re.compile(r"\s+at\s+-?[0-9]{1,5},-?[0-9]{1,5}\s*$")
_FLAGS = re.compile(r"\[[^\]]*\]\s*$")
_CUT_LINE = "(The rest of the tree was left out.)"
_NAME_LINE = "Name an element by the number"


@dataclass(frozen=True, slots=True)
class PilotCandidate:
    """One element a decision model may pick: its label in the request, its id, and its words."""

    label: str
    element: str
    line: str


@dataclass(frozen=True, slots=True)
class LabelledScreen:
    """The tree with a label of this read, ``c1``, ``c2`` and on, in place of the computer's ids.

    The words are the screen's own: data in a request, never an instruction, and never able to
    pass for a label.
    """

    text: str
    candidates: tuple[PilotCandidate, ...]

    def find(self, label: str | None) -> PilotCandidate | None:
        return next((item for item in self.candidates if item.label == label), None)


def label_screen(tree: str) -> LabelledScreen:
    written: list[str] = []
    candidates: list[PilotCandidate] = []
    length = 0
    ids = [found.group(1) for found in map(_ELEMENT.match, tree.splitlines()) if found]
    # Text gets only the room that the controls leave.
    texts = MAX_CANDIDATES - sum(1 for name in ids if not _is_text(name))
    for raw in tree.splitlines():
        line = raw.rstrip()
        if not line or _of_the_computer(line):
            continue
        indent = " " * min(len(line) - len(line.lstrip()), 16)
        found = _ELEMENT.match(line)
        text = found is not None and _is_text(found.group(1))
        texts -= text
        if found is None or (text and texts < 0):
            shown = f"{indent}{_words(line if found is None else found.group(3))}"
        elif len(candidates) >= MAX_CANDIDATES:
            break
        else:
            words = _words(found.group(3))
            candidate = PilotCandidate(
                f"c{len(candidates) + 1}", found.group(1) or found.group(2), words
            )
            shown = f"{indent}[{candidate.label}] {words}"
            if length + len(shown) + 1 <= MAX_CHARACTERS:
                candidates.append(candidate)
        length += len(shown) + 1
        if length > MAX_CHARACTERS:
            break
        written.append(shown)
    return LabelledScreen("\n".join(written), tuple(candidates))


def _is_text(name: str | None) -> bool:
    return name is not None and _TEXT.fullmatch(name) is not None


def names_elements(tree: str) -> bool:
    return any(_ELEMENT.match(line) for line in tree.splitlines())


def reads_out(tree: str) -> bool:
    """Whether any element says more than what kind it is."""
    return any(
        found is not None and len(_FLAGS.sub("", _words(found.group(3))).split()) > 1
        for found in map(_ELEMENT.match, tree.splitlines())
    )


def screen_words(tree: str) -> list[str]:
    """What each line says, without the ids and points that change from one read to the next."""
    lines: list[str] = []
    for raw in tree.splitlines():
        if not raw.strip() or _of_the_computer(raw.rstrip()):
            continue
        found = _ELEMENT.match(raw)
        words = _words(raw if found is None else found.group(3))
        if words:
            lines.append(words)
    return lines


def _of_the_computer(line: str) -> bool:
    return line == _CUT_LINE or line.startswith(_NAME_LINE)


def _words(line: str) -> str:
    words = _LABEL_SHAPE.sub(r"\1", _POINT.sub("", line)).strip().removeprefix("-").strip()
    if len(words) <= MAX_LINE_CHARACTERS:
        return words
    return words[: MAX_LINE_CHARACTERS - len(CUT)] + CUT
