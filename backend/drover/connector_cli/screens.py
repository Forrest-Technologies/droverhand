"""The seam between the connector loop and an optional local screen host."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Protocol

from drover.connector_cli.models import JobOutcome

NO_SCREEN_SENTENCE: Final = (
    "This computer does not offer its screen. Its person can turn on Screen under Computers in "
    "the DroverHand app there, then start sharing."
)
ROUTINE_SCREEN_SENTENCE: Final = (
    "A routine cannot use this computer's screen, because nobody may be at the computer."
)
SCREEN_JOB_KINDS: Final = frozenset(
    {
        "screen_windows",
        "screen_look",
        "screen_tree",
        "screen_click",
        "screen_type",
        "screen_key",
        "screen_repeat",
        "screen_scroll",
        "screen_queue",
        "screen_open",
        "screen_clipboard_read",
        "screen_clipboard_write",
        "screen_notifications",
        "screen_show",
    }
)


@dataclass(frozen=True, slots=True)
class ScreenCaller:
    connector_id: str
    connector_name: str
    account_name: str


class ScreenHost(Protocol):
    """What a desktop screen host provides to a connector loop."""

    async def offered(self) -> dict[str, object] | None:
        """The screen to report in this computer's state, or None when it offers none."""
        ...

    async def execute(self, kind: str, request: object, caller: ScreenCaller) -> JobOutcome:
        """Run one screen job for this computer."""
        ...
