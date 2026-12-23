"""Opt-in interactive desktop screen controls for the connector CLI, tested offline."""

from __future__ import annotations

import asyncio
import io
import queue
import sys
import threading
import time
import types
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar, Self, TextIO, cast
from uuid import uuid4

import pytest

from drover.connector_cli import cli
from drover.connector_cli.desktop import (
    SCREEN_NEEDS_TERMINAL_SENTENCE,
    DesktopSession,
    create_desktop_host,
    is_interactive_terminal,
    require_interactive_terminal,
)
from drover.connector_cli.errors import CliUsageError, ConnectorRefusedError, ConnectorRemovedError
from drover.connector_cli.local_process import screen_shell
from drover.connector_cli.models import (
    CliSettings,
    ConnectorCredential,
    ConnectorSettings,
    JobOutcome,
)
from drover.connector_cli.screens import ScreenCaller
from drover.connector_cli.store import FileTokenStore, save_cli_settings
from drover.desktop_screen.checks import (
    ScreenAppRequest,
    ScreenReadiness,
    ScreenState,
)
from drover.desktop_screen.connector import DesktopConnector
from drover.desktop_screen.host import DesktopScreenHost
from drover.desktop_screen.models import ScreenAppAnswer

ORIGIN = "http://127.0.0.1:8080"
CONNECTOR_ID = "connector-sample-1"
USER_ID = "Sample person"


class TTYStringIO(io.StringIO):
    def isatty(self) -> bool:
        return True


class FakeInput:
    """A TTY-like line stream that can be fed from the test."""

    def __init__(self) -> None:
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._closed = threading.Event()
        self._eof_sent = False

    def isatty(self) -> bool:
        return True

    def feed(self, line: str) -> None:
        self._lines.put(line if line.endswith("\n") else f"{line}\n")

    def eof(self) -> None:
        if not self._eof_sent:
            self._eof_sent = True
            self._lines.put(None)

    def readline(self) -> str:
        while not self._closed.is_set():
            try:
                line = self._lines.get(timeout=0.02)
            except queue.Empty:
                continue
            return "" if line is None else line
        return ""

    def close(self) -> None:
        self._closed.set()


class BlockedInput:
    """A TTY-like stream whose readline blocks until the test releases it."""

    def __init__(self) -> None:
        self.release = threading.Event()

    def isatty(self) -> bool:
        return True

    def readline(self) -> str:
        self.release.wait(5)
        return ""


class FakeHost:
    """A mocked DesktopScreenHost with just the state and methods the CLI UI uses."""

    def __init__(self, *, allowed: bool = False) -> None:
        self.state = ScreenState(
            readiness=ScreenReadiness.READY,
            allowed=allowed,
            take_over=False,
            apps=(),
        )
        self.jobs: object = None
        self.reconnect: Callable[[], Any] | None = None
        self.opened: list[str] = []
        self.closed = False
        self.disposed = False
        self.allowed_calls: list[bool] = []
        self.answers: list[tuple[str, ScreenAppAnswer | None]] = []
        self.pause_calls = 0
        self.resume_calls = 0
        self._callbacks: list[Callable[[], None]] = []
        self._removed: list[Callable[[], None]] = []
        self._lock = threading.Lock()

    def add_changed(self, callback: Callable[[], None]) -> None:
        with self._lock:
            self._callbacks.append(callback)

    def remove_changed(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)
            self._removed.append(callback)

    def announce(self) -> None:
        with self._lock:
            callbacks = list(self._callbacks)
        for callback in callbacks:
            callback()

    def update(self, **changes: Any) -> None:
        self.state = replace(self.state, **changes)
        self.announce()

    async def open(self, user_id: str) -> None:
        self.opened.append(user_id)

    async def set_allowed(self, allowed: bool) -> None:
        self.allowed_calls.append(allowed)
        self.update(allowed=allowed)

    async def close(self) -> None:
        self.closed = True
        self.announce()

    def dispose(self) -> None:
        self.disposed = True

    def pause(self) -> None:
        self.pause_calls += 1
        self.update(paused=True)

    def resume(self) -> None:
        self.resume_calls += 1
        self.update(paused=False)

    def answer(self, request_id: str, choice: ScreenAppAnswer | None) -> None:
        self.answers.append((request_id, choice))
        remaining = tuple(request for request in self.state.asking if request.id != request_id)
        if len(remaining) != len(self.state.asking):
            self.update(asking=remaining)


