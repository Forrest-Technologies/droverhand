"""The screen a host supplies to ScreenJobs.

Protocol port of Drover.Connector/IScreen.cs. ScreenJobs checks every job before it calls any
member, so an implementation is handed only a listed window whose app the person allowed, a
point inside the last picture it returned, key names from the fixed list, and text within the
limit. It holds platform, picture and driver code; this package holds none of the OS interop.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol

from drover.desktop_overlay.place import Box
from drover.desktop_screen.errors import ConnectorRefusedError
from drover.desktop_screen.models import (
    ScreenAct,
    ScreenButton,
    ScreenCapture,
    ScreenDirection,
    ScreenField,
    ScreenNotification,
    ScreenPictureAsk,
    ScreenSize,
    ScreenStroke,
    ScreenTarget,
    ScreenWindow,
)
from drover.desktop_screen.sentences import (
    DRIVER_NOT_DONE_SENTENCE,
    NO_CLIPBOARD_SENTENCE,
    NO_HELD_KEYS_SENTENCE,
    NO_MENU_SENTENCE,
    NO_TOUCH_SENTENCE,
    NOTIFICATIONS_NOT_ON_THIS_COMPUTER_SENTENCE,
)


class Screen(Protocol):
    async def size(self) -> ScreenSize: ...

    async def locked(self) -> bool: ...

    async def windows(self) -> Sequence[ScreenWindow]: ...

    async def focused(self) -> str | None: ...

    async def capture(
        self, window: str | None, ask: ScreenPictureAsk | None = None
    ) -> ScreenCapture: ...

    async def read_tree(self, window: str) -> str | None: ...

    async def read_whole_tree(self, window: str) -> str | None: ...

    async def field(self, window: str, element: str | None) -> ScreenField: ...

    async def click(
        self,
        window: str,
        target: ScreenTarget,
        button: ScreenButton,
        twice: bool,
        foreground: bool,
    ) -> ScreenAct: ...

    async def click_holding(
        self, window: str, target: ScreenTarget, keys: Sequence[str], foreground: bool
    ) -> ScreenAct: ...

    async def choose_menu(
        self, window: str, path: Sequence[str], foreground: bool
    ) -> ScreenAct: ...

    def takes_value(self, window: str, element: str) -> bool: ...

    async def set_value(self, window: str, element: str, value: str) -> ScreenAct: ...

    async def type_text(
        self,
        window: str,
        element: str | None,
        text: str,
        foreground: bool,
        *,
        more: bool = False,
    ) -> ScreenAct:
        """Types a piece of text. More says that the piece before it went to the same place."""
        ...

    async def key(self, window: str, keys: Sequence[str], foreground: bool) -> ScreenAct: ...

    async def scroll(
        self,
        window: str,
        target: ScreenTarget,
        direction: ScreenDirection,
        clicks: int,
        foreground: bool,
    ) -> ScreenAct: ...

    async def touch(
        self, window: str, strokes: Sequence[ScreenStroke], foreground: bool
    ) -> ScreenAct: ...

    async def opener(self, app: str | None, link: str | None) -> ScreenWindow: ...

    async def open(self, app: ScreenWindow, link: str | None) -> ScreenAct: ...

    async def read_clipboard(self) -> str | None: ...

    async def write_clipboard(self, text: str) -> None: ...

    async def notifications(self) -> Sequence[ScreenNotification]: ...

    async def release(self) -> None: ...

    def overlook(self, process: Callable[[], int | None]) -> None:
        """Leaves the windows of this program out of every list. It draws the bot's pointer."""
        ...

    def bounds(self, window: str) -> Box | None:
        """Where the window was in the last list."""
        ...

    def covered(self, window: str, point: tuple[float, float]) -> bool:
        """Whether the last list had another window over this place of the screen."""
        ...

    def overlapped(self, window: str) -> bool:
        """Whether the last list had another window over any part of this one, or cannot say."""
        ...

    def place(
        self, window: str, target: ScreenTarget, picture: ScreenSize | None
    ) -> tuple[Box | None, str | None]:
        """Where a target is on the screen, and its name, as of the last look and list."""
        ...

    def holds_secret(self, window: str, area: Box) -> bool:
        """Whether a password field is in this part of the screen, or could be."""
        ...

    async def find_again(self, window: str) -> None:
        """Reads where the elements of the last look are now. One that is gone has no place."""
        ...

    async def glance(self, window: str) -> bytes | None:
        """A picture for the person's conversation, or None when the window asks for a password."""
        ...

    def when_ended(self, tell: Callable[[], None]) -> None:
        """Tells once when the program that uses the screen ended by itself."""
        ...

    def close(self) -> None: ...

    async def aclose(self) -> None: ...


