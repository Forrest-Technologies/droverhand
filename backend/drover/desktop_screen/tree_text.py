"""A window's accessibility tree as lines for queue watchers and text-named targets.

Port of Drover.Connector/ScreenTreeText.cs.
"""

from __future__ import annotations

import re
from typing import Final

from drover.desktop_screen.mac_window import PLACE
from drover.desktop_screen.sentences import TREE_CUT_LINE

TREE_HEADER: Final = "Name an element by the number in its brackets: [12] is element 12."
TEXTS_HEADER: Final = f"{TREE_HEADER} Text to click has a name such as {PLACE}3."
NOT_OF_THE_WINDOW: Final = frozenset({TREE_HEADER, TEXTS_HEADER, TREE_CUT_LINE})
"""Lines for the bot that the window itself does not show."""

_DESKTOP_ID: Final = re.compile(r"^(?:-\s*)?\[(t?[0-9]{1,6})\]")
_PHONE_ID: Final = re.compile(r"\[(e[0-9]{1,6})\](?:\s+at\s+[0-9]{1,5},[0-9]{1,5})?$")


_CONTROL: Final = re.compile(r'^[A-Za-z][\w.$-]* ".*"$')
"""A control by its kind and whole name, which only that kind with that name fits."""


class ScreenTreeText:
    def __init__(self, lines: tuple[tuple[str, str | None], ...]) -> None:
        self._lines = lines

    @classmethod
    def read(cls, tree: str | None) -> ScreenTreeText:
        lines: list[tuple[str, str | None]] = []
        for raw in (tree or "").split("\n"):
            line = raw.strip()
            if not line or line in NOT_OF_THE_WINDOW:
                continue
            desktop = _DESKTOP_ID.search(line)
            if desktop is not None:
                start, end = desktop.span()
                lines.append(((line[:start] + line[end:]).strip(), desktop.group(1)))
                continue
            phone = _PHONE_ID.search(line)
            if phone is not None:
                start, end = phone.span()
                lines.append(((line[:start] + line[end:]).strip(), phone.group(1)))
                continue
            lines.append((line, None))
        return cls(tuple(lines))

    def shows(self, text: str) -> bool:
        folded = text.casefold()
        return any(folded in words.casefold() for words, _ in self._lines)

    def element(self, text: str) -> tuple[str | None, bool]:
        folded = text.casefold()
        control = _CONTROL.match(text) is not None
        fits = [
            (words, element)
            for words, element in self._lines
            if element is not None
            and folded in words.casefold()
            and (not control or _is_control(words, text))
        ]
        # A label often says the same as the control next to it, and the control is what is meant.
        fits = [fit for fit in fits if not fit[1].startswith("t")] or fits
        if len(fits) > 1:
            whole = [fit for fit in fits if _whole_words(fit[0], text)]
            if whole:
                fits = whole
        if len(fits) > 1:
            named = [fit for fit in fits if f'"{folded}"' in fit[0].casefold()]
            if named:
                fits = named
        if not fits:
            return None, False
        if len(fits) == 1:
            return fits[0][1], False
        return None, True


def _is_control(words: str, control: str) -> bool:
    rest = words[len(control) :]
    return (
        words.casefold().startswith(control.casefold())
        and (not rest or rest[0].isspace())
        and '"' not in rest
    )


def _whole_words(words: str, text: str) -> bool:
    lowered = words.casefold()
    needle = text.casefold()
    if not needle:
        return False
    at = lowered.find(needle)
    while at >= 0:
        before = at == 0 or not words[at - 1].isalnum()
        after_at = at + len(needle)
        after = after_at >= len(words) or not words[after_at].isalnum()
        if before and after:
            return True
        at = lowered.find(needle, at + 1)
    return False
