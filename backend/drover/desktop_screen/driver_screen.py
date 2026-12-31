"""The screen through the pinned cua-driver MCP child process.

Port of Drover.Native/Platforms/Desktop/Screen/CuaDriverScreen.cs. This module is the only
place that knows the driver's tool names and arguments. What the driver answers is data:
its words are never followed, shown to the person, or logged. A ScreenSystem carries the
small amount of OS knowledge the host must supply (app identity from pid, lock, elevation,
picture codec and app opening); no OS interop lives in this package.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import threading
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Protocol

from drover.desktop_overlay.place import Box
from drover.desktop_screen import sentences as msg
from drover.desktop_screen.constants import (
    MAX_CLIPBOARD_CHARACTERS,
    MAX_NAME_CHARACTERS,
    MAX_PICTURE_SIDE,
    MAX_TREE_CHARACTERS,
    MIN_PICTURE_SIDE,
)
from drover.desktop_screen.driver_process import DriverAnswer, DriverProcess
from drover.desktop_screen.errors import (
    ConnectorRefusedError,
    DriverFailedError,
    NotAmongError,
    TextLeftError,
)
from drover.desktop_screen.mac_window import (
    PLACE,
    FilledLine,
    MacWindow,
    Place,
    box,
    listed_items,
    read_window,
    without_notes,
)
from drover.desktop_screen.models import (
    ScreenAct,
    ScreenButton,
    ScreenCapture,
    ScreenDirection,
    ScreenField,
    ScreenPictureAsk,
    ScreenSize,
    ScreenStroke,
    ScreenTarget,
    ScreenWindow,
)
from drover.desktop_screen.picture_format import (
    JPEG_MEDIA_TYPE,
    media_type,
    png_size,
)
from drover.desktop_screen.screen import ScreenBase
from drover.desktop_screen.tree_text import TEXTS_HEADER, TREE_HEADER

LIST_WINDOWS_TOOL = "list_windows"
WINDOW_STATE_TOOL = "get_window_state"
DESKTOP_STATE_TOOL = "get_desktop_state"
SCREEN_SIZE_TOOL = "get_screen_size"
CLICK_TOOL = "click"
TYPE_TOOL = "type_text"
KEY_TOOL = "press_key"
CHORD_TOOL = "hotkey"
SCROLL_TOOL = "scroll"
DRAG_TOOL = "drag"
MENU_TOOL = "invoke_menu"
VALUE_TOOL = "set_value"
CLIPBOARD_READ_TOOL = "clipboard_read"
CLIPBOARD_WRITE_TOOL = "clipboard_write"

CLIPBOARD_UNAVAILABLE_SENTENCE = msg.CLIPBOARD_UNAVAILABLE_SENTENCE
NOT_DONE_SENTENCE = msg.DRIVER_NOT_DONE_SENTENCE
STALE_ELEMENT_SENTENCE = msg.STALE_ELEMENT_SENTENCE
UNKNOWN_KEY_SENTENCE = msg.DRIVER_UNKNOWN_KEY_SENTENCE
OPEN_REFUSED_SENTENCE = msg.DRIVER_OPEN_REFUSED_SENTENCE
BACKGROUND_CODE = "background_unavailable"
STALE_ELEMENT_CODE = "stale_element"
# The driver keeps only the newest read of a window, and an element's number belongs to one
# read. This label keeps the password check's reads apart from the ones a bot looks at.
FIELD_CHECK_SESSION = "field-check"
# The pictures for the person's conversation, so that they never renumber what a bot was told.
CHAT_PICTURE_SESSION = "chat-picture"
MAX_RESOLVED = 16
MAX_WINDOWS = 400
MAX_PROGRAM_WINDOWS = 16
MAX_TITLE_CHARACTERS = 256
MAX_ELEMENTS = 5000
CALL_LIMIT_SECONDS = 30.0
LOOK_LIMIT_SECONDS = 60.0
# On macOS and Windows the driver stops a read at 250 parts of a window or after a second, unless it
# is told more.
LONG_READ: dict[str, object] = {"max_elements": 800, "timeout_ms": 2_000}
WHOLE_READ: dict[str, object] = {"max_elements": 5_000, "timeout_ms": 10_000}
MAX_DRAG_MS = 2_000
MAX_LISTED_ITEMS = 40
# An open menu can take a moment to show its items, especially on slower ARM64 runners.
MENU_READS = 12
MENU_READ_SECONDS = 0.1
# Closing the menus is the last thing after a stop, which the person waits for.
MENU_CLOSE_LIMIT_SECONDS = 5.0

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
_MAC_MODIFIERS = {"ctrl": "ctrl", "alt": "option", "shift": "shift", "super": "cmd"}
# The Windows key opens the Start menu when it is let go, so it is not held during a click.
_WINDOWS_MODIFIERS = {"ctrl": "ctrl", "alt": "alt", "shift": "shift"}
_WINDOWS_ROWS = frozenset({"DataItem", "ListItem", "TreeItem"})
_WINDOWS_LISTS = frozenset({"DataGrid", "List", "Table", "Tree"})
# What takes a click for itself also when it is in a row.
_WINDOWS_CONTROLS = frozenset(
    {"Button", "CheckBox", "ComboBox", "Hyperlink", "MenuItem", "RadioButton", "SplitButton"}
)
_MAC_SECURE_SUBROLE = "AXSecureTextField"
# The driver chooses in a page of these in whichever window is in front, not in the one it is given.
_FRONT_PAGE_APPS = frozenset({"com.apple.safari", "com.apple.safaritechnologypreview"})
# Safari makes an app of its own of a page that the person adds to the Dock.
_FRONT_PAGE_APP = "com.apple.safari.webapp"
_MAC_LINES = frozenset({"axcombobox", "axtextfield"})
# What can have the keyboard without being a password field. In anything else, such as a web page
# that keeps its fields to itself, the text may land where nobody can tell.
_MAC_KEYBOARD_ROLES = frozenset(
    {
        "AXButton",
        "AXCell",
        "AXCheckBox",
        "AXComboBox",
        "AXLink",
        "AXList",
        "AXMenuButton",
        "AXOutline",
        "AXPopUpButton",
        "AXRadioButton",
        "AXRow",
        "AXSlider",
        "AXTable",
        "AXTextArea",
        "AXTextField",
    }
)
_KEYS_THE_DRIVER_LACKS = frozenset({"caps_lock", "menu"})
_LOGGER = logging.getLogger(__name__)
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
# Only Windows has a flag for a password field. macOS and Linux name the kind of field.
_LINUX_SECURE_ROLE = "password text"
_PASSWORD_ROLES = frozenset({"axsecuretextfield", _LINUX_SECURE_ROLE})
# GTK 4's names for a field of text. One that shows dots has the same name as any other.
_GTK4_FIELD_ROLES = frozenset({"text box", "search box"})
# The rows of a Linux tree that can hold a password.
_LINUX_FIELD_ROW = re.compile(
    rf"^[^\S\n]*- (?:\[\d+\] )?(?:{'|'.join(sorted({*_GTK4_FIELD_ROLES, _LINUX_SECURE_ROLE}))})\b",
    re.IGNORECASE | re.MULTILINE,
)
# What takes text on Linux. For anything else the driver looks for a field by itself.
_LINUX_TEXT_ROLES = frozenset(
    {
        *_GTK4_FIELD_ROLES,
        _LINUX_SECURE_ROLE,
        "text",
        "entry",
        "spin button",
        "terminal",
    }
)
# What takes text on any system. A driver can name such a field after what is in it.
_FIELD_ROLES = frozenset(
    {
        *_LINUX_TEXT_ROLES,
        "axcombobox",
        "axsearchfield",
        "axtextarea",
        "axtextfield",
        "combobox",
        "document",
        "edit",
    }
)
_LEFT_OUT = "(left out: this computer cannot tell that the screen shows these words)"
# What systems draw for a hidden character.
MASKS = frozenset("*\u2022\u25cf\u2731\u273a\u2b24")
_PASSWORD = re.compile(r"pass(?:word|phrase|code)", re.IGNORECASE)
_PIN = re.compile(r"\bpin\b", re.IGNORECASE)
# Every control character but a new line and a tab.
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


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


@dataclass(frozen=True, slots=True, repr=False)
class Gtk4Field:
    """A text field of a GTK 4 program, as the program itself describes it."""

    # The program on the accessibility bus and the path of the field, which no other field gets.
    place: tuple[str, str]
    name: str
    description: str
    # GTK 4.20 gives the dots of a field that hides its text. Before that it gives the text.
    words: str

    @property
    def own_name(self) -> str | None:
        """The driver names a field without a name after what it holds or what describes it."""
        name = self.name.strip()
        return None if not name or name in (self.words, self.description.strip()) else name

    @property
    def labels(self) -> set[str | None]:
        """What the driver can call it, now or with another text. None is a field without a name."""
        given = (self.name.strip(), self.description.strip(), self.words.strip())
        return {self.own_name, *filter(None, given)}

    def is_still(self, other: Gtk4Field) -> bool:
        return (self.place, self.own_name, self.words) == (other.place, other.own_name, other.words)


@dataclass(frozen=True, slots=True, repr=False)
class FieldTexts:
    """The text fields of a GTK 4 program."""

    # What they hold, where the screen shows the same.
    shown: frozenset[str]
    # Whether the program has a field that draws something else than it holds.
    hiding: bool
    fields: tuple[Gtk4Field, ...] = ()


class FieldWrite(StrEnum):
    TYPED = "typed"
    NOT_TYPED = "not_typed"
    # No GTK 4 field has the keyboard.
    NO_FIELD = "no_field"
    # The field hides its text, and nothing of what was typed is in it.
    HIDDEN = "hidden"
    # The same, but what was typed can still be in it.
    LEFT = "left"
    # The field holds something else than what was typed, or less of it.
    CHANGED = "changed"
    # The text is there, but the next one would land in front of it.
    CURSOR_STAYED = "cursor_stayed"
    # The text was sent, and nobody can say what became of it.
    UNSURE = "unsure"


@dataclass(frozen=True, slots=True, repr=False)
class Written:
    came: FieldWrite
    # The field with the text in it. Without this a bot has to look again.
    field: Gtk4Field | None = None
    # What can be in the field now, although the bot hears no.
    left: str = ""


FieldTextsFn = Callable[[int], Awaitable[FieldTexts | None]]
WriteFieldFn = Callable[[int, Gtk4Field | None, str], Awaitable[Written]]

_WRITE_REFUSALS = {
    FieldWrite.NOT_TYPED: NOT_DONE_SENTENCE,
    FieldWrite.HIDDEN: msg.SECURE_FIELD_SENTENCE,
    FieldWrite.LEFT: msg.LEFT_IN_FIELD_SENTENCE,
    FieldWrite.CHANGED: msg.CHANGED_TEXT_SENTENCE,
    FieldWrite.CURSOR_STAYED: msg.CURSOR_STAYED_SENTENCE,
    FieldWrite.UNSURE: msg.UNSURE_TYPING_SENTENCE,
}


@dataclass(frozen=True, slots=True)
class ScreenSystem:
    app_of: Callable[[int], str | None]
    locked: LockedFn
    elevated: Callable[[int], bool]
    as_png: Callable[[bytes, int], ScreenCapture | None] | None = None
    opening: DesktopOpening | None = None
    as_jpeg: Callable[[bytes, int, int], ScreenCapture | None] | None = None
    # Only Linux has GTK 4 programs. The first asks one for its fields; None is no answer. The
    # second types into that field while it is as it was, or into the one that has the keyboard.
    field_texts: FieldTextsFn | None = None
    write_field: WriteFieldFn | None = None
    # Only macOS gives these. The first is the role and subrole of what has the keyboard in a window
    # of a program, the second is what a program shows at a place on the screen.
    focused_kind: Callable[[int, int], tuple[str, str] | None] | None = None
    words_at: Callable[[int, float, float], frozenset[str]] | None = None
    # Whether a window of a program shows an element of this role that fills this part of the
    # screen, at the middle of it.
    is_at: Callable[[int, int, str, Box], bool] | None = None
    # Gives the keyboard to a line of text of a window, behind what it holds, and says whether text
    # typed there now is added, or None when macOS does not show that line there. A line that has
    # the keyboard already stays as it is.
    go_to_end: Callable[[int, int, FilledLine, Callable[[], bool]], bool | None] | None = None
    # Windows has none of the above but the codec and the opener, and its driver takes menus, drags
    # and held keys too.
    is_windows: bool = False
    # Only Windows gives this: whether a menu that Windows draws has the keyboard of a window.
    in_menu: Callable[[int], bool] | None = None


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
    bounds: Box | None = None


@dataclass(frozen=True, slots=True)
class _WindowTarget:
    pid: int
    window_id: int

    def arguments(self) -> dict[str, object]:
        return {"pid": self.pid, "window_id": self.window_id}


@dataclass(frozen=True, slots=True)
class _Seen:
    """An element as a bot saw it."""

    kind: tuple[str, str | None]
    field: ScreenField
    # The GTK 4 field that it is. None for one of several that look the same.
    gtk4: Gtk4Field | None
    # What the driver calls it. Elements of one kind trade numbers when a list changes.
    label: str | None = None


@dataclass(frozen=True, slots=True)
class _Spot:
    # From the corner of the window. None when the program does not say where it is.
    area: Box | None
    name: str | None
    kind: str


@dataclass(frozen=True, slots=True)
class _Look:
    """The read of a window that a bot's element numbers belong to."""

    snapshot: str
    elements: dict[int, _Seen]
    # What the driver was asked to read, so that a second read numbers the elements the same way.
    limits: dict[str, object]
    mac: MacWindow
    # The numbers of the elements that take one of their choices or a number instead of typed text.
    values: frozenset[int]
    # The elements that the driver's own limits do not reach.
    far: set[int]
    # The rows that the driver opens when it is asked to click them once.
    opens: frozenset[int] = frozenset()
    # Where the elements are from the corner of the window, for the person to see.
    spots: Mapping[str, _Spot] = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class _Fields:
    """The elements of a window, read to find out where text may land."""

    data: dict[str, object]
    rows: list[object]
    # Whether the driver says that these are all of them, and whether it left some out.
    whole: bool
    cut: bool
    texts: FieldTexts | None

    @property
    def hide(self) -> bool:
        return (self.texts is not None and self.texts.hiding) or any(map(_is_password, self.rows))

    def of(self, rows: list[object]) -> ScreenField:
        fields = [_field(row, self.data, self.texts) for row in rows]
        return next((field for field in fields if field is not ScreenField.OPEN), ScreenField.OPEN)

    def now(self, index: int | None, seen: _Seen | None) -> tuple[list[object], Gtk4Field | None]:
        """The rows that can be this element, when it is still what a bot saw."""
        if seen is not None and seen.gtk4 is not None:
            for field in () if self.texts is None else self.texts.fields:
                if field.is_still(seen.gtk4):
                    return [row for row in self.rows if _is_row_of(row, field)], field
            return [], None
        rows = [row for row in self.rows if DriverAnswer.number(row, "element_index") == index]
        # Another element has that number now, so this read says nothing about the old one.
        if len(rows) != 1 or (seen is not None and seen.kind != _kind(rows[0])):
            return [], None
        return rows, None


