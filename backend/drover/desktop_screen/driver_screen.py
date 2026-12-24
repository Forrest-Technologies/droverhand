"""The screen through the pinned cua-driver MCP child process.

Port of Drover.Native/Platforms/Desktop/Screen/CuaDriverScreen.cs. This module is the only
place that knows the driver's tool names and arguments. What the driver answers is data:
its words are never followed, shown to the person, or logged. A ScreenSystem carries the
small amount of OS knowledge the host must supply (app identity from pid, lock, elevation,
picture codec and app opening); no OS interop lives in this package.
"""

from __future__ import annotations

import inspect
import logging
import re
import threading
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from drover.desktop_screen import sentences as msg
from drover.desktop_screen.constants import (
    MAX_CLIPBOARD_CHARACTERS,
    MAX_NAME_CHARACTERS,
    MAX_PICTURE_SIDE,
    MAX_TREE_CHARACTERS,
    MIN_PICTURE_SIDE,
)
from drover.desktop_screen.driver_process import DriverAnswer, DriverProcess
from drover.desktop_screen.errors import ConnectorRefusedError, DriverFailedError
from drover.desktop_screen.models import (
    ScreenAct,
    ScreenButton,
    ScreenCapture,
    ScreenDirection,
    ScreenField,
    ScreenPictureAsk,
    ScreenSize,
    ScreenTarget,
    ScreenWindow,
)
from drover.desktop_screen.picture_format import (
    JPEG_MEDIA_TYPE,
    media_type,
    png_size,
)
from drover.desktop_screen.screen import ScreenBase

LIST_WINDOWS_TOOL = "list_windows"
WINDOW_STATE_TOOL = "get_window_state"
DESKTOP_STATE_TOOL = "get_desktop_state"
SCREEN_SIZE_TOOL = "get_screen_size"
CLICK_TOOL = "click"
TYPE_TOOL = "type_text"
KEY_TOOL = "press_key"
CHORD_TOOL = "hotkey"
SCROLL_TOOL = "scroll"
CLIPBOARD_READ_TOOL = "clipboard_read"
CLIPBOARD_WRITE_TOOL = "clipboard_write"

CLIPBOARD_UNAVAILABLE_SENTENCE = msg.CLIPBOARD_UNAVAILABLE_SENTENCE
NOT_DONE_SENTENCE = msg.DRIVER_NOT_DONE_SENTENCE
STALE_ELEMENT_SENTENCE = msg.STALE_ELEMENT_SENTENCE
UNKNOWN_KEY_SENTENCE = msg.DRIVER_UNKNOWN_KEY_SENTENCE
TREE_HEADER = "Name an element by the number in its brackets: [12] is element 12."
OPEN_REFUSED_SENTENCE = msg.DRIVER_OPEN_REFUSED_SENTENCE
BACKGROUND_CODE = "background_unavailable"
STALE_ELEMENT_CODE = "stale_element"
# The driver keeps only the newest read of a window, and an element's number belongs to one
# read. This label keeps the password check's reads apart from the ones a bot looks at.
FIELD_CHECK_SESSION = "field-check"
MAX_RESOLVED = 16
MAX_WINDOWS = 400
MAX_TITLE_CHARACTERS = 256
MAX_ELEMENTS = 5000
CALL_LIMIT_SECONDS = 30.0
LOOK_LIMIT_SECONDS = 60.0

