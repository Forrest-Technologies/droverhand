"""Bounds, wire words and key names for the desktop screen host adapter.

Ported from Drover.Contracts/Connectors/LocalJobContracts.cs, FieldLimits.cs and the constants
of Drover.Connector/ScreenJobs.cs.
"""

from __future__ import annotations

from typing import Final

MAX_SCREEN_ID_CHARACTERS: Final = 256
MAX_TREE_SEARCH_CHARACTERS: Final = 128
MAX_PICTURE_SIDE: Final = 1280
MIN_PICTURE_SIDE: Final = 256
MAX_TYPED_CHARACTERS: Final = 2000
MAX_KEYS_AT_ONCE: Final = 5
MAX_NAVIGATION_PRESSES: Final = 20
MAX_SCROLL_CLICKS: Final = 20
MAX_PICTURE_BYTES: Final = 4 * 1024 * 1024
TYPED_CHUNK_CHARACTERS: Final = 32
MAX_APP_NAME_CHARACTERS: Final = 80
MAX_LINK_CHARACTERS: Final = 2048
MAX_CLIPBOARD_CHARACTERS: Final = 20_000
MAX_NOTIFICATIONS: Final = 50
MAX_NOTIFICATION_CHARACTERS: Final = 500
MAX_QUEUE_STEPS: Final = 24
MAX_QUEUE_WAIT_MS: Final = 30_000
MAX_QUEUE_MS: Final = 90_000
MAX_STROKES: Final = 5
MAX_STROKE_POINTS: Final = 16
MAX_TOUCH_MS: Final = 30_000
MAX_WATCH_CHARACTERS: Final = 120
MAX_NAME_CHARACTERS: Final = 80
TYPED_TAIL_CHARACTERS: Final = 256
MAX_TREE_CHARACTERS: Final = 200_000
MAX_SETTLE_MS: Final = 2000
WHOLE_SCREEN_ID: Final = "*"

SCREEN_WINDOWS: Final = "screen_windows"
SCREEN_LOOK: Final = "screen_look"
SCREEN_TREE: Final = "screen_tree"
SCREEN_CLICK: Final = "screen_click"
SCREEN_TYPE: Final = "screen_type"
SCREEN_KEY: Final = "screen_key"
SCREEN_REPEAT: Final = "screen_repeat"
SCREEN_SCROLL: Final = "screen_scroll"
SCREEN_QUEUE: Final = "screen_queue"
SCREEN_OPEN: Final = "screen_open"
SCREEN_CLIPBOARD_READ: Final = "screen_clipboard_read"
SCREEN_CLIPBOARD_WRITE: Final = "screen_clipboard_write"
SCREEN_NOTIFICATIONS: Final = "screen_notifications"
SCREEN_SHOW: Final = "screen_show"

SCREEN_JOB_KINDS: Final[frozenset[str]] = frozenset(
    {
        SCREEN_WINDOWS,
        SCREEN_LOOK,
        SCREEN_TREE,
        SCREEN_CLICK,
        SCREEN_TYPE,
        SCREEN_KEY,
        SCREEN_REPEAT,
        SCREEN_SCROLL,
        SCREEN_QUEUE,
        SCREEN_OPEN,
        SCREEN_CLIPBOARD_READ,
        SCREEN_CLIPBOARD_WRITE,
        SCREEN_NOTIFICATIONS,
        SCREEN_SHOW,
    }
)

READ_SCREEN_JOB_KINDS: Final[frozenset[str]] = frozenset(
    {
        SCREEN_WINDOWS,
        SCREEN_LOOK,
        SCREEN_TREE,
        SCREEN_CLIPBOARD_READ,
        SCREEN_NOTIFICATIONS,
    }
)

REFUSAL_PAUSED: Final = "paused"
REFUSAL_NEEDS_PERSON: Final = "needs_person"
REFUSAL_NO_TREE: Final = "no_tree"

QUEUE_CLICK: Final = "click"
QUEUE_TOUCH: Final = "touch"
QUEUE_TYPE: Final = "type"
QUEUE_KEY: Final = "key"
QUEUE_SCROLL: Final = "scroll"
QUEUE_WAIT: Final = "wait"
# These have words of their own. A computer that does not know them then refuses the step, and
# never does a plain click instead.
QUEUE_CLICK_HOLDING: Final = "click_holding"
QUEUE_MENU: Final = "menu"
QUEUE_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        QUEUE_CLICK,
        QUEUE_CLICK_HOLDING,
        QUEUE_MENU,
        QUEUE_TOUCH,
        QUEUE_TYPE,
        QUEUE_KEY,
        QUEUE_SCROLL,
        QUEUE_WAIT,
    }
)

HELD_KEYS: Final[frozenset[str]] = frozenset({"alt", "ctrl", "shift", "super"})
MIN_MENU_NAMES: Final = 2
MAX_MENU_NAMES: Final = 8

QUEUE_DONE: Final = "done"
QUEUE_TIMEOUT: Final = "timeout"
QUEUE_AMBIGUOUS: Final = "ambiguous"
QUEUE_REFUSED: Final = "refused"

KEY_NAMES: Final[frozenset[str]] = frozenset(
    {
        "alt",
        "alt_left",
        "alt_right",
        "backspace",
        "caps_lock",
        "ctrl",
        "control",
        "ctrl_left",
        "ctrl_right",
        "delete",
        "down",
        "end",
        "enter",
        "escape",
        "esc",
        "home",
        "insert",
        "left",
        "menu",
        "page_down",
        "page_up",
        "right",
        "shift",
        "shift_left",
        "shift_right",
        "space",
        "super",
        "tab",
        "up",
        "minus",
        "equal",
        "period",
        "comma",
        "slash",
        *(f"f{number}" for number in range(1, 13)),
        *(letter for letter in "abcdefghijklmnopqrstuvwxyz0123456789"),
    }
)

REPEATABLE_KEYS: Final[frozenset[str]] = frozenset(
    {"up", "down", "left", "right", "page_up", "page_down"}
)


def is_screen_job(kind: str) -> bool:
    """True for the kinds handled by ScreenJobs."""
    return kind in SCREEN_JOB_KINDS


def can_repeat(keys: object) -> bool:
    """True when the list is exactly one repeatable navigation key."""
    return isinstance(keys, list) and len(keys) == 1 and keys[0] in REPEATABLE_KEYS