def _session(
    host: FakeHost,
    *,
    terminal: TextIO | None = None,
    answers: FakeInput | None = None,
) -> tuple[DesktopSession, TTYStringIO, FakeInput]:
    screen_terminal = terminal if terminal is not None else TTYStringIO()
    input_stream = answers if answers is not None else FakeInput()
    session = DesktopSession(
        cast("DesktopScreenHost", host),
        connector_id=CONNECTOR_ID,
        user_id=USER_ID,
        terminal=screen_terminal,
        answers=cast("TextIO", input_stream),
    )
    assert isinstance(screen_terminal, io.StringIO)
    return session, cast("TTYStringIO", screen_terminal), input_stream


async def _wait_until(condition: Callable[[], bool], limit_seconds: float = 2.0) -> None:
    deadline = time.monotonic() + limit_seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition was not met in time")
        await asyncio.sleep(0.005)


def test_parse_arguments_accepts_opt_in_screen_and_usage_lists_it() -> None:
    default = cli.parse_arguments([])
    explicit = cli.parse_arguments(["--allow-screen", "--folder", "/srv/site"])
    pairing = cli.parse_arguments(["https://drover.example", "ABCD-EFGH-JKLM", "--allow-screen"])
    assert default.allow_screen is False
    assert explicit.allow_screen is True
    assert explicit.allow_routines is False
    assert explicit.allow_shared is False
    assert pairing.allow_screen is True
    assert "--allow-screen" in cli.USAGE
    with pytest.raises(CliUsageError):
        cli.parse_arguments(["--disconnect", "--allow-screen"])


def test_interactive_terminal_requires_both_streams_to_be_a_tty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tty = TTYStringIO()
    plain = io.StringIO()
    assert is_interactive_terminal(tty, cast("TextIO", tty)) is True
    assert is_interactive_terminal(plain, plain) is False
    assert is_interactive_terminal(tty, plain) is False
    assert is_interactive_terminal(plain, tty) is False
    with pytest.raises(ConnectorRefusedError) as error:
        require_interactive_terminal(tty, plain)
    assert str(error.value) == SCREEN_NEEDS_TERMINAL_SENTENCE

    def broken_isatty() -> bool:
        raise OSError("closed")

    broken = io.StringIO()
    monkeypatch.setattr(broken, "isatty", broken_isatty)
    assert is_interactive_terminal(broken, tty) is False


def test_create_desktop_host_uses_the_lazy_platform_factory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = FakeHost()
    calls: list[int] = []

    def create_host() -> FakeHost:
        calls.append(1)
        return host

    module = types.ModuleType("drover.desktop_screen.platform_host")
    module.create_host = create_host  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "drover.desktop_screen.platform_host", module)
    assert create_desktop_host() is cast("DesktopScreenHost", host)
    assert calls == [1]


def test_create_desktop_host_refuses_when_the_factory_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = types.ModuleType("drover.desktop_screen.platform_host")
    monkeypatch.setitem(sys.modules, "drover.desktop_screen.platform_host", module)
    with pytest.raises(ConnectorRefusedError):
        create_desktop_host()


async def test_session_binds_host_open_user_and_bridge_connector_id() -> None:
    host = FakeHost(allowed=False)
    session, _terminal, _input = _session(host)
    assert isinstance(session.bridge, DesktopConnector)
    assert session.bridge.connector_id == CONNECTOR_ID
    assert session.bridge.host is cast("DesktopScreenHost", host)
    await session.open()
    assert host.opened == [USER_ID]
    await session.enable()
    assert host.allowed_calls == [True]
    await session.enable()
    assert host.allowed_calls == [True]
    await session.close()
    await session.close()
    assert host.closed is True
    assert host.disposed is True
    assert host.reconnect is None


