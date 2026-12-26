"""Offline tests for the Windows desktop screen callbacks.

Every Win32 call is scripted through a fake; no real desktop, hot key, process or session
is read or changed.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable

import pytest

from drover.desktop_screen import sentences, windows_host
from drover.desktop_screen.checks import (
    ScreenFacts,
    ScreenReadiness,
    screen_obstacle,
    screen_platform_report,
)
from drover.desktop_screen.driver_screen import ScreenSystem
from drover.desktop_screen.driver_source import StopKey
from drover.desktop_screen.windows_host import (
    WindowsStopKey,
    current_session,
    is_elevated,
    is_locked,
    program_of,
    screen_facts,
    screen_system,
)

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MESSAGE_HOLD = 0x8001
MESSAGE_LET_GO = 0x8002
HOTKEY_ID = 0x4452


def _wait_for(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("condition was not met before the timeout")
        time.sleep(0.002)


class FakeWin32:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.failures: set[str] = set()
        self.process_handle: int | None = 10
        self.image_path: str | None = "C:\\Apps\\Sample.exe"
        self.self_process: int = 1
        self.self_token: int | None = 2
        self.process_token: int | None = 3
        self.self_elevated: bool | None = False
        self.process_elevated: bool | None = False
        self.desktop_handle: int | None = 4
        self.pid: int = 55
        self.session: int | None = 1
        self.thread: int = 7
        self.flags: int | None = 0x4

    def _record(self, name: str, *args: object) -> None:
        self.calls.append((name, args))
        if name in self.failures:
            raise OSError(f"{name} failed")

    def count(self, name: str) -> int:
        return sum(1 for call, _ in self.calls if call == name)

    def args(self, name: str) -> list[tuple[object, ...]]:
        return [args for call, args in self.calls if call == name]

    def open_process(self, access: int, inherit: bool, pid: int) -> int | None:
        self._record("open_process", access, inherit, pid)
        return self.process_handle

    def close_handle(self, handle: int) -> None:
        self._record("close_handle", handle)

    def process_image_path(self, process: int) -> str | None:
        self._record("process_image_path", process)
        return self.image_path

    def current_process(self) -> int:
        self._record("current_process")
        return self.self_process

    def open_process_token(self, process: int, access: int) -> int | None:
        self._record("open_process_token", process, access)
        if process == self.self_process:
            return self.self_token
        return self.process_token

    def token_is_elevated(self, token: int) -> bool | None:
        self._record("token_is_elevated", token)
        if token == self.self_token:
            return self.self_elevated
        if token == self.process_token:
            return self.process_elevated
        return None

    def open_input_desktop(self, flags: int, inherit: bool, access: int) -> int | None:
        self._record("open_input_desktop", flags, inherit, access)
        return self.desktop_handle

    def close_desktop(self, desktop: int) -> None:
        self._record("close_desktop", desktop)

    def current_process_id(self) -> int:
        self._record("current_process_id")
        return self.pid

    def process_session_id(self, pid: int) -> int | None:
        self._record("process_session_id", pid)
        return self.session

    def window_thread(self, window: int) -> int:
        self._record("window_thread", window)
        return self.thread

    def thread_flags(self, thread: int) -> int | None:
        self._record("thread_flags", thread)
        return self.flags


class FakeStopKeyApi:
    def __init__(self, register_results: list[bool] | None = None) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.failures: set[str] = set()
        self.thread_id = 77
        self._gate = threading.Lock()
        self._register_results = list(register_results) if register_results is not None else []
        self._queue: queue.Queue[tuple[int, int]] = queue.Queue()

    def _record(self, name: str, *args: object) -> None:
        self.calls.append((name, args))
        if name in self.failures:
            raise OSError(f"{name} failed")

    def count(self, name: str) -> int:
        return sum(1 for call, _ in self.calls if call == name)

    def args(self, name: str) -> list[tuple[object, ...]]:
        return [args for call, args in self.calls if call == name]

    def current_thread_id(self) -> int:
        self._record("current_thread_id")
        return self.thread_id

    def register_hot_key(self, window: int, hotkey_id: int, modifiers: int, key: int) -> bool:
        self._record("register_hot_key", window, hotkey_id, modifiers, key)
        with self._gate:
            if self._register_results:
                return self._register_results.pop(0)
        return True

    def unregister_hot_key(self, window: int, hotkey_id: int) -> bool:
        self._record("unregister_hot_key", window, hotkey_id)
        return True

    def create_queue(self) -> None:
        self._record("create_queue")

    def next_message(self) -> tuple[int, int] | None:
        self._record("next_message")
        message = self._queue.get()
        if message[0] == WM_QUIT:
            return None
        return message

    def post_thread_message(self, thread_id: int, message: int) -> bool:
        self._record("post_thread_message", thread_id, message)
        self._queue.put((message, 0))
        return thread_id == self.thread_id

    def send_hotkey(self, w_param: int = HOTKEY_ID) -> None:
        self._queue.put((WM_HOTKEY, w_param))


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (r"C:\Program Files\Sample\Sample Mail.exe", "Sample Mail"),
        (r"C:\Apps\Mail.EXE", "Mail"),
        (r"C:\Apps\helper", "helper"),
        ("/opt/apps/tool.exe", "tool"),
        (r"C:\Apps\.exe", None),
        ("C:\\Apps\\", None),
        ("", None),
        ("C:\\Apps\\bad\nname.exe", None),
    ],
)
def test_program_of_reads_process_image_name_and_fails_closed(
    path: str, expected: str | None
) -> None:
    fake = FakeWin32()
    fake.image_path = path

    assert program_of(4242, api=fake) == expected
    assert fake.args("open_process") == [(0x1000, False, 4242)]
    assert fake.args("process_image_path") == [(10,)]
    assert fake.args("close_handle") == [(10,)]


def test_program_of_fails_closed_on_open_query_and_close_failures() -> None:
    fake = FakeWin32()
    fake.process_handle = None
    assert program_of(4242, api=fake) is None
    assert [name for name, _ in fake.calls] == ["open_process"]

    fake = FakeWin32()
    fake.image_path = None
    assert program_of(4242, api=fake) is None
    assert [name for name, _ in fake.calls] == [
        "open_process",
        "process_image_path",
        "close_handle",
    ]

    fake = FakeWin32()
    fake.failures.add("process_image_path")
    assert program_of(4242, api=fake) is None
    assert fake.count("close_handle") == 1

    fake = FakeWin32()
    fake.failures.add("close_handle")
    assert program_of(4242, api=fake) is None

    fake = FakeWin32()
    fake.failures.add("open_process")
    assert program_of(4242, api=fake) is None


@pytest.mark.parametrize("pid", [0, -1, 2_147_483_648, True])
def test_program_of_rejects_invalid_pids_without_calling_win32(pid: int) -> None:
    fake = FakeWin32()
    assert program_of(pid, api=fake) is None
    assert fake.calls == []


def test_screen_callbacks_without_win32_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_host, "_default_api", lambda: None)

    assert program_of(4242) is None
    assert is_locked() is True
    assert is_elevated(4242) is True
    assert current_session() is None


def test_is_locked_reports_open_input_desktop_and_fails_closed() -> None:
    fake = FakeWin32()
    fake.desktop_handle = 77
    assert is_locked(api=fake) is False
    assert fake.args("open_input_desktop") == [(0, False, 0x0001)]
    assert fake.args("close_desktop") == [(77,)]

    fake = FakeWin32()
    fake.desktop_handle = None
    assert is_locked(api=fake) is True
    assert fake.count("close_desktop") == 0

    fake = FakeWin32()
    fake.failures.add("open_input_desktop")
    assert is_locked(api=fake) is True

    fake = FakeWin32()
    fake.failures.add("close_desktop")
    assert is_locked(api=fake) is True


def test_is_elevated_returns_false_when_app_is_elevated_or_window_is_not() -> None:
    fake = FakeWin32()
    fake.self_elevated = True
    fake.process_handle = None
    assert is_elevated(4242, api=fake) is False
    assert fake.count("open_process") == 0
    assert fake.args("close_handle") == [(2,)]

    fake = FakeWin32()
    assert is_elevated(4242, api=fake) is False
    assert fake.args("open_process") == [(0x1000, False, 4242)]
    assert fake.args("open_process_token") == [(1, 0x0008), (10, 0x0008)]
    assert fake.args("token_is_elevated") == [(2,), (3,)]
    assert fake.args("close_handle") == [(2,), (3,), (10,)]


def test_is_elevated_fails_closed_when_self_probe_is_unknown_or_fails() -> None:
    fake = FakeWin32()
    fake.self_token = None
    assert is_elevated(4242, api=fake) is True
    assert fake.count("open_process") == 0

    fake = FakeWin32()
    fake.self_elevated = None
    assert is_elevated(4242, api=fake) is True
    assert fake.count("open_process") == 0
    assert fake.args("close_handle") == [(2,)]

    fake = FakeWin32()
    fake.failures.add("open_process_token")
    assert is_elevated(4242, api=fake) is True
    assert fake.count("open_process") == 0


def test_is_elevated_fails_closed_when_target_probe_is_unknown_or_fails() -> None:
    fake = FakeWin32()
    fake.process_handle = None
    assert is_elevated(4242, api=fake) is True
    assert fake.args("close_handle") == [(2,)]

    fake = FakeWin32()
    fake.process_token = None
    assert is_elevated(4242, api=fake) is True
    assert fake.args("close_handle") == [(2,), (10,)]

    fake = FakeWin32()
    fake.process_elevated = None
    assert is_elevated(4242, api=fake) is True
    assert fake.args("close_handle") == [(2,), (3,), (10,)]

    fake = FakeWin32()
    fake.process_elevated = True
    assert is_elevated(4242, api=fake) is True

    fake = FakeWin32()
    fake.failures.add("token_is_elevated")
    assert is_elevated(4242, api=fake) is True

    fake = FakeWin32()
    fake.failures.add("close_handle")
    assert is_elevated(4242, api=fake) is True


@pytest.mark.parametrize("pid", [0, -1, 2_147_483_648, True])
def test_is_elevated_rejects_invalid_pids_without_calling_win32(pid: int) -> None:
    fake = FakeWin32()
    assert is_elevated(pid, api=fake) is True
    assert fake.calls == []


def test_current_session_probes_this_process_and_fails_closed() -> None:
    fake = FakeWin32()
    fake.pid = 55
    fake.session = 2
    assert current_session(api=fake) == 2
    assert fake.args("current_process_id") == [()]
    assert fake.args("process_session_id") == [(55,)]

    fake.session = 0
    assert current_session(api=fake) == 0

    fake.session = None
    assert current_session(api=fake) is None

    fake = FakeWin32()
    fake.pid = 0
    assert current_session(api=fake) is None
    assert fake.count("process_session_id") == 0

    fake = FakeWin32()
    fake.session = 0x1_0000_0000
    assert current_session(api=fake) is None

    fake = FakeWin32()
    fake.failures.add("process_session_id")
    assert current_session(api=fake) is None

    fake = FakeWin32()
    fake.failures.add("current_process_id")
    assert current_session(api=fake) is None


def test_screen_facts_probes_session_each_time_and_fails_closed_to_session_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_host, "current_version", lambda: (10, 0, 19045))
    fake = FakeWin32()
    fake.session = 2

    facts = screen_facts(r"C:\Users\sample\drover", True, api=fake)
    assert facts == ScreenFacts("windows", 2, r"C:\Users\sample\drover", True, (10, 0, 19045))
    assert screen_platform_report(facts).readiness is ScreenReadiness.READY

    fake.session = 0
    facts = screen_facts(r"C:\Users\sample\drover", True, api=fake)
    assert facts.session == 0
    report = screen_platform_report(facts)
    assert report.readiness is ScreenReadiness.NO_DESKTOP_SESSION
    assert fake.count("process_session_id") == 2

    fake.session = None
    assert screen_facts(r"C:\Users\sample\drover", True, api=fake).session == 0

    fake = FakeWin32()
    fake.session = 2
    protected = screen_facts(r"C:\Program Files\WindowsApps\Sample\driver", True, api=fake)
    assert screen_platform_report(protected).readiness is ScreenReadiness.PROTECTED_FOLDER

    fake = FakeWin32()
    fake.session = None
    assert screen_facts(r"C:\Users\sample\drover", True, api=fake).session == 0


def test_screen_system_wires_win32_callbacks_and_fails_closed_without_win32(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeWin32()
    fake.image_path = r"C:\Apps\Mail.exe"
    fake.desktop_handle = 77
    fake.process_elevated = True

    system = screen_system(fake)
    assert isinstance(system, ScreenSystem)
    assert system.app_of(4242) == "Mail"
    assert system.locked() is False
    assert system.elevated(4242) is True
    assert system.as_png is None
    assert system.as_jpeg is None
    assert system.opening is None

    fake.process_elevated = False
    assert system.elevated(4242) is False

    monkeypatch.setattr(windows_host, "_default_api", lambda: None)
    offline = screen_system()
    assert offline.app_of(4242) is None
    assert offline.locked() is True
    assert offline.elevated(4242) is True


def test_windows_stop_key_registers_esc_only_while_held_and_lets_go() -> None:
    fake = FakeStopKeyApi([True, True, True])
    key = WindowsStopKey(api=fake)
    stop_key: StopKey = key
    assert stop_key.works is True
    assert fake.args("register_hot_key") == [(0, HOTKEY_ID, 0x4000, 0x1B)]
    assert fake.args("unregister_hot_key") == [(0, HOTKEY_ID)]
    assert fake.count("post_thread_message") == 0

    pressed = 0

    def stop() -> None:
        nonlocal pressed
        pressed += 1

    key.pressed = stop
    assert stop_key.pressed is stop
    try:
        key.hold(True)
        _wait_for(lambda: fake.count("register_hot_key") == 2)
        assert fake.args("post_thread_message")[-1] == (77, MESSAGE_HOLD)
        assert fake.args("register_hot_key")[-1] == (0, HOTKEY_ID, 0x4000, 0x1B)
        assert pressed == 0

        fake.send_hotkey(HOTKEY_ID)
        _wait_for(lambda: pressed == 1)

        key.hold(False)
        _wait_for(lambda: fake.count("unregister_hot_key") == 2)
        assert fake.args("post_thread_message")[-1] == (77, MESSAGE_LET_GO)
        assert fake.args("unregister_hot_key")[-1] == (0, HOTKEY_ID)

        fake.send_hotkey(HOTKEY_ID)
        key.hold(True)
        _wait_for(lambda: fake.count("register_hot_key") == 3)
        assert pressed == 1
        fake.send_hotkey(HOTKEY_ID)
        _wait_for(lambda: pressed == 2)
        key.hold(False)
        _wait_for(lambda: fake.count("unregister_hot_key") == 3)
    finally:
        key.dispose()
    assert fake.args("post_thread_message")[-1] == (77, WM_QUIT)


def test_windows_stop_key_ignores_other_hotkey_messages() -> None:
    fake = FakeStopKeyApi([True, True])
    key = WindowsStopKey(api=fake)
    pressed = 0

    def stop() -> None:
        nonlocal pressed
        pressed += 1

    key.pressed = stop
    try:
        key.hold(True)
        _wait_for(lambda: fake.count("register_hot_key") == 2)
        fake.send_hotkey(0x9999)
        key.hold(False)
        _wait_for(lambda: fake.count("unregister_hot_key") == 2)
        assert pressed == 0
    finally:
        key.dispose()


def test_windows_stop_key_dispose_releases_registered_key_and_is_idempotent() -> None:
    fake = FakeStopKeyApi([True, True])
    key = WindowsStopKey(api=fake)
    try:
        key.hold(True)
        _wait_for(lambda: fake.count("register_hot_key") == 2)
    finally:
        key.dispose()

    assert fake.args("post_thread_message")[-1] == (77, WM_QUIT)
    assert fake.args("unregister_hot_key") == [(0, HOTKEY_ID), (0, HOTKEY_ID)]
    posts = fake.count("post_thread_message")
    key.dispose()
    key.hold(True)
    assert fake.count("post_thread_message") == posts
    assert fake.count("register_hot_key") == 2


def test_windows_stop_key_does_not_promise_esc_when_probe_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeStopKeyApi([False])
    with caplog.at_level(logging.INFO):
        key = WindowsStopKey(api=fake)
    try:
        assert key.works is False
        assert fake.args("register_hot_key") == [(0, HOTKEY_ID, 0x4000, 0x1B)]
        assert fake.count("unregister_hot_key") == 0
        key.hold(True)
        key.hold(False)
        assert fake.count("post_thread_message") == 0
    finally:
        key.dispose()
    assert fake.args("post_thread_message") == [(77, WM_QUIT)]
    assert "names Pause only" in caplog.text


def test_windows_stop_key_probe_exception_fails_closed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeStopKeyApi()
    fake.failures.add("current_thread_id")
    with caplog.at_level(logging.INFO):
        key = WindowsStopKey(api=fake)
    try:
        assert key.works is False
        key.hold(True)
        key.dispose()
        assert fake.count("post_thread_message") == 0
    finally:
        key.dispose()
    assert "names Pause only" in caplog.text


def test_windows_stop_key_queue_failure_fails_closed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeStopKeyApi([True])
    fake.failures.add("create_queue")
    with caplog.at_level(logging.INFO):
        key = WindowsStopKey(api=fake)
    try:
        assert key.works is False
        key.hold(True)
        assert fake.count("post_thread_message") == 0
    finally:
        key.dispose()
    assert "names Pause only" in caplog.text


def test_windows_stop_key_hold_registration_failure_is_not_unregistered() -> None:
    fake = FakeStopKeyApi([True, False])
    key = WindowsStopKey(api=fake)
    try:
        assert key.works is True
        key.hold(True)
        _wait_for(lambda: fake.count("register_hot_key") == 2)
        key.hold(False)
    finally:
        key.dispose()
    assert fake.count("register_hot_key") == 2
    assert fake.count("unregister_hot_key") == 1


def test_windows_stop_key_press_failure_keeps_thread_alive_and_hides_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeStopKeyApi([True, True])
    key = WindowsStopKey(api=fake)
    calls = 0

    def fail() -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("private text")

    def good() -> None:
        nonlocal calls
        calls += 1

    try:
        key.hold(True)
        _wait_for(lambda: fake.count("register_hot_key") == 2)
        key.pressed = fail
        with caplog.at_level(logging.ERROR):
            fake.send_hotkey()
            _wait_for(lambda: calls == 1)
            _wait_for(lambda: "RuntimeError" in caplog.text)
        assert "private text" not in caplog.text

        key.pressed = good
        fake.send_hotkey()
        _wait_for(lambda: calls == 2)
    finally:
        key.dispose()


def test_windows_stop_key_without_win32_does_not_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_host, "_default_stop_key_api", lambda: None)
    key = WindowsStopKey()
    stop_key: StopKey = key
    assert stop_key.works is False
    assert stop_key.pressed is None
    stop_key.pressed = lambda: None
    assert stop_key.pressed is not None
    stop_key.hold(True)
    stop_key.hold(False)
    stop_key.dispose()
    stop_key.dispose()


def test_a_menu_is_looked_for_in_the_thread_of_the_window() -> None:
    api = FakeWin32()
    ask = screen_system(api).in_menu
    assert ask is not None and ask(77)
    assert api.args("window_thread") == [(77,)] and api.args("thread_flags") == [(7,)]
    for flags in (0, 0x1, None):
        api.flags = flags
        assert not ask(77)
    api.flags = 0x14
    assert ask(77)
    api.failures = {"thread_flags"}
    assert not ask(77)
    # Without a thread Windows would answer for the window in front.
    api.failures, api.thread = set(), 0
    asked = api.count("thread_flags")
    assert not ask(77) and api.count("thread_flags") == asked


@pytest.mark.parametrize(
    ("session", "desktop", "folder", "sentence"),
    [
        (1, 4, r"C:\Users\sample\Driver", None),
        (0, 4, r"C:\Users\sample\Driver", sentences.WINDOWS_SERVICE_SENTENCE),
        (1, None, r"C:\Users\sample\Driver", sentences.SCREEN_LOCKED_SENTENCE),
        (1, 4, r"C:\Program Files\WindowsApps\Sample\Driver", sentences.PROTECTED_FOLDER_SENTENCE),
    ],
)
def test_windows_says_what_stands_in_the_way_before_anyone_shares(
    session: int, desktop: int | None, folder: str, sentence: str | None
) -> None:
    api = FakeWin32()
    api.session, api.desktop_handle = session, desktop
    assert screen_obstacle(windows_host.screen_setup(folder, True, api=api)) == sentence
    unsupported = windows_host.screen_setup(folder, False, api=api)
    assert screen_obstacle(unsupported) == sentences.NO_SCREEN_SUPPORT_SENTENCE
