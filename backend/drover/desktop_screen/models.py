"""Plain data types shared by the desktop screen host adapter."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from drover.desktop_screen.picture_format import PNG_MEDIA_TYPE


class ScreenAct(StrEnum):
    DONE = "done"
    NOT_IN_BACKGROUND = "not_in_background"


class ScreenField(StrEnum):
    UNKNOWN = "unknown"
    # Nobody can tell what has the keyboard, and it can be a password field that the window shows.
    MAY_BE_SECURE = "may_be_secure"
    OPEN = "open"
    SECURE = "secure"


class ScreenDirection(StrEnum):
    UP = "up"
    DOWN = "down"
    LEFT = "left"
    RIGHT = "right"


class ScreenButton(StrEnum):
    LEFT = "left"
    RIGHT = "right"
    MIDDLE = "middle"


class ScreenAppAnswer(StrEnum):
    DONT_ALLOW = "dont_allow"
    ALLOW_ONCE = "allow_once"
    ALWAYS_ALLOW = "always_allow"


@dataclass(frozen=True, slots=True)
class ScreenSize:
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class ScreenCaller:
    """Whose job it is, with the names the server gave at pairing."""

    connector: str
    computer: str
    person: str


@dataclass(frozen=True, slots=True)
class ScreenWindow:
    id: str
    app: str
    title: str | None
    app_id: str | None
    is_home: bool = False
    in_front: bool = field(default=False, compare=False)


@dataclass(frozen=True, slots=True)
class ScreenNotification:
    app: str
    app_id: str | None
    title: str | None
    text: str | None
    time: datetime

    def __repr__(self) -> str:
        return f"ScreenNotification(app={self.app!r}, time={self.time!r})"


@dataclass(frozen=True, slots=True)
class ScreenTarget:
    element: str | None = None
    x: int | None = None
    y: int | None = None


@dataclass(frozen=True, slots=True)
class ScreenTouchPoint:
    target: ScreenTarget
    dx: float = 0.0
    dy: float = 0.0


@dataclass(frozen=True, slots=True)
class ScreenStroke:
    points: tuple[ScreenTouchPoint, ...]
    ms: int
    start_ms: int = 0
    hold_ms: int = 0


@dataclass(frozen=True, slots=True)
class ScreenCapture:
    picture: bytes
    width: int
    height: int
    tree: str | None = None
    media_type: str = PNG_MEDIA_TYPE

    def __repr__(self) -> str:
        return f"ScreenCapture({self.width} by {self.height}, {self.media_type})"


@dataclass(frozen=True, slots=True)
class ScreenPictureAsk:
    side: int = 1280
    quality: int | None = None


@dataclass(frozen=True, slots=True)
class ScreenStatus:
    active: bool
    paused: bool
    app: str | None = None
    bot: str | None = None


@dataclass(frozen=True, slots=True)
class ScreenAppQuestion:
    app: str
    app_id: str
    conversation: str
    caller: ScreenCaller
    bot: str


@dataclass(frozen=True, slots=True)
class ConnectorScreenItem:
    width: int
    height: int
    platform: str


@dataclass(frozen=True, slots=True)
class AllowedApp:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class LocalJobOutcome:
    """What a screen job returns: JSON result, error flag and optional picture bytes."""

    result: dict[str, Any]
    is_error: bool = False
    picture: bytes | None = None
    # Takes a picture for the person's conversation, after the bot has its answer.
    frame: Callable[[], Awaitable[bytes | None]] | None = field(
        default=None, repr=False, compare=False
    )
