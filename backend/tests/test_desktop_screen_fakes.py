"""Scripted fakes for the desktop screen offline tests. No real screen or driver is touched."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace

from drover.desktop_screen.checks import (
    ScreenCheck,
    ScreenCheckKind,
    ScreenFinding,
    ScreenFix,
    ScreenReport,
)
from drover.desktop_screen.errors import ConnectorRefusedError, DriverFailedError
from drover.desktop_screen.models import (
    ScreenAct,
    ScreenAppAnswer,
    ScreenAppQuestion,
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
from drover.desktop_screen.screen import ScreenBase
from drover.desktop_screen.sentences import (
    NO_TOUCH_SENTENCE,
    NOTIFICATIONS_NOT_ON_THIS_COMPUTER_SENTENCE,
)

PNG_HEADER = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + (800).to_bytes(4, "big") + (600).to_bytes(4, "big")
)
JPEG_HEADER = b"\xff\xd8\xff\xe0\x00\x10\x01\x02\x03\x04\x05\x06\x07\x08"
TREE = 'window "Inbox (sample)"\n  button "Reply" [e12]\n  text field "Search" [e13]'


def png_header(width: int, height: int) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
    )


@dataclass(frozen=True, slots=True)
class Call:
    name: str
    window: str | None = None
    detail: str | None = None
    foreground: bool = False


ActionHook = Callable[[Call], Awaitable[None] | None]


class FakeScreen(ScreenBase):
    MAIL = "w-mail"
    NOTES = "w-notes"
    MAIL_APP = "com.sample.mail"
    NOTES_APP = "com.sample.notes"
    TREE = TREE

    def __init__(self) -> None:
        self.on_screen: list[ScreenWindow] = [
            ScreenWindow(self.MAIL, "Mail", "Inbox (sample)", self.MAIL_APP),
            ScreenWindow(self.NOTES, "Notes", "Shopping (sample)", self.NOTES_APP),
        ]
        self.installed: list[ScreenWindow] = [
            ScreenWindow("app-browser", "Browser (sample)", None, "com.sample.browser"),
            ScreenWindow("app-maps", "Maps (sample)", None, "com.sample.maps"),
        ]
        self.posted: list[ScreenNotification] = []
        self.notification_access_off = False
        self.secure_elements: set[str] = set()
        self.has_keyboard = ScreenField.OPEN
        self.picture = ScreenCapture(PNG_HEADER, 800, 600, self.TREE)
        self.asks: list[ScreenPictureAsk] = []
        self.sized: Callable[[ScreenPictureAsk], ScreenCapture] | None = None
        self.on_tree: Callable[[int], str | None] | None = None
        self.no_touch = False
        self.has_focus: str | None = None
        self.is_locked = False
        self.clipboard: str | None = None
        self.need_foreground: set[str] = set()
        self.on_action: ActionHook | None = None
        self.calls: list[Call] = []
        self.disposed = False
        self.size_calls = 0
        self.ended = False
        self._tell_end: Callable[[], None] | None = None

    @property
    def actions(self) -> list[Call]:
        return [
            call
            for call in self.calls
            if call.name in ("click", "type", "key", "scroll", "open", "touch")
        ]

    @property
    def releases(self) -> int:
        return sum(1 for call in self.calls if call.name == "release")

    async def _record(self, call: Call) -> None:
        if self.on_action is not None:
            outcome = self.on_action(call)
            if inspect.isawaitable(outcome):
                await outcome
        self.calls.append(call)

    async def size(self) -> ScreenSize:
        self.size_calls += 1
        if self.ended:
            raise DriverFailedError("The sample driver ended.")
        return ScreenSize(2560, 1440)

    async def locked(self) -> bool:
        self.calls.append(Call("locked"))
        return self.is_locked

    async def windows(self) -> Sequence[ScreenWindow]:
        self.calls.append(Call("windows"))
        return [replace(window, in_front=window.id == self.has_focus) for window in self.on_screen]

    async def focused(self) -> str | None:
        self.calls.append(Call("focused"))
        return self.has_focus

    async def capture(
        self, window: str | None, ask: ScreenPictureAsk | None = None
    ) -> ScreenCapture:
        chosen = ask or ScreenPictureAsk(1280, None)
        self.asks.append(chosen)
        self.calls.append(Call("capture", window))
        if self.sized is not None:
            made = self.sized(chosen)
            return replace(made, tree=self.picture.tree)
        return self.picture

    async def read_tree(self, window: str) -> str | None:
        self.calls.append(Call("tree", window))
        if self.on_tree is not None:
            count = sum(1 for call in self.calls if call.name == "tree")
            return self.on_tree(count)
        return self.picture.tree

    async def field(self, window: str, element: str | None) -> ScreenField:
        self.calls.append(Call("field", window, element))
        if element is None:
            return self.has_keyboard
        if element in self.secure_elements:
            return ScreenField.SECURE
        return ScreenField.OPEN

    async def click(
        self,
        window: str,
        target: ScreenTarget,
        button: ScreenButton,
        twice: bool,
        foreground: bool,
    ) -> ScreenAct:
        detail = (
            f"{target.element or ''}"
            f"{'' if target.x is None else target.x},{'' if target.y is None else target.y} "
            f"{button.value} {twice}"
        )
        call = Call("click", window, detail, foreground)
        await self._record(call)
        if window in self.need_foreground and not foreground:
            return ScreenAct.NOT_IN_BACKGROUND
        return ScreenAct.DONE

    async def type_text(
        self,
        window: str,
        element: str | None,
        text: str,
        foreground: bool,
        *,
        more: bool = False,
    ) -> ScreenAct:
        await self._record(Call("type", window, text, foreground))
        if window in self.need_foreground and not foreground:
            return ScreenAct.NOT_IN_BACKGROUND
        return ScreenAct.DONE

    async def key(self, window: str, keys: Sequence[str], foreground: bool) -> ScreenAct:
        await self._record(Call("key", window, "+".join(keys), foreground))
        if window in self.need_foreground and not foreground:
            return ScreenAct.NOT_IN_BACKGROUND
        return ScreenAct.DONE

    async def scroll(
        self,
        window: str,
        target: ScreenTarget,
        direction: ScreenDirection,
        clicks: int,
        foreground: bool,
    ) -> ScreenAct:
        await self._record(Call("scroll", window, f"{direction.value} {clicks}", foreground))
        if window in self.need_foreground and not foreground:
            return ScreenAct.NOT_IN_BACKGROUND
        return ScreenAct.DONE

    async def touch(
        self, window: str, strokes: Sequence[ScreenStroke], foreground: bool
    ) -> ScreenAct:
        if self.no_touch:
            raise ConnectorRefusedError(NO_TOUCH_SENTENCE)
        details: list[str] = []
        for stroke in strokes:
            points = ">".join(
                f"{point.target.element or ''}"
                f"{'' if point.target.x is None else point.target.x},"
                f"{'' if point.target.y is None else point.target.y}"
                f"{'' if point.dx == 0 and point.dy == 0 else f'+{point.dx:g},{point.dy:g}'}"
                for point in stroke.points
            )
            details.append(f"{points} {stroke.start_ms}/{stroke.hold_ms}/{stroke.ms}")
        await self._record(Call("touch", window, " | ".join(details), foreground))
        return ScreenAct.DONE

    async def opener(self, app: str | None, link: str | None) -> ScreenWindow:
        self.calls.append(Call("opener", None, app or link))
        if link is not None:
            if not self.installed:
                raise ConnectorRefusedError("No app on this sample screen is called that.")
            return self.installed[0]
        for installed in self.installed:
            if app is not None and installed.app.casefold() == app.casefold():
                return installed
        raise ConnectorRefusedError("No app on this sample screen is called that.")

    async def open(self, app: ScreenWindow, link: str | None) -> ScreenAct:
        await self._record(Call("open", app.app_id, link or app.app))
        return ScreenAct.DONE

    async def read_clipboard(self) -> str | None:
        self.calls.append(Call("clipboard_read"))
        return self.clipboard

    async def write_clipboard(self, text: str) -> None:
        self.calls.append(Call("clipboard_write", None, text))
        self.clipboard = text

    async def notifications(self) -> Sequence[ScreenNotification]:
        self.calls.append(Call("notifications"))
        if self.notification_access_off:
            raise ConnectorRefusedError(NOTIFICATIONS_NOT_ON_THIS_COMPUTER_SENTENCE)
        return list(self.posted)

    async def release(self) -> None:
        self.calls.append(Call("release"))

    def when_ended(self, tell: Callable[[], None]) -> None:
        self._tell_end = tell

    def end(self) -> None:
        """The driver ends although nobody asked it to."""
        self.ended = True
        if self._tell_end is not None:
            self._tell_end()

    def close(self) -> None:
        self.disposed = True

    async def aclose(self) -> None:
        self.disposed = True


class FakePrompt:
    def __init__(self) -> None:
        self.questions: list[ScreenAppQuestion] = []
        self.open: list[asyncio.Future[ScreenAppAnswer]] = []

    async def ask(self, question: ScreenAppQuestion) -> ScreenAppAnswer:
        self.questions.append(question)
        future: asyncio.Future[ScreenAppAnswer] = asyncio.get_running_loop().create_future()
        self.open.append(future)
        return await future

    def answer(self, answer: ScreenAppAnswer) -> None:
        for future in reversed(self.open):
            if not future.done():
                future.set_result(answer)
                return

    def fail(self, error: BaseException) -> None:
        for future in reversed(self.open):
            if not future.done():
                future.set_exception(error)
                return

    def close(self) -> None:
        for future in reversed(self.open):
            if not future.done():
                future.cancel()
                return


class FakeStopKey:
    def __init__(self, works: bool = True) -> None:
        self._works = works
        self._pressed: Callable[[], None] | None = None
        self.held: list[bool] = []
        self.disposed = False

    @property
    def works(self) -> bool:
        return self._works

    @property
    def pressed(self) -> Callable[[], None] | None:
        return self._pressed

    @pressed.setter
    def pressed(self, stop: Callable[[], None] | None) -> None:
        self._pressed = stop

    def hold(self, held: bool) -> None:
        self.held.append(held)

    def dispose(self) -> None:
        self.disposed = True
        self.held.clear()


class FakeSource:
    def __init__(self) -> None:
        self.report = ScreenReport(
            (
                ScreenCheck(ScreenCheckKind.WINDOWS_SESSION, ScreenFinding.PASSED),
                ScreenCheck(ScreenCheckKind.DRIVER_FOLDER, ScreenFinding.PASSED),
            )
        )
        self.requests = 0
        self.checks = 0
        self.fixes: list[ScreenFix] = []
        self.held: list[bool] = []
        self.started: list[FakeScreen] = []
        self.disposed = False
        self.fails_to_start = False
        self.fail_with: BaseException | None = None
        self.stop: Callable[[], None] | None = None
        self.stop_key: FakeStopKey | None = None
        self.next_screen: FakeScreen | None = None

    @property
    def esc_stops(self) -> bool:
        return bool(self.stop_key is not None and self.stop_key.works)

    async def check(self) -> ScreenReport:
        self.checks += 1
        return self.report

    async def request(self) -> None:
        self.requests += 1

    async def fix(self, fix: ScreenFix) -> None:
        self.fixes.append(fix)

    async def start(self, stop: Callable[[], None]) -> FakeScreen:
        if self.fails_to_start:
            if self.fail_with is not None:
                raise self.fail_with
            raise RuntimeError("sample driver said something private")
        screen = self.next_screen if self.next_screen is not None else FakeScreen()
        self.stop = stop
        if self.stop_key is not None:
            self.stop_key.pressed = stop
        self.started.append(screen)
        return screen

    def hold(self, held: bool) -> None:
        self.held.append(held)
        if self.stop_key is not None:
            self.stop_key.hold(held)

    def dispose(self) -> None:
        self.disposed = True


class FakeTestWindow:
    def __init__(self, title: str = "DroverHand screen test") -> None:
        self._title = title
        self.button_words = "Press to finish the test"
        self.clicked = asyncio.Event()
        self.closed = False

    @property
    def title(self) -> str:
        return self._title

    async def wait_clicked(self) -> None:
        await self.clicked.wait()

    def press(self) -> None:
        self.clicked.set()

    async def aclose(self) -> None:
        self.closed = True


def report_with(*checks: ScreenCheck) -> ScreenReport:
    return ScreenReport(tuple(checks))