async def test_controls_shows_pending_app_and_bot_and_needs_an_explicit_answer() -> None:
    host = FakeHost(allowed=True)
    request = ScreenAppRequest("request-1", "Sample bot", "Mail")
    host.update(asking=(request,), in_use=True, bot="Sample bot")
    session, terminal, input_stream = _session(host)
    stop = asyncio.Event()
    task = asyncio.create_task(session.controls(stop))
    try:
        await _wait_until(
            lambda: '"Sample bot"' in terminal.getvalue() and '"Mail"' in terminal.getvalue()
        )
        prompt_line = next(line for line in terminal.getvalue().splitlines() if '"Mail"' in line)
        assert "[y] once" in prompt_line and "[n] deny" in prompt_line

        input_stream.feed("")
        input_stream.feed("maybe\n")
        await _wait_until(lambda: terminal.getvalue().count('wants to use "Mail"') >= 3)
        assert host.answers == []

        input_stream.feed("y\n")
        await _wait_until(lambda: len(host.answers) == 1)
        assert host.answers[0] == ("request-1", ScreenAppAnswer.ALLOW_ONCE)

        stop.set()
        await asyncio.wait_for(task, timeout=2)
    finally:
        if not task.done():
            stop.set()
            await asyncio.gather(task, return_exceptions=True)
        input_stream.close()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a\n", ScreenAppAnswer.ALWAYS_ALLOW),
        ("n\n", ScreenAppAnswer.DONT_ALLOW),
        ("deny\n", ScreenAppAnswer.DONT_ALLOW),
    ],
)
async def test_controls_answers_approve_always_and_deny(
    text: str, expected: ScreenAppAnswer
) -> None:
    host = FakeHost(allowed=True)
    request = ScreenAppRequest("request-2", "Other bot", "Notes")
    host.update(asking=(request,), in_use=True, bot="Other bot")
    session, terminal, input_stream = _session(host)
    stop = asyncio.Event()
    task = asyncio.create_task(session.controls(stop))
    try:
        await _wait_until(lambda: '"Other bot"' in terminal.getvalue())
        input_stream.feed(text)
        await _wait_until(lambda: len(host.answers) == 1)
        assert host.answers == [("request-2", expected)]
        stop.set()
        await asyncio.wait_for(task, timeout=2)
    finally:
        if not task.done():
            stop.set()
            await asyncio.gather(task, return_exceptions=True)
        input_stream.close()


async def test_pause_and_resume_are_immediate_even_while_an_app_prompt_waits() -> None:
    host = FakeHost(allowed=True)
    request = ScreenAppRequest("request-3", "Sample bot", "Mail")
    host.update(asking=(request,), in_use=True, bot="Sample bot", app="Mail")
    session, terminal, input_stream = _session(host)
    stop = asyncio.Event()
    task = asyncio.create_task(session.controls(stop))
    try:
        await _wait_until(lambda: '"Mail"' in terminal.getvalue())
        input_stream.feed("p\n")
        await _wait_until(lambda: host.pause_calls == 1)
        assert host.answers == []
        assert "paused" in terminal.getvalue().lower()

        input_stream.feed("r\n")
        await _wait_until(lambda: host.resume_calls == 1)
        assert host.answers == []
        assert '"Mail"' in terminal.getvalue()

        input_stream.feed("n\n")
        await _wait_until(lambda: len(host.answers) == 1)
        assert host.answers == [("request-3", ScreenAppAnswer.DONT_ALLOW)]
        stop.set()
        await asyncio.wait_for(task, timeout=2)
    finally:
        if not task.done():
            stop.set()
            await asyncio.gather(task, return_exceptions=True)
        input_stream.close()


