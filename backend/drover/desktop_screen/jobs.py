"""Every screen job on this computer passes through ScreenJobs.

Port of Drover.Connector/ScreenJobs.cs. It holds what belongs to the computer: the one screen
session and the conversation that holds it, Pause, and "Let bots take over the screen". Before
IScreen is called it checks the job again, whatever the server sent. A paused screen, a locked
computer, and a job from a conversation that does not hold the session never reach the screen.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
import time
import unicodedata
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, nullcontext, suppress
from dataclasses import dataclass, replace
from functools import partial
from typing import Any
from urllib.parse import urlsplit

from drover.connectors.clipboard_text import looks_secret
from drover.desktop_overlay.marks import (
    BOX,
    CIRCLE,
    MARK_SECONDS,
    Mark,
    MarkRefusedError,
    read_marks,
    read_seconds,
)
from drover.desktop_overlay.painting import POINT_ACROSS, Drawn
from drover.desktop_overlay.place import Box
from drover.desktop_screen import feedback
from drover.desktop_screen import sentences as msg
from drover.desktop_screen.allowed_apps import AllowedApps
from drover.desktop_screen.constants import (
    HELD_KEYS,
    KEY_NAMES,
    MAX_APP_NAME_CHARACTERS,
    MAX_CLIPBOARD_CHARACTERS,
    MAX_KEYS_AT_ONCE,
    MAX_LINK_CHARACTERS,
    MAX_MENU_NAMES,
    MAX_NAVIGATION_PRESSES,
    MAX_PICTURE_BYTES,
    MAX_PICTURE_SIDE,
    MAX_QUEUE_STEPS,
    MAX_QUEUE_WAIT_MS,
    MAX_SCROLL_CLICKS,
    MAX_SETTLE_MS,
    MAX_STROKE_POINTS,
    MAX_STROKES,
    MAX_TOUCH_MS,
    MAX_TREE_CHARACTERS,
    MAX_TREE_SEARCH_CHARACTERS,
    MAX_TYPED_CHARACTERS,
    MAX_WATCH_CHARACTERS,
    MIN_MENU_NAMES,
    MIN_PICTURE_SIDE,
    QUEUE_ACTIONS,
    QUEUE_AMBIGUOUS,
    QUEUE_CLICK,
    QUEUE_CLICK_HOLDING,
    QUEUE_DONE,
    QUEUE_KEY,
    QUEUE_MENU,
    QUEUE_REFUSED,
    QUEUE_SCROLL,
    QUEUE_TIMEOUT,
    QUEUE_TOUCH,
    QUEUE_TYPE,
    READ_SCREEN_JOB_KINDS,
    REFUSAL_NEEDS_PERSON,
    REFUSAL_NO_TREE,
    REFUSAL_PAUSED,
    SCREEN_CLICK,
    SCREEN_CLIPBOARD_READ,
    SCREEN_CLIPBOARD_WRITE,
    SCREEN_KEY,
    SCREEN_LOOK,
    SCREEN_NOTIFICATIONS,
    SCREEN_OPEN,
    SCREEN_QUEUE,
    SCREEN_REPEAT,
    SCREEN_SCROLL,
    SCREEN_SHOW,
    SCREEN_TREE,
    SCREEN_TYPE,
    SCREEN_WINDOWS,
    TYPED_CHUNK_CHARACTERS,
    TYPED_TAIL_CHARACTERS,
    WHOLE_SCREEN_ID,
    can_repeat,
    is_screen_job,
)
from drover.desktop_screen.errors import (
    ConnectorRefusedError,
    DriverFailedError,
    NotAmongError,
    TextLeftError,
    _ClosedError,
    _ScreenStopped,
)
from drover.desktop_screen.limits import (
    ScreenAppLimit,
    ScreenChoices,
    ScreenLimits,
)
from drover.desktop_screen.models import (
    ConnectorScreenItem,
    LocalJobOutcome,
    ScreenAct,
    ScreenAppAnswer,
    ScreenAppQuestion,
    ScreenButton,
    ScreenCaller,
    ScreenCapture,
    ScreenDirection,
    ScreenField,
    ScreenNotification,
    ScreenPictureAsk,
    ScreenSize,
    ScreenStatus,
    ScreenStroke,
    ScreenTarget,
    ScreenTouchPoint,
    ScreenWindow,
)
from drover.desktop_screen.names import bot_name, shown
from drover.desktop_screen.notifications import shape_notifications
from drover.desktop_screen.overlay import Overlay
from drover.desktop_screen.picture_format import PNG_MEDIA_TYPE, media_type
from drover.desktop_screen.screen import Screen
from drover.desktop_screen.tree_text import NOT_OF_THE_WINDOW, ScreenTreeText

_LOGGER = logging.getLogger(__name__)

AskFn = Callable[[ScreenAppQuestion], Awaitable[ScreenAppAnswer]]
ChangedFn = Callable[[], None]

SESSION_IDLE_SECONDS = 120.0
ANSWER_WAIT_SECONDS = 60.0
WATCH_EVERY_SECONDS = 0.08
MAX_QUEUE_TIME_SECONDS = 90.0
RELEASE_LIMIT_SECONDS = 10.0
_READ_KINDS = READ_SCREEN_JOB_KINDS
# A window needs a moment to show what a step did.
FRAME_WAIT_SECONDS = 0.15
FRAME_EVERY_SECONDS = 1.0
FRAME_LIMIT_SECONDS = 10.0
MARKS_WATCH_SECONDS = 1.0
# How long a window that the bot's step brings to the front may take to come, and how long one that
# is there already may take to be in front.
COMING_SECONDS = 30.0
FRONT_SECONDS = 3.0
PARTLY_TYPED_SENTENCE = (
    "Only the first part of that text was typed, and it is in the window. Look at the window before "
    "you type the rest, so that nothing is typed twice."
)


_FRAMED_KINDS = frozenset(
    {
        SCREEN_LOOK,
        SCREEN_TREE,
        SCREEN_CLICK,
        SCREEN_TYPE,
        SCREEN_KEY,
        SCREEN_REPEAT,
        SCREEN_SCROLL,
        SCREEN_QUEUE,
        SCREEN_SHOW,
    }
)


def current_platform() -> str:
    import platform as platform_module

    system = platform_module.system().lower()
    if system == "windows":
        return "windows"
    if system == "darwin":
        return "macos"
    if system == "linux":
        return "linux"
    return system


@dataclass(frozen=True, slots=True)
class _BaseJob:
    run: str | None
    conversation: str | None
    bot: str | None


@dataclass(frozen=True, slots=True)
class _LookJob(_BaseJob):
    window: str | None = None
    tree_only: bool = False
    find: str | None = None
    side: int | None = None
    quality: int | None = None


@dataclass(frozen=True, slots=True)
class _ShowJob(_BaseJob):
    window: str | None = None
    marks: tuple[Mark, ...] = ()
    seconds: int = MARK_SECONDS


@dataclass(frozen=True, slots=True)
class _ClickJob(_BaseJob):
    window: str | None = None
    element: str | None = None
    x: int | None = None
    y: int | None = None
    button: str | None = None
    twice: bool = False


@dataclass(frozen=True, slots=True)
class _TypeJob(_BaseJob):
    window: str | None = None
    text: str | None = None
    element: str | None = None


@dataclass(frozen=True, slots=True)
class _KeyJob(_BaseJob):
    window: str | None = None
    keys: list[str] | None = None
    repeat: int | None = None


@dataclass(frozen=True, slots=True)
class _ScrollJob(_BaseJob):
    window: str | None = None
    direction: str | None = None
    amount: int = 0
    element: str | None = None
    x: int | None = None
    y: int | None = None


@dataclass(frozen=True, slots=True)
class _OpenJob(_BaseJob):
    app: str | None = None
    link: str | None = None


@dataclass(frozen=True, slots=True)
class _ClipboardWriteJob(_BaseJob):
    text: str | None = None


@dataclass(frozen=True, slots=True)
class _PointSpec:
    element: str | None
    on: str | None
    x: int | None
    y: int | None
    dx: float
    dy: float


@dataclass(frozen=True, slots=True)
class _StrokeSpec:
    points: tuple[_PointSpec, ...]
    ms: int
    start_ms: int
    hold_ms: int


@dataclass(frozen=True, slots=True)
class _QueueStepSpec:
    do: str
    see: str | None = None
    gone: str | None = None
    wait_ms: int | None = None
    on: str | None = None
    element: str | None = None
    x: int | None = None
    y: int | None = None
    button: str | None = None
    twice: bool = False
    text: str | None = None
    keys: list[str] | None = None
    path: list[str] | None = None
    direction: str | None = None
    amount: int | None = None
    ms: int | None = None
    strokes: tuple[_StrokeSpec, ...] | None = None


@dataclass(frozen=True, slots=True)
class _QueueJob(_BaseJob):
    window: str | None = None
    steps: tuple[_QueueStepSpec, ...] = ()
    settle_ms: int | None = None
    # Reading numbers the elements anew, so a server can ask for the steps alone.
    read: bool = True
    picture: bool = False
    side: int | None = None
    quality: int | None = None


@dataclass(frozen=True, slots=True)
class _Holder:
    connector: str
    conversation: str


@dataclass(frozen=True, slots=True)
class _Asked:
    connector: str
    conversation: str
    app: str


@dataclass(frozen=True, slots=True)
class _Refusal:
    sentence: str
    code: str | None = None


@dataclass(frozen=True, slots=True)
class _Checked:
    refusal: str | None = None
    work: Callable[[], Awaitable[LocalJobOutcome]] | None = None
    app: ScreenWindow | None = None


@dataclass(frozen=True, slots=True)
class _QueueEnd:
    stop: str
    note: str | None = None
    reason: str | None = None
    names: list[str] | None = None


@dataclass(frozen=True, slots=True)
class _Coming:
    """A window of this app comes to the front because of what the bot did, but not one of these."""

    app: str
    others: frozenset[str]
    since: float


@dataclass(slots=True)
class _Acting:
    stop: asyncio.Event
    loop: asyncio.AbstractEventLoop


class _ShapeError(Exception):
    pass


def _is_control(character: str) -> bool:
    return unicodedata.category(character) == "Cc"


def _is_root_id(value: str | None) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 32
        and all(character in "0123456789abcdefABCDEF" for character in value)
    )


def _is_id(value: str | None) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and len(value) <= 256
        and not any(_is_control(character) for character in value)
    )


def _is_cut(tree: str) -> bool:
    return len(tree) > MAX_TREE_CHARACTERS or msg.TREE_CUT_LINE in tree


def _chunks(text: str) -> list[str]:
    pieces: list[str] = []
    start = 0
    length = len(text)
    while start < length:
        units = 0
        end = start
        cut: int | None = None
        while end < length:
            character = text[end]
            width = len(character.encode("utf-16-le")) // 2
            if units + width > TYPED_CHUNK_CHARACTERS:
                break
            units += width
            end += 1
            if character in "\n\t":
                cut = end
                break
        if cut is not None:
            end = cut
        if end == start:
            end = start + 1
        pieces.append(text[start:end])
        start = end
    return pieces


def _cut_at_character(text: str, length: int) -> str:
    if length <= 0:
        return ""
    cut = text[:length]
    if len(text) > length and cut:
        last = cut[-1]
        if unicodedata.category(last) == "Cs":
            cut = cut[:-1]
    return cut


def _outcome(
    result: dict[str, Any], *, is_error: bool = False, picture: bytes | None = None
) -> LocalJobOutcome:
    return LocalJobOutcome(result, is_error, picture)


def _ok(result: dict[str, Any], picture: bytes | None = None) -> LocalJobOutcome:
    return LocalJobOutcome(result, False, picture)


def _action_result(
    done: bool, note: str | None = None, reason: str | None = None
) -> dict[str, Any]:
    result: dict[str, Any] = {"done": done, "note": note}
    if reason is not None:
        result["reason"] = reason
    return result


def _not_done(sentence: str, code: str | None = None) -> LocalJobOutcome:
    return _ok(_action_result(False, sentence, code))


def _error(sentence: str, code: str | None = None) -> LocalJobOutcome:
    result: dict[str, Any] = {"error": sentence}
    if code is not None:
        result["reason"] = code
    return _outcome(result, is_error=True)


def _refused(action: bool, sentence: str, code: str | None = None) -> LocalJobOutcome:
    return _not_done(sentence, code) if action else _error(sentence, code)


def _unqueued(sentence: str, code: str | None = None) -> LocalJobOutcome:
    return _ok(_queue_result(0, QUEUE_REFUSED, sentence, code))


def _queue_result(
    ran: int,
    stop: str,
    note: str | None = None,
    reason: str | None = None,
    tree: str | None = None,
    truncated: bool = False,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {"ran": ran, "stop": stop}
    if note is not None:
        result["note"] = note
    if reason is not None:
        result["reason"] = reason
    if tree is not None:
        result["tree"] = tree
    if truncated:
        result["truncated"] = True
    if width is not None:
        result["width"] = width
    if height is not None:
        result["height"] = height
    return result


def _parse_request(request: Mapping[str, object] | str | bytes) -> dict[str, object] | None:
    if isinstance(request, Mapping):
        return dict(request)
    if isinstance(request, (str, bytes, bytearray)):
        try:
            parsed: object = json.loads(request)
        except (ValueError, UnicodeDecodeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return None


def _opt_str(raw: Mapping[str, object], key: str) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    if isinstance(value, str):
        return value
    raise _ShapeError(key)


def _opt_int(raw: Mapping[str, object], key: str) -> int | None:
    value = raw.get(key)
    if value is None:
        return None
    if type(value) is int and -(2**31) <= value < 2**31:
        return value
    raise _ShapeError(key)


def _opt_float(raw: Mapping[str, object], key: str) -> float:
    value = raw.get(key)
    if value is None:
        return 0.0
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    raise _ShapeError(key)


def _bool(raw: Mapping[str, object], key: str, default: bool = False) -> bool:
    if key not in raw or raw[key] is None:
        return default
    value = raw[key]
    if isinstance(value, bool):
        return value
    raise _ShapeError(key)


def _opt_str_list(raw: Mapping[str, object], key: str) -> list[str] | None:
    value = raw.get(key)
    if value is None:
        return None
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return list(value)
    raise _ShapeError(key)


def _base(raw: Mapping[str, object]) -> _BaseJob:
    return _BaseJob(_opt_str(raw, "run"), _opt_str(raw, "conversation"), _opt_str(raw, "bot"))


def _parse_look(raw: Mapping[str, object]) -> _LookJob:
    base = _base(raw)
    return _LookJob(
        base.run,
        base.conversation,
        base.bot,
        window=_opt_str(raw, "window"),
        tree_only=_bool(raw, "treeOnly"),
        find=_opt_str(raw, "find"),
        side=_opt_int(raw, "side"),
        quality=_opt_int(raw, "quality"),
    )


def _parse_show(raw: Mapping[str, object]) -> _ShowJob:
    base = _base(raw)
    return _ShowJob(
        base.run,
        base.conversation,
        base.bot,
        window=_opt_str(raw, "window"),
        marks=read_marks(raw.get("marks")),
        seconds=read_seconds(raw.get("seconds")),
    )


def _parse_click(raw: Mapping[str, object]) -> _ClickJob:
    base = _base(raw)
    return _ClickJob(
        base.run,
        base.conversation,
        base.bot,
        window=_opt_str(raw, "window"),
        element=_opt_str(raw, "element"),
        x=_opt_int(raw, "x"),
        y=_opt_int(raw, "y"),
        button=_opt_str(raw, "button"),
        twice=_bool(raw, "double"),
    )


def _parse_type(raw: Mapping[str, object]) -> _TypeJob:
    base = _base(raw)
    return _TypeJob(
        base.run,
        base.conversation,
        base.bot,
        window=_opt_str(raw, "window"),
        text=_opt_str(raw, "text"),
        element=_opt_str(raw, "element"),
    )


def _parse_key(raw: Mapping[str, object]) -> _KeyJob:
    base = _base(raw)
    return _KeyJob(
        base.run,
        base.conversation,
        base.bot,
        window=_opt_str(raw, "window"),
        keys=_opt_str_list(raw, "keys"),
        repeat=_opt_int(raw, "repeat"),
    )


def _parse_scroll(raw: Mapping[str, object]) -> _ScrollJob:
    base = _base(raw)
    amount = _opt_int(raw, "amount")
    return _ScrollJob(
        base.run,
        base.conversation,
        base.bot,
        window=_opt_str(raw, "window"),
        direction=_opt_str(raw, "direction"),
        amount=amount or 0,
        element=_opt_str(raw, "element"),
        x=_opt_int(raw, "x"),
        y=_opt_int(raw, "y"),
    )


def _parse_open(raw: Mapping[str, object]) -> _OpenJob:
    base = _base(raw)
    return _OpenJob(
        base.run,
        base.conversation,
        base.bot,
        app=_opt_str(raw, "app"),
        link=_opt_str(raw, "link"),
    )


def _parse_clipboard_write(raw: Mapping[str, object]) -> _ClipboardWriteJob:
    base = _base(raw)
    return _ClipboardWriteJob(
        base.run,
        base.conversation,
        base.bot,
        text=_opt_str(raw, "text"),
    )


def _parse_point(raw: object) -> _PointSpec:
    if not isinstance(raw, dict):
        raise _ShapeError("point")
    return _PointSpec(
        element=_opt_str(raw, "element"),
        on=_opt_str(raw, "on"),
        x=_opt_int(raw, "x"),
        y=_opt_int(raw, "y"),
        dx=_opt_float(raw, "dx"),
        dy=_opt_float(raw, "dy"),
    )


def _parse_stroke(raw: object) -> _StrokeSpec:
    if not isinstance(raw, dict):
        raise _ShapeError("stroke")
    points_raw = raw.get("points")
    if not isinstance(points_raw, list):
        raise _ShapeError("points")
    return _StrokeSpec(
        tuple(_parse_point(point) for point in points_raw),
        _opt_int(raw, "ms") or 0,
        _opt_int(raw, "startMs") or 0,
        _opt_int(raw, "holdMs") or 0,
    )


def _parse_step(raw: object) -> _QueueStepSpec:
    if not isinstance(raw, dict):
        raise _ShapeError("step")
    strokes_raw = raw.get("strokes")
    if strokes_raw is not None and not isinstance(strokes_raw, list):
        raise _ShapeError("strokes")
    strokes = (
        tuple(_parse_stroke(stroke) for stroke in strokes_raw)
        if isinstance(strokes_raw, list)
        else None
    )
    return _QueueStepSpec(
        do=_opt_str(raw, "do") or "",
        see=_opt_str(raw, "see"),
        gone=_opt_str(raw, "gone"),
        wait_ms=_opt_int(raw, "waitMs"),
        on=_opt_str(raw, "on"),
        element=_opt_str(raw, "element"),
        x=_opt_int(raw, "x"),
        y=_opt_int(raw, "y"),
        button=_opt_str(raw, "button"),
        twice=_bool(raw, "twice"),
        text=_opt_str(raw, "text"),
        keys=_opt_str_list(raw, "keys"),
        path=_opt_str_list(raw, "path"),
        direction=_opt_str(raw, "direction"),
        amount=_opt_int(raw, "amount"),
        ms=_opt_int(raw, "ms"),
        strokes=strokes,
    )


def _parse_queue(raw: Mapping[str, object]) -> _QueueJob | None:
    base = _base(raw)
    steps_raw = raw.get("steps")
    if not isinstance(steps_raw, list):
        return None
    try:
        steps = tuple(_parse_step(step) for step in steps_raw)
    except _ShapeError:
        return None
    return _QueueJob(
        base.run,
        base.conversation,
        base.bot,
        window=_opt_str(raw, "window"),
        steps=steps,
        settle_ms=_opt_int(raw, "settleMs"),
        read=raw.get("read") is not False,
        picture=_bool(raw, "picture"),
        side=_opt_int(raw, "side"),
        quality=_opt_int(raw, "quality"),
    )


def _watchable(text: str | None) -> bool:
    return text is None or (
        len(text) <= MAX_WATCH_CHARACTERS
        and not text.isspace()
        and not any(_is_control(character) for character in text)
    )


def _well_formed(step: _QueueStepSpec) -> bool:
    if step.do not in QUEUE_ACTIONS:
        return False
    if step.wait_ms is not None and not 0 <= step.wait_ms <= MAX_QUEUE_WAIT_MS:
        return False
    if not (_watchable(step.see) and _watchable(step.gone) and _watchable(step.on)):
        return False
    if step.on is not None and (
        step.element is not None or step.x is not None or step.y is not None
    ):
        return False
    for stroke in step.strokes or ():
        for point in stroke.points:
            if not _watchable(point.on):
                return False
            if point.on is not None and (point.element is not None or point.x is not None):
                return False
    return True


def _named_by_text(step: _QueueStepSpec) -> list[str]:
    names: list[str] = []
    candidates: list[str | None] = [step.on]
    for stroke in step.strokes or ():
        candidates.extend(point.on for point in stroke.points)
    for name in candidates:
        if name is not None and name not in names:
            names.append(name)
    return names


def _watches(step: _QueueStepSpec) -> bool:
    return step.see is not None or step.gone is not None or bool(_named_by_text(step))


def _uses_a_point(step: _QueueStepSpec) -> bool:
    if step.x is not None or step.y is not None:
        return True
    for stroke in step.strokes or ():
        if any(point.x is not None or point.y is not None for point in stroke.points):
            return True
    return False


class ScreenJobs:
    def __init__(
        self,
        screen: Screen,
        *,
        limits: ScreenLimits | None = None,
        allowed: AllowedApps | None = None,
        ask: AskFn | None = None,
        answer_wait: float = ANSWER_WAIT_SECONDS,
        session_idle: float = SESSION_IDLE_SECONDS,
        watch_every: float = WATCH_EVERY_SECONDS,
        max_queue_time: float = MAX_QUEUE_TIME_SECONDS,
        logger: logging.Logger | None = None,
        overlay: Overlay | None = None,
        frame_every: float = FRAME_EVERY_SECONDS,
    ) -> None:
        self._screen = screen
        self._feedback = feedback.Feedback(overlay)
        screen.overlook(lambda: self._feedback.process)
        self._frame_every = frame_every
        self._framing: asyncio.Task[bytes | None] | None = None
        # Counts the jobs, so that a picture is only ever of the newest one.
        self._entered = 0
        self._framed_at = -math.inf
        self._watching_marks: asyncio.Task[None] | None = None
        self._logger = logger or _LOGGER
        self._limits = limits or ScreenLimits.for_platform(current_platform())
        self._always = allowed or AllowedApps(None, self._logger)
        self._ask = ask
        self._answer_wait = answer_wait
        self._session_idle = session_idle
        self._watch_every = watch_every
        self._max_queue_time = max_queue_time
        self._lock = threading.RLock()
        self._turn = asyncio.Lock()
        self._closing_event = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._listed_windows: dict[str, ScreenWindow] = {}
        self._pictures: dict[str, ScreenSize] = {}
        self._typed: dict[str, str] = {}
        self._asked: dict[_Asked, ScreenAppAnswer | None] = {}
        self._answering: dict[_Asked, asyncio.Future[None]] = {}
        self._ask_tasks: set[asyncio.Task[None]] = set()
        self._callbacks: list[ChangedFn] = []
        self._holder: _Holder | None = None
        self._in_use: str | None = None
        self._holder_bot = msg.UNNAMED_BOT
        self._last_job_at = 0.0
        self._running = 0
        self._paused = False
        # Counts the pauses. A job that began before the last one does not go on after Resume.
        self._pauses = 0
        self._job_pauses = 0
        self._taken_back_unsaid = False
        # The windows that are in front because of the bot, the newest last, and the one to come.
        self._own: list[str] = []
        self._coming: _Coming | None = None
        self._there: frozenset[str] = frozenset()
        # When the running job was asked for, and until when it may go on with a queue.
        self._job_began = 0.0
        self._queue_ends = math.inf
        self._acting: _Acting | None = None
        self._idle_task: asyncio.Task[None] | None = None
        self._closing = False
        self._disposed = False
        self._size: ScreenSize | None = None
        self.take_over = False
        self.choices = ScreenChoices()

    # -- public API ---------------------------------------------------------------

    @staticmethod
    def is_screen_job(kind: str) -> bool:
        return is_screen_job(kind)

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._paused

    @property
    def status(self) -> ScreenStatus:
        with self._lock:
            ended = (
                self._holder is not None
                and self._running == 0
                and self._last_job_at > 0
                and time.monotonic() - self._last_job_at >= self._session_idle
            )
            held = self._holder is not None and not ended
            return ScreenStatus(
                held,
                self._paused,
                self._in_use if held else None,
                self._holder_bot if held else None,
            )

    def add_changed(self, callback: ChangedFn) -> None:
        with self._lock:
            self._callbacks.append(callback)

    def remove_changed(self, callback: ChangedFn) -> None:
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    async def offered(self) -> ConnectorScreenItem:
        try:
            self._size = await self._screen.size()
        except (DriverFailedError, TimeoutError):
            # Without an answer here the computer would lose its folders and commands too.
            if self._size is None:
                raise
        return ConnectorScreenItem(self._size.width, self._size.height, self._limits.platform)

    def pause(self) -> None:
        with self._lock:
            if self._paused:
                return
            self._paused = True
            self._pauses += 1
            self._taken_back_unsaid = True
            acting = self._acting
        self._feedback.clear()
        if acting is not None:
            self._signal_event(acting.stop, acting.loop)
        self._announce()

    def resume(self) -> None:
        with self._lock:
            self._paused = False
            self._taken_back_unsaid = False
            if self._holder is not None and self._running == 0:
                self._end_session_locked()
        self._announce()

    def dispose(self) -> None:
        with self._lock:
            if self._disposed:
                return
            self._disposed = True
            self._closing = True
            idle = self._idle_task
            self._idle_task = None
            acting = self._acting
            framing, watching = self._framing, self._watching_marks
        self._feedback.close()
        for task in (framing, watching):
            if task is not None:
                self._cancel_task(task)
        self._signal_event(self._closing_event, self._loop)
        if idle is not None:
            self._cancel_task(idle)
        if acting is not None:
            self._signal_event(acting.stop, acting.loop)

    async def ended(self, limit: float = RELEASE_LIMIT_SECONDS) -> None:
        """Waits until the running job has let go of the screen, but not for long."""
        with suppress(TimeoutError):
            async with asyncio.timeout(limit), self._turn:
                return

    async def do(
        self,
        kind: str,
        request: Mapping[str, object] | str | bytes,
        caller: ScreenCaller,
        *,
        unattended: bool = False,
    ) -> LocalJobOutcome:
        self._loop = asyncio.get_running_loop()
        began = time.monotonic()
        if unattended and is_screen_job(kind):
            return _error(msg.ROUTINE_SENTENCE)
        action = kind not in _READ_KINDS
        raw = _parse_request(request)
        if raw is None:
            return _refused(action, msg.INCOMPLETE_SENTENCE)
        try:
            base = _base(raw)
        except _ShapeError as error:
            self._logger.warning(
                "A screen job's request could not be read (%s).", type(error).__name__
            )
            return _refused(action, msg.INCOMPLETE_SENTENCE)
        if not _is_root_id(base.run) or not _is_root_id(base.conversation):
            return _refused(action, msg.INCOMPLETE_SENTENCE)
        asking = _Holder(caller.connector, (base.conversation or "").lower())
        bot = bot_name(base.bot)
        with self._lock:
            pauses = self._pauses
        busy = self._enter(asking, bot, caller, action)
        if busy is not None:
            return _refused(action, busy.sentence, busy.code)
        entered = self._entered
        try:
            if not await self._acquire_turn():
                return _error(msg.NO_SCREEN_SENTENCE)
            try:
                if self._closing:
                    return _error(msg.NO_SCREEN_SENTENCE)
                self._job_pauses = pauses
                self._job_began, self._queue_ends = began, math.inf
                result = await self._run(kind, raw, asking, bot, caller, action)
                if self._closing:
                    return _error(msg.NO_SCREEN_SENTENCE)
                return self._with_frame(kind, raw, asking, result, entered)
            finally:
                self._turn.release()
        except _ClosedError:
            self._logger.debug("Screen closed during a job.")
            return _error(msg.NO_SCREEN_SENTENCE)
        finally:
            self._leave()

    # -- session and pause --------------------------------------------------------

    def _enter(
        self, asking: _Holder, bot: str, caller: ScreenCaller, action: bool
    ) -> _Refusal | None:
        with self._lock:
            if self._closing:
                return _Refusal(msg.NO_SCREEN_SENTENCE)
            stopped = self._while_paused_locked(asking, caller, action)
            if stopped is not None:
                return _Refusal(stopped, REFUSAL_PAUSED)
            now = time.monotonic()
            if (
                self._holder is not None
                and self._running == 0
                and now - self._last_job_at >= self._session_idle
            ):
                self._end_session_locked()
            started = self._holder is None
            if self._holder is None:
                self._holder = asking
            if self._holder != asking:
                return _Refusal(
                    msg.in_use_sentence(
                        caller.computer, self._holder_bot, round(self._session_idle)
                    )
                )
            self._running += 1
            self._entered += 1
            self._last_job_at = now
            self._holder_bot = bot
            framing = self._framing
        if framing is not None:
            # A picture for the conversation never holds up the next step.
            framing.cancel()
        if started:
            self._announce()
        return None

    async def _acquire_turn(self) -> bool:
        if self._closing:
            return False
        acquire = asyncio.ensure_future(self._turn.acquire())
        closed = asyncio.ensure_future(self._closing_event.wait())
        try:
            done, _ = await asyncio.wait({acquire, closed}, return_when=asyncio.FIRST_COMPLETED)
        except BaseException:
            acquire.cancel()
            closed.cancel()
            await asyncio.gather(acquire, closed, return_exceptions=True)
            if acquire.done() and not acquire.cancelled() and acquire.result():
                self._turn.release()
            raise
        if acquire in done and acquire.result():
            closed.cancel()
            await asyncio.gather(closed, return_exceptions=True)
            if self._closing:
                self._turn.release()
                return False
            return True
        acquire.cancel()
        await asyncio.gather(acquire, return_exceptions=True)
        if acquire.done() and not acquire.cancelled() and acquire.result():
            self._turn.release()
        closed.cancel()
        await asyncio.gather(closed, return_exceptions=True)
        return False

    def _leave(self) -> None:
        with self._lock:
            self._running -= 1
            self._last_job_at = time.monotonic()
            if self._running == 0 and self._disposed:
                return
            if self._running == 0:
                self._schedule_idle_locked()

    def _schedule_idle_locked(self) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        if self._idle_task is not None and not self._idle_task.done():
            self._idle_task.cancel()
        try:
            self._idle_task = loop.create_task(self._idle_after(self._session_idle))
        except RuntimeError:
            self._idle_task = None

    async def _idle_after(self, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        ended = False
        with self._lock:
            if (
                self._disposed
                or self._holder is None
                or self._running > 0
                or time.monotonic() - self._last_job_at < self._session_idle
            ):
                return
            self._end_session_locked()
            ended = True
        if ended:
            self._announce()

    def _end_session_locked(self) -> None:
        self._holder = None
        self._listed_windows.clear()
        self._pictures.clear()
        self._typed.clear()
        self._own.clear()
        self._coming = None
        self._in_use = None
        self._holder_bot = msg.UNNAMED_BOT
        self._feedback.rest()

    def _while_paused_locked(
        self, asking: _Holder, caller: ScreenCaller, action: bool
    ) -> str | None:
        if not self._paused:
            return None
        if not action or not self._taken_back_unsaid or self._holder != asking:
            return msg.paused_sentence(caller.person, caller.computer)
        self._taken_back_unsaid = False
        return msg.TAKEN_BACK_SENTENCE

    def _while_paused(self, asking: _Holder, caller: ScreenCaller, action: bool) -> str | None:
        with self._lock:
            return self._while_paused_locked(asking, caller, action)

    def _interrupted(self) -> bool:
        """Whether the person paused the screen after the running job was asked for."""
        with self._lock:
            return self._paused or self._pauses != self._job_pauses

    def _with_names(self, outcome: LocalJobOutcome, names: list[str]) -> LocalJobOutcome:
        """Names that an app shows go beside the sentence. The server keeps them from a bot that may
        not read the screen, and a person who paused keeps them too."""
        if outcome.result.get("reason") is None and not self._interrupted():
            outcome.result["names"] = names
        return outcome

    def _stop_if_interrupted(self) -> None:
        if self._interrupted():
            raise _ScreenStopped()

    def _stopped_by_the_person(self) -> bool:
        with self._lock:
            if not self._interrupted():
                return False
            self._taken_back_unsaid = False
            return True

    async def _taken_back(self, window: str, stop: asyncio.Event | None) -> bool:
        if self._stopped_by_the_person():
            return True
        if stop is not None:
            windows = await self._await_stop(self._screen.windows, stop)
        else:
            windows = await self._screen.windows()
        with self._lock:
            focused = self._follow_locked(windows)
            took = not self._paused and focused == window and not self._is_own_locked(window)
            if took:
                self._paused = True
                self._pauses += 1
            self._taken_back_unsaid = self._taken_back_unsaid and not self._paused
        if took:
            self._feedback.clear()
            self._announce()
        return self._interrupted()

    def _is_own_locked(self, window: str | None) -> bool:
        """Whether the bot, and not the person, brought this window to the front."""
        return self._own[-1:] == [window]

    def _make_own_locked(self, window: str) -> None:
        self._own = [*(own for own in self._own if own != window), window]

    def _follow_locked(self, windows: Sequence[ScreenWindow]) -> str | None:
        """The window in front, after finding out who brought it there."""
        focused = next((window.id for window in windows if window.in_front), None)
        self._there = frozenset(window.id for window in windows)
        # A dialog that closed gives the front back to the window that it came from.
        self._own = [window for window in self._own if window in self._there]
        coming = self._coming
        if coming is not None:
            came = [
                window.id
                for window in windows
                if window.id not in coming.others
                and ScreenLimits.identity(window.app_id) == coming.app
            ]
            waited = time.monotonic() - coming.since
            went_away = bool(self._own) and focused is not None and not self._is_own_locked(focused)
            if focused in came and waited <= COMING_SECONDS:
                self._make_own_locked(focused)
                self._coming = None
            elif went_away or waited > (FRONT_SECONDS if came else COMING_SECONDS):
                # From now on it is the person who brings it to the front.
                self._coming = None
        if not self._is_own_locked(focused):
            self._own.clear()
        return focused

    def _comes_next_locked(self, app_id: str | None, others: frozenset[str]) -> None:
        app = ScreenLimits.identity(app_id)
        self._coming = None if app is None else _Coming(app, others, time.monotonic())

    # -- running a job ------------------------------------------------------------

    async def _run(
        self,
        kind: str,
        raw: dict[str, object],
        asking: _Holder,
        bot: str,
        caller: ScreenCaller,
        action: bool,
    ) -> LocalJobOutcome:
        queued = kind == SCREEN_QUEUE

        def answer(sentence: str, code: str | None = None) -> LocalJobOutcome:
            return _unqueued(sentence, code) if queued else _refused(action, sentence, code)

        try:
            stopped = self._while_paused(asking, caller, action)
            if stopped is not None:
                return answer(stopped, REFUSAL_PAUSED)
            checked = self._checked(kind, raw, asking, bot, caller)
            if checked.refusal is not None or checked.work is None:
                return answer(checked.refusal or msg.INCOMPLETE_SENTENCE)
            if await self._screen.locked():
                return answer(msg.locked_sentence(caller.computer), REFUSAL_NEEDS_PERSON)
            self._stop_if_interrupted()
            if checked.app is not None:
                unanswered = await self._unanswered(asking, bot, caller, checked.app)
                if unanswered is not None:
                    return answer(unanswered.sentence, unanswered.code)
                # The answer can take a minute, and the computer can lock in that time.
                if await self._screen.locked():
                    return answer(msg.locked_sentence(caller.computer), REFUSAL_NEEDS_PERSON)
            if self._closing:
                raise _ClosedError()
            self._stop_if_interrupted()
            return await (checked.work() if action else self._read(checked.work))
        except _ClosedError:
            raise
        except _ScreenStopped:
            if self._closing:
                raise _ClosedError() from None
            if not action:
                paused = msg.paused_sentence(caller.person, caller.computer)
                return answer(paused, REFUSAL_PAUSED)
            self._stopped_by_the_person()
            return answer(msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
        except NotAmongError as refusal:
            return self._with_names(answer(str(refusal)), refusal.names)
        except ConnectorRefusedError as refusal:
            return answer(str(refusal))
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling() > 0:
                raise
            self._logger.warning("A screen job failed (%s).", "CancelledError")
            return _unqueued(msg.FAILED_SENTENCE) if queued else _error(msg.FAILED_SENTENCE)
        except Exception as error:  # noqa: BLE001 - screen boundary hides driver text
            self._logger.warning("A screen job failed (%s).", type(error).__name__)
            return _unqueued(msg.FAILED_SENTENCE) if queued else _error(msg.FAILED_SENTENCE)

    async def _read[Read](self, work: Callable[[], Awaitable[Read]]) -> Read:
        """Runs a job that only reads. Nothing it saw is sent after the person paused."""
        acting = _Acting(asyncio.Event(), asyncio.get_running_loop())
        with self._lock:
            self._acting = acting
        try:
            outcome = await self._await_stop(work, acting.stop)
        finally:
            with self._lock:
                if self._acting is acting:
                    self._acting = None
        self._stop_if_interrupted()
        return outcome

    def _checked(
        self,
        kind: str,
        raw: dict[str, object],
        asking: _Holder,
        bot: str,
        caller: ScreenCaller,
    ) -> _Checked:
        try:
            if kind == SCREEN_WINDOWS:
                return _Checked(work=self._windows)
            if kind == SCREEN_LOOK:
                return self._look(_parse_look(raw))
            if kind == SCREEN_TREE:
                return self._tree(_parse_look(raw))
            if kind == SCREEN_CLICK:
                return self._click(_parse_click(raw))
            if kind == SCREEN_TYPE:
                return self._type(_parse_type(raw))
            if kind == SCREEN_KEY:
                return self._key(_parse_key(raw), False)
            if kind == SCREEN_REPEAT:
                return self._key(_parse_key(raw), True)
            if kind == SCREEN_SCROLL:
                return self._scroll(_parse_scroll(raw))
            if kind == SCREEN_QUEUE:
                parsed = _parse_queue(raw)
                return self._queue(parsed)
            if kind == SCREEN_OPEN:
                return self._open(_parse_open(raw), asking, bot, caller)
            if kind == SCREEN_NOTIFICATIONS:
                return _Checked(work=self._notifications)
            if kind == SCREEN_SHOW:
                return self._show(_parse_show(raw))
            if kind == SCREEN_CLIPBOARD_READ:
                return self._clipboard_read()
            if kind == SCREEN_CLIPBOARD_WRITE:
                return self._clipboard_write(_parse_clipboard_write(raw))
        except _ShapeError as error:
            self._logger.warning(
                "A screen job's request could not be read (%s).", type(error).__name__
            )
            return _Checked(refusal=msg.INCOMPLETE_SENTENCE)
        except MarkRefusedError as refused:
            return _Checked(refusal=str(refused))
        return _Checked(
            refusal=f"This connector does not do {kind} jobs. Update the connector on this computer."
        )

    # -- windows, look, tree, notifications --------------------------------------

    async def _windows(self) -> LocalJobOutcome:
        windows = await self._screen.windows()
        with self._lock:
            self._follow_locked(windows)
            self._listed_windows.clear()
            for window in windows:
                if window is not None and _is_id(window.id):
                    self._listed_windows[window.id] = window
            for gone in [
                key for key in (*self._pictures, *self._typed) if key not in self._listed_windows
            ]:
                self._pictures.pop(gone, None)
                self._typed.pop(gone, None)
            shown_windows = [
                self._describe_window(window) for window in self._listed_windows.values()
            ]
            shown_windows.sort(key=lambda item: item.get("usable") is False)
            return _ok({"windows": shown_windows})

    def _describe_window(self, window: ScreenWindow) -> dict[str, Any]:
        usable = self._limit(window) is ScreenAppLimit.NONE
        item: dict[str, Any] = {
            "id": window.id,
            "app": window.app,
            "title": window.title if usable else None,
        }
        if self._limits.platform == "android":
            item["usable"] = usable
            if usable and window.is_home:
                item["isHome"] = True
        return item

    async def _notifications(self) -> LocalJobOutcome:
        showing = await self._screen.notifications()

        def kept_out(item: ScreenNotification) -> bool:
            return (
                self._limit(ScreenWindow("", item.app, None, item.app_id))
                is not ScreenAppLimit.NONE
            )

        return _ok(shape_notifications(showing, kept_out))

    def _tree(self, job: _LookJob) -> _Checked:
        if job.tree_only is not True or job.window is None:
            return _Checked(refusal=msg.INCOMPLETE_SENTENCE)
        if job.find is not None and (
            job.find.isspace()
            or len(job.find) > MAX_TREE_SEARCH_CHARACTERS
            or any(_is_control(character) for character in job.find)
        ):
            return _Checked(refusal=msg.INCOMPLETE_SENTENCE)
        refusal = self._window_refusal(job.window)
        if refusal is not None:
            return _Checked(refusal=refusal)
        return _Checked(work=lambda: self._read_tree(job.window or "", job.find))

    async def _read_tree(self, window: str, find: str | None) -> LocalJobOutcome:
        with self._lock:
            self._pictures.pop(window, None)
        self._point(window, feedback.READ)
        tree = await self._screen.read_tree(window)
        if tree is None or not tree.strip():
            return _error(msg.NO_TREE_SENTENCE, REFUSAL_NO_TREE)
        found = None if find is None else self._found(tree, find)
        if find is not None and not found and _is_cut(tree):
            try:
                tree = await self._screen.read_whole_tree(window) or tree
            except (DriverFailedError, TimeoutError):
                # The first reading still says that nothing was found in a window that was cut.
                self._logger.info("The whole window could not be read.")
            found = self._found(tree, find)
        return _ok(
            {"tree": self._cut(tree) if found is None else found, "truncated": _is_cut(tree)}
        )

    def _found(self, tree: str, find: str) -> str:
        return "\n".join(
            line
            for line in (self._cut(tree) or "").split("\n")
            if find.casefold() in line.casefold() and line not in NOT_OF_THE_WINDOW
        )

    def _look(self, job: _LookJob) -> _Checked:
        if job.tree_only is not False or job.find is not None:
            return _Checked(refusal=msg.INCOMPLETE_SENTENCE)
        ask = self._picture_ask(job)
        if job.window is not None:
            refusal = self._window_refusal(job.window)
            if refusal is not None:
                return _Checked(refusal=refusal)
        return _Checked(work=lambda: self._look_work(job.window, ask))

    @staticmethod
    def _picture_ask(job: _LookJob) -> ScreenPictureAsk:
        side = max(MIN_PICTURE_SIDE, min(MAX_PICTURE_SIDE, job.side or MAX_PICTURE_SIDE))
        quality = job.quality if job.quality is not None and 1 <= job.quality <= 100 else None
        return ScreenPictureAsk(side, quality)

    async def _kept_out_of_the_picture(self) -> str | None:
        windows = await self._screen.windows()
        for window in windows:
            if window is not None and self._limit(window) in (
                ScreenAppLimit.SECRETS,
                ScreenAppLimit.MONEY,
            ):
                return msg.whole_screen_sentence(self._name_of(window))
        return None

    async def _look_work(self, window: str | None, ask: ScreenPictureAsk) -> LocalJobOutcome:
        if window is None:
            kept = await self._kept_out_of_the_picture()
            if kept is not None:
                return _error(kept)
            self._stop_if_interrupted()
            await self._point_at_the_screen(feedback.READ_SCREEN)
        else:
            self._point(window, feedback.READ)
        capture = await self._capture(window, ask)
        if not self._can_be_sent(capture, ask):
            return _error(msg.BAD_PICTURE_SENTENCE)
        if window is None:
            return _ok(
                {"width": capture.width, "height": capture.height, "tree": None},
                capture.picture,
            )
        with self._lock:
            self._pictures[window] = ScreenSize(capture.width, capture.height)
        return _ok(
            {
                "width": capture.width,
                "height": capture.height,
                "tree": self._cut(capture.tree),
            },
            capture.picture,
        )

    # -- what the person sees -----------------------------------------------------

    def _point(self, window: str, deed: feedback.Deed) -> None:
        """Shows the bot's pointer where the bot acts. It never holds up the step."""
        with self._lock:
            bot, picture = self._holder_bot, self._pictures.get(window)
        place, name = None, None
        if deed.target is not None:
            place, name = self._screen.place(window, deed.target, picture)
        self._feedback.point(
            window,
            bot,
            deed,
            place=place,
            name=name,
            seen=self._screen.bounds(window),
            app=self._app_of(window),
            covered=lambda at: self._screen.covered(window, at),
        )

    async def _point_at_the_screen(self, deed: feedback.Deed) -> None:
        if not self._feedback.shows:
            return
        with suppress(DriverFailedError, TimeoutError):
            size = await self._screen.size()
            with self._lock:
                bot, paused = self._holder_bot, self._paused
            if paused:
                return
            self._feedback.point(
                None,
                bot,
                deed,
                place=None,
                name=None,
                seen=Box(0, 0, size.width, size.height),
                app="",
                covered=lambda _: False,
            )

    async def _capture(self, window: str | None, ask: ScreenPictureAsk) -> ScreenCapture:
        if window is not None:
            with self._lock:
                # The driver goes by its newest picture, also when the bot never gets that one.
                self._pictures.pop(window, None)
        async with self._out_of(window):
            return await self._screen.capture(window, ask)

    def _out_of(self, window: str | None) -> AbstractAsyncContextManager[None]:
        """Keeps what a bot drew out of a picture that can hold more than the window."""
        if window is None or self._limits.platform == "linux":
            return self._feedback.away()
        return nullcontext()

    def _show(self, job: _ShowJob) -> _Checked:
        if job.window is None:
            return _Checked(refusal=msg.INCOMPLETE_SENTENCE)
        window = job.window
        refusal = self._window_refusal(window)
        for mark in job.marks:
            refusal = refusal or self._target_refusal(
                window, mark.element, mark.x, mark.y, required=True
            )
            if mark.to_x is not None:
                refusal = refusal or self._target_refusal(
                    window, None, mark.to_x, mark.to_y, required=True
                )
        if refusal is not None:
            return _Checked(refusal=refusal)
        return _Checked(work=lambda: self._show_work(window, job))

    async def _show_work(self, window: str, job: _ShowJob) -> LocalJobOutcome:
        if not job.marks:
            self._feedback.unmark()
            return _ok(_action_result(True))
        if not await self._feedback.can_mark():
            return _not_done(msg.NO_MARKS_SENTENCE)
        # The person can lock the computer or close the window while the drawing program starts.
        listed = self._listed(window)
        refusal = await self._unmarkable(listed)
        if refusal is None:
            seen = self._screen.bounds(window)
            await self._screen.find_again(window)
            # Reading takes a moment, in which the same can happen.
            refusal = await self._unmarkable(listed)
            if refusal is None and self._screen.bounds(window) != seen:
                refusal = _not_done(msg.MARK_NOT_THERE_SENTENCE)
        if self._closing:
            raise _ClosedError()
        self._stop_if_interrupted()
        if refusal is not None:
            return refusal
        drawn: list[Drawn] = []
        for mark in job.marks:
            there = self._drawn(window, mark)
            if there is None:
                return _not_done(msg.MARK_NOT_THERE_SENTENCE)
            if mark.element is None and self._screen.holds_secret(window, _goes_around(there)):
                return _not_done(msg.MARK_PASSWORD_SENTENCE)
            if self._screen.covered(window, there.area.middle):
                return _not_done(msg.MARK_COVERED_SENTENCE)
            drawn.append(there)
        # The person can pause from another thread, and that has taken away what was there.
        self._stop_if_interrupted()
        self._feedback.mark(window, drawn, job.seconds)
        if self._watching_marks is None or self._watching_marks.done():
            self._watching_marks = asyncio.create_task(self._watch_marks())
        return _ok(_action_result(True))

    async def _unmarkable(self, listed: ScreenWindow | None) -> LocalJobOutcome | None:
        if listed is None or not await self._is_still(listed):
            return _not_done(msg.MARK_NOT_THERE_SENTENCE)
        if await self._screen.locked():
            return _not_done(msg.SCREEN_LOCKED_REPEAT_SENTENCE, REFUSAL_NEEDS_PERSON)
        return None

    def _drawn(self, window: str, mark: Mark) -> Drawn | None:
        with self._lock:
            picture = self._pictures.get(window)
        seen = self._screen.bounds(window)
        place, _ = self._screen.place(window, ScreenTarget(mark.element, mark.x, mark.y), picture)
        # An element can be scrolled out of its window, and the mark would lie on something else.
        if place is None or seen is None or not seen.holds(place.middle):
            return None
        if mark.to_x is not None:
            other = ScreenTarget(None, mark.to_x, mark.to_y)
            corner, _ = self._screen.place(window, other, picture)
            if corner is None:
                return None
            left, right = sorted((place.x, corner.x))
            top, bottom = sorted((place.y, corner.y))
            place = Box(left, top, right - left, bottom - top)
        return Drawn(
            mark.shape, place, mark.text, mark.element is not None or mark.to_x is not None
        )

    async def _watch_marks(self) -> None:
        """Marks belong to a window. They go when it moves, closes or goes behind another one, and
        when the computer locks."""
        began = None
        while (marked := self._feedback.marked) is not None:
            window, drawn = marked
            try:
                if began is None or began[0] is not drawn:
                    began = drawn, self._screen.bounds(window)
                await asyncio.sleep(MARKS_WATCH_SECONDS)
                await self._screen.windows()
                gone = (
                    self._screen.bounds(window) != began[1]
                    or any(self._screen.covered(window, mark.area.middle) for mark in drawn)
                    or await self._screen.locked()
                )
            except (DriverFailedError, ConnectorRefusedError, TimeoutError):
                gone = True
            now = self._feedback.marked
            if gone and now is not None and now[1] is drawn:
                self._feedback.unmark()

    def _with_frame(
        self,
        kind: str,
        raw: dict[str, object],
        asking: _Holder,
        outcome: LocalJobOutcome,
        entered: int,
    ) -> LocalJobOutcome:
        """Adds the picture for the person's conversation to a step that did something."""
        window = raw.get("window")
        result = outcome.result
        if (
            raw.get("frame") is not True
            or kind not in _FRAMED_KINDS
            or outcome.is_error
            or result.get("done") is False
            or result.get("stop") == QUEUE_REFUSED
            or not isinstance(window, str)
        ):
            # A look at the whole screen has none: it can show any window, also a password in it.
            return outcome
        listed = self._listed(window)
        if listed is None:
            return outcome

        async def frame() -> bytes | None:
            with self._lock:
                # The screen belongs to a step that came meanwhile, also when that one is over.
                if self._entered != entered or self._closing:
                    return None
                task = asyncio.create_task(self._frame(listed, asking))
                self._framing = task
            try:
                await asyncio.wait({task})
            except asyncio.CancelledError:
                task.cancel()
                raise
            return None if task.cancelled() else task.result()

        return replace(outcome, frame=frame)

    async def _frame(self, listed: ScreenWindow, asking: _Holder) -> bytes | None:
        window = listed.id
        try:
            async with asyncio.timeout(FRAME_LIMIT_SECONDS + self._frame_every):
                since = time.monotonic() - self._framed_at
                await asyncio.sleep(max(FRAME_WAIT_SECONDS, self._frame_every - since))
                seen = await self._picturable(listed, asking)
                if seen is None:
                    return None
                async with self._out_of(window):
                    picture = await self._screen.glance(window)
                # The screen can change while the picture is taken, so it is checked again.
                if picture is None or await self._picturable(listed, asking) != seen:
                    return None
                painted = await asyncio.to_thread(self._feedback.paint, window, picture, seen)
                if not self._may_picture(asking):
                    return None
                self._framed_at = time.monotonic()
                return painted
        except Exception as error:  # noqa: BLE001 - the step is over, and its answer is sent
            self._logger.info("No picture for the conversation (%s).", type(error).__name__)
            return None

    async def _picturable(self, listed: ScreenWindow, asking: _Holder) -> Box | None:
        """Where the window is, while a picture of it may go to the conversation."""
        if not self._may_picture(asking) or await self._screen.locked():
            return None
        if not await self._is_still(listed):
            return None
        # On Linux the picture is a part of the screen, with whatever is over the window.
        if self._limits.platform == "linux" and self._screen.overlapped(listed.id):
            return None
        return self._screen.bounds(listed.id)

    async def _is_still(self, listed: ScreenWindow) -> bool:
        """Whether a new list has this window, of the same app, and the app may be used."""
        now = next((w for w in await self._screen.windows() if w.id == listed.id), None)
        return now is not None and now.app_id == listed.app_id and self._app_refusal(now) is None

    def _may_picture(self, asking: _Holder) -> bool:
        with self._lock:
            return not self._closing and not self._paused and self._holder == asking

    # -- actions ------------------------------------------------------------------

    def _click(self, job: _ClickJob) -> _Checked:
        if job.window is None:
            return _Checked(refusal=msg.INCOMPLETE_SENTENCE)
        refusal = self._window_refusal(job.window) or self._target_refusal(
            job.window, job.element, job.x, job.y, required=True
        )
        if refusal is not None:
            return _Checked(refusal=refusal)
        button = {
            "left": ScreenButton.LEFT,
            "right": ScreenButton.RIGHT,
            "middle": ScreenButton.MIDDLE,
        }.get(job.button or "")
        if button is None:
            return _Checked(refusal="The button is left, right or middle.")
        target = ScreenTarget(job.element, job.x, job.y)
        window = job.window
        listed = self._listed(window)
        twice = job.twice

        async def work() -> LocalJobOutcome:
            return await self._act(
                window,
                [lambda foreground: self._screen.click(window, target, button, twice, foreground)],
                deed=feedback.click(target, button, twice),
            )

        return _Checked(work=work, app=listed)

    def _click_holding(self, window: str, step: _QueueStepSpec, element: str | None) -> _Checked:
        keys = step.keys or []
        if not keys or len(set(keys)) != len(keys) or not HELD_KEYS.issuperset(keys):
            return _Checked(refusal=msg.HELD_KEYS_SENTENCE)
        refusal = self._window_refusal(window) or self._target_refusal(
            window, element, step.x, step.y, required=True
        )
        if refusal is not None:
            return _Checked(refusal=refusal)
        target = ScreenTarget(element, step.x, step.y)
        return _Checked(
            work=lambda: self._act(
                window,
                [lambda foreground: self._screen.click_holding(window, target, keys, foreground)],
                deed=feedback.click(target),
            ),
            app=self._listed(window),
        )

    def _menu(self, window: str, path: list[str]) -> _Checked:
        if not MIN_MENU_NAMES <= len(path) <= MAX_MENU_NAMES or any(
            not name.strip()
            or len(name) > MAX_WATCH_CHARACTERS
            or any(_is_control(character) for character in name)
            for name in path
        ):
            return _Checked(refusal=msg.MENU_PATH_SENTENCE)
        if self.choices.refuse_keys and self._limits.refuses_menu(path):
            return _Checked(refusal=msg.REFUSED_MENU_SENTENCE)
        refusal = self._window_refusal(window)
        if refusal is not None:
            return _Checked(refusal=refusal)
        return _Checked(
            work=lambda: self._act(
                window,
                [lambda foreground: self._screen.choose_menu(window, path, foreground)],
                deed=feedback.choose(path),
                lands_where_may_not=lambda: self._secure_refusal(window),
            ),
            app=self._listed(window),
        )

    async def _secure_refusal(self, window: str) -> str | None:
        """A menu can paste or fill in, so it waits while a password field can have the keyboard."""
        field = await self._screen.field(window, None)
        if field not in (ScreenField.SECURE, ScreenField.MAY_BE_SECURE):
            return None
        on_windows = self._limits.platform == "windows"
        return msg.WINDOWS_SECURE_MENU_SENTENCE if on_windows else msg.SECURE_MENU_SENTENCE

    def _type(self, job: _TypeJob) -> _Checked:
        if job.window is None:
            return _Checked(refusal=msg.INCOMPLETE_SENTENCE)
        refusal = (
            self._window_refusal(job.window)
            or self._element_refusal(job.element)
            or self._text_refusal(job.text)
            or self._shape_refusal(job.window, job.text or "")
        )
        if refusal is not None:
            return _Checked(refusal=refusal)
        window = job.window
        element = job.element
        text = job.text or ""
        listed = self._listed(window)
        steps: list[Callable[[bool], Awaitable[ScreenAct]]] = [
            self._type_step(window, element, chunk, more=number > 0)
            for number, chunk in enumerate(_chunks(text))
        ]

        async def choose(_: bool) -> ScreenAct:
            came = await self._screen.set_value(window, element or "", text)
            if came is ScreenAct.DONE:
                self._remember(window, text)
            return came

        async def work() -> LocalJobOutcome:
            chooses = element is not None and self._screen.takes_value(window, element)
            return await self._act(
                window,
                [choose] if chooses else steps,
                deed=feedback.set_value(element) if chooses else feedback.type_into(element),
                lands_where_may_not=lambda: self._field_refusal(window, element),
                partly=None if chooses else PARTLY_TYPED_SENTENCE,
            )

        return _Checked(work=work, app=listed)

    def _type_step(
        self, window: str, element: str | None, chunk: str, *, more: bool
    ) -> Callable[[bool], Awaitable[ScreenAct]]:
        async def run(foreground: bool) -> ScreenAct:
            try:
                came = await self._screen.type_text(window, element, chunk, foreground, more=more)
            except TextLeftError as error:
                self._remember(window, error.text)
                raise
            if came is ScreenAct.DONE:
                self._remember(window, chunk)
            return came

        return run

    async def _press_and_remember(
        self, window: str, keys: list[str], foreground: bool
    ) -> ScreenAct:
        came = await self._screen.key(window, keys, foreground)
        if came is ScreenAct.DONE:
            character = ScreenLimits.typed(keys)
            if character is not None:
                self._remember(window, character)
        return came

    async def _field_refusal(self, window: str, element: str | None) -> str | None:
        field = await self._screen.field(window, element)
        if field is ScreenField.OPEN:
            return None
        if field is ScreenField.SECURE:
            return msg.SECURE_FIELD_SENTENCE
        return msg.UNKNOWN_FIELD_SENTENCE

    def _key(self, job: _KeyJob, repeating: bool) -> _Checked:
        if (
            job.window is None
            or job.keys is None
            or repeating != (job.repeat is not None)
            or (
                repeating
                and (
                    job.repeat is None
                    or job.repeat < 2
                    or job.repeat > MAX_NAVIGATION_PRESSES
                    or not can_repeat(job.keys)
                )
            )
        ):
            return _Checked(refusal=msg.INCOMPLETE_SENTENCE)
        keys = job.keys
        window = job.window
        leaves = self._limits.leaves(keys)
        if leaves and window == "":
            window_refusal = None
        elif leaves:
            window_refusal = self._listed_refusal(window)
        else:
            window_refusal = self._window_refusal(window)
        refusal = (
            window_refusal or self._keys_refusal(keys) or self._combination_refusal(window, keys)
        )
        if refusal is not None:
            return _Checked(refusal=refusal)
        key_list = list(keys)
        needs_yes = self._whole_screen() if leaves else self._listed(window)
        press: Callable[[bool], Awaitable[ScreenAct]] = lambda foreground: self._press_and_remember(
            window, key_list, foreground
        )
        count = job.repeat if job.repeat is not None else 1
        steps: list[Callable[[bool], Awaitable[ScreenAct]]] = [press for _ in range(count)]
        lands: Callable[[], Awaitable[str | None]] | None
        if repeating:
            lands = self._navigation_refusal
        elif ScreenLimits.would_type(keys):
            lands = lambda: self._field_refusal(window, None)
        else:
            lands = None

        async def work() -> LocalJobOutcome:
            return await self._act(
                window,
                steps,
                deed=feedback.press(keys),
                lands_where_may_not=lands,
            )

        return _Checked(work=work, app=needs_yes)

    async def _navigation_refusal(self) -> str | None:
        if await self._screen.locked():
            return msg.SCREEN_LOCKED_REPEAT_SENTENCE
        return None

    def _scroll(self, job: _ScrollJob) -> _Checked:
        if job.window is None:
            return _Checked(refusal=msg.INCOMPLETE_SENTENCE)
        refusal = self._window_refusal(job.window) or self._target_refusal(
            job.window, job.element, job.x, job.y, required=False
        )
        if refusal is not None:
            return _Checked(refusal=refusal)
        direction = {
            "up": ScreenDirection.UP,
            "down": ScreenDirection.DOWN,
            "left": ScreenDirection.LEFT,
            "right": ScreenDirection.RIGHT,
        }.get(job.direction or "")
        if direction is None:
            return _Checked(refusal=msg.DIRECTION_SENTENCE)
        if job.amount < 1 or job.amount > MAX_SCROLL_CLICKS:
            return _Checked(refusal=f"Scroll by 1 to {MAX_SCROLL_CLICKS}.")
        target = ScreenTarget(job.element, job.x, job.y)
        window = job.window
        amount = job.amount
        listed = self._listed(window)

        async def work() -> LocalJobOutcome:
            return await self._act(
                window,
                [
                    lambda foreground: self._screen.scroll(
                        window, target, direction, amount, foreground
                    )
                ],
                deed=feedback.scroll(direction, target),
            )

        return _Checked(work=work, app=listed)

    def _open(self, job: _OpenJob, asking: _Holder, bot: str, caller: ScreenCaller) -> _Checked:
        refusal, link = self._opening_refusal(job.app, job.link)
        if refusal is not None:
            return _Checked(refusal=refusal)
        app_name = job.app.strip() if job.app is not None else None

        async def work() -> LocalJobOutcome:
            if self._stopped_by_the_person():
                return _not_done(msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
            app = await self._screen.opener(app_name, link)
            app_refusal = self._app_refusal(app)
            if app_refusal is not None:
                return _not_done(app_refusal)
            unanswered = await self._unanswered(asking, bot, caller, app)
            if unanswered is not None:
                return _not_done(unanswered.sentence, unanswered.code)
            if self._stopped_by_the_person():
                return _not_done(msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
            await self._point_at_the_screen(feedback.open_app(self._name_of(app)))
            others: frozenset[str] | None = None
            with suppress(DriverFailedError, TimeoutError):
                before = await self._screen.focused()
                others = frozenset() if before is None else frozenset({before})
            if self._stopped_by_the_person():
                return _not_done(msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
            if await self._screen.open(app, link) is ScreenAct.DONE:
                if others is not None:
                    with self._lock:
                        self._comes_next_locked(app.app_id, others)
                return _ok(
                    {
                        "done": True,
                        "note": msg.opened_sentence(self._name_of(app)),
                    }
                )
            return _not_done(msg.background_sentence(self._name_of(app)))

        return _Checked(work=work)

    # -- clipboard ----------------------------------------------------------------

    def _clipboard_read(self) -> _Checked:
        if self._limits.platform == "android":
            return _Checked(refusal=msg.PHONE_CLIPBOARD_SENTENCE)

        async def work() -> LocalJobOutcome:
            text = await self._screen.read_clipboard()
            if not text:
                return _error(msg.EMPTY_CLIPBOARD_SENTENCE)
            if looks_secret(text):
                return _error(msg.CLIPBOARD_DISALLOWED_SENTENCE)
            cut = len(text) > MAX_CLIPBOARD_CHARACTERS
            kept = _cut_at_character(text, MAX_CLIPBOARD_CHARACTERS) if cut else text
            return _ok({"text": kept, "truncated": cut})

        return _Checked(work=work, app=self._whole_screen())

    def _clipboard_write(self, job: _ClipboardWriteJob) -> _Checked:
        text = job.text
        if text is None or not 1 <= len(text) <= MAX_CLIPBOARD_CHARACTERS:
            return _Checked(
                refusal=(
                    f"The text for the clipboard is 1 to {MAX_CLIPBOARD_CHARACTERS} "
                    "characters long."
                )
            )
        if any(_is_control(character) and character not in "\n\r\t" for character in text):
            return _Checked(
                refusal=(
                    "The text for the clipboard cannot hold control characters other than "
                    "new lines and tabs."
                )
            )
        if looks_secret(text):
            return _Checked(refusal=msg.CLIPBOARD_DISALLOWED_SENTENCE)
        if self.choices.refuse_text and ScreenLimits.refuses_text(text):
            return _Checked(refusal=msg.REFUSED_TEXT_SENTENCE)

        async def work() -> LocalJobOutcome:
            if self._stopped_by_the_person():
                return _not_done(msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
            await self._screen.write_clipboard(text)
            return _ok({"done": True, "note": msg.CLIPBOARD_WRITTEN_SENTENCE})

        return _Checked(work=work, app=self._whole_screen())

    # -- queue --------------------------------------------------------------------

    def _queue(self, job: _QueueJob | None) -> _Checked:
        if (
            job is None
            or not 1 <= len(job.steps) <= MAX_QUEUE_STEPS
            or any(not _well_formed(step) for step in job.steps)
        ):
            return _Checked(refusal=msg.INCOMPLETE_SENTENCE)
        if job.window is None:
            return _Checked(refusal=msg.INCOMPLETE_SENTENCE)
        refusal = self._window_refusal(job.window)
        if refusal is not None:
            return _Checked(refusal=refusal)
        if any(_uses_a_point(step) for step in job.steps) and any(
            _watches(step) for step in job.steps
        ):
            return _Checked(refusal=msg.QUEUE_MIX_SENTENCE)
        return _Checked(work=lambda: self._run_queue(job), app=self._listed(job.window))

    async def _run_queue(self, job: _QueueJob) -> LocalJobOutcome:
        # The wait for the person's answer and for the job before this one is a part of this time.
        self._queue_ends = self._job_began + self._max_queue_time
        ran = 0
        window = job.window or ""
        for step in job.steps:
            if self._closing:
                raise _ClosedError()
            if self._queue_time_left() <= 0:
                return await self._ended(
                    job, ran, _QueueEnd(QUEUE_TIMEOUT, msg.QUEUE_TIME_SENTENCE)
                )
            if ran > 0 and await self._locked_safe():
                return await self._ended(
                    job,
                    ran,
                    _QueueEnd(QUEUE_REFUSED, msg.LOCKED_QUEUE_SENTENCE, REFUSAL_NEEDS_PERSON),
                )
            ended = await self._step(window, step, ran + 1)
            if ended is not None:
                came = await self._ended(job, ran, ended)
                return came if ended.names is None else self._with_names(came, ended.names)
            ran += 1
        return await self._ended(job, ran, _QueueEnd(QUEUE_DONE))

    async def _step(
        self,
        window: str,
        step: _QueueStepSpec,
        number: int,
    ) -> _QueueEnd | None:
        try:
            found: dict[str, str] = {}
            if _watches(step):
                watched = await self._watch(window, step, number, found)
                if watched is not None:
                    return watched
            inner = self._inner(window, step, found)
            if inner.refusal is not None or inner.work is None:
                return _QueueEnd(QUEUE_REFUSED, inner.refusal or msg.INCOMPLETE_SENTENCE)
            return self._failure(await inner.work())
        except _ClosedError:
            raise
        except _ScreenStopped:
            self._stopped_by_the_person()
            return _QueueEnd(QUEUE_REFUSED, msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
        except NotAmongError as refusal:
            return _QueueEnd(QUEUE_REFUSED, str(refusal), names=refusal.names)
        except ConnectorRefusedError as refusal:
            return _QueueEnd(QUEUE_REFUSED, str(refusal))
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling() > 0:
                raise
            self._logger.warning("A step of a screen queue failed (%s).", "CancelledError")
            return _QueueEnd(QUEUE_REFUSED, msg.FAILED_SENTENCE)
        except Exception as error:  # noqa: BLE001 - screen boundary hides driver text
            self._logger.warning("A step of a screen queue failed (%s).", type(error).__name__)
            return _QueueEnd(QUEUE_REFUSED, msg.FAILED_SENTENCE)

    def _queue_time_left(self) -> float:
        return self._queue_ends - time.monotonic()

    async def _locked_safe(self) -> bool:
        try:
            return await self._screen.locked()
        except Exception as error:  # noqa: BLE001 - screen boundary hides driver text
            self._logger.warning(
                "The lock could not be read between steps (%s).", type(error).__name__
            )
            return True

    async def _watch(
        self,
        window: str,
        step: _QueueStepSpec,
        number: int,
        found: dict[str, str],
    ) -> _QueueEnd | None:
        wait = max(0, min(step.wait_ms or 0, MAX_QUEUE_WAIT_MS))
        began = time.monotonic()
        names = _named_by_text(step)
        while True:
            if self._stopped_by_the_person():
                return _QueueEnd(QUEUE_REFUSED, msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
            with self._lock:
                self._pictures.pop(window, None)
            tree = ScreenTreeText.read(await self._read(partial(self._screen.read_tree, window)))
            shown_now = (step.see is None or tree.shows(step.see)) and (
                step.gone is None or not tree.shows(step.gone)
            )
            found.clear()
            unclear: str | None = None
            for name in names if shown_now else []:
                element, many = tree.element(name)
                if many:
                    unclear = name
                if element is None:
                    shown_now = False
                    break
                found[name] = element
            if shown_now:
                # The step itself finds out first whether the person is in the window.
                return None
            if await self._taken_back(window, None):
                return _QueueEnd(QUEUE_REFUSED, msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
            if unclear is not None:
                return _QueueEnd(
                    QUEUE_AMBIGUOUS,
                    f'Step {number}: more than one element of the window fits "{unclear}".',
                )
            if time.monotonic() - began >= wait / 1000.0 or self._queue_time_left() <= 0:
                return _QueueEnd(
                    QUEUE_TIMEOUT,
                    f"Step {number} waited {wait} ms and the window did not show what it "
                    "watches for.",
                )
            await self._sleep(self._watch_every)
        return None

    def _inner(self, window: str, step: _QueueStepSpec, found: dict[str, str]) -> _Checked:
        element = step.element if step.on is None else found.get(step.on)
        do = step.do
        if do == QUEUE_CLICK:
            return self._click(
                _ClickJob(
                    run=None,
                    conversation=None,
                    bot=None,
                    window=window,
                    element=element,
                    x=step.x,
                    y=step.y,
                    button=step.button or "left",
                    twice=step.twice,
                )
            )
        if do == QUEUE_TYPE:
            return self._type(
                _TypeJob(
                    run=None,
                    conversation=None,
                    bot=None,
                    window=window,
                    text=step.text or "",
                    element=element,
                )
            )
        if do == QUEUE_KEY:
            return self._key(
                _KeyJob(
                    run=None,
                    conversation=None,
                    bot=None,
                    window=window,
                    keys=step.keys or [],
                    repeat=None,
                ),
                False,
            )
        if do == QUEUE_SCROLL:
            return self._scroll(
                _ScrollJob(
                    run=None,
                    conversation=None,
                    bot=None,
                    window=window,
                    direction=step.direction or "",
                    amount=step.amount or 0,
                    element=element,
                    x=step.x,
                    y=step.y,
                )
            )
        if do == QUEUE_CLICK_HOLDING:
            return self._click_holding(window, step, element)
        if do == QUEUE_MENU:
            return self._menu(window, step.path or [])
        if do == QUEUE_TOUCH:
            return self._touch(window, step.strokes or (), found)
        return self._idle(window, step.ms or 0)

    def _idle(self, window: str, milliseconds: int) -> _Checked:
        if milliseconds < 1 or milliseconds > MAX_QUEUE_WAIT_MS:
            return _Checked(refusal=f"A wait is 1 to {MAX_QUEUE_WAIT_MS} milliseconds.")

        async def wait_step(foreground: bool) -> ScreenAct:
            del foreground
            await self._sleep(min(milliseconds / 1000.0, self._queue_time_left()))
            return ScreenAct.DONE

        async def work() -> LocalJobOutcome:
            return await self._act(window, [wait_step])

        return _Checked(work=work)

    def _touch(
        self,
        window: str,
        strokes: Sequence[_StrokeSpec],
        found: dict[str, str],
    ) -> _Checked:
        if len(strokes) < 1 or len(strokes) > MAX_STROKES:
            return _Checked(refusal=msg.TOUCH_SENTENCE)
        fingers: list[ScreenStroke] = []
        for stroke in strokes:
            if (
                len(stroke.points) < 1
                or len(stroke.points) > MAX_STROKE_POINTS
                or stroke.ms < 1
                or stroke.start_ms < 0
                or stroke.hold_ms < 0
                or stroke.ms + stroke.start_ms + stroke.hold_ms > MAX_TOUCH_MS
                or (stroke.hold_ms > 0 and len(strokes) > 1)
            ):
                return _Checked(refusal=msg.TOUCH_SENTENCE)
            places: list[ScreenTouchPoint] = []
            for point in stroke.points:
                if not _share(point.dx) or not _share(point.dy):
                    return _Checked(refusal=msg.TOUCH_SENTENCE)
                element = point.element if point.on is None else found.get(point.on)
                refusal = self._target_refusal(window, element, point.x, point.y, required=False)
                if refusal is not None:
                    return _Checked(refusal=refusal)
                places.append(
                    ScreenTouchPoint(ScreenTarget(element, point.x, point.y), point.dx, point.dy)
                )
            fingers.append(ScreenStroke(tuple(places), stroke.ms, stroke.start_ms, stroke.hold_ms))
        listed = self._listed(window)

        async def work() -> LocalJobOutcome:
            return await self._act(
                window,
                [lambda foreground: self._screen.touch(window, fingers, foreground)],
                deed=feedback.drag(fingers[0].points[0].target, len(fingers[0].points) > 1),
            )

        return _Checked(work=work, app=listed)

    async def _ended(self, job: _QueueJob, ran: int, end: _QueueEnd) -> LocalJobOutcome:
        window = job.window or ""
        if not job.read or end.reason in (REFUSAL_PAUSED, REFUSAL_NEEDS_PERSON):
            return _ok(_queue_result(ran, end.stop, end.note, end.reason))
        if end.reason is None and ran > 0 and await self._locked_safe():
            return _ok(_queue_result(ran, end.stop, end.note, end.reason))
        # A person who paused meanwhile keeps the screen to themselves. What ran is still said.
        paused = _queue_result(ran, QUEUE_REFUSED, msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
        try:
            if ran > 0 and job.settle_ms is not None and job.settle_ms > 0:
                await self._read(partial(self._sleep, min(job.settle_ms, MAX_SETTLE_MS) / 1000.0))
            self._stop_if_interrupted()
            if job.picture:
                ask = ScreenPictureAsk(
                    max(
                        MIN_PICTURE_SIDE,
                        min(MAX_PICTURE_SIDE, job.side or MAX_PICTURE_SIDE),
                    ),
                    job.quality if job.quality is not None and 1 <= job.quality <= 100 else None,
                )
                capture = await self._read(partial(self._capture, window, ask))
                if self._can_be_sent(capture, ask):
                    with self._lock:
                        self._pictures[window] = ScreenSize(capture.width, capture.height)
                    return _ok(
                        _queue_result(
                            ran,
                            end.stop,
                            end.note,
                            end.reason,
                            tree=self._cut(capture.tree),
                            width=capture.width,
                            height=capture.height,
                        ),
                        capture.picture,
                    )
                return _ok(
                    _queue_result(
                        ran,
                        end.stop,
                        end.note or msg.BAD_PICTURE_SENTENCE,
                        end.reason,
                    )
                )
            with self._lock:
                self._pictures.pop(window, None)
            tree = await self._read(partial(self._screen.read_tree, window))
            return _ok(
                _queue_result(
                    ran,
                    end.stop,
                    end.note,
                    end.reason,
                    tree=None if tree is None or not tree.strip() else self._cut(tree),
                    truncated=tree is not None and _is_cut(tree),
                )
            )
        except _ClosedError:
            raise
        except _ScreenStopped:
            return _ok(paused)
        except ConnectorRefusedError as unread:
            return _ok(_queue_result(ran, end.stop, end.note or str(unread), end.reason))
        except Exception as error:  # noqa: BLE001 - screen boundary hides driver text
            self._logger.warning(
                "The screen could not be read after a queue (%s).", type(error).__name__
            )
            return _ok(_queue_result(ran, end.stop, end.note or msg.FAILED_SENTENCE, end.reason))

    @staticmethod
    def _failure(outcome: LocalJobOutcome) -> _QueueEnd | None:
        if outcome.is_error:
            error = outcome.result.get("error")
            reason = outcome.result.get("reason")
            return _QueueEnd(
                QUEUE_REFUSED,
                error if isinstance(error, str) else msg.FAILED_SENTENCE,
                reason if isinstance(reason, str) else None,
            )
        if outcome.result.get("done") is True:
            return None
        note = outcome.result.get("note")
        reason = outcome.result.get("reason")
        return _QueueEnd(
            QUEUE_REFUSED,
            note if isinstance(note, str) else msg.FAILED_SENTENCE,
            reason if isinstance(reason, str) else None,
        )

    # -- acting -------------------------------------------------------------------

    async def _act(
        self,
        window: str,
        steps: Sequence[Callable[[bool], Awaitable[ScreenAct]]],
        *,
        deed: feedback.Deed | None = None,
        lands_where_may_not: Callable[[], Awaitable[str | None]] | None = None,
        partly: str | None = None,
    ) -> LocalJobOutcome:
        """Does the steps one after the other. Partly is what to say when only some were done."""
        app = self._listed(window)
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        acting = _Acting(stop, loop)
        with self._lock:
            self._acting = acting
        finished = landed = False

        def unfinished(sentence: str) -> str:
            if partly is None or not landed:
                return sentence
            if sentence == msg.SECURE_FIELD_SENTENCE:
                # A tab in the text can have moved to a password field.
                return f"{partly} {sentence}"
            return partly

        async def may_not() -> LocalJobOutcome | None:
            if self._closing:
                raise _ClosedError()
            if await self._taken_back(window, stop):
                return _not_done(msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
            if lands_where_may_not is not None:
                field = await self._await_stop(lands_where_may_not, stop)
                if field is not None:
                    return _not_done(unfinished(field), REFUSAL_NEEDS_PERSON)
            if self._closing:
                raise _ClosedError()
            return None

        try:
            foreground = False
            for step in steps:
                if landed and self._queue_time_left() <= 0:
                    return _not_done(unfinished(msg.QUEUE_TIME_SENTENCE))
                refused = await may_not()
                if refused is not None:
                    return refused
                if deed is not None:
                    self._point(window, deed)
                came = await self._await_stop(partial(step, foreground), stop)
                if came is ScreenAct.NOT_IN_BACKGROUND and not foreground:
                    if not self.take_over:
                        return _not_done(unfinished(msg.background_sentence(self._app_of(window))))
                    # The window can have changed during the first attempt.
                    refused = await may_not()
                    if refused is not None:
                        return refused
                    try:
                        came = await self._await_stop(partial(step, True), stop)
                    except (ConnectorRefusedError, DriverFailedError, TimeoutError):
                        # The window can be in front now, and the person did not do that.
                        focused = None
                        with suppress(DriverFailedError, TimeoutError):
                            focused = await self._await_stop(self._screen.focused, stop)
                        if focused == window:
                            with self._lock:
                                self._make_own_locked(window)
                        raise
                    foreground = came is ScreenAct.DONE
                    if foreground:
                        with self._lock:
                            self._make_own_locked(window)
                if came is not ScreenAct.DONE:
                    return _error(msg.FAILED_SENTENCE)
                landed = True
                with self._lock:
                    if self._is_own_locked(window):
                        # What the bot does in front can open a dialog, which is in front then.
                        self._comes_next_locked(None if app is None else app.app_id, self._there)
            finished = True
            return _ok(_action_result(True))
        except _ScreenStopped:
            if self._closing:
                raise _ClosedError() from None
            self._stopped_by_the_person()
            return _not_done(msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
        except ConnectorRefusedError as refusal:
            said = str(refusal)
            if isinstance(refusal, TextLeftError) and said != msg.SECURE_FIELD_SENTENCE:
                # It says what is in the field.
                raise
            if unfinished(said) == said:
                raise
            raise ConnectorRefusedError(unfinished(said)) from None
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling() > 0:
                raise
            if self._stopped_by_the_person():
                return _not_done(msg.TAKEN_BACK_SENTENCE, REFUSAL_PAUSED)
            raise
        finally:
            with self._lock:
                if self._acting is acting:
                    self._acting = None
            if not finished:
                await self._release()

    async def _await_stop[Came](
        self, start: Callable[[], Awaitable[Came]], stop: asyncio.Event
    ) -> Came:
        """Runs one operation. A stop ends it, and none starts after a stop.

        An operation that ended together with the stop keeps its answer, because it did happen.
        """

        async def begin() -> Came:
            # Here and not before the task is made, because a stop can come before its first step.
            if stop.is_set() or self._interrupted():
                raise _ScreenStopped()
            return await start()

        work = asyncio.ensure_future(begin())
        waiter = asyncio.ensure_future(stop.wait())
        try:
            done, _ = await asyncio.wait({work, waiter}, return_when=asyncio.FIRST_COMPLETED)
        except BaseException:
            work.cancel()
            waiter.cancel()
            await asyncio.gather(work, waiter, return_exceptions=True)
            raise
        if work in done:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
            return await work
        work.cancel()
        await asyncio.gather(work, return_exceptions=True)
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        raise _ScreenStopped()

    async def _release(self) -> None:
        try:
            await asyncio.wait_for(self._screen.release(), timeout=RELEASE_LIMIT_SECONDS)
        except Exception as error:  # noqa: BLE001 - screen boundary hides driver text
            self._logger.error(
                "Letting go of held keys and buttons failed (%s).", type(error).__name__
            )
        except asyncio.CancelledError:
            pass

    def _app_of(self, window: str) -> str:
        known = self._listed(window)
        return self._name_of(known) if known is not None else "That window"

    def _name_of(self, window: ScreenWindow) -> str:
        return shown(window.app, "That window")

    def _remember(self, window: str, text: str) -> None:
        with self._lock:
            all_text = f"{self._typed.get(window, '')}{text}"
            self._typed[window] = all_text[-TYPED_TAIL_CHARACTERS:]

    # -- consent for an app -------------------------------------------------------

    def _asks_for_the_screen(self) -> bool:
        return self.choices.ask_for_each_app and self.choices.ask_once_for_the_screen

    def _whole_screen(self) -> ScreenWindow | None:
        if self._asks_for_the_screen():
            return ScreenWindow(WHOLE_SCREEN_ID, "", None, None)
        return None

    async def _unanswered(
        self,
        asking: _Holder,
        bot: str,
        caller: ScreenCaller,
        window: ScreenWindow,
    ) -> _Refusal | None:
        # Let a prompt task that was just answered record the answer before this job reads it.
        await asyncio.sleep(0)
        whole = self._asks_for_the_screen()
        identity = ScreenLimits.identity(window.app_id)
        if identity is None and not whole:
            return _Refusal(msg.UNIDENTIFIED_APP_SENTENCE)
        app = self._name_of(window)
        subject = shown(caller.computer, "this computer") if whole else app
        about = _Asked(
            asking.connector,
            asking.conversation,
            WHOLE_SCREEN_ID if whole else (identity or ""),
        )
        question = ScreenAppQuestion(subject, about.app, asking.conversation, caller, bot)
        verdict, signal = self._decide(
            about, identity, app, subject, question, caller, bot, may_ask=True
        )
        if signal is None:
            return self._for_the_person(verdict)
        if self._answer_wait <= 0:
            # Let the prompt task start (as C#'s fire-and-forget Ask runs to its first await)
            # so the host sees the question before this job returns.
            await asyncio.sleep(0)
            return self._for_the_person(verdict)
        status = await self._wait_for_signal(signal)
        if status == "closed":
            raise _ClosedError()
        if status == "timeout":
            self._logger.info("The person has not answered the prompt yet.")
            return self._for_the_person(verdict)
        answered, _ = self._decide(
            about, identity, app, subject, question, caller, bot, may_ask=False
        )
        return self._for_the_person(answered)

    @staticmethod
    def _for_the_person(verdict: str | None) -> _Refusal | None:
        return None if verdict is None else _Refusal(verdict, REFUSAL_NEEDS_PERSON)

    def _decide(
        self,
        about: _Asked,
        identity: str | None,
        app: str,
        subject: str,
        question: ScreenAppQuestion,
        caller: ScreenCaller,
        bot: str,
        *,
        may_ask: bool,
    ) -> tuple[str | None, asyncio.Future[None] | None]:
        moved = False
        first = False
        decided: tuple[str | None, asyncio.Future[None] | None]
        with self._lock:
            known = about in self._asked
            answer = self._asked.get(about)
            if (
                (identity is not None and self._always.allows(identity))
                or answer is ScreenAppAnswer.ALLOW_ONCE
                or (not self.choices.ask_for_each_app and answer is not ScreenAppAnswer.DONT_ALLOW)
            ):
                moved = self._in_use != app
                self._in_use = app
                decided = (None, None)
            elif answer is ScreenAppAnswer.DONT_ALLOW:
                decided = (msg.not_allowed_sentence(caller.person, subject), None)
            elif not known and self._ask is None:
                decided = (msg.cannot_ask_sentence(subject), None)
            elif not known and not may_ask:
                decided = (msg.needs_yes_sentence(bot, subject), None)
            else:
                if not known:
                    first = True
                    self._asked[about] = None
                    loop = self._loop or asyncio.get_running_loop()
                    self._answering[about] = loop.create_future()
                decided = (
                    msg.needs_yes_sentence(bot, subject),
                    self._answering.get(about),
                )
        if first:
            task = asyncio.create_task(self._ask_guarded(about, question))
            self._ask_tasks.add(task)
            task.add_done_callback(self._ask_tasks.discard)
        if moved:
            self._announce()
        return decided

    async def _ask_guarded(self, about: _Asked, question: ScreenAppQuestion) -> None:
        answer: ScreenAppAnswer | None = None
        try:
            if self._ask is not None:
                answer = await self._ask(question)
        except asyncio.CancelledError:
            if self._closing:
                with self._lock:
                    self._answering.pop(about, None)
                return
            answer = None
        except Exception as error:  # noqa: BLE001 - screen boundary hides driver text
            self._logger.warning(
                "Asking the person about an app failed (%s).", type(error).__name__
            )
            answer = None
        if not isinstance(answer, ScreenAppAnswer):
            answer = None
        if answer is ScreenAppAnswer.ALWAYS_ALLOW and about.app == WHOLE_SCREEN_ID:
            answer = ScreenAppAnswer.ALLOW_ONCE
        signal: asyncio.Future[None] | None = None
        stored_always = False
        with self._lock:
            signal = self._answering.pop(about, None)
            if self._closing or self._disposed:
                return
            if answer in (ScreenAppAnswer.ALLOW_ONCE, ScreenAppAnswer.DONT_ALLOW):
                self._asked[about] = answer
            else:
                self._asked.pop(about, None)
                if answer is ScreenAppAnswer.ALWAYS_ALLOW:
                    self._always.add(question.app_id, question.app)
                    stored_always = True
        if signal is not None and not signal.done():
            signal.set_result(None)
        if stored_always:
            self._announce()

    async def _wait_for_signal(self, signal: asyncio.Future[None]) -> str:
        if self._closing:
            return "closed"
        closed_task = asyncio.ensure_future(self._closing_event.wait())
        waiters: set[asyncio.Future[Any]] = {signal, closed_task}
        try:
            done, _ = await asyncio.wait(
                waiters,
                timeout=self._answer_wait,
                return_when=asyncio.FIRST_COMPLETED,
            )
        except BaseException:
            closed_task.cancel()
            await asyncio.gather(closed_task, return_exceptions=True)
            raise
        if closed_task in done and closed_task.result():
            closed_task.cancel()
            await asyncio.gather(closed_task, return_exceptions=True)
            return "closed"
        closed_task.cancel()
        await asyncio.gather(closed_task, return_exceptions=True)
        if signal in done:
            if not signal.cancelled():
                try:
                    await signal
                except asyncio.CancelledError:
                    pass
            return "answered"
        return "timeout"

    # -- checks -------------------------------------------------------------------

    def _window_refusal(self, window: str | None) -> str | None:
        refusal = self._listed_refusal(window)
        if refusal is not None:
            return refusal
        target = self._listed(window or "")
        if target is None:
            return msg.NOT_LISTED_SENTENCE
        if self._limits.platform == "android" and self._limit(target) in (
            ScreenAppLimit.SYSTEM,
            ScreenAppLimit.ITSELF,
        ):
            return msg.phone_blocked_window_sentence(self._name_of(target))
        return self._app_refusal(target)

    def _listed_refusal(self, window: str | None) -> str | None:
        if not _is_id(window):
            return msg.INCOMPLETE_SENTENCE
        return None if self._listed(window or "") is not None else msg.NOT_LISTED_SENTENCE

    def _app_refusal(self, window: ScreenWindow) -> str | None:
        limit = self._limit(window)
        if limit is ScreenAppLimit.NONE:
            return None
        if limit is ScreenAppLimit.UNIDENTIFIED:
            return msg.UNIDENTIFIED_APP_SENTENCE
        return msg.refused_app_sentence(self._name_of(window))

    def _limit(self, window: ScreenWindow) -> ScreenAppLimit:
        limit = self._limits.app_limit(window.app_id, window.app)
        if not self.choices.refuse_apps and self._limits.person_may_lift(limit):
            return ScreenAppLimit.NONE
        return limit

    def _shape_refusal(self, window: str, text: str) -> str | None:
        if not self.choices.refuse_text:
            return None
        with self._lock:
            before = self._typed.get(window, "")
        if ScreenLimits.refuses_text(text) or ScreenLimits.refuses_text(f"{before}{text}"):
            return msg.REFUSED_TEXT_SENTENCE
        return None

    def _combination_refusal(self, window: str, keys: list[str]) -> str | None:
        if self.choices.refuse_keys and self._limits.refuses_keys(keys):
            return msg.REFUSED_KEYS_SENTENCE
        character = ScreenLimits.typed(keys)
        if character is not None:
            return self._shape_refusal(window, character)
        return None

    @staticmethod
    def _opening_refusal(app: str | None, link: str | None) -> tuple[str | None, str | None]:
        named = app is not None and not app.isspace() and bool(app)
        linked = link is not None and not link.isspace() and bool(link)
        if named == linked:
            return msg.OPEN_WHAT_SENTENCE, None
        if named and app is not None:
            if len(app.strip()) > MAX_APP_NAME_CHARACTERS or any(
                _is_control(character) for character in app
            ):
                return (
                    f"The app's name is at most {MAX_APP_NAME_CHARACTERS} characters on one line.",
                    None,
                )
            return None, None
        if link is None:
            return msg.WEB_LINK_SENTENCE, None
        if (
            len(link) > MAX_LINK_CHARACTERS
            or any(_is_control(character) or character.isspace() for character in link)
            or any(character in link for character in "\r\n\t")
        ):
            return msg.WEB_LINK_SENTENCE, None
        try:
            parsed = urlsplit(link)
        except ValueError:
            return msg.WEB_LINK_SENTENCE, None
        if parsed.scheme.lower() not in ("https", "http") or not parsed.hostname:
            return msg.WEB_LINK_SENTENCE, None
        return None, link

    @staticmethod
    def _element_refusal(element: str | None) -> str | None:
        if element is None or _is_id(element):
            return None
        return msg.INCOMPLETE_SENTENCE

    def _target_refusal(
        self,
        window: str,
        element: str | None,
        x: int | None,
        y: int | None,
        *,
        required: bool,
    ) -> str | None:
        refusal = self._element_refusal(element)
        if refusal is not None:
            return refusal
        if (x is None) != (y is None):
            return "Give both x and y for a point, or neither."
        if element is not None and x is not None:
            return "Give element, or x and y, not both."
        if x is None or y is None:
            if required and element is None:
                return (
                    "Give element from the window's tree, or both x and y in the last "
                    "picture's pixels."
                )
            return None
        with self._lock:
            picture = self._pictures.get(window)
        if picture is None:
            return msg.NO_PICTURE_YET_SENTENCE
        if x < 0 or x >= picture.width or y < 0 or y >= picture.height:
            return (
                f"The point ({x}, {y}) is outside the window's last picture, which is "
                f"{picture.width} by {picture.height} pixels."
            )
        return None

    @staticmethod
    def _text_refusal(text: str | None) -> str | None:
        if text is None or not 1 <= len(text) <= MAX_TYPED_CHARACTERS:
            return f"The text to type is 1 to {MAX_TYPED_CHARACTERS} characters long."
        if any(_is_control(character) and character not in "\n\t" for character in text):
            return "The text to type cannot hold control characters other than new lines and tabs."
        return None

    @staticmethod
    def _keys_refusal(keys: list[str] | None) -> str | None:
        if keys is None or not 1 <= len(keys) <= MAX_KEYS_AT_ONCE:
            return f"Press 1 to {MAX_KEYS_AT_ONCE} keys at once."
        if all(key in KEY_NAMES for key in keys):
            return None
        return msg.UNKNOWN_KEY_SENTENCE

    @staticmethod
    def _can_be_sent(capture: ScreenCapture | None, ask: ScreenPictureAsk) -> bool:
        if capture is None or capture.picture is None:
            return False
        picture = capture.picture
        if len(picture) > MAX_PICTURE_BYTES:
            return False
        found = media_type(picture)
        if found is None or found != capture.media_type:
            return False
        if found != PNG_MEDIA_TYPE and ask.quality is None:
            return False
        return 1 <= capture.width <= MAX_PICTURE_SIDE and 1 <= capture.height <= MAX_PICTURE_SIDE

    @staticmethod
    def _cut(tree: str | None) -> str | None:
        if tree is None:
            return None
        if len(tree) > MAX_TREE_CHARACTERS:
            return f"{tree[:MAX_TREE_CHARACTERS]}\n{msg.TREE_CUT_LINE}"
        return tree

    def _listed(self, window: str) -> ScreenWindow | None:
        with self._lock:
            return self._listed_windows.get(window)

    # -- plumbing -----------------------------------------------------------------

    def _announce(self) -> None:
        with self._lock:
            callbacks = list(self._callbacks)
        for callback in callbacks:
            try:
                callback()
            except Exception as error:  # noqa: BLE001 - screen boundary hides driver text
                self._logger.warning(
                    "Telling the app the screen changed failed (%s).", type(error).__name__
                )

    @staticmethod
    def _signal_event(event: asyncio.Event, loop: asyncio.AbstractEventLoop | None) -> None:
        if loop is None or not loop.is_running():
            event.set()
            return
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if current is loop:
            event.set()
        else:
            loop.call_soon_threadsafe(event.set)

    @staticmethod
    def _cancel_task(task: asyncio.Task[Any]) -> None:
        loop = task.get_loop()
        if not loop.is_running():
            task.cancel()
            return
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if current is loop:
            task.cancel()
        else:
            loop.call_soon_threadsafe(task.cancel)

    async def _sleep(self, seconds: float) -> None:
        if self._closing:
            raise _ClosedError()
        if seconds <= 0:
            await asyncio.sleep(0)
            if self._closing:
                raise _ClosedError()
            return
        closed_task = asyncio.ensure_future(self._closing_event.wait())
        sleep_task = asyncio.ensure_future(asyncio.sleep(seconds))
        tasks: set[asyncio.Future[Any]] = {closed_task, sleep_task}
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._closing:
            raise _ClosedError()


def _share(part: float) -> bool:
    return math.isfinite(part) and -1.0 <= part <= 1.0


def chunks(text: str) -> list[str]:
    """The text in pieces of at most 32 UTF-16 units, never splitting a character."""
    return _chunks(text)


def _goes_around(drawn: Drawn) -> Box:
    """What a mark is around. A circle and a box at a point have a size of their own."""
    area = drawn.area
    if drawn.is_area or drawn.shape not in (CIRCLE, BOX):
        return area
    room = POINT_ACROSS / 2
    return Box(area.x - room, area.y - room, POINT_ACROSS, POINT_ACROSS)
