"""What the person sees of a bot at work: on the screen, and in the picture for the conversation."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass

from drover.desktop_overlay.painting import Drawn, Point, Pointer, paint_frame
from drover.desktop_overlay.place import Box
from drover.desktop_overlay.stage import drawn_message
from drover.desktop_screen.models import ScreenDirection, ScreenTarget
from drover.desktop_screen.names import shown
from drover.desktop_screen.overlay import Overlay, out_of_the_picture

FRAME_SIDE = 960
MAX_FRAME_BYTES = 512 * 1024
# The pointer stays in the picture as long as it stays on the screen.
_POINTER_SECONDS = 2.5
_NAME_CHARACTERS = 40


@dataclass(frozen=True, slots=True)
class Deed:
    """What a bot does, in words for the person, and where."""

    words: str
    target: ScreenTarget | None = None
    # Whether the name of the element belongs to the words.
    named: bool = False
    ring: bool = False


_CHORD_KEYS = frozenset({"alt", "control", "ctrl", "super"})

READ = Deed("Read the window")
READ_SCREEN = Deed("Look at the screen")


def click(target: ScreenTarget, button: str = "left", twice: bool = False) -> Deed:
    words = {"right": "Right-click", "middle": "Middle-click"}.get(button, "Click")
    return Deed("Double-click" if twice else words, target, named=True, ring=True)


def press(keys: Sequence[str]) -> Deed:
    # One letter alone, or with Shift, can be a part of a password that is typed key by key.
    letters = any(len(key) == 1 for key in keys)
    chord = any(key.split("_")[0] in _CHORD_KEYS for key in keys)
    return Deed("Press a key" if letters and not chord else f"Press {'+'.join(keys)}")


def scroll(direction: ScreenDirection, target: ScreenTarget) -> Deed:
    return Deed(f"Scroll {direction.value}", target)


def choose(path: Sequence[str]) -> Deed:
    return Deed(f"Choose {_short(path[-1])}")


def drag(target: ScreenTarget, moves: bool) -> Deed:
    return Deed("Drag" if moves else "Press", target)


def type_into(element: str | None) -> Deed:
    return Deed("Type", None if element is None else ScreenTarget(element))


def set_value(element: str | None) -> Deed:
    return Deed("Choose a value", None if element is None else ScreenTarget(element))


def open_app(name: str) -> Deed:
    return Deed(f"Open {_short(name)}")


def _short(name: str) -> str:
    return shown(name, "an item", _NAME_CHARACTERS)


@dataclass(frozen=True, slots=True)
class _Pointed:
    window: str | None
    pointer: Pointer
    until: float


@dataclass(frozen=True, slots=True)
class _Marked:
    window: str
    marks: tuple[Drawn, ...]
    until: float


class Feedback:
    def __init__(
        self, overlay: Overlay | None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._overlay = overlay
        self._clock = clock
        self._pointed: _Pointed | None = None
        self._marked: _Marked | None = None

    @property
    def process(self) -> int | None:
        return self._overlay.process if self._overlay is not None else None

    @property
    def shows(self) -> bool:
        return self._overlay is not None

    async def can_mark(self) -> bool:
        return self._overlay is not None and await self._overlay.ready()

    def point(
        self,
        window: str | None,
        bot: str,
        deed: Deed,
        *,
        place: Box | None,
        name: str | None,
        seen: Box | None,
        app: str,
        covered: Callable[[Point], bool],
    ) -> None:
        """Shows the pointer. The words name the app when another window covers the place."""
        at = self._where(window, place, seen)
        if at is None:
            return
        words = f"{deed.words} {_short(name)}" if deed.named and name else deed.words
        text = f"{bot}: {words}" + (f" in {_short(app)}" if covered(at) else "")
        self._pointed = _Pointed(window, Pointer(at, text), self._clock() + _POINTER_SECONDS)
        if self._overlay is not None:
            self._overlay.send({"do": "point", "at": list(at), "text": text, "ring": deed.ring})

    def mark(self, window: str, marks: Sequence[Drawn], seconds: int) -> None:
        self._marked = _Marked(window, tuple(marks), self._clock() + seconds) if marks else None
        if self._overlay is not None:
            drawn = [drawn_message(mark) for mark in marks]
            self._overlay.send({"do": "marks", "marks": drawn, "seconds": seconds})

    @property
    def marked(self) -> tuple[str, tuple[Drawn, ...]] | None:
        """The window that has marks now, and the marks."""
        marked = self._marked
        if marked is None or marked.until <= self._clock():
            return None
        return marked.window, marked.marks

    def unmark(self) -> None:
        marked = self._marked
        if marked is not None:
            self.mark(marked.window, (), 0)

    def clear(self) -> None:
        self._pointed = self._marked = None
        if self._overlay is not None:
            self._overlay.send({"do": "clear"})

    def rest(self) -> None:
        self._pointed = self._marked = None
        if self._overlay is not None:
            self._overlay.rest()

    def close(self) -> None:
        """Ends the program for good. Nothing starts it again."""
        self.rest()
        self._overlay = None

    def away(self) -> AbstractAsyncContextManager[None]:
        """Takes everything off the screen while a picture is taken of it."""
        nothing = self._pointed is None and self._marked is None
        return out_of_the_picture(None if nothing else self._overlay)

    def paint(self, window: str | None, picture: bytes, seen: Box) -> bytes | None:
        """The picture as the person's conversation shows it. It works without an overlay too."""
        pointed, marked = self._pointed, self.marked
        now = self._clock()
        pointer = (
            pointed.pointer
            # The picture is taken a moment after the step, and still belongs to it.
            if pointed is not None and pointed.window == window and pointed.until + 2 > now
            else None
        )
        marks = marked[1] if marked is not None and window in (None, marked[0]) else ()
        return paint_frame(picture, seen, pointer, marks, side=FRAME_SIDE, limit=MAX_FRAME_BYTES)

    def _where(self, window: str | None, place: Box | None, seen: Box | None) -> Point | None:
        if place is not None:
            return place.middle
        pointed = self._pointed
        if (
            pointed is not None
            and pointed.window == window
            and pointed.until > self._clock()
            and (seen is None or seen.holds(pointed.pointer.at))
        ):
            return pointed.pointer.at
        if seen is None:
            return None
        return seen.x + seen.width / 2, seen.y + min(seen.height / 2, 60)