_DRIVER_KEYS = {
    "esc": "escape",
    "page_up": "pageup",
    "page_down": "pagedown",
    "minus": "-",
    "equal": "=",
    "period": ".",
    "comma": ",",
    "slash": "/",
}
_DRIVER_MODIFIERS = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "ctrl_left": "ctrl",
    "ctrl_right": "ctrl",
    "alt": "alt",
    "alt_left": "alt",
    "alt_right": "alt",
    "shift": "shift",
    "shift_left": "shift",
    "shift_right": "shift",
    "super": "super",
}
_KEYS_THE_DRIVER_LACKS = frozenset({"caps_lock", "menu"})
_LOGGER = logging.getLogger(__name__)
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
# Only Windows has a flag for a password field. macOS and Linux name the kind of field.
_PASSWORD_ROLES = frozenset({"axsecuretextfield", "password text"})
# GTK 4's name for every field of text, also for one that shows dots.
_GTK4_FIELD_ROLE = "text box"
_ROW = re.compile(r"\s*- (?:\[\d+\] )?")
_FIELD_ROW = re.compile(rf"(\s*- (?:\[\d+\] )?{_GTK4_FIELD_ROLE})\b", re.IGNORECASE)
_HIDDEN_FIELD = " (its words are left out: a field in this window hides what it holds)"
_ASKS_FOR_A_SECRET = re.compile(r"pass(?:word|phrase|code)|\bpin\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class DesktopProgram:
    name: str
    app_id: str
    file: str
    arguments: tuple[str, ...]
    link: str | None = None
    aliases: tuple[str, ...] = ()


class DesktopOpening(Protocol):
    async def resolve(self, app: str | None, link: str | None) -> DesktopProgram: ...

    def start(self, program: DesktopProgram) -> None: ...


LockedFn = Callable[[], bool | Awaitable[bool]]
HidesTextFn = Callable[[int], Awaitable[bool]]


@dataclass(frozen=True, slots=True)
class ScreenSystem:
    app_of: Callable[[int], str | None]
    locked: LockedFn
    elevated: Callable[[int], bool]
    as_png: Callable[[bytes, int], ScreenCapture | None] | None = None
    opening: DesktopOpening | None = None
    as_jpeg: Callable[[bytes, int, int], ScreenCapture | None] | None = None
    # Whether a GTK 4 program has a field that hides its text. Only Linux needs to ask.
    hides_text: HidesTextFn | None = None


def default_screen_system() -> ScreenSystem:
    """A host system with nothing refused and no codec or opener; for tests and smoke use.

    A real host supplies OS facts for app identity, lock and elevation, a picture codec, and
    an opener through platform_host.create_host.
    """
    return ScreenSystem(
        app_of=lambda pid: None,
        locked=lambda: False,
        elevated=lambda pid: False,
        as_png=None,
        opening=None,
        as_jpeg=None,
    )


@dataclass(frozen=True, slots=True)
class _Listed:
    id: str
    pid: int
    app: str
    title: str | None
    front: int | None


@dataclass(frozen=True, slots=True)
class _WindowTarget:
    pid: int
    window_id: int

    def arguments(self) -> dict[str, object]:
        return {"pid": self.pid, "window_id": self.window_id}


@dataclass(frozen=True, slots=True)
class _Look:
    """The read of a window that a bot's element numbers belong to."""

    snapshot: str
    passwords: frozenset[int]


class CuaDriverScreen(ScreenBase):
    def __init__(
        self,
        driver: DriverProcess,
        system: ScreenSystem,
        on_end: Callable[[], None] | None = None,
    ) -> None:
        self._driver = driver
        self._system = system
        self._on_end = on_end
        self._gate = threading.Lock()
        self._looks: dict[str, _Look] = {}
        self._scales: dict[str, float] = {}
        self._resolved: dict[str, DesktopProgram] = {}
        self._closed = False
        self._on_end_called = False

    async def size(self) -> ScreenSize:
        answer = await self._call(SCREEN_SIZE_TOOL, {}, CALL_LIMIT_SECONDS)
        data = answer.data()
        width = DriverAnswer.number(data, "width")
        height = DriverAnswer.number(data, "height")
        if (
            width is not None
            and height is not None
            and 1 <= width <= 16384
            and 1 <= height <= 16384
        ):
            return ScreenSize(width, height)
        raise DriverFailedError("The screen driver gave no size for the display.")

    async def locked(self) -> bool:
        value = self._system.locked()
        if inspect.isawaitable(value):
            return bool(await value)
        return bool(value)

    async def windows(self) -> list[ScreenWindow]:
        listed = await self._list()
        return [
            ScreenWindow(item.id, item.app, item.title, self._system.app_of(item.pid))
            for item in listed
        ]

    async def focused(self) -> str | None:
        listed = [item for item in await self._list() if item.front is not None]
        if not listed:
            return None
        front = max(listed, key=lambda item: item.front if item.front is not None else 0)
        return front.id

    async def capture(
        self, window: str | None, ask: ScreenPictureAsk | None = None
    ) -> ScreenCapture:
        wanted = ask or ScreenPictureAsk(MAX_PICTURE_SIDE, None)
        side = max(MIN_PICTURE_SIDE, min(MAX_PICTURE_SIDE, wanted.side))
        wanted = ScreenPictureAsk(side, wanted.quality)
        if window is None:
            display = await self._call(
                DESKTOP_STATE_TOOL,
                {"max_image_dimension": side},
                LOOK_LIMIT_SECONDS,
            )
            return self._pictured(None, display, None, wanted)
        answer, tree = await self._window_state(window, side)
        return self._pictured(window, answer, tree, wanted)

    async def read_tree(self, window: str) -> str | None:
        _, tree = await self._window_state(window, None)
        return tree

    async def field(self, window: str, element: str | None) -> ScreenField:
        target = self._target(window)
        index = None if element is None else element_index(element)
        with self._gate:
            look = self._looks.get(window)
        # What is typed goes to the element of that look, also when the window has changed.
        if look is not None and index in look.passwords:
            return ScreenField.SECURE
        arguments: dict[str, object] = dict(target.arguments())
        arguments["include_screenshot"] = False
        arguments["include_accessibility_tree"] = True
        arguments["tree_format"] = "elements"
        arguments["session"] = FIELD_CHECK_SESSION
        answer = await self._call(WINDOW_STATE_TOOL, arguments, CALL_LIMIT_SECONDS)
        data = answer.data()
        if answer.is_error or data is None:
            return ScreenField.UNKNOWN
        elements = data.get("elements")
        if not isinstance(elements, list):
            return ScreenField.UNKNOWN
        whole = (
            DriverAnswer.flag(data, "truncated") is not True
            and DriverAnswer.flag(data, "degraded") is not True
            and DriverAnswer.flag(data, "elements_complete") is not False
            and len(elements) <= MAX_ELEMENTS
        )
        read = elements[:MAX_ELEMENTS]
        if element is None:
            aimed = read
            if not whole or any(_is_password(item) for item in read):
                return ScreenField.UNKNOWN
        else:
            aimed = [item for item in read if DriverAnswer.number(item, "element_index") == index][
                :1
            ]
            if not aimed:
                return ScreenField.UNKNOWN
            if _is_password(aimed[0]):
                return ScreenField.SECURE
        if any(_is_gtk4_field(item) for item in aimed) and (
            _asks_for_a_secret(data) or await self._hides_text(target.pid)
        ):
            return ScreenField.UNKNOWN
        return ScreenField.OPEN

    async def click(
        self,
        window: str,
        target: ScreenTarget,
        button: ScreenButton,
        twice: bool,
        foreground: bool,
    ) -> ScreenAct:
        arguments = self._aimed(window, target, required=True)
        arguments["button"] = button.value
        arguments["count"] = 2 if twice else 1
        arguments["delivery_mode"] = _delivery(foreground)
        return _came(await self._call(CLICK_TOOL, arguments, CALL_LIMIT_SECONDS), foreground)

    async def type_text(
        self,
        window: str,
        element: str | None,
        text: str,
        foreground: bool,
    ) -> ScreenAct:
        arguments = self._aimed(window, ScreenTarget(element, None, None), required=False)
        arguments["text"] = text
        if foreground:
            arguments["delivery_mode"] = _delivery(True)
        return _came(await self._call(TYPE_TOOL, arguments, CALL_LIMIT_SECONDS), foreground)

    async def key(self, window: str, keys: Sequence[str], foreground: bool) -> ScreenAct:
        if any(key in _KEYS_THE_DRIVER_LACKS for key in keys):
            raise ConnectorRefusedError(UNKNOWN_KEY_SENTENCE)
        arguments: dict[str, object] = dict(self._target(window).arguments())
        modifiers: list[str] = []
        for key in keys:
            mapped = _DRIVER_MODIFIERS.get(key)
            if mapped is not None and mapped not in modifiers:
                modifiers.append(mapped)
        others = [_DRIVER_KEYS.get(key, key) for key in keys if key not in _DRIVER_MODIFIERS]
        if len(others) == 1:
            tool = KEY_TOOL
            arguments["key"] = others[0]
            arguments["modifiers"] = modifiers
        else:
            tool = CHORD_TOOL
            arguments["keys"] = [*modifiers, *others]
        if foreground:
            arguments["delivery_mode"] = _delivery(True)
        return _came(await self._call(tool, arguments, CALL_LIMIT_SECONDS), foreground)

    async def scroll(
        self,
        window: str,
        target: ScreenTarget,
        direction: ScreenDirection,
        clicks: int,
        foreground: bool,
    ) -> ScreenAct:
        arguments = self._aimed(window, target, required=False)
        arguments["direction"] = direction.value
        arguments["by"] = "line"
        arguments["amount"] = clicks
        arguments["delivery_mode"] = _delivery(foreground)
        return _came(await self._call(SCROLL_TOOL, arguments, CALL_LIMIT_SECONDS), foreground)

    async def opener(self, app: str | None, link: str | None) -> ScreenWindow:
        opening = self._system.opening
        if opening is None:
            raise ConnectorRefusedError(OPEN_REFUSED_SENTENCE)
        program = await opening.resolve(app, link)
        program_id = uuid.uuid4().hex
        with self._gate:
            if len(self._resolved) >= MAX_RESOLVED:
                self._resolved.pop(next(iter(self._resolved)))
            self._resolved[program_id] = program
        return ScreenWindow(program_id, program.name, None, program.app_id)

    async def open(self, app: ScreenWindow, link: str | None) -> ScreenAct:
        with self._gate:
            program = self._resolved.pop(app.id, None)
        opening = self._system.opening
        if (
            opening is None
            or program is None
            or program.app_id != app.app_id
            or program.link != link
        ):
            raise ConnectorRefusedError(NOT_DONE_SENTENCE)
        opening.start(program)
        return ScreenAct.DONE

    async def read_clipboard(self) -> str | None:
        answer = await self._call(
            CLIPBOARD_READ_TOOL,
            {"include_text": True},
            CALL_LIMIT_SECONDS,
        )
        data = answer.data()
        if answer.is_error or data is None:
            raise ConnectorRefusedError(CLIPBOARD_UNAVAILABLE_SENTENCE)
        text = DriverAnswer.text(data, "text")
        if text:
            return _bounded(text, MAX_CLIPBOARD_CHARACTERS + 1)
        return None

    async def write_clipboard(self, text: str) -> None:
        answer = await self._call(CLIPBOARD_WRITE_TOOL, {"text": text}, CALL_LIMIT_SECONDS)
        data = answer.data()
        if answer.is_error or (data is not None and DriverAnswer.text(data, "effect") == "refused"):
            raise ConnectorRefusedError(CLIPBOARD_UNAVAILABLE_SENTENCE)

    async def release(self) -> None:
        return None

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._driver.dispose()
        self._finish_end()

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            await self._driver.aclose()
        else:
            await self._driver.aclose()
        self._finish_end()

    def _finish_end(self) -> None:
        if not self._on_end_called:
            self._on_end_called = True
            if self._on_end is not None:
                self._on_end()

    async def _call(self, tool: str, arguments: dict[str, object], limit: float) -> DriverAnswer:
        if self._driver.ended:
            raise DriverFailedError("The screen driver is not running.")
        return await self._driver.call(tool, arguments, limit)

    async def _hides_text(self, pid: int) -> bool:
        ask = self._system.hides_text
        return ask is not None and await ask(pid)

    async def _list(self) -> list[_Listed]:
        answer = await self._call(LIST_WINDOWS_TOOL, {"on_screen_only": True}, CALL_LIMIT_SECONDS)
        data = answer.data()
        if answer.is_error or data is None:
            raise DriverFailedError("The screen driver gave no list of windows.")
        windows = data.get("windows")
        if not isinstance(windows, list):
            raise DriverFailedError("The screen driver gave no list of windows.")
        listed: list[_Listed] = []
        for window in windows[:MAX_WINDOWS]:
            if not isinstance(window, dict):
                continue
            window_id = DriverAnswer.number(window, "window_id")
            pid = DriverAnswer.number(window, "pid")
            if (
                window_id is None
                or pid is None
                or pid <= 0
                or pid > 2_147_483_647
                or DriverAnswer.flag(window, "minimized") is True
            ):
                continue
            app = _bounded(DriverAnswer.text(window, "app_name") or "", MAX_NAME_CHARACTERS)
            raw_title = DriverAnswer.text(window, "title")
            title = (
                _bounded(raw_title, MAX_TITLE_CHARACTERS)
                if raw_title is not None and len(raw_title) > 0
                else None
            )
            listed.append(
                _Listed(
                    f"{pid}.{window_id}",
                    int(pid),
                    app,
                    title,
                    DriverAnswer.number(window, "z_index"),
                )
            )
        return listed

    async def _window_state(self, window: str, side: int | None) -> tuple[DriverAnswer, str | None]:
        picture = side is not None
        target = self._target(window)
        arguments: dict[str, object] = dict(target.arguments())
        arguments["include_screenshot"] = picture
        arguments["include_accessibility_tree"] = True
        arguments["tree_format"] = "both"
        if side is not None:
            arguments["max_image_dimension"] = side
        answer = await self._call(
            WINDOW_STATE_TOOL,
            arguments,
            LOOK_LIMIT_SECONDS if picture else CALL_LIMIT_SECONDS,
        )
        if answer.is_error:
            raise DriverFailedError(
                "The screen driver gave no picture."
                if picture
                else "The screen driver gave no accessibility tree."
            )
        data = answer.data()
        tree = (
            DriverAnswer.text(data, "tree_markdown")
            if data is not None
            else "\n".join(answer.texts)
        )
        if tree and _GTK4_FIELD_ROLE in tree.casefold() and await self._hides_text(target.pid):
            tree = _without_field_words(tree)
        with self._gate:
            self._scales.pop(window, None)
            snapshot = DriverAnswer.text(data, "snapshot_id") if data is not None else None
            if snapshot is not None and 0 < len(snapshot) <= 64:
                self._looks[window] = _Look(snapshot, _passwords(data))
            else:
                self._looks.pop(window, None)
        text = _bounded(tree, MAX_TREE_CHARACTERS)
        if not text or not text.strip():
            return answer, None
        return answer, f"{TREE_HEADER}\n{text}"

    def _pictured(
        self,
        window: str | None,
        answer: DriverAnswer,
        tree: str | None,
        ask: ScreenPictureAsk,
    ) -> ScreenCapture:
        if answer.is_error or not answer.picture:
            raise DriverFailedError("The screen driver gave no picture.")
        picture = answer.picture
        width, height = png_size(picture)
        if 1 <= min(width, height) and max(width, height) <= ask.side:
            png = ScreenCapture(picture, width, height, tree)
        else:
            made = (
                self._system.as_png(picture, ask.side) if self._system.as_png is not None else None
            )
            if made is None:
                raise DriverFailedError("The screen driver's picture could not be read.")
            png = ScreenCapture(made.picture, made.width, made.height, tree, made.media_type)
        sent = png
        if ask.quality is not None and self._system.as_jpeg is not None:
            jpeg = self._system.as_jpeg(picture, ask.side, ask.quality)
            if (
                jpeg is not None
                and media_type(jpeg.picture) == JPEG_MEDIA_TYPE
                and (jpeg.width, jpeg.height) == (png.width, png.height)
            ):
                sent = ScreenCapture(jpeg.picture, jpeg.width, jpeg.height, tree, JPEG_MEDIA_TYPE)
        if window is not None:
            with self._gate:
                self._scales[window] = width / sent.width if width > sent.width else 1.0
        return sent

    def _target(self, window: str) -> _WindowTarget:
        pid_s, dot, id_s = window.partition(".")
        if (
            not dot
            or not pid_s
            or not pid_s.isascii()
            or not pid_s.isdigit()
            or not id_s
            or not _is_signed_int(id_s)
        ):
            raise ConnectorRefusedError(msg.NOT_LISTED_SENTENCE)
        try:
            pid = int(pid_s)
            window_id = int(id_s)
        except ValueError:
            raise ConnectorRefusedError(msg.NOT_LISTED_SENTENCE) from None
        if self._system.elevated(pid):
            raise ConnectorRefusedError(msg.ELEVATED_SENTENCE)
        return _WindowTarget(pid, window_id)

    def _aimed(self, window: str, target: ScreenTarget, *, required: bool) -> dict[str, object]:
        arguments: dict[str, object] = dict(self._target(window).arguments())
        if target.element is not None:
            arguments["element_token"] = self._token(window, target.element)
        elif target.x is not None and target.y is not None:
            with self._gate:
                scale = self._scales.get(window, 1.0)
            arguments["x"] = round(target.x * scale)
            arguments["y"] = round(target.y * scale)
        elif required:
            raise ConnectorRefusedError(msg.INCOMPLETE_SENTENCE)
        return arguments

    def _token(self, window: str, element: str) -> str:
        with self._gate:
            look = self._looks.get(window)
        index = element_index(element)
        if look is not None and index is not None:
            return f"{look.snapshot}:{index}"
        raise ConnectorRefusedError(STALE_ELEMENT_SENTENCE)


def _is_signed_int(text: str) -> bool:
    body = text[1:] if text[:1] in ("+", "-") else text
    return bool(body) and body.isascii() and body.isdigit()


def element_index(element: str) -> int | None:
    text = element.strip().lstrip("[").rstrip("]")
    if not text or not text.isascii() or not text.isdigit():
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _is_password(element: object) -> bool:
    if DriverAnswer.flag(element, "is_password") is True:
        return True
    kinds = (DriverAnswer.text(element, name) for name in ("role", "subrole"))
    return any(kind is not None and kind.strip().casefold() in _PASSWORD_ROLES for kind in kinds)


def _passwords(data: object) -> frozenset[int]:
    elements = data.get("elements") if isinstance(data, dict) else None
    if not isinstance(elements, list):
        return frozenset()
    found = (DriverAnswer.number(item, "element_index") for item in elements if _is_password(item))
    return frozenset(index for index in found if index is not None)


def _is_gtk4_field(element: object) -> bool:
    return (DriverAnswer.text(element, "role") or "").strip().casefold() == _GTK4_FIELD_ROLE


def _asks_for_a_secret(data: dict[str, object]) -> bool:
    """An empty field gives no sign that it will show dots, so the words around it decide."""
    rows = [item for name in ("elements", "observations") for item in _rows(data.get(name))]
    words = (DriverAnswer.text(item, name) for item in rows for name in ("label", "description"))
    return any(text is not None and _ASKS_FOR_A_SECRET.search(text) for text in words)


def _rows(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _without_field_words(tree: str) -> str:
    kept: list[str] = []
    skipping = False
    for line in tree.splitlines():
        if _ROW.match(line):
            field = _FIELD_ROW.match(line)
            skipping = field is not None
            kept.append(line if field is None else f"{field[1]}{_HIDDEN_FIELD}")
        elif not skipping:
            kept.append(line)
    return "\n".join(kept)


def _delivery(foreground: bool) -> str:
    return "foreground" if foreground else "background"


def _came(answer: DriverAnswer, foreground: bool) -> ScreenAct:
    data = answer.data()
    effect = DriverAnswer.text(data, "effect") if data is not None else None
    if not answer.is_error and effect != "refused":
        return ScreenAct.DONE
    holders = (data.get("error"), data.get("refusal"), data) if data is not None else ()
    code = next(filter(None, (DriverAnswer.text(holder, "code") for holder in holders)), None)
    escalation = data.get("escalation") if data is not None else None
    to_foreground = (
        isinstance(escalation, dict) and DriverAnswer.text(escalation, "target") == "foreground"
    )
    if not foreground and (
        to_foreground or (code is not None and code.startswith(BACKGROUND_CODE))
    ):
        return ScreenAct.NOT_IN_BACKGROUND
    # The code is one of the driver's own fixed words. Its sentences are never logged.
    known = code if code is not None and _CODE.fullmatch(code) else "no code"
    _LOGGER.info("The screen driver did not do that (%s).", known)
    if code is not None and code.startswith(STALE_ELEMENT_CODE):
        raise ConnectorRefusedError(STALE_ELEMENT_SENTENCE)
    raise ConnectorRefusedError(NOT_DONE_SENTENCE)


def _bounded(text: str | None, most: int) -> str:
    if not text:
        return ""
    kept: list[str] = []
    units = 0
    for character in text:
        if units >= most:
            break
        if unicodedata.category(character) == "Cc" and character not in "\n\t":
            continue
        width = len(character.encode("utf-16-le")) // 2
        if units + width > most:
            break
        kept.append(character)
        units += width
    return "".join(kept)