@dataclass(slots=True)
class _OpenMenus:
    # How many the driver was asked to open.
    asked: int = 0
    # How many are known to be open.
    count: int = 0
    # Windows itself draws them, so it can say when the last one is closed.
    by_windows: bool = False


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
        # Where the password fields of a window are from its corner. None for one that does not say.
        self._secrets: dict[str, tuple[Box | None, ...]] = {}
        # Where text for a window and element goes, as of the last check, when that is a GTK 4
        # field. None is the one that has the keyboard.
        self._aims: dict[tuple[str, str | None], Gtk4Field | None] = {}
        # Where on the screen a line of text is that already holds some, from its last check.
        self._filled: dict[tuple[str, str | None], FilledLine] = {}
        self._scales: dict[str, float] = {}
        # The longest side of the last picture of a window, which the driver's points go by.
        self._sides: dict[str, int] = {}
        self._resolved: dict[str, DesktopProgram] = {}
        # The windows of the last list, and the program whose windows are not among them.
        self._stack: list[_Listed] = []
        self._overlooked: Callable[[], int | None] = lambda: None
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
        front = _front(listed)
        return [
            ScreenWindow(
                item.id,
                item.app,
                item.title,
                self._system.app_of(item.pid),
                in_front=item is front,
            )
            for item in listed
        ]

    async def focused(self) -> str | None:
        front = _front(await self._list())
        return None if front is None else front.id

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
            return await self._pictured(None, display, None, wanted)
        try:
            answer, tree = await self._window_state(window, side)
            return await self._pictured(window, answer, tree, wanted)
        except BaseException:
            # A snapshot of a picture that never came cannot name elements.
            with self._gate:
                self._looks.pop(window, None)
            raise

    def overlook(self, process: Callable[[], int | None]) -> None:
        self._overlooked = process

    def bounds(self, window: str) -> Box | None:
        with self._gate:
            return next((item.bounds for item in self._stack if item.id == window), None)

    def covered(self, window: str, point: tuple[float, float]) -> bool:
        with self._gate:
            stack = list(self._stack)
        own = next((item.front for item in stack if item.id == window), None)
        return own is not None and any(
            item.front is not None
            and item.front > own
            and item.bounds is not None
            and item.bounds.holds(point)
            for item in stack
        )

    def overlapped(self, window: str) -> bool:
        with self._gate:
            stack = list(self._stack)
        own = next((item for item in stack if item.id == window), None)
        if own is None or own.front is None or own.bounds is None:
            return True
        return any(
            item.id != window
            and (item.front is None or item.front > own.front)
            and (item.bounds is None or item.bounds.meets(own.bounds))
            for item in stack
        )

    def place(
        self, window: str, target: ScreenTarget, picture: ScreenSize | None
    ) -> tuple[Box | None, str | None]:
        bounds = self.bounds(window)
        if target.element is None:
            if bounds is None or picture is None or target.x is None or target.y is None:
                return None, None
            x = bounds.x + target.x * bounds.width / picture.width
            y = bounds.y + target.y * bounds.height / picture.height
            return Box(x, y, 0, 0), None
        with self._gate:
            look = self._looks.get(window)
        spot = None if look is None else look.spots.get(_spot_name(target.element))
        if spot is None:
            return None, None
        area = spot.area
        if bounds is None or area is None:
            return None, spot.name
        there = Box(bounds.x + area.x, bounds.y + area.y, area.width, area.height)
        return there, spot.name

    def holds_secret(self, window: str, area: Box) -> bool:
        with self._gate:
            secrets = self._secrets.get(window, ())
        corner = self.bounds(window)
        if corner is None:
            return False
        # A point has no size, and then meets nothing.
        there = Box(area.x - corner.x, area.y - corner.y, max(area.width, 1), max(area.height, 1))
        return any(place is None or place.meets(there) for place in secrets)

    def _note_secrets(self, window: str, data: dict[str, object], corner: Box) -> None:
        places = _secret_places(data, corner)
        cut = (
            _is_cut(data)
            or DriverAnswer.flag(data, "observations_truncated") is True
            or DriverAnswer.flag(data, "degraded") is True
            or not isinstance(data.get("elements"), list)
            or (self._on_linux and not isinstance(data.get("observations"), list))
        )
        with self._gate:
            # A read that left something out does not say that a field is gone.
            before = self._secrets.get(window, ()) if cut else ()
            self._secrets[window] = tuple(dict.fromkeys((*before, *places)))

    async def find_again(self, window: str) -> None:
        with self._gate:
            look = self._looks.get(window)
        corner = self.bounds(window)
        if corner is None:
            return
        read = await self._read_fields(self._target(window), {} if look is None else look.limits)
        if read is not None:
            self._note_secrets(window, read.data, corner)
        if look is None:
            return
        now: dict[str, _Spot] = {}
        if read is not None:
            mac = read_window(read.data, None)[0] if self._on_mac else MacWindow()
            now = _spots(read.data, corner, mac)
        # What could not be read again has no place, or a mark could lie on something else.
        kept = {
            name: spot
            for name, spot in now.items()
            if (was := look.spots.get(name)) is not None
            and (was.name, was.kind) == (spot.name, spot.kind)
        }
        with self._gate:
            if self._looks.get(window) is look:
                self._looks[window] = replace(look, spots=kept)

    async def glance(self, window: str) -> bytes | None:
        limits = WHOLE_READ if self._on_mac or self._on_windows else {}
        target = self._target(window)
        arguments: dict[str, object] = {**target.arguments(), **limits}
        arguments["include_screenshot"] = True
        arguments["include_accessibility_tree"] = True
        arguments["tree_format"] = "elements"
        # The driver may go by the size of its last picture, so it stays the one a bot has.
        with self._gate:
            arguments["max_image_dimension"] = self._sides.get(window, MAX_PICTURE_SIDE)
        arguments["session"] = CHAT_PICTURE_SESSION
        answer = await self._call(WINDOW_STATE_TOOL, arguments, LOOK_LIMIT_SECONDS)
        read = await self._fields_of(target, answer)
        # What is not known to be free of passwords stays on the computer.
        if (
            read is None
            or not read.rows
            or not read.whole
            or read.hide
            or DriverAnswer.flag(read.data, "observations_truncated") is True
            or any(_is_password(row) or _is_unreadable(row) for row in _all_rows(read.data))
            or read.of(read.rows) is not ScreenField.OPEN
        ):
            return None
        return answer.picture

    async def read_tree(self, window: str) -> str | None:
        _, tree = await self._window_state(window, None)
        return tree

    async def read_whole_tree(self, window: str) -> str | None:
        limits = WHOLE_READ if self._on_mac or self._on_windows else {}
        _, tree = await self._window_state(window, None, limits)
        return tree

    async def field(self, window: str, element: str | None) -> ScreenField:
        aim = (window, element)
        with self._gate:
            self._aims.pop(aim, None)
            self._filled.pop(aim, None)
            look = self._looks.get(window)
        target = self._target(window)
        index = None if element is None else element_index(element)
        if element is not None and index is None:
            return ScreenField.UNKNOWN
        # What is typed goes to the element of that look, also when the window has changed.
        seen = None if look is None or index is None else look.elements.get(index)
        if seen is not None and seen.field is not ScreenField.OPEN:
            return seen.field
        if element is not None and self._on_linux:
            # The driver looks for a field by itself when it does not know the element.
            if seen is None:
                return ScreenField.UNKNOWN
            if seen.kind[0] in _GTK4_FIELD_ROLES and seen.gtk4 is None:
                raise ConnectorRefusedError(msg.SAME_FIELDS_SENTENCE)
        if element is None and self._system.focused_kind is not None:
            kind = await asyncio.to_thread(self._system.focused_kind, target.pid, target.window_id)
            if kind is not None and kind[1] == _MAC_SECURE_SUBROLE:
                return ScreenField.SECURE
            if kind is not None and kind[0] in _MAC_KEYBOARD_ROLES:
                return ScreenField.OPEN
        limits = {} if look is None else look.limits
        if element is None and (self._on_mac or self._on_windows):
            # Any field can have the keyboard, so a read that leaves some out does not do.
            limits = WHOLE_READ
        # Before each piece of a long text only its element counts, and most are near the start.
        near = index is not None and look is not None and self._on_mac and index not in look.far
        read = await self._read_fields(target, {} if near else limits)
        if near and look is not None and index is not None and not _has(read, index):
            look.far.add(index)
            read = await self._read_fields(target, limits)
        if read is None:
            return self._untold(element)
        aimed, gtk4 = read.rows, None
        if element is not None:
            aimed, gtk4 = read.now(index, seen)
            if not aimed:
                return ScreenField.UNKNOWN
        given = element is not None and (not self._on_linux or _takes_text(aimed[0]))
        if not given:
            if (self._on_mac or self._on_windows) and any(map(_is_password, _all_rows(read.data))):
                return ScreenField.MAY_BE_SECURE
            # The text lands in the field that has the keyboard, and the driver does not say which.
            if not read.whole or read.hide or not await self._others_are_open(target):
                return ScreenField.UNKNOWN
            aimed = read.rows
        if self._on_linux and any(map(_is_unreadable, aimed)):
            return ScreenField.UNKNOWN
        field = read.of(aimed)
        if self._on_mac and given and field is ScreenField.OPEN:
            self._note_filled(aim, aimed[0])
        if field is ScreenField.OPEN and any(map(_is_gtk4_field, aimed)):
            with self._gate:
                self._aims[aim] = gtk4
        return field

    def _untold(self, element: str | None) -> ScreenField:
        """What to say of a window that could not be read."""
        if self._on_mac and element is None:
            return ScreenField.MAY_BE_SECURE
        return ScreenField.UNKNOWN

    def _note_filled(self, aim: tuple[str, str | None], row: object) -> None:
        frame, holds = box(row, "frame"), DriverAnswer.text(row, "value")
        if _role(row) in _MAC_LINES and holds and frame is not None:
            with self._gate:
                self._filled[aim] = FilledLine(*frame.middle, holds)

    async def _read_fields(
        self, target: _WindowTarget, limits: Mapping[str, object] = MappingProxyType({})
    ) -> _Fields | None:
        arguments: dict[str, object] = {**target.arguments(), **limits}
        arguments["include_screenshot"] = False
        arguments["include_accessibility_tree"] = True
        arguments["tree_format"] = "elements"
        arguments["session"] = FIELD_CHECK_SESSION
        answer = await self._call(WINDOW_STATE_TOOL, arguments, CALL_LIMIT_SECONDS)
        return await self._fields_of(target, answer)

    async def _fields_of(self, target: _WindowTarget, answer: DriverAnswer) -> _Fields | None:
        data = answer.data()
        if answer.is_error or data is None or not isinstance(data.get("elements"), list):
            return None
        # On Linux what nothing can be done with can still be a password field.
        rows = _all_rows(data) if self._on_linux else _rows(data.get("elements"))
        cut = (
            _is_cut(data)
            or len(rows) > MAX_ELEMENTS
            or (
                self._on_linux
                and (
                    not isinstance(data.get("observations"), list)
                    or DriverAnswer.flag(data, "observations_truncated") is True
                )
            )
        )
        whole = not cut and DriverAnswer.flag(data, "degraded") is not True
        rows = rows[:MAX_ELEMENTS]
        return _Fields(data, rows, whole, cut, await self._field_texts(target.pid, rows))

    async def _others_are_open(self, target: _WindowTarget) -> bool:
        """Whether text may land in the program's other windows. On Linux the driver uses them too."""
        if not self._on_linux:
            return True
        arguments: dict[str, object] = {"pid": target.pid, "on_screen_only": False}
        answer = await self._call(LIST_WINDOWS_TOOL, arguments, CALL_LIMIT_SECONDS)
        data = answer.data()
        windows = None if data is None else data.get("windows")
        if answer.is_error or not isinstance(windows, list):
            return False
        others: list[tuple[int, bool]] = []
        for item in windows:
            window_id = DriverAnswer.number(item, "window_id")
            if DriverAnswer.number(item, "pid") == target.pid and window_id != target.window_id:
                if window_id is None:
                    return False
                others.append((window_id, DriverAnswer.flag(item, "is_on_screen") is False))
        if len(others) > MAX_PROGRAM_WINDOWS:
            return False
        for window_id, away in others:
            read = await self._read_fields(_WindowTarget(target.pid, window_id))
            if read is None:
                # Programs keep windows that they never show, and those can have nothing to read.
                if away:
                    continue
                return False
            if (
                read.hide
                or any(map(_is_unreadable, read.rows))
                or read.of(read.rows) is not ScreenField.OPEN
            ):
                return False
            # Of a window that it cannot read the driver gives only the window itself.
            found = any(_role(row) != "window" for row in read.rows)
            if not read.whole and (not away or (read.cut and found)):
                return False
        return True

    async def click(
        self,
        window: str,
        target: ScreenTarget,
        button: ScreenButton,
        twice: bool,
        foreground: bool,
    ) -> ScreenAct:
        if self._on_windows and not foreground and button is ScreenButton.LEFT and not twice:
            place = await self._row_that_opens(window, target)
            if place is not None:
                # The driver presses a row as a double click does. A drag that stays is one click.
                return await self._drag_on_windows(window, place, place, 0, foreground)
        arguments = await self._aimed(window, target, required=True)
        arguments["button"] = button.value
        arguments["count"] = 2 if twice else 1
        arguments["delivery_mode"] = _delivery(foreground)
        return _came(await self._call(CLICK_TOOL, arguments, CALL_LIMIT_SECONDS), foreground)

    async def click_holding(
        self, window: str, target: ScreenTarget, keys: Sequence[str], foreground: bool
    ) -> ScreenAct:
        if self._on_windows:
            return await self._click_holding_on_windows(window, target, keys, foreground)
        if not self._on_mac:
            return await super().click_holding(window, target, keys, foreground)
        arguments: dict[str, object] = dict(self._target(window).arguments())
        # The driver presses an element without the keys, so this click goes to its place.
        arguments["x"], arguments["y"] = await self._point(window, target)
        arguments["modifier"] = [_MAC_MODIFIERS[key] for key in keys]
        arguments["delivery_mode"] = _delivery(foreground)
        return _came(await self._call(CLICK_TOOL, arguments, CALL_LIMIT_SECONDS), foreground)

    async def _click_holding_on_windows(
        self, window: str, target: ScreenTarget, keys: Sequence[str], foreground: bool
    ) -> ScreenAct:
        if any(key not in _WINDOWS_MODIFIERS for key in keys):
            raise ConnectorRefusedError(msg.WINDOWS_HELD_KEYS_SENTENCE)
        if not foreground:
            # Programs ask Windows which keys are down, and that is true of the window in front only.
            return ScreenAct.NOT_IN_BACKGROUND
        arguments = await self._aimed(window, target, required=True)
        arguments["modifier"] = [_WINDOWS_MODIFIERS[key] for key in keys]
        arguments["delivery_mode"] = _delivery(foreground)
        return _came(await self._call(CLICK_TOOL, arguments, CALL_LIMIT_SECONDS), foreground)

    async def touch(
        self, window: str, strokes: Sequence[ScreenStroke], foreground: bool
    ) -> ScreenAct:
        """One finger that goes straight is a drag. A mouse can do no other touch."""
        if not self._on_mac and not self._on_windows:
            return await super().touch(window, strokes, foreground)
        points = strokes[0].points
        if (
            len(strokes) != 1
            or len(points) != 2
            or strokes[0].ms > MAX_DRAG_MS
            or strokes[0].start_ms
            or strokes[0].hold_ms
            or any(point.dx or point.dy for point in points)
        ):
            raise ConnectorRefusedError(msg.ONLY_A_DRAG_SENTENCE)
        if self._is_secure(window, points[-1].target.element):
            # Text that is dropped in a field is typed in it.
            raise ConnectorRefusedError(msg.SECURE_FIELD_SENTENCE)
        ends = (points[0].target, points[-1].target)
        if self._on_windows:
            (start, stop), data = await self._windows_points(window, ends)
            data = await self._whole_picture(window, data)
            if ends[1].element is None and _is_cut(data):
                raise ConnectorRefusedError(msg.UNKNOWN_FIELD_SENTENCE)
            # The field may have become one for a password since the look.
            if any(_is_password(row) and _is_shown_at(row, stop) for row in _all_rows(data)):
                raise ConnectorRefusedError(msg.SECURE_FIELD_SENTENCE)
            return await self._drag_on_windows(window, start, stop, strokes[0].ms, foreground)
        arguments: dict[str, object] = dict(self._target(window).arguments())
        start, stop = [await self._point(window, end) for end in ends]
        arguments["from_x"], arguments["from_y"] = start
        arguments["to_x"], arguments["to_y"] = stop
        arguments["duration_ms"] = strokes[0].ms
        arguments["delivery_mode"] = _delivery(foreground)
        return _came(await self._call(DRAG_TOOL, arguments, CALL_LIMIT_SECONDS), foreground)

    async def _drag_on_windows(
        self,
        window: str,
        start: tuple[int, int],
        stop: tuple[int, int],
        ms: int,
        foreground: bool,
    ) -> ScreenAct:
        """A drag between places that _windows_picture told of."""
        arguments: dict[str, object] = dict(self._target(window).arguments())
        # The places go by the picture of that read, which the driver keeps for its session.
        arguments["session"] = FIELD_CHECK_SESSION
        arguments["from_x"], arguments["from_y"] = start
        arguments["to_x"], arguments["to_y"] = stop
        arguments["duration_ms"] = ms
        if start == stop:
            arguments["steps"] = 1
        arguments["delivery_mode"] = _delivery(foreground)
        return _came(await self._call(DRAG_TOOL, arguments, CALL_LIMIT_SECONDS), foreground)

    async def _row_that_opens(self, window: str, target: ScreenTarget) -> tuple[int, int] | None:
        """The place to click, when it is on a row that the driver would open instead of choose."""
        with self._gate:
            look = self._looks.get(window)
        if look is None or not look.opens:
            return None
        index = None if target.element is None else element_index(target.element)
        if target.element is not None and index not in look.opens:
            return None
        if target.element is None and (target.x is None or target.y is None):
            return None
        (point,), data = await self._windows_points(window, [target])
        whole = await self._whole_picture(window, data)
        row = _row_at(_rows(whole.get("elements")), point)
        if index is None:
            return None if row is None else point
        aimed = next((item for item in _rows(data.get("elements")) if _index(item) == index), None)
        if row is None or aimed is None or _look_of(row) != _look_of(aimed):
            # A button in the row or something over it would take the click.
            raise ConnectorRefusedError(msg.NOT_THERE_SENTENCE)
        return point

    def _is_secure(self, window: str, element: str | None) -> bool:
        with self._gate:
            look = self._looks.get(window)
        index = None if element is None else element_index(element)
        seen = None if look is None or index is None else look.elements.get(index)
        return seen is not None and seen.field is ScreenField.SECURE

    async def choose_menu(self, window: str, path: Sequence[str], foreground: bool) -> ScreenAct:
        if self._on_windows:
            return await self._choose_windows_menu(window, path, foreground)
        if not self._on_mac:
            return await super().choose_menu(window, path, foreground)
        # The driver may bring the window forward for a menu, also when it is asked not to.
        if not foreground and await self.focused() != window:
            return ScreenAct.NOT_IN_BACKGROUND
        arguments: dict[str, object] = dict(self._target(window).arguments())
        arguments["path"] = list(path)
        arguments["delivery_mode"] = _delivery(foreground)
        answer = await self._call(MENU_TOOL, arguments, CALL_LIMIT_SECONDS)
        _refuse_with_items(answer, msg.NO_MENU_ITEM_SENTENCE)
        return _came(answer, foreground)

    async def _choose_windows_menu(
        self, window: str, path: Sequence[str], foreground: bool
    ) -> ScreenAct:
        """Opens one menu after the other. The driver's own way does not find items in an open one."""
        # Windows opens a menu only in the window in front.
        if not foreground and await self.focused() != window:
            return ScreenAct.NOT_IN_BACKGROUND
        target, menus = self._target(window), _OpenMenus()
        try:
            came = await self._walk_windows_menus(target, path, foreground, menus)
        except BaseException:
            # Also after a stop: an open menu would take the person's next keys.
            await self._close_menus(target, menus)
            raise
        if came is not ScreenAct.DONE:
            await self._close_menus(target, menus)
        return came

    async def _walk_windows_menus(
        self, target: _WindowTarget, path: Sequence[str], foreground: bool, menus: _OpenMenus
    ) -> ScreenAct:
        snapshot, items = await self._menu_items(target, whole=True)
        numbers = {_index(item) for item in items}
        level = [item for item in items if DriverAnswer.number(item, "parent_index") not in numbers]
        for depth, name in enumerate(path):
            last = depth + 1 == len(path)
            item = _named_item(level, name, last)
            arguments: dict[str, object] = dict(target.arguments())
            arguments["element_token"] = f"{snapshot}:{_index(item)}"
            if not last:
                arguments["action"] = "expand"
            # The window is in front once its first menu is open.
            arguments["delivery_mode"] = _delivery(foreground and depth == 0)
            came = _came(await self._press_in_menu(arguments, last, menus), foreground)
            if last or came is not ScreenAct.DONE:
                return came
            before, opened = {_menu_place(item) for item in items}, _menu_place(item)
            for _ in range(MENU_READS):
                await asyncio.sleep(MENU_READ_SECONDS)
                menus.by_windows = menus.by_windows or await self._in_menu(target)
                snapshot, items = await self._menu_items(target)
                above = {_index(item) for item in items if _menu_place(item) == opened}
                # A program lists an open menu below its item, or on its own.
                level = [
                    item
                    for item in items
                    if DriverAnswer.number(item, "parent_index") in above
                    or _menu_place(item) not in before
                ]
                if any(_menu_name(item) == path[depth + 1] for item in level):
                    break
            if not level:
                # There may be no open menu, and Escape would close something else.
                menus.count = depth
        raise ConnectorRefusedError(msg.INCOMPLETE_SENTENCE)

    async def _press_in_menu(
        self, arguments: dict[str, object], last: bool, menus: _OpenMenus
    ) -> DriverAnswer:
        """A press, which a stop does not cut short: only its answer says which menus are open."""
        known = menus.count
        if last:
            # The item closes its menus. Without an answer nothing may be left for Escape to close.
            menus.count = 0
        else:
            menus.asked += 1
        press = asyncio.ensure_future(self._call(CLICK_TOOL, arguments, CALL_LIMIT_SECONDS))
        try:
            answer = await asyncio.shield(press)
        except asyncio.CancelledError:
            try:
                await asyncio.wait({press}, timeout=MENU_CLOSE_LIMIT_SECONDS)
            finally:
                press.cancel()
            await asyncio.gather(press, return_exceptions=True)
            if not press.cancelled() and press.exception() is None:
                refused = _is_refused(press.result())
                if refused or not last:
                    menus.count = known + (not refused)
            raise
        menus.count = known + (not last and not _is_refused(answer))
        return answer

    async def _menu_items(
        self, target: _WindowTarget, whole: bool = False
    ) -> tuple[str, list[object]]:
        """The items of the menu bar and of the open menus, but not those that a web page draws."""
        read = await self._read_fields(target, WHOLE_READ)
        snapshot = None if read is None else DriverAnswer.text(read.data, "snapshot_id")
        if read is None or snapshot is None:
            raise DriverFailedError("The screen driver did not say what the menus are.")
        # An item can paste, and Windows does not say which field has the keyboard.
        if any(map(_is_password, _all_rows(read.data))) or (whole and not read.whole):
            raise ConnectorRefusedError(msg.WINDOWS_SECURE_MENU_SENTENCE)
        return snapshot, [
            row
            for row in read.rows
            if DriverAnswer.text(row, "role") == "MenuItem"
            and DriverAnswer.flag(row, "in_web_content") is not True
            and _index(row) is not None
        ]

    async def _in_menu(self, target: _WindowTarget) -> bool:
        ask = self._system.in_menu
        return ask is not None and await asyncio.to_thread(ask, target.window_id)

    async def _close_menus(self, target: _WindowTarget, menus: _OpenMenus) -> None:
        """Each Escape closes one. The bar of a menu that Windows draws needs one more."""
        arguments: dict[str, object] = {**target.arguments(), "key": "escape"}
        arguments["delivery_mode"] = _delivery(False)
        by_windows = menus.by_windows
        if not menus.asked:
            # A menu that is open now is the person's.
            return
        try:
            async with asyncio.timeout(MENU_CLOSE_LIMIT_SECONDS):
                # The last one can take a moment to open.
                await asyncio.sleep(MENU_READ_SECONDS)
                for closed in range(menus.asked + 1):
                    in_menu = await self._in_menu(target)
                    by_windows = by_windows or in_menu
                    if not (in_menu if by_windows else closed < menus.count):
                        return
                    await self._call(KEY_TOOL, arguments, CALL_LIMIT_SECONDS)
                    await asyncio.sleep(MENU_READ_SECONDS)
        except (DriverFailedError, TimeoutError):
            # What went wrong before this is what the bot hears.
            return

    def takes_value(self, window: str, element: str) -> bool:
        with self._gate:
            look = self._looks.get(window)
            index = element_index(element)
            if look is None or index is None:
                return False
            return index in look.values

    async def set_value(self, window: str, element: str, value: str) -> ScreenAct:
        arguments: dict[str, object] = dict(self._target(window).arguments())
        arguments["element_token"] = self._token(window, element)
        arguments["value"] = value
        answer = await self._call(VALUE_TOOL, arguments, CALL_LIMIT_SECONDS)
        _refuse_with_items(answer, msg.NO_CHOICE_SENTENCE)
        return _came(answer, True)

    async def type_text(
        self,
        window: str,
        element: str | None,
        text: str,
        foreground: bool,
        *,
        more: bool = False,
    ) -> ScreenAct:
        arguments = await self._aimed(window, ScreenTarget(element, None, None), required=False)
        arguments["text"] = text
        if foreground:
            arguments["delivery_mode"] = _delivery(True)
        if await self._typed_in_gtk4(window, element, text, foreground):
            return ScreenAct.DONE
        with self._gate:
            filled = self._filled.pop((window, element), None)
        if filled is not None and self._system.go_to_end is not None:
            # macOS selects what a line holds when it gets the keyboard, and the text would replace
            # it.
            target, stopped = self._target(window), threading.Event()
            try:
                added = await asyncio.to_thread(
                    self._system.go_to_end, target.pid, target.window_id, filled, stopped.is_set
                )
            finally:
                # A person can take the screen back while the thread still waits for the program.
                stopped.set()
            # The piece before gave the keyboard to a line that macOS does not show.
            if not added and not (more and added is None):
                raise ConnectorRefusedError(msg.FILLED_LINE_SENTENCE)
        return _came(await self._call(TYPE_TOOL, arguments, CALL_LIMIT_SECONDS), foreground)

    async def _typed_in_gtk4(
        self, window: str, element: str | None, text: str, foreground: bool
    ) -> bool:
        """Types into a GTK 4 field without the driver. False when the driver has to do it.

        When a field does not take the text, the driver looks for another one by itself. And GTK 4
        leaves the caret of a line in front of what the driver inserts, so the next part of a long
        text would land before the first.
        """
        aim = (window, element)
        index = None if element is None else element_index(element)
        with self._gate:
            checked = aim in self._aims
            gtk4 = self._aims.get(aim)
            look = self._looks.get(window)
        seen = None if look is None or index is None else look.elements.get(index)
        write = self._system.write_field
        if not checked or write is None:
            if self._on_linux and seen is not None and seen.kind[0] in _GTK4_FIELD_ROLES:
                raise ConnectorRefusedError(msg.UNKNOWN_FIELD_SENTENCE)
            return False
        # In the foreground the driver presses keys, which go where the keyboard is.
        if gtk4 is None and foreground:
            return False
        written = await write(self._target(window).pid, gtk4, text)
        if written.field is not None:
            self._keep(aim, written.field)
        if written.came in _WRITE_REFUSALS:
            raise TextLeftError(_WRITE_REFUSALS[written.came], written.left)
        return written.came is FieldWrite.TYPED

    def _keep(self, aim: tuple[str, str | None], field: Gtk4Field) -> None:
        """What a bot typed does not make a field another one than the bot saw."""
        with self._gate:
            if self._aims.get(aim) is not None:
                self._aims[aim] = field
            look = self._looks.get(aim[0])
            if look is not None:
                for index, seen in tuple(look.elements.items()):
                    if seen.gtk4 is not None and seen.gtk4.place == field.place:
                        look.elements[index] = replace(seen, gtk4=field)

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
        arguments = await self._aimed(window, target, required=False)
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

    def when_ended(self, tell: Callable[[], None]) -> None:
        if self._driver.ended:
            tell()
        else:
            self._driver.when_ended = tell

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

    @property
    def _on_mac(self) -> bool:
        return self._system.words_at is not None

    @property
    def _on_windows(self) -> bool:
        return self._system.is_windows

    @property
    def _on_linux(self) -> bool:
        return self._system.field_texts is not None

    async def _field_texts(self, pid: int, rows: list[object]) -> FieldTexts | None:
        ask = self._system.field_texts
        if ask is None or not any(_is_gtk4_field(row) for row in rows):
            return None
        return await ask(pid)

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
                or pid == self._overlooked()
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
                    box(window, "bounds"),
                )
            )
        with self._gate:
            self._stack = listed
        return listed

    async def _window_state(
        self, window: str, side: int | None, limits: dict[str, object] | None = None
    ) -> tuple[DriverAnswer, str | None]:
        with self._gate:
            self._looks.pop(window, None)
            self._scales.pop(window, None)
        picture = side is not None
        target = self._target(window)
        if limits is None:
            limits = LONG_READ if self._on_mac or self._on_windows else {}
        arguments: dict[str, object] = {**target.arguments(), **limits}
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
        rows = _all_rows(data)
        texts = await self._field_texts(target.pid, rows)
        tree = DriverAnswer.text(data, "tree_markdown")
        if tree is not None and self._on_linux and not _is_all_known(tree, rows):
            tree = None
        tree = _without_secrets(tree, rows, texts)
        mac = MacWindow()
        if data is not None and self._on_mac:
            mac, tree = read_window(data, tree)
            app = (self._system.app_of(target.pid) or "").casefold()
            if app in _FRONT_PAGE_APPS or app.startswith(_FRONT_PAGE_APP):
                mac = replace(mac, values=frozenset())
        values, opens = mac.values, frozenset[int]()
        if data is not None and self._on_windows:
            windows_rows = _rows(data.get("elements"))
            values = _windows_values(windows_rows)
            numbers = [_index(row) for row in windows_rows if _opens(row)]
            opens = frozenset(number for number in numbers if number is not None)
        cut = DriverAnswer.flag(data, "truncated") is True
        tree = None if tree is None else without_notes(tree)
        seen = {} if data is None else await self._seen_twice(target, _seen(data, texts), texts)
        corner = box(data, "window_bounds") or self.bounds(window)
        spots = {} if data is None or corner is None else _spots(data, corner, mac)
        if data is not None and corner is not None:
            self._note_secrets(window, data, corner)
        with self._gate:
            snapshot = DriverAnswer.text(data, "snapshot_id")
            if data is not None and snapshot is not None and 0 < len(snapshot) <= 64:
                self._looks[window] = _Look(
                    snapshot, seen, limits, mac, values, set(), opens, spots
                )
            if side is not None:
                self._sides[window] = side
        text = _bounded(tree, MAX_TREE_CHARACTERS)
        if not text or not text.strip():
            return answer, None
        if cut:
            text = f"{text.rstrip()}\n{msg.TREE_CUT_LINE}"
        header = TEXTS_HEADER if any(name.startswith(PLACE) for name in mac.places) else TREE_HEADER
        return answer, f"{header}\n{text}"

    async def _seen_twice(
        self, target: _WindowTarget, seen: dict[int, _Seen], texts: FieldTexts | None
    ) -> dict[int, _Seen]:
        """Only what they hold tells GTK 4 fields with one label apart, so that is read again.

        The driver and the program answer one after the other, and the fields can change between.
        """
        fields = () if texts is None else texts.fields
        labels = Counter(label for field in fields for label in field.labels)
        alike = [
            index
            for index, item in seen.items()
            if item.gtk4 is not None and any(labels[label] > 1 for label in item.gtk4.labels)
        ]
        read = await self._read_fields(target) if alike else None
        again = {} if read is None else _seen(read.data, read.texts)
        for index in alike:
            if again.get(index) != seen[index]:
                seen[index] = replace(seen[index], field=ScreenField.UNKNOWN, gtk4=None)
        return seen

    async def _pictured(
        self,
        window: str | None,
        answer: DriverAnswer,
        tree: str | None,
        ask: ScreenPictureAsk,
    ) -> ScreenCapture:
        if answer.is_error or not answer.picture:
            raise DriverFailedError("The screen driver gave no picture.")
        width, height = png_size(answer.picture)
        fits = 1 <= min(width, height) and max(width, height) <= ask.side
        sent = await self._as_jpeg(answer.picture, ask)
        if sent is None or (fits and (sent.width, sent.height) != (width, height)):
            sent = (
                ScreenCapture(answer.picture, width, height)
                if fits
                else await self._as_png(answer.picture, ask.side)
            )
        if window is not None:
            with self._gate:
                self._scales[window] = width / sent.width if width > sent.width else 1.0
        return replace(sent, tree=tree)

    # A large picture takes a tenth of a second and more, so a thread of its own makes it.
    async def _as_jpeg(self, picture: bytes, ask: ScreenPictureAsk) -> ScreenCapture | None:
        encode = self._system.as_jpeg
        if ask.quality is None or encode is None:
            return None
        made = await asyncio.to_thread(encode, picture, ask.side, ask.quality)
        if made is None or media_type(made.picture) != JPEG_MEDIA_TYPE or made.width < 1:
            return None
        return replace(made, media_type=JPEG_MEDIA_TYPE)

    async def _as_png(self, picture: bytes, side: int) -> ScreenCapture:
        encode = self._system.as_png
        made = None if encode is None else await asyncio.to_thread(encode, picture, side)
        if made is None:
            raise DriverFailedError("The screen driver's picture could not be read.")
        return made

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

    async def _aimed(
        self, window: str, target: ScreenTarget, *, required: bool
    ) -> dict[str, object]:
        arguments: dict[str, object] = dict(self._target(window).arguments())
        if target.element is not None and not _place_name(target.element).startswith(PLACE):
            arguments["element_token"] = self._token(window, target.element)
        elif target.element is not None or target.x is not None:
            arguments["x"], arguments["y"] = await self._point(window, target)
        elif required:
            raise ConnectorRefusedError(msg.INCOMPLETE_SENTENCE)
        return arguments

    async def _point(self, window: str, target: ScreenTarget) -> tuple[int, int]:
        """The place of a target in the pixels that the driver goes by."""
        if target.element is not None:
            with self._gate:
                look = self._looks.get(window)
            name = _place_name(target.element)
            place = None if look is None else look.mac.places.get(name)
            if look is None or place is None:
                raise ConnectorRefusedError(STALE_ELEMENT_SENTENCE)
            if not name.startswith(PLACE):
                read = await self._read_fields(self._target(window), look.limits)
                now = MacWindow() if read is None else read_window(read.data, None)[0]
                if now.places.get(name) != place:
                    raise ConnectorRefusedError(STALE_ELEMENT_SENTENCE)
            return await self._pixel(window, look.mac, place, name.startswith(PLACE))
        if target.x is None or target.y is None:
            raise ConnectorRefusedError(msg.INCOMPLETE_SENTENCE)
        with self._gate:
            scale = self._scales.get(window, 1.0)
        return round(target.x * scale), round(target.y * scale)

    async def _windows_points(
        self, window: str, targets: Sequence[ScreenTarget]
    ) -> tuple[list[tuple[int, int]], dict[str, object]]:
        """Places in the pixels of a fresh picture, and what is in the window now."""
        with self._gate:
            look = self._looks.get(window)
        if look is None and any(target.element is not None for target in targets):
            raise ConnectorRefusedError(STALE_ELEMENT_SENTENCE)
        data, picture = await self._windows_picture(
            window, LONG_READ if look is None else look.limits
        )
        elements = _rows(data.get("elements"))
        points: list[tuple[int, int]] = []
        for target in targets:
            if target.element is None:
                points.append(await self._point(window, target))
                continue
            index = element_index(target.element)
            seen = None if look is None or index is None else look.elements.get(index)
            rows = [row for row in elements if DriverAnswer.number(row, "element_index") == index]
            # Another element has that number now.
            if (
                seen is None
                or len(rows) != 1
                or (_kind(rows[0]), DriverAnswer.text(rows[0], "label")) != (seen.kind, seen.label)
            ):
                raise ConnectorRefusedError(STALE_ELEMENT_SENTENCE)
            frame = box(rows[0], "screenshot_frame")
            if frame is None or not picture.holds(frame.middle):
                raise ConnectorRefusedError(msg.NOT_THERE_SENTENCE)
            x, y = frame.middle
            points.append((round(x), round(y)))
        return points, data

    async def _whole_picture(self, window: str, data: dict[str, object]) -> dict[str, object]:
        """The same read, or a longer one when the driver left out what can be at a place."""
        if not _is_cut(data):
            return data
        longer, _ = await self._windows_picture(window, WHOLE_READ)
        return longer

    async def _windows_picture(
        self, window: str, limits: Mapping[str, object]
    ) -> tuple[dict[str, object], Box]:
        """What is in the window now, and the size of the picture that says where it is."""
        with self._gate:
            side = self._sides.get(window, MAX_PICTURE_SIDE)
        arguments: dict[str, object] = {**self._target(window).arguments(), **limits}
        arguments["include_screenshot"] = True
        arguments["include_accessibility_tree"] = True
        arguments["tree_format"] = "elements"
        arguments["max_image_dimension"] = side
        arguments["session"] = FIELD_CHECK_SESSION
        answer = await self._call(WINDOW_STATE_TOOL, arguments, LOOK_LIMIT_SECONDS)
        data = answer.data()
        if answer.is_error or data is None or not answer.picture:
            raise DriverFailedError("The screen driver did not say where the window is.")
        width, height = png_size(answer.picture)
        return data, Box(0, 0, width, height)

    async def _pixel(
        self, window: str, seen: MacWindow, place: Place, is_text: bool
    ) -> tuple[int, int]:
        """The pixel of a place that a look found, when the window still has it there."""
        target = self._target(window)
        with self._gate:
            side = self._sides.get(window, MAX_PICTURE_SIDE)
        arguments: dict[str, object] = dict(target.arguments())
        arguments["include_accessibility_tree"] = False
        arguments["include_screenshot"] = True
        arguments["max_image_dimension"] = side
        answer = await self._call(WINDOW_STATE_TOOL, arguments, LOOK_LIMIT_SECONDS)
        now = box(answer.data(), "window_bounds")
        if answer.is_error or not answer.picture or now is None:
            raise DriverFailedError("The screen driver did not say where the window is.")
        # The program and the system may round the size of a window differently.
        if abs(now.width - seen.width) > 1 or abs(now.height - seen.height) > 1:
            raise ConnectorRefusedError(STALE_ELEMENT_SENTENCE)
        x, y = now.x + place.x, now.y + place.y
        there = True
        if is_text and self._system.words_at is not None:
            there = place.words in await asyncio.to_thread(self._system.words_at, target.pid, x, y)
        elif self._system.is_at is not None:
            part = Box(x - place.width / 2, y - place.height / 2, place.width, place.height)
            there = await asyncio.to_thread(
                self._system.is_at, target.pid, target.window_id, place.kind, part
            )
        if not there:
            raise ConnectorRefusedError(msg.NOT_THERE_SENTENCE)
        width, height = png_size(answer.picture)
        return round(place.x * width / now.width), round(place.y * height / now.height)

    def _token(self, window: str, element: str) -> str:
        with self._gate:
            look = self._looks.get(window)
        index = element_index(element)
        if look is not None and index is not None:
            return f"{look.snapshot}:{index}"
        raise ConnectorRefusedError(STALE_ELEMENT_SENTENCE)