async def test_disconnect_is_immediate_and_releases_a_pending_prompt() -> None:
    host = FakeHost(allowed=True)
    request = ScreenAppRequest("request-4", "Sample bot", "Mail")
    host.update(asking=(request,), in_use=True, bot="Sample bot")
    session, terminal, input_stream = _session(host)
    stop = asyncio.Event()
    task = asyncio.create_task(session.controls(stop))
    try:
        await _wait_until(lambda: '"Mail"' in terminal.getvalue())
        started = time.monotonic()
        input_stream.feed("d\n")
        await asyncio.wait_for(task, timeout=2)
        assert time.monotonic() - started < 1.5
        assert stop.is_set()
        assert "Disconnecting." in terminal.getvalue()
        assert host.answers == [("request-4", None)]
        assert host._callbacks == []
    finally:
        input_stream.close()


async def test_eof_disconnects_and_cleans_up_pending_prompt() -> None:
    host = FakeHost(allowed=True)
    request = ScreenAppRequest("request-5", "Sample bot", "Mail")
    host.update(asking=(request,), in_use=True, bot="Sample bot")
    session, terminal, input_stream = _session(host)
    stop = asyncio.Event()
    task = asyncio.create_task(session.controls(stop))
    try:
        await _wait_until(lambda: '"Mail"' in terminal.getvalue())
        input_stream.eof()
        await asyncio.wait_for(task, timeout=2)
        assert stop.is_set()
        assert "Input closed" in terminal.getvalue()
        assert host.answers == [("request-5", None)]
        assert host._callbacks == []
    finally:
        input_stream.close()


async def test_controls_do_not_block_the_loop_or_wait_for_blocked_input_on_shutdown() -> None:
    host = FakeHost(allowed=True)
    blocked = BlockedInput()
    session = DesktopSession(
        cast("DesktopScreenHost", host),
        connector_id=CONNECTOR_ID,
        user_id=USER_ID,
        terminal=TTYStringIO(),
        answers=cast("TextIO", blocked),
    )
    stop = asyncio.Event()
    task = asyncio.create_task(session.controls(stop))
    try:
        await _wait_until(lambda: bool(host._callbacks))
        ticks = 0
        for _ in range(5):
            await asyncio.sleep(0.005)
            ticks += 1
        assert ticks == 5
        assert not task.done()

        stop.set()
        await asyncio.wait_for(task, timeout=1)
        assert task.done()
        assert host.answers == []
        assert host._callbacks == []
    finally:
        blocked.release.set()
        if not task.done():
            await asyncio.gather(task, return_exceptions=True)


async def test_controls_cleanup_when_terminal_fails() -> None:
    class FailingTerminal(TTYStringIO):
        def write(self, text: str) -> int:
            if "wants to use" in text or "Screen controls" in text:
                raise OSError("terminal gone")
            return super().write(text)

    host = FakeHost(allowed=True)
    request = ScreenAppRequest("request-6", "Sample bot", "Mail")
    host.update(asking=(request,), in_use=True, bot="Sample bot")
    session, terminal, input_stream = _session(host, terminal=FailingTerminal())
    stop = asyncio.Event()
    task = asyncio.create_task(session.controls(stop))
    try:
        with pytest.raises(OSError):
            await asyncio.wait_for(task, timeout=2)
        assert host._callbacks == []
        assert host.answers == [("request-6", None)]
        assert not terminal.closed
    finally:
        input_stream.close()


class FakeJobs:
    async def offered(self) -> object:
        from drover.desktop_screen.models import ConnectorScreenItem

        return ConnectorScreenItem(1280, 720, "windows")


class FakeApi:
    def __init__(self, origin: str, tokens: object) -> None:
        self.origin = origin
        self.tokens = tokens

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_error: object) -> None:
        return None


