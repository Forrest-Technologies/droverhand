"""Opt-in interactive desktop screen controls for the connector command line.

The screen host and the connector bridge stay behind this module: the default connector
command line never imports the platform host, and a person only reaches a screen session
after passing ``--allow-screen`` in a local interactive terminal.
"""

from __future__ import annotations

import asyncio
import importlib
import threading
from collections.abc import Callable
from typing import Final, Protocol, TextIO, cast

from drover.connector_cli.errors import ConnectorRefusedError
from drover.connector_cli.loop import ConnectorLoop
from drover.desktop_screen.checks import ScreenAppRequest, ScreenState
from drover.desktop_screen.connector import DesktopConnector
from drover.desktop_screen.host import DesktopScreenHost
from drover.desktop_screen.models import ScreenAppAnswer

SCREEN_NEEDS_TERMINAL_SENTENCE: Final = (
    "--allow-screen needs a local interactive terminal to show the screen controls."
)
SCREEN_UNAVAILABLE_SENTENCE: Final = (
    "The desktop screen is not available in this connector installation."
)
CONTROLS_HELP: Final = (
    "Screen controls: p pause, r resume, d disconnect. "
    "Use foreground on or foreground off to control foreground input. Answer with y once, a for this session or n deny.\n"
)
PROMPT_HELP: Final = "Answer y once, a for this session or n deny. p pauses and d disconnects.\n"
COMMANDS_HELP: Final = "Commands: p pause, r resume, d disconnect.\n"

_PAUSE_WORDS = frozenset({"p", "pause"})
_RESUME_WORDS = frozenset({"r", "resume"})
_DISCONNECT_WORDS = frozenset({"d", "disconnect"})
_HELP_WORDS = frozenset({"?", "help"})
_APPROVE_WORDS = frozenset({"y", "yes", "once", "allow"})
_ALWAYS_WORDS = frozenset({"a", "always"})
_DENY_WORDS = frozenset({"n", "no", "deny"})


class _WritableTerminal(Protocol):
    def write(self, text: str) -> object: ...

    def flush(self) -> object: ...


def _is_tty(stream: object) -> bool:
    probe = getattr(stream, "isatty", None)
    if not callable(probe):
        return False
    try:
        return bool(probe())
    except (OSError, ValueError):
        return False


def is_interactive_terminal(terminal: TextIO, answers: TextIO) -> bool:
    """Whether both the display and the input are a local interactive terminal."""
    return _is_tty(terminal) and _is_tty(answers)


def require_interactive_terminal(terminal: TextIO, answers: TextIO) -> None:
    if not is_interactive_terminal(terminal, answers):
        raise ConnectorRefusedError(SCREEN_NEEDS_TERMINAL_SENTENCE)


def create_desktop_host() -> DesktopScreenHost:
    """Create this computer's host through the platform factory, only on opt-in."""
    try:
        module = importlib.import_module("drover.desktop_screen.platform_host")
    except ImportError as error:
        raise ConnectorRefusedError(SCREEN_UNAVAILABLE_SENTENCE) from error
    factory: object = getattr(module, "create_host", None)
    if not callable(factory):
        raise ConnectorRefusedError(SCREEN_UNAVAILABLE_SENTENCE)
    return cast("Callable[[], DesktopScreenHost]", factory)()


class _LineReader:
    """Pump a terminal's lines from a daemon thread so the event loop and shutdown never wait.

    A blocking ``readline`` runs in a daemon thread rather than the default executor. The
    thread is never joined, because joining a thread blocked on stdin would stall shutdown.
    """

    def __init__(self, stream: TextIO, loop: asyncio.AbstractEventLoop) -> None:
        self._stream = stream
        self._loop = loop
        self._queue: asyncio.Queue[tuple[str | None, str | None]] = asyncio.Queue()
        self.prompt: str | None = None
        self._closed = threading.Event()
        self._thread = threading.Thread(
            target=self._pump,
            name="drover-connector-screen-input",
            daemon=True,
        )
        self._thread.start()

    def _pump(self) -> None:
        try:
            while not self._closed.is_set():
                line = self._stream.readline()
                if line == "":
                    self._put(None)
                    return
                self._put(line.rstrip("\r\n"))
        except Exception:  # noqa: BLE001 - any input failure is treated as EOF
            self._put(None)

    def _put(self, line: str | None) -> None:
        if self._closed.is_set():
            return
        try:
            self._loop.call_soon_threadsafe(self._queue.put_nowait, (line, self.prompt))
        except RuntimeError:
            # The loop closed while the daemon thread was still blocked in readline.
            return

    async def read(self) -> tuple[str | None, str | None]:
        return await self._queue.get()

    def close(self) -> None:
        self._closed.set()