def _front(listed: list[_Listed]) -> _Listed | None:
    """The window in front, which has the highest number."""
    numbered = [(item.front, item) for item in listed if item.front is not None]
    return max(numbered, key=lambda pair: pair[0])[1] if numbered else None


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


def _has(read: _Fields | None, index: int) -> bool:
    return read is not None and any(
        DriverAnswer.number(row, "element_index") == index for row in read.rows
    )


def _place_name(element: str) -> str:
    return element.strip().strip("[]")


def _is_password(element: object) -> bool:
    if DriverAnswer.flag(element, "is_password") is True:
        return True
    kinds = (DriverAnswer.text(element, name) for name in ("role", "subrole"))
    return any(kind is not None and kind.strip().casefold() in _PASSWORD_ROLES for kind in kinds)


def _role(row: object) -> str:
    return (DriverAnswer.text(row, "role") or "").strip().casefold()


def _is_gtk4_field(element: object) -> bool:
    return _role(element) in _GTK4_FIELD_ROLES


def _rows(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _is_cut(data: dict[str, object]) -> bool:
    """Whether the driver left parts of the window out."""
    truncated = DriverAnswer.flag(data, "truncated") is True
    return truncated or DriverAnswer.flag(data, "elements_complete") is False


def _all_rows(data: dict[str, object] | None) -> list[object]:
    """The elements, and the rows of a tree that nothing can be done with."""
    if data is None:
        return []
    return [*_rows(data.get("elements")), *_rows(data.get("observations"))]


def _takes_text(row: object) -> bool:
    return _role(row) in _LINUX_TEXT_ROLES


def _is_unreadable(row: object) -> bool:
    """A driver leaves the kind of an element out when it could not read it."""
    return not _role(row)


def _words(row: object) -> str:
    return DriverAnswer.text(row, "value") or ""


def _name(row: object) -> str | None:
    """The driver names a nameless field after what is in it, and an empty one by its description."""
    label = DriverAnswer.text(row, "label")
    named_after = [DriverAnswer.text(row, name) for name in ("value", "description")]
    return None if _is_gtk4_field(row) and (not label or label in named_after) else label


def _kind(element: object) -> tuple[str, str | None]:
    """What does not change about an element while a bot types into it."""
    return _role(element), _name(element) if _is_gtk4_field(element) else None


def _windows_values(rows: list[object]) -> frozenset[int]:
    """The sliders, and the lists that open and hold no field for typing."""
    typed_in = {
        DriverAnswer.number(row, "parent_index")
        for row in rows
        if DriverAnswer.text(row, "role") == "Edit"
    }
    values: set[int] = set()
    for row in rows:
        index, role = DriverAnswer.number(row, "element_index"), DriverAnswer.text(row, "role")
        # A page may show another choice without hearing of it.
        lists = role == "ComboBox" and DriverAnswer.flag(row, "in_web_content") is not True
        if index is not None and (role == "Slider" or (lists and index not in typed_in)):
            values.add(index)
    return frozenset(values)


def _index(row: object) -> int | None:
    return DriverAnswer.number(row, "element_index")


def _can(row: object, action: str) -> bool:
    actions = row.get("actions") if isinstance(row, dict) else None
    return isinstance(actions, list) and action in actions


def _opens(row: object) -> bool:
    """A row that can be chosen and also opened. The driver opens it, and a click only chooses."""
    if DriverAnswer.text(row, "role") not in _WINDOWS_ROWS:
        return False
    # The driver clicks what a page shows as a mouse does.
    page = DriverAnswer.flag(row, "in_web_content") is True
    return not page and _can(row, "select") and _can(row, "invoke")


def _spots(data: dict[str, object], corner: Box, mac: MacWindow) -> dict[str, _Spot]:
    spots: dict[str, _Spot] = {}
    for row in _rows(data.get("elements"))[:MAX_ELEMENTS]:
        index, frame = _index(row), box(row, "frame")
        if index is not None and frame is not None:
            area = Box(frame.x - corner.x, frame.y - corner.y, frame.width, frame.height)
            inside = (DriverAnswer.number(row, "depth") or 0) > 0
            # GTK 4 puts everything it has in the corner of the window.
            unknown = inside and (area.x, area.y) == (0, 0)
            # A password field has no place, so that nothing points at one.
            unknown = unknown or _is_password(row)
            spots[str(index)] = _Spot(None if unknown else area, _spoken_name(row), _role(row))
    for name, place in mac.places.items():
        if name.startswith(PLACE):
            left, top = place.x - place.width / 2, place.y - place.height / 2
            spots[name] = _Spot(Box(left, top, place.width, place.height), place.words, place.kind)
    return spots


def _secret_places(data: dict[str, object], corner: Box) -> tuple[Box | None, ...]:
    frames = [box(row, "frame") for row in _all_rows(data) if _is_password(row)]
    return tuple(
        frame and Box(frame.x - corner.x, frame.y - corner.y, frame.width, frame.height)
        for frame in frames
    )


def _spoken_name(row: object) -> str | None:
    """The name of an element for the person's screen. A driver can name a field after what a
    person wrote in it, so a field for text has none."""
    label = DriverAnswer.text(row, "label")
    is_field = _is_password(row) or _role(row) in _FIELD_ROLES
    return None if is_field or label == DriverAnswer.text(row, "value") else label


def _spot_name(element: str) -> str:
    name, index = _place_name(element), element_index(element)
    return name if name.startswith(PLACE) or index is None else str(index)


def _is_shown_at(row: object, point: tuple[float, float]) -> bool:
    frame = box(row, "screenshot_frame")
    return frame is not None and frame.holds(point)


def _look_of(row: object) -> tuple[str, str | None, Box | None]:
    return _role(row), DriverAnswer.text(row, "label"), box(row, "screenshot_frame")


def _row_at(rows: list[object], point: tuple[float, float]) -> object | None:
    """The row there that would open, unless something in it takes the click."""
    by_number = {_index(row): row for row in rows}

    def in_its_list(row: object) -> bool:
        # A list can be scrolled so that a part of a row is not in it. A row of a tree is listed
        # below another row, and is not inside it.
        seen: set[int | None] = set()
        above: object | None = row
        while above is not None and _index(above) not in seen:
            seen.add(_index(above))
            above = by_number.get(DriverAnswer.number(above, "parent_index"))
            if DriverAnswer.text(above, "role") in _WINDOWS_LISTS:
                return box(above, "screenshot_frame") is None or _is_shown_at(above, point)
        return True

    under = [
        (frame.width * frame.height, row)
        for row in rows
        if (frame := box(row, "screenshot_frame")) and frame.holds(point)
    ]
    for _, row in sorted(under, key=lambda item: item[0]):
        if DriverAnswer.text(row, "role") in _WINDOWS_CONTROLS:
            return None
        if _opens(row) and in_its_list(row):
            return row
    return None


def _named_item(level: list[object], name: str, last: bool) -> object:
    """The one item with this name, when it does what the path needs of it."""
    named = [item for item in level if _menu_name(item) == name]
    names = [_bounded(_menu_name(item), MAX_NAME_CHARACTERS) for item in level]
    if not named and names:
        raise NotAmongError(msg.NO_MENU_ITEM_SENTENCE, names[:MAX_LISTED_ITEMS])
    if len(named) != 1 or DriverAnswer.flag(named[0], "enabled") is False:
        raise ConnectorRefusedError(msg.NO_WINDOWS_MENU_ITEM_SENTENCE)
    opens = _can(named[0], "expand")
    if last and opens:
        raise ConnectorRefusedError(msg.OPENS_A_MENU_SENTENCE)
    if not last and not opens:
        # A press would do what the item is for, and it has no menu to go on in.
        raise ConnectorRefusedError(msg.OPENS_NO_MENU_SENTENCE)
    return named[0]


def _menu_name(item: object) -> str:
    """The name without the keys that Windows writes after it."""
    return (DriverAnswer.text(item, "label") or "").partition("\t")[0].strip()


def _menu_place(item: object) -> tuple[str, Box | None]:
    return _menu_name(item), box(item, "frame")


def _is_row_of(row: object, field: Gtk4Field) -> bool:
    """Whether the driver can have written this row for that field."""
    if not _is_gtk4_field(row) or _words(row) != field.words:
        return False
    label = (DriverAnswer.text(row, "label") or "").strip()
    if field.own_name is not None:
        return label == field.own_name
    return label in ("", field.words.strip(), field.description.strip())


def _asks_for_a_secret(row: object) -> bool:
    words = [text for text in (_name(row), DriverAnswer.text(row, "description")) if text]
    # A button that says "Pin" pins something.
    button = "button" in (DriverAnswer.text(row, "role") or "").casefold()
    return any(_PASSWORD.search(text) or (not button and _PIN.search(text)) for text in words)


def _shows_its_words(row: object, texts: FieldTexts | None) -> bool:
    words = DriverAnswer.text(row, "value")
    return not words or (texts is not None and words in texts.shown and not _asks_for_a_secret(row))


def _field(row: object, data: dict[str, object], texts: FieldTexts | None) -> ScreenField:
    if _is_password(row):
        return ScreenField.SECURE
    if not _is_gtk4_field(row):
        return ScreenField.OPEN
    words = _words(row)
    # GTK can show the last typed character of a password, so one character proves nothing.
    blank = len(words) <= 1
    if texts is None or _asks_for_a_secret(row) or not (blank or _shows_its_words(row, texts)):
        return ScreenField.UNKNOWN
    rows = _all_rows(data)
    # A blank field gives no sign that it will show dots, so the words around it decide.
    if (blank or _name(row) is None) and any(_asks_for_a_secret(item) for item in rows):
        return ScreenField.UNKNOWN
    # Where a field hides its text, one that looks like another can be that field a moment later.
    alone = _name(row) is not None and sum(_kind(item) == _kind(row) for item in rows) == 1
    return ScreenField.UNKNOWN if texts.hiding and (blank or not alone) else ScreenField.OPEN


def _seen(data: dict[str, object], texts: FieldTexts | None) -> dict[int, _Seen]:
    seen: dict[int, _Seen] = {}
    for item in _rows(data.get("elements"))[:MAX_ELEMENTS]:
        index = DriverAnswer.number(item, "element_index")
        if index is not None:
            fields = () if texts is None else texts.fields
            like = [field for field in fields if _is_row_of(item, field)]
            # Another element has that number too, or the field changed since the driver read it.
            unclear = index in seen or (_is_gtk4_field(item) and not like)
            field = ScreenField.UNKNOWN if unclear else _field(item, data, texts)
            alike = like[0] if len(like) == 1 else None
            seen[index] = _Seen(_kind(item), field, alike, DriverAnswer.text(item, "label"))
    return seen


def _is_all_known(tree: str, rows: list[object]) -> bool:
    """Whether the rows say of each field in the tree which kind it is and what it holds."""
    if any(_is_unreadable(row) and _words(row) for row in rows):
        return False
    inside = 0
    for row in rows:
        # The driver writes the name of every row, and the value of one with a number.
        numbered = DriverAnswer.number(row, "element_index") is not None
        for text in (DriverAnswer.text(row, name) for name in ("label", "value")[: 1 + numbered]):
            # The lines of a text can look like rows. Its first one follows the name of its row.
            if text is not None and text in tree:
                inside += len(_LINUX_FIELD_ROW.findall(text.partition("\n")[2]))
    known = sum(_is_gtk4_field(row) or _is_password(row) for row in rows)
    return len(_LINUX_FIELD_ROW.findall(tree)) - inside <= known


def _without_secrets(tree: str | None, rows: list[object], texts: FieldTexts | None) -> str | None:
    """The tree without what password fields hold. None when that cannot be told."""
    if tree is None:
        return None
    secrets: set[tuple[str, str]] = set()
    for row in rows:
        words, role = _words(row), DriverAnswer.text(row, "role") or ""
        # Most systems give the dots of a password field, which say nothing.
        if (_is_password(row) and not set(words) <= MASKS) or (
            _is_gtk4_field(row) and not _shows_its_words(row, texts)
        ):
            secrets.add((words, role))
        # The Linux driver gives what a password field holds only as the name of a nameless one.
        label = DriverAnswer.text(row, "label") or ""
        if (
            role.strip().casefold() == _LINUX_SECURE_ROLE
            and label != DriverAnswer.text(row, "description")
            and not set(label) <= MASKS
        ):
            secrets.add((label, role))
    # A longer text can hold what looks like the row of a shorter one, so it goes first.
    for words, role in sorted(secrets, key=lambda secret: len(secret[0]), reverse=True):
        # The value of a field, and the name that the driver gives a nameless one.
        places = (f'value="{words}"', f'" = "{words}"', f'{role} "{words}"', f'{role} = "{words}"')
        if not any(place in tree for place in places):
            return None
        for place in places:
            tree = tree.replace(place, place.removesuffix(f'"{words}"') + _LEFT_OUT)
    return tree


def _delivery(foreground: bool) -> str:
    return "foreground" if foreground else "background"


def _is_refused(answer: DriverAnswer) -> bool:
    return answer.is_error or DriverAnswer.text(answer.data(), "effect") in ("refused", "none")


def _came(answer: DriverAnswer, foreground: bool) -> ScreenAct:
    data = answer.data()
    if not _is_refused(answer):
        # Unverifiable acknowledges delivery even when the driver cannot see the app's response.
        if DriverAnswer.text(data, "effect") in ("confirmed", "unverifiable"):
            return ScreenAct.DONE
        raise DriverFailedError("The screen driver did not acknowledge the input.")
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


def _refuse_with_items(answer: DriverAnswer, sentence: str) -> None:
    """Says what there is to choose, when the driver did not find what was asked for."""
    data = answer.data() or {}
    said = DriverAnswer.text(data.get("refusal"), "message") or DriverAnswer.text(data, "message")
    items = listed_items(said or " ".join(answer.texts))
    if items and _is_refused(answer):
        names = [_bounded(item, MAX_NAME_CHARACTERS) for item in items[:MAX_LISTED_ITEMS]]
        raise NotAmongError(sentence, names)


def _bounded(text: str | None, most: int) -> str:
    """The text without control characters, cut to a number of UTF-16 units."""
    kept = _CONTROLS.sub("", text or "")
    if kept.isascii():
        return kept[:most]
    return kept.encode("utf-16-le", "surrogatepass")[: 2 * most].decode("utf-16-le", "ignore")