class FakeLoop:
    instances: ClassVar[list[FakeLoop]] = []

    def __init__(
        self,
        api: object,
        settings: ConnectorSettings,
        guard: object,
        tokens: object,
        logger: object,
        *,
        screen: object = None,
        shell: object = None,
    ) -> None:
        self.screen = screen
        self.shell = shell
        self.stop: asyncio.Event | None = None
        self.started = asyncio.Event()
        FakeLoop.instances.append(self)

    async def run(self, stop: asyncio.Event) -> None:
        self.stop = stop
        self.started.set()
        await stop.wait()


class RaisingLoop(FakeLoop):
    async def run(self, stop: asyncio.Event) -> None:
        self.stop = stop
        self.started.set()
        raise ConnectorRemovedError()


@pytest.fixture(autouse=True)
def _reset_fake_loops() -> Iterator[None]:
    FakeLoop.instances.clear()
    yield
    FakeLoop.instances.clear()


async def _paired_config(tmp_path: Path) -> Path:
    config = tmp_path / "config"
    site = tmp_path / "site"
    site.mkdir()
    tokens = FileTokenStore(config / "credential.json")
    await tokens.save(
        ConnectorCredential(
            origin=ORIGIN,
            refresh_token=f"r-{uuid4().hex}",
            connector_id=CONNECTOR_ID,
            connector_name="Test laptop",
            account_name=USER_ID,
            space_name="Sample space",
        )
    )
    await save_cli_settings(
        config / "connector.json",
        CliSettings(origin=ORIGIN, folders=(str(site),)),
    )
    return config


def _install_platform_factory(
    monkeypatch: pytest.MonkeyPatch, host: FakeHost, calls: list[int] | None = None
) -> None:
    created = calls if calls is not None else []

    def create_host() -> FakeHost:
        created.append(1)
        return host

    module = types.ModuleType("drover.desktop_screen.platform_host")
    module.create_host = create_host  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "drover.desktop_screen.platform_host", module)


async def test_cli_opt_in_shows_prompt_answers_it_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = await _paired_config(tmp_path)
    host = FakeHost(allowed=False)
    host.jobs = FakeJobs()
    _install_platform_factory(monkeypatch, host)
    monkeypatch.setattr(cli, "ConnectorApi", FakeApi)
    monkeypatch.setattr(cli, "ConnectorLoop", FakeLoop)
    terminal = TTYStringIO()
    input_stream = FakeInput()
    stop = asyncio.Event()
    running = asyncio.create_task(
        cli.run_async(
            ["--allow-screen"],
            terminal=cast("TextIO", terminal),
            errors=io.StringIO(),
            answers=cast("TextIO", input_stream),
            stop=stop,
            config_folder=config,
        )
    )
    try:
        await _wait_until(lambda: len(FakeLoop.instances) == 1)
        loop = FakeLoop.instances[0]
        # On a Mac a command must not have this program's use of the screen.
        assert loop.shell == screen_shell()
        assert host.opened == [USER_ID]
        assert host.allowed_calls == [True]
        assert isinstance(loop.screen, DesktopConnector)
        assert loop.screen.connector_id == CONNECTOR_ID
        assert loop.screen.host is cast("DesktopScreenHost", host)
        assert await loop.screen.offered() == {
            "width": 1280,
            "height": 720,
            "platform": "windows",
        }

        request = ScreenAppRequest("request-7", "Sample bot", "Mail")
        host.update(asking=(request,), in_use=True, bot="Sample bot")
        await _wait_until(lambda: '"Sample bot"' in terminal.getvalue())
        assert '"Mail"' in terminal.getvalue()
        input_stream.feed("y\n")
        await _wait_until(lambda: host.answers == [("request-7", ScreenAppAnswer.ALLOW_ONCE)])

        input_stream.feed("d\n")
        assert await asyncio.wait_for(running, timeout=3) == 0
        assert stop.is_set()
        assert host.closed is True
        assert host.disposed is True
        assert host.reconnect is None
        assert "Connected to 127.0.0.1." in terminal.getvalue()
    finally:
        input_stream.close()
        if not running.done():
            stop.set()
            await asyncio.gather(running, return_exceptions=True)