class ScreenBase:
    """Default refusals for members a screen does not offer, as IScreen's defaults do."""

    async def read_tree(self, window: str) -> str | None:
        del window
        raise ConnectorRefusedError("This screen needs a picture. Use local_look without treeOnly.")

    async def read_whole_tree(self, window: str) -> str | None:
        """The tree without the limits that keep an ordinary read of a large window short."""
        return await self.read_tree(window)

    async def click_holding(
        self, window: str, target: ScreenTarget, keys: Sequence[str], foreground: bool
    ) -> ScreenAct:
        del window, target, keys, foreground
        raise ConnectorRefusedError(NO_HELD_KEYS_SENTENCE)

    async def choose_menu(self, window: str, path: Sequence[str], foreground: bool) -> ScreenAct:
        del window, path, foreground
        raise ConnectorRefusedError(NO_MENU_SENTENCE)

    def takes_value(self, window: str, element: str) -> bool:
        """Whether the element takes one of its choices or a number instead of typed text."""
        del window, element
        return False

    async def set_value(self, window: str, element: str, value: str) -> ScreenAct:
        del window, element, value
        raise ConnectorRefusedError(DRIVER_NOT_DONE_SENTENCE)

    async def touch(
        self, window: str, strokes: Sequence[ScreenStroke], foreground: bool
    ) -> ScreenAct:
        del window, strokes, foreground
        raise ConnectorRefusedError(NO_TOUCH_SENTENCE)

    async def opener(self, app: str | None, link: str | None) -> ScreenWindow:
        del app, link
        raise ConnectorRefusedError(
            "This computer cannot say which program an app's name or a link would start, "
            "so a bot cannot open one. Open it from the windows instead: a click on its icon, "
            "or a key such as super."
        )

    async def open(self, app: ScreenWindow, link: str | None) -> ScreenAct:
        del app, link
        raise ConnectorRefusedError(DRIVER_NOT_DONE_SENTENCE)

    async def read_clipboard(self) -> str | None:
        raise ConnectorRefusedError(NO_CLIPBOARD_SENTENCE)

    async def write_clipboard(self, text: str) -> None:
        del text
        raise ConnectorRefusedError(NO_CLIPBOARD_SENTENCE)

    async def notifications(self) -> Sequence[ScreenNotification]:
        raise ConnectorRefusedError(NOTIFICATIONS_NOT_ON_THIS_COMPUTER_SENTENCE)

    async def release(self) -> None:
        return None

    def overlook(self, process: Callable[[], int | None]) -> None:
        del process

    def bounds(self, window: str) -> Box | None:
        del window
        return None

    def covered(self, window: str, point: tuple[float, float]) -> bool:
        del window, point
        return False

    def overlapped(self, window: str) -> bool:
        del window
        return True

    def place(
        self, window: str, target: ScreenTarget, picture: ScreenSize | None
    ) -> tuple[Box | None, str | None]:
        del window, target, picture
        return None, None

    def holds_secret(self, window: str, area: Box) -> bool:
        del window, area
        return False

    async def find_again(self, window: str) -> None:
        del window

    async def glance(self, window: str) -> bytes | None:
        del window
        return None

    def when_ended(self, tell: Callable[[], None]) -> None:
        del tell

    def close(self) -> None:
        return None

    async def aclose(self) -> None:
        self.close()