class ConnectorLoopRunner:
    """Run one connector loop and restart it when the offered screen changes."""

    def __init__(
        self,
        make_loop: Callable[[], ConnectorLoop],
        stop: asyncio.Event,
    ) -> None:
        self._make_loop = make_loop
        self._stop = stop
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self._failure: BaseException | None = None
        self.failed = asyncio.Event()

    @property
    def failure(self) -> BaseException | None:
        return self._failure

    async def start(self) -> None:
        async with self._lock:
            if self._closed or self._stop.is_set() or self._task is not None:
                return
            self._task = asyncio.create_task(self._run_once())

    async def reconnect(self) -> None:
        """Restart the loop so the server receives state with or without the screen."""
        async with self._lock:
            if self._closed or self._stop.is_set() or self._failure is not None:
                return
            previous = self._task
            self._task = None
            if previous is not None:
                await _cancel_task(previous)
            if self._closed or self._stop.is_set() or self._failure is not None:
                return
            self._task = asyncio.create_task(self._run_once())

    async def stop(self) -> None:
        async with self._lock:
            self._closed = True
            task = self._task
            self._task = None
            if task is not None:
                await _cancel_task(task)

    async def _run_once(self) -> None:
        try:
            await self._make_loop().run(self._stop)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - reported through run_loop after cleanup
            self._failure = error
            self._stop.set()
            self.failed.set()


async def _cancel_task(task: asyncio.Task[None]) -> None:
    if task is asyncio.current_task() or task.done():
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        return