async def test_cli_reconnect_restarts_the_loop_for_updated_screen_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = await _paired_config(tmp_path)
    host = FakeHost(allowed=False)
    host.jobs = FakeJobs()
    _install_platform_factory(monkeypatch, host)
    monkeypatch.setattr(cli, "ConnectorApi", FakeApi)
    monkeypatch.setattr(cli, "ConnectorLoop", FakeLoop)
    terminal = TTYStringIO()
    input_stream = FakeInput()
    stop = asyncio.Event()
    running = asyncio.create_task(
        cli.run_async(
            ["--allow-screen"],
            terminal=cast("TextIO", terminal),
            errors=io.StringIO(),
            answers=cast("TextIO", input_stream),
            stop=stop,
            config_folder=config,
        )
    )
    try:
        await _wait_until(lambda: len(FakeLoop.instances) == 1)
        reconnect = host.reconnect
        assert reconnect is not None
        await reconnect()
        await _wait_until(lambda: len(FakeLoop.instances) == 2)
        assert FakeLoop.instances[1].screen is FakeLoop.instances[0].screen
        input_stream.feed("d\n")
        assert await asyncio.wait_for(running, timeout=3) == 0
        assert host.closed is True and host.disposed is True
    finally:
        input_stream.close()
        if not running.done():
            stop.set()
            await asyncio.gather(running, return_exceptions=True)


async def test_cli_eof_disconnects_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = await _paired_config(tmp_path)
    host = FakeHost(allowed=True)
    host.jobs = FakeJobs()
    _install_platform_factory(monkeypatch, host)
    monkeypatch.setattr(cli, "ConnectorApi", FakeApi)
    monkeypatch.setattr(cli, "ConnectorLoop", FakeLoop)
    terminal = TTYStringIO()
    input_stream = FakeInput()
    stop = asyncio.Event()
    running = asyncio.create_task(
        cli.run_async(
            ["--allow-screen"],
            terminal=cast("TextIO", terminal),
            errors=io.StringIO(),
            answers=cast("TextIO", input_stream),
            stop=stop,
            config_folder=config,
        )
    )
    try:
        await _wait_until(lambda: len(FakeLoop.instances) == 1)
        request = ScreenAppRequest("request-8", "Sample bot", "Mail")
        host.update(asking=(request,), in_use=True, bot="Sample bot")
        await _wait_until(lambda: '"Sample bot"' in terminal.getvalue())
        input_stream.eof()
        assert await asyncio.wait_for(running, timeout=3) == 0
        assert stop.is_set()
        assert host.closed is True and host.disposed is True
        assert host.answers == [("request-8", None)]
    finally:
        input_stream.close()
        if not running.done():
            stop.set()
            await asyncio.gather(running, return_exceptions=True)


async def test_cli_loop_error_stops_controls_and_cleans_up_promptly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = await _paired_config(tmp_path)
    host = FakeHost(allowed=True)
    host.jobs = FakeJobs()
    request = ScreenAppRequest("request-9", "Sample bot", "Mail")
    host.update(asking=(request,), in_use=True, bot="Sample bot")
    _install_platform_factory(monkeypatch, host)
    monkeypatch.setattr(cli, "ConnectorApi", FakeApi)
    monkeypatch.setattr(cli, "ConnectorLoop", RaisingLoop)
    terminal = TTYStringIO()
    blocked = BlockedInput()
    stop = asyncio.Event()
    errors = io.StringIO()
    started = time.monotonic()
    running = asyncio.create_task(
        cli.run_async(
            ["--allow-screen"],
            terminal=cast("TextIO", terminal),
            errors=errors,
            answers=cast("TextIO", blocked),
            stop=stop,
            config_folder=config,
        )
    )
    try:
        code = await asyncio.wait_for(running, timeout=3)
        assert time.monotonic() - started < 2.0
        assert code == 3
        assert errors.getvalue() == f"{ConnectorRemovedError.SENTENCE}\n"
        assert stop.is_set()
        assert host.closed is True and host.disposed is True
        assert host.reconnect is None
        assert host.answers == [("request-9", None)]
    finally:
        blocked.release.set()
        if not running.done():
            stop.set()
            await asyncio.gather(running, return_exceptions=True)