class DesktopSession:
    """One paired person's desktop screen host and its terminal controls."""

    def __init__(
        self,
        host: DesktopScreenHost,
        *,
        connector_id: str,
        user_id: str,
        terminal: TextIO,
        answers: TextIO,
    ) -> None:
        self._host = host
        self._connector_id = connector_id
        self._user_id = user_id
        self._terminal = cast("_WritableTerminal", terminal)
        self._answers = answers
        self._bridge = DesktopConnector(host, connector_id)
        self._closed = False
        self._changed: Callable[[], None] | None = None

    @property
    def host(self) -> DesktopScreenHost:
        return self._host

    @property
    def bridge(self) -> DesktopConnector:
        return self._bridge

    async def open(self) -> None:
        await self._host.open(self._user_id)

    async def enable(self) -> None:
        if not self._host.state.allowed:
            await self._host.set_allowed(True)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._host.reconnect = None
        self._close_pending_prompts()
        try:
            await self._host.close()
        finally:
            self._host.dispose()

    async def run_loop(
        self,
        make_loop: Callable[[], ConnectorLoop],
        stop: asyncio.Event,
    ) -> None:
        runner = ConnectorLoopRunner(make_loop, stop)
        self._host.reconnect = runner.reconnect
        await runner.start()
        controls_task = asyncio.create_task(self.controls(stop))
        failed_task = asyncio.create_task(runner.failed.wait())
        try:
            done, _pending = await asyncio.wait(
                {controls_task, failed_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if failed_task in done and runner.failure is not None:
                raise runner.failure
            if controls_task in done:
                controls_task.result()
        finally:
            stop.set()
            for task in (controls_task, failed_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(controls_task, failed_task, return_exceptions=True)
            self._host.reconnect = None
            await runner.stop()

    async def controls(self, stop: asyncio.Event) -> None:
        loop = asyncio.get_running_loop()
        wake = asyncio.Event()

        def changed() -> None:
            if loop.is_closed() or self._closed:
                return
            try:
                loop.call_soon_threadsafe(wake.set)
            except RuntimeError:
                return

        reader = _LineReader(self._answers, loop)
        self._changed = changed
        line_task: asyncio.Task[tuple[str | None, str | None]] | None = None
        prompt_id: str | None = None
        last_status: str | None = None
        try:
            self._host.add_changed(changed)
            line_task = asyncio.create_task(reader.read())
            self._terminal.write(CONTROLS_HELP)
            self._terminal.flush()
            while not stop.is_set():
                wake.clear()
                state = self._host.state
                status = _status_line(state)
                if status is not None and status != last_status:
                    self._terminal.write(f"{status}\n")
                    self._terminal.flush()
                last_status = status
                request = state.asking[0] if state.asking else None
                if request is None:
                    prompt_id = None
                elif request.id != prompt_id:
                    prompt_id = request.id
                    self._terminal.write(_ask_prompt(request))
                    self._terminal.flush()

                reader.prompt = prompt_id
                if line_task is None:
                    line_task = asyncio.create_task(reader.read())
                wake_task = asyncio.create_task(wake.wait())
                stop_task = asyncio.create_task(stop.wait())
                try:
                    done, _pending = await asyncio.wait(
                        {line_task, wake_task, stop_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    for helper in (wake_task, stop_task):
                        if not helper.done():
                            helper.cancel()
                    await asyncio.gather(wake_task, stop_task, return_exceptions=True)

                if stop.is_set():
                    break
                if line_task not in done:
                    continue

                line, shown_prompt = line_task.result()
                line_task = None
                if line is None:
                    self._terminal.write("\nInput closed. Disconnecting.\n")
                    self._terminal.flush()
                    stop.set()
                    break

                if line.strip().lower() in {"foreground on", "foreground off"}:
                    enabled = line.strip().lower() == "foreground on"
                    await self._host.set_take_over(enabled)
                    self._terminal.write(
                        "Foreground input allowed.\n" if enabled else "Foreground input disabled.\n"
                    )
                    self._terminal.flush()
                    continue
                last_status = self._handle_line(
                    line,
                    stop,
                    shown_prompt,
                    last_status,
                )
                if stop.is_set():
                    break
        finally:
            if self._changed is not None:
                self._host.remove_changed(self._changed)
                self._changed = None
            if line_task is not None:
                line_task.cancel()
                await asyncio.gather(line_task, return_exceptions=True)
            reader.close()
            self._close_pending_prompts()

    def _close_pending_prompts(self) -> None:
        try:
            for request in self._host.state.asking:
                self._host.answer(request.id, None)
        except Exception:  # noqa: BLE001 - cleanup must not hide the original failure
            return

    def _handle_line(
        self,
        line: str,
        stop: asyncio.Event,
        prompt_id: str | None,
        last_status: str | None,
    ) -> str | None:
        command = line.strip().lower()
        if command in _DISCONNECT_WORDS:
            self._terminal.write("Disconnecting.\n")
            self._terminal.flush()
            stop.set()
            return last_status
        if command in _PAUSE_WORDS:
            self._host.pause()
            return self._announce_control(last_status, "Screen paused. Type r to resume.")
        if command in _RESUME_WORDS:
            self._host.resume()
            return self._announce_control(last_status, "Screen resumed.")
        if command in _HELP_WORDS:
            self._terminal.write(CONTROLS_HELP)
            self._terminal.flush()
            return last_status

        state = self._host.state
        request = state.asking[0] if state.asking else None
        if request is not None and request.id == prompt_id:
            answer = _answer_for(command)
            if answer is not None:
                self._host.answer(request.id, answer)
                return last_status
            self._terminal.write(PROMPT_HELP)
            self._terminal.write(_ask_prompt(request))
            self._terminal.flush()
            return last_status

        self._terminal.write(COMMANDS_HELP)
        self._terminal.flush()
        return last_status

    def _announce_control(self, last_status: str | None, fallback: str) -> str | None:
        status = _status_line(self._host.state)
        message = status if status is not None else fallback
        if message != last_status:
            self._terminal.write(f"{message}\n")
            self._terminal.flush()
        return status


def _label(value: str) -> str:
    # Terminal escape sequences and line breaks must never become part of the prompt.
    return "".join(c if c.isprintable() and c != '"' else "?" for c in value.strip())[:160]


def _status_line(state: ScreenState) -> str | None:
    parts: list[str] = []
    if state.problem is not None:
        parts.append(f"Screen problem: {_label(state.problem)}")
    if state.paused:
        parts.append("Screen paused. Type r to resume.")
    if state.bot is not None:
        if state.app is not None:
            parts.append(f'Bot "{_label(state.bot)}" is using "{_label(state.app)}".')
        else:
            parts.append(f'Bot "{_label(state.bot)}" is using the screen.')
    elif state.in_use:
        parts.append("A bot is using the screen.")
    if state.problem is None and (not state.allowed or state.readiness.value != "ready"):
        failed = [
            check.finding.value
            for check in state.checks
            if not check.passed and check.finding.value != "not_checked_yet"
        ]
        details = ", ".join(failed) or state.readiness.value
        parts.append(f"The screen is off ({details.replace('_', ' ')}).")
    return " ".join(parts) or None


def _ask_prompt(request: ScreenAppRequest) -> str:
    bot = _label(request.bot) or "A bot"
    app = _label(request.app) or "an app"
    return f'"{bot}" wants to use "{app}". Allow? [y] once, [a] this session, [n] deny: '


def _answer_for(command: str) -> ScreenAppAnswer | None:
    if command in _APPROVE_WORDS:
        return ScreenAppAnswer.ALLOW_ONCE
    if command in _ALWAYS_WORDS:
        return ScreenAppAnswer.ALWAYS_ALLOW
    if command in _DENY_WORDS:
        return ScreenAppAnswer.DONT_ALLOW
    return None