async def test_cli_refuses_screen_opt_in_without_a_tty_before_creating_a_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created: list[int] = []
    _install_platform_factory(monkeypatch, FakeHost(), created)
    errors = io.StringIO()
    code = await cli.run_async(
        ["--allow-screen"],
        terminal=cast("TextIO", io.StringIO()),
        errors=errors,
        answers=cast("TextIO", io.StringIO()),
        stop=asyncio.Event(),
        config_folder=tmp_path,
    )
    assert code == 1
    assert errors.getvalue() == f"{SCREEN_NEEDS_TERMINAL_SENTENCE}\n"
    assert created == []


async def test_default_cli_stays_unchanged_and_never_creates_a_desktop_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = await _paired_config(tmp_path)
    created: list[int] = []
    _install_platform_factory(monkeypatch, FakeHost(), created)
    monkeypatch.setattr(cli, "ConnectorApi", FakeApi)
    monkeypatch.setattr(cli, "ConnectorLoop", FakeLoop)
    terminal = io.StringIO()
    stop = asyncio.Event()
    running = asyncio.create_task(
        cli.run_async(
            [],
            terminal=cast("TextIO", terminal),
            errors=io.StringIO(),
            answers=cast("TextIO", io.StringIO()),
            stop=stop,
            config_folder=config,
        )
    )
    try:
        await _wait_until(lambda: len(FakeLoop.instances) == 1)
        assert FakeLoop.instances[0].screen is None
        assert created == []
        assert "Screen controls" not in terminal.getvalue()
        stop.set()
        assert await asyncio.wait_for(running, timeout=3) == 0
    finally:
        if not running.done():
            stop.set()
            await asyncio.gather(running, return_exceptions=True)


async def test_default_cli_passes_an_injected_screen_host_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class InjectedScreen:
        async def offered(self) -> dict[str, object] | None:
            return None

        async def execute(self, kind: str, request: object, caller: ScreenCaller) -> JobOutcome:
            return JobOutcome({"error": "unused"}, True)

    config = await _paired_config(tmp_path)
    created: list[int] = []
    _install_platform_factory(monkeypatch, FakeHost(), created)
    monkeypatch.setattr(cli, "ConnectorApi", FakeApi)
    monkeypatch.setattr(cli, "ConnectorLoop", FakeLoop)
    injected = InjectedScreen()
    stop = asyncio.Event()
    running = asyncio.create_task(
        cli.run_async(
            [],
            terminal=cast("TextIO", io.StringIO()),
            errors=io.StringIO(),
            answers=cast("TextIO", io.StringIO()),
            stop=stop,
            config_folder=config,
            screen=injected,
        )
    )
    try:
        await _wait_until(lambda: len(FakeLoop.instances) == 1)
        assert FakeLoop.instances[0].screen is injected
        assert created == []
        stop.set()
        assert await asyncio.wait_for(running, timeout=3) == 0
    finally:
        if not running.done():
            stop.set()
            await asyncio.gather(running, return_exceptions=True)


async def test_prompts_do_not_render_terminal_controls_or_spoof_another_line() -> None:
    host = FakeHost(allowed=True)
    request = ScreenAppRequest("id", "Bot\x1b[2J", "App\nAllow?\rnext")
    host.update(asking=(request,))
    session, terminal, stream = _session(host)
    stop = asyncio.Event()
    task = asyncio.create_task(session.controls(stop))
    try:
        await _wait_until(lambda: "wants to use" in terminal.getvalue())
        assert "\x1b" not in terminal.getvalue()
        assert "App?Allow??next" in terminal.getvalue()
    finally:
        stop.set()
        stream.close()
        await asyncio.wait_for(task, timeout=2)
