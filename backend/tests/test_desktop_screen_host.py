"""DesktopScreenHost, checks, fixes, self-test and consent prompt offline tests, ported from
DesktopConnectorTests and ScreenSetupTests in dotnet-final."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from test_desktop_screen_fakes import (
    Call,
    FakeScreen,
    FakeSource,
    FakeStopKey,
    FakeTestWindow,
    png_header,
)

from drover.connector_cli.screens import ScreenCaller as ConnectorCaller
from drover.desktop_screen.checks import (
    NOT_IN_THIS_BUILD,
    LinuxAccessibility,
    LinuxDesktop,
    ScreenCheck,
    ScreenCheckKind,
    ScreenFacts,
    ScreenFinding,
    ScreenFix,
    ScreenFreedom,
    ScreenProbes,
    ScreenReadiness,
    ScreenReport,
    ScreenSelfTest,
    screen_fix_link,
    screen_platform_report,
)
from drover.desktop_screen.connector import DesktopConnector
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.driver_screen import default_screen_system
from drover.desktop_screen.driver_source import DriverScreenSource
from drover.desktop_screen.driver_store import DriverStore
from drover.desktop_screen.errors import DriverFailedError, ScreenStartError
from drover.desktop_screen.host import (
    DRIVER_ENDED_SENTENCE,
    SETTINGS_KEY,
    DesktopScreenHost,
    MemorySettingsStore,
    taken_permission_sentence,
)
from drover.desktop_screen.models import (
    ScreenAppAnswer,
    ScreenCaller,
    ScreenCapture,
    ScreenWindow,
)
from drover.desktop_screen.sentences import (
    DRIVER_START_FAILED_SENTENCE,
    DRIVER_WRONG_FILE_SENTENCE,
    FAILED_SENTENCE,
    NO_SCREEN_SENTENCE,
    TAKEN_BACK_SENTENCE,
)

USER_A = "0196f1a0-0000-7000-8000-0000000000a1"
USER_B = "0196f1a0-0000-7000-8000-0000000000b2"
RUN_A = "a" * 32
RUN_B = "b" * 32
TALK_A = "c" * 32
TALK_B = "d" * 32
CALLER = ScreenCaller("11111111-1111-1111-1111-111111111111", "Sample laptop", "Sample person")


_OPEN_HOSTS: list[DesktopScreenHost] = []


@pytest.fixture(autouse=True)
async def _dispose_hosts() -> Any:
    yield
    for host in _OPEN_HOSTS:
        host.dispose()
    _OPEN_HOSTS.clear()


def _host(
    source: FakeSource,
    storage: MemorySettingsStore,
    tmp_path: Path,
    **kwargs: Any,
) -> DesktopScreenHost:
    host = DesktopScreenHost(
        source,
        storage,
        tmp_path / "allowed-apps.json",
        logger=logging.getLogger("test-host"),
        watch_every=0.005,
        **{"system": "windows", **kwargs},
    )
    _OPEN_HOSTS.append(host)
    return host


def _windows_job(run: str = RUN_A, talk: str = TALK_A, bot: str | None = None) -> dict[str, object]:
    return {"run": run, "conversation": talk, "bot": bot}


def _click_job(window: str = FakeScreen.MAIL, bot: str | None = None) -> dict[str, object]:
    return {
        "run": RUN_A,
        "conversation": TALK_A,
        "window": window,
        "element": "e12",
        "x": None,
        "y": None,
        "button": "left",
        "double": False,
        "bot": bot,
    }


async def _wait_until(condition: Any, limit: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit
    while not condition():
        if loop.time() > deadline:
            raise AssertionError("condition was not met in time")
        await asyncio.sleep(0.005)


def _note(outcome: Any) -> str | None:
    assert not outcome.is_error, outcome.result
    assert outcome.result["done"] is False
    note = outcome.result.get("note")
    return note if isinstance(note, str) else None


def _done(outcome: Any) -> bool:
    return not outcome.is_error and outcome.result.get("done") is True


async def test_screen_is_off_by_default_and_turning_on_off_reports_and_lets_go(
    tmp_path: Path,
) -> None:
    source = FakeSource()
    storage = MemorySettingsStore()
    host = _host(source, storage, tmp_path)
    initial = host.state
    assert host.jobs is None
    assert initial.readiness is ScreenReadiness.NOT_IN_THIS_BUILD
    assert not initial.checks
    assert initial.allowed is False
    assert initial.system == "windows"
    assert initial.self_test is ScreenSelfTest.NOT_RUN

    await host.open(USER_A)
    opened = host.state
    assert opened.readiness is ScreenReadiness.READY
    assert opened.allowed is False
    assert host.jobs is None
    assert source.requests == 0
    assert source.started == []
    assert [check.kind for check in host.state.checks] == [
        ScreenCheckKind.WINDOWS_SESSION,
        ScreenCheckKind.DRIVER_FOLDER,
        ScreenCheckKind.DRIVER,
    ]
    assert host.state.checks[-1].finding is ScreenFinding.NOT_CHECKED_YET

    events: list[tuple[bool, bool]] = []

    async def reconnect() -> None:
        events.append((host.jobs is None, source.started[0].disposed))

    host.reconnect = reconnect
    await host.set_allowed(True)
    assert source.requests == 1
    jobs = host.jobs
    assert jobs is not None
    assert source.started and not source.started[0].disposed
    assert host.state.allowed is True
    assert all(check.passed for check in host.state.checks)
    assert events == [(False, False)]
    offered = await jobs.offered()
    assert (offered.width, offered.height, offered.platform) == (2560, 1440, "windows")
    assert host.state.readiness is ScreenReadiness.READY

    await host.set_allowed(False)
    assert source.requests == 1
    assert host.jobs is None
    assert source.started[0].disposed
    assert events == [(False, False), (True, False)]
    assert host.state.allowed is False
    assert host.state.checks[-1].finding is ScreenFinding.NOT_CHECKED_YET

    await host.open(USER_A)
    await host.close()
    assert host.jobs is None
    assert await storage.get(SETTINGS_KEY) is not None


async def test_the_driver_ends_after_the_job_that_still_needs_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = FakeSource()
    host = _host(source, MemorySettingsStore(), tmp_path)
    await host.open(USER_A)
    await host.set_allowed(True)
    jobs = host.jobs
    assert jobs is not None
    seen: list[bool] = []

    async def ended() -> None:
        seen.append(source.started[0].disposed)

    monkeypatch.setattr(jobs, "ended", ended)
    await host.set_allowed(False)
    assert seen == [False] and source.started[0].disposed


async def test_switches_are_kept_for_the_person_who_set_them(tmp_path: Path) -> None:
    source = FakeSource()
    storage = MemorySettingsStore()
    host = _host(source, storage, tmp_path)
    await host.open(USER_A)
    await host.set_allowed(True)
    await host.set_take_over(True)
    for freedom in (
        ScreenFreedom.EVERY_APP,
        ScreenFreedom.ANY_TEXT,
        ScreenFreedom.ANY_KEYS,
    ):
        await host.set_freedom(freedom, True)
    await host.set_freedom(ScreenFreedom.ANY_KEYS, False)
    assert host.state.freedoms == (ScreenFreedom.EVERY_APP, ScreenFreedom.ANY_TEXT)
    kept_text = await storage.get(SETTINGS_KEY)
    assert kept_text is not None
    assert '"takeOver":true' in kept_text
    assert '"freedoms":["EveryApp","AnyText"]' in kept_text
    assert '"allowed":true' in kept_text

    reopened = _host(source, storage, tmp_path)
    await reopened.open(USER_A)
    assert reopened.state.allowed is True
    assert reopened.state.take_over is True
    assert reopened.state.freedoms == (
        ScreenFreedom.EVERY_APP,
        ScreenFreedom.ANY_TEXT,
    )
    assert reopened.jobs is not None

    await storage.set(
        SETTINGS_KEY,
        kept_text.replace('"AnyText"', '"SampleUnknown"'),
    )
    newer = _host(FakeSource(), storage, tmp_path)
    await newer.open(USER_A)
    assert newer.state.freedoms == (ScreenFreedom.EVERY_APP,)

    other = _host(FakeSource(), storage, tmp_path)
    await other.open(USER_B)
    assert other.state.allowed is False
    assert other.state.take_over is False
    assert other.state.freedoms == ()
    assert other.jobs is None

    await storage.set(SETTINGS_KEY, "not json")
    broken = _host(FakeSource(), storage, tmp_path)
    await broken.open(USER_A)
    assert broken.state.allowed is False
    assert broken.state.freedoms == ()


async def test_freedoms_choices_takeover_and_stop_key_hold(tmp_path: Path) -> None:
    source = FakeSource()
    key = FakeStopKey(works=True)
    source.stop_key = key
    host = _host(source, MemorySettingsStore(), tmp_path)
    await host.open(USER_A)
    await host.set_freedom(ScreenFreedom.GUARDED_APPS, True)
    await host.set_take_over(True)
    await host.set_allowed(True)
    assert source.requests == 1
    jobs = host.jobs
    assert jobs is not None
    assert jobs.choices.refuse_apps is False
    assert jobs.choices.ask_for_each_app is True
    assert jobs.take_over is True
    assert key.held == []
    assert host.state.esc_stops is True

    await host.set_freedom(ScreenFreedom.EVERY_APP, True)
    await host.set_freedom(ScreenFreedom.ANY_KEYS, True)
    await host.set_freedom(ScreenFreedom.ANY_TEXT, True)
    assert jobs.choices.ask_for_each_app is False
    assert jobs.choices.refuse_apps is False
    assert jobs.choices.refuse_keys is False
    assert jobs.choices.refuse_text is False

    listed = await jobs.do("screen_windows", _windows_job(bot="Sample bot"), CALLER)
    assert not listed.is_error
    assert host.state.in_use is True
    assert host.state.bot == "Sample bot"
    assert key.held[-1] is True
    host.pause()
    assert host.state.paused is True
    assert key.held[-1] is False
    paused_note = await jobs.do("screen_click", _click_job(), CALLER)
    assert _note(paused_note) == TAKEN_BACK_SENTENCE
    host.resume()
    assert host.state.paused is False
    assert host.state.in_use is False

    # The stop key's callback is the same Pause method.
    assert source.stop == host.pause
    pressed = key.pressed
    assert pressed is not None
    pressed()
    assert host.state.paused is True
    host.resume()

    await host.set_take_over(False)
    assert jobs.take_over is False
    await host.set_allowed(False)
    assert host.jobs is None
    assert key.held[-1] is False
    assert source.report.readiness is ScreenReadiness.READY


async def test_start_failure_checks_permissions_and_fixes(tmp_path: Path) -> None:
    source = FakeSource()
    restarts: list[int] = []

    async def restart() -> None:
        restarts.append(1)

    host = _host(source, MemorySettingsStore(), tmp_path, restart=restart)
    await host.open(USER_A)
    source.fails_to_start = True
    await host.set_allowed(True)
    assert host.jobs is None
    assert host.state.problem == DRIVER_START_FAILED_SENTENCE
    assert "sample driver" not in (host.state.problem or "")
    assert host.state.checks[-1].finding is ScreenFinding.DRIVER_FAILED
    assert source.started == []

    await host.check()
    assert source.started == []
    source.fails_to_start = False
    await host.fix(ScreenFix.TRY_AGAIN)
    assert host.state.problem is None
    assert host.jobs is not None
    assert host.state.checks[-1].finding is ScreenFinding.PASSED

    await host.fix(ScreenFix.ACCESSIBILITY_SETTINGS)
    await host.fix(ScreenFix.NONE)
    assert source.fixes == [ScreenFix.ACCESSIBILITY_SETTINGS]
    await host.fix(ScreenFix.RESTART)
    assert restarts == [1]
    assert source.fixes == [ScreenFix.ACCESSIBILITY_SETTINGS]

    # A start refused with its own sentence shows that sentence, not driver text.
    refused_source = FakeSource()
    refused_source.fails_to_start = True
    refused_source.fail_with = ScreenStartError(DRIVER_WRONG_FILE_SENTENCE)
    refused_host = _host(refused_source, MemorySettingsStore(), tmp_path / "refused")
    await refused_host.open(USER_A)
    await refused_host.set_allowed(True)
    assert refused_host.state.problem == DRIVER_WRONG_FILE_SENTENCE
    assert refused_host.jobs is None

    # Missing permission asks the system only when the switch is turned on.
    perm_source = FakeSource()
    perm_source.report = ScreenReport(
        (
            ScreenCheck(ScreenCheckKind.MAC_ACCESSIBILITY, ScreenFinding.ACCESSIBILITY_MISSING),
            ScreenCheck(ScreenCheckKind.MAC_SCREEN_RECORDING, ScreenFinding.PASSED),
        )
    )
    perm_host = _host(perm_source, MemorySettingsStore(), tmp_path / "perm")
    await perm_host.open(USER_A)
    await perm_host.check()
    await perm_host.check()
    assert perm_source.requests == 0
    await perm_host.set_allowed(True)
    assert perm_source.requests == 1
    assert perm_host.state.allowed is True
    assert perm_host.state.readiness is ScreenReadiness.MISSING_PERMISSION
    assert perm_host.jobs is None
    assert [(check.kind, check.finding) for check in perm_host.state.checks] == [
        (ScreenCheckKind.MAC_ACCESSIBILITY, ScreenFinding.ACCESSIBILITY_MISSING),
        (ScreenCheckKind.MAC_SCREEN_RECORDING, ScreenFinding.PASSED),
        (ScreenCheckKind.DRIVER, ScreenFinding.NOT_CHECKED_YET),
    ]
    await perm_host.check()
    await perm_host.set_allowed(False)
    assert perm_source.requests == 1
    assert perm_source.started == []

    perm_source.report = ScreenReport(
        (
            ScreenCheck(ScreenCheckKind.MAC_ACCESSIBILITY, ScreenFinding.PASSED),
            ScreenCheck(ScreenCheckKind.MAC_SCREEN_RECORDING, ScreenFinding.PASSED),
        )
    )
    await perm_host.set_allowed(True)
    assert perm_source.requests == 2
    await perm_host.check()
    assert perm_host.jobs is not None

    # Conditions that can never work here keep the switch off.
    for readiness, finding in (
        (ScreenReadiness.NOT_IN_THIS_BUILD, None),
        (ScreenReadiness.UNSIGNED_BUILD, ScreenFinding.UNSIGNED_BUILD),
        (ScreenReadiness.DESKTOP_NOT_SUPPORTED, ScreenFinding.DESKTOP_NOT_SUPPORTED),
        (ScreenReadiness.NO_DESKTOP_SESSION, ScreenFinding.NO_DESKTOP_SESSION),
        (ScreenReadiness.PROTECTED_FOLDER, ScreenFinding.PROTECTED_FOLDER),
    ):
        blocked_source = FakeSource()
        blocked_source.report = (
            NOT_IN_THIS_BUILD
            if finding is None
            else ScreenReport((ScreenCheck(ScreenCheckKind.WINDOWS_SESSION, finding),))
        )
        blocked_host = _host(blocked_source, MemorySettingsStore(), tmp_path / readiness.value)
        await blocked_host.open(USER_A)
        await blocked_host.set_allowed(True)
        assert blocked_host.state.allowed is False, readiness
        assert blocked_host.jobs is None
        assert blocked_source.requests == 0
        assert blocked_source.started == []


async def test_one_screen_prompt_queue_answers_always_allow_remove_and_dont_allow(
    tmp_path: Path,
) -> None:
    source = FakeSource()
    storage = MemorySettingsStore()
    host = _host(source, storage, tmp_path)
    changes = 0

    def changed() -> None:
        nonlocal changes
        changes += 1

    host.add_changed(changed)
    await host.open(USER_A)
    await host.set_allowed(True)
    jobs = host.jobs
    assert jobs is not None
    listed = await jobs.do("screen_windows", _windows_job(bot="Sample bot"), CALLER)
    assert not listed.is_error
    assert host.state.in_use and host.state.bot == "Sample bot" and host.state.app is None
    screen = source.started[0]

    first = asyncio.create_task(jobs.do("screen_click", _click_job(bot="Sample bot"), CALLER))
    await _wait_until(lambda: len(host.state.asking) == 1)
    request = host.state.asking[0]
    assert len(source.started) == 1
    assert screen.actions == []
    second = asyncio.create_task(jobs.do("screen_click", _click_job(bot="Sample bot"), CALLER))
    await asyncio.sleep(0)
    assert not first.done() and not second.done()
    assert len(host.state.asking) == 1
    assert (request.bot, request.app) == ("Sample bot", "Mail")

    # Closed with no answer: nothing allowed, the app asks again.
    host.answer(request.id, None)
    first_outcome = await first
    assert _note(first_outcome) == "Sample bot needs your yes to use Mail."
    await _wait_until(lambda: len(host.state.asking) == 1)
    asked_again = host.state.asking[0]
    assert asked_again.id != request.id
    assert not second.done()
    assert screen.actions == []
    host.answer(asked_again.id, ScreenAppAnswer.ALWAYS_ALLOW)
    second_outcome = await second
    assert _done(second_outcome)
    assert [(app.id, app.name) for app in host.state.apps] == [("com.sample.mail", "Mail")]
    apps_text = (tmp_path / "allowed-apps.json").read_text(encoding="utf-8")
    assert "com.sample.mail" in apps_text
    assert host.state.in_use and host.state.bot == "Sample bot" and host.state.app == "Mail"
    assert not host.state.asking
    assert changes > 0

    host.remove_app("com.sample.mail")
    assert not host.state.apps
    after_removal = asyncio.create_task(
        jobs.do("screen_click", _click_job(bot="Sample bot"), CALLER)
    )
    await _wait_until(lambda: len(host.state.asking) == 1)
    removal_request = host.state.asking[0]
    host.answer(removal_request.id, ScreenAppAnswer.DONT_ALLOW)
    assert _note(await after_removal) == "Sample person did not allow Mail in this conversation."
    assert (
        _note(await jobs.do("screen_click", _click_job(bot="Sample bot"), CALLER))
        == "Sample person did not allow Mail in this conversation."
    )
    assert not host.state.asking
    host.answer("no-such-request", ScreenAppAnswer.ALLOW_ONCE)
    host.remove_app("no-such-app")


async def test_turning_off_cancels_prompt_and_the_self_test_reports_how_it_went(
    tmp_path: Path,
) -> None:
    source = FakeSource()
    host = _host(source, MemorySettingsStore(), tmp_path)
    await host.open(USER_A)
    await host.set_allowed(True)
    jobs = host.jobs
    assert jobs is not None
    await jobs.do("screen_windows", _windows_job(bot="Sample bot"), CALLER)
    waiting = asyncio.create_task(jobs.do("screen_click", _click_job(), CALLER))
    await _wait_until(lambda: len(host.state.asking) == 1)
    reconnected = 0

    async def reconnect() -> None:
        nonlocal reconnected
        reconnected += 1
        assert host.jobs is None
        assert source.started[0].disposed is False

    host.reconnect = reconnect
    await host.set_allowed(False)
    outcome = await waiting
    assert outcome.is_error and outcome.result["error"] == NO_SCREEN_SENTENCE
    assert reconnected == 1
    assert host.jobs is None
    assert source.started[0].disposed
    assert host.state.in_use is False
    assert host.state.paused is False
    assert not host.state.asking

    # Self-test needs the screen on and no bot holding it.
    source2 = FakeSource()
    window = FakeTestWindow()
    screen2 = FakeScreen()
    screen2.on_screen.append(
        ScreenWindow("w-test", "DroverHand", window.title, "com.forresttechnologies.drover")
    )
    screen2.picture = ScreenCapture(
        png_header(320, 320),
        320,
        320,
        '[1] AXWindow "DroverHand screen test"\n  [14] AXButton "Press to finish the test"',
    )

    def press_on_click(call: Any) -> None:
        if call.name == "click" and call.window == "w-test":
            window.press()

    screen2.on_action = press_on_click
    source2.next_screen = screen2
    seen: list[ScreenSelfTest] = []

    async def open_test_window() -> FakeTestWindow:
        return window

    host2 = _host(
        source2,
        MemorySettingsStore(),
        tmp_path / "selftest",
        open_test_window=open_test_window,
    )
    await host2.open(USER_A)
    await host2.test()
    before = host2.state
    assert before.self_test is ScreenSelfTest.NOT_RUN
    await host2.set_allowed(True)
    host2.add_changed(lambda: seen.append(host2.state.self_test))
    await host2.test()
    assert seen == [ScreenSelfTest.RUNNING, ScreenSelfTest.PASSED]
    after = host2.state
    assert after.self_test is ScreenSelfTest.PASSED
    assert window.closed
    clicks = [call for call in screen2.actions if call.name == "click"]
    assert clicks and clicks[-1].detail is not None
    assert clicks[-1].detail.startswith("14,")

    # No window to open means the test fails; turning the screen off resets the result.
    host3 = _host(FakeSource(), MemorySettingsStore(), tmp_path / "no-window")
    await host3.open(USER_A)
    await host3.set_allowed(True)
    await host3.test()
    failed_state = host3.state
    assert failed_state.self_test is ScreenSelfTest.FAILED
    await host3.set_allowed(False)
    reset_state = host3.state
    assert reset_state.self_test is ScreenSelfTest.NOT_RUN

    # The self-test is not run while a bot holds the screen.
    source4 = FakeSource()
    host4 = _host(source4, MemorySettingsStore(), tmp_path / "busy")
    await host4.open(USER_A)
    await host4.set_allowed(True)
    jobs4 = host4.jobs
    assert jobs4 is not None
    await jobs4.do("screen_windows", _windows_job(), CALLER)
    await host4.test()
    assert host4.state.self_test is ScreenSelfTest.NOT_RUN


async def test_self_test_center_click_foreground_fallback_and_timeout(
    tmp_path: Path,
) -> None:
    async def run_one(
        *,
        tree: str | None,
        background_only: bool,
        reaches: bool,
        limit: float = 0.3,
    ) -> tuple[bool, FakeScreen, FakeTestWindow]:
        screen = FakeScreen()
        window = FakeTestWindow()
        screen.on_screen.append(ScreenWindow("w-test", "DroverHand", window.title, "com.drover"))
        screen.picture = ScreenCapture(png_header(320, 240), 320, 240, tree)
        if background_only:
            screen.need_foreground.add("w-test")

        def on_click(call: Any) -> None:
            if (
                call.name == "click"
                and reaches
                and call.foreground
                or call.name == "click"
                and reaches
                and not background_only
            ):
                window.press()

        screen.on_action = on_click

        async def open_window() -> FakeTestWindow:
            return window

        from drover.desktop_screen.screen_test import ScreenTest

        passed = await ScreenTest.run(screen, open_window, limit=limit, list_every=0.01)
        return passed, screen, window

    passed, screen, window = await run_one(
        tree='[3] AXWindow "DroverHand screen test"\n  [14] AXButton "Press to finish the test"',
        background_only=False,
        reaches=True,
    )
    assert passed and window.closed
    assert screen.actions and screen.actions[0].detail is not None
    assert screen.actions[0].detail.startswith("14,")

    passed, screen, window = await run_one(tree=None, background_only=True, reaches=True)
    assert passed and window.closed
    clicks = [call for call in screen.actions if call.name == "click"]
    assert [(call.detail, call.foreground) for call in clicks] == [
        ("160,120 left False", False),
        ("160,120 left False", True),
    ]

    passed, screen, window = await run_one(tree=None, background_only=False, reaches=False)
    assert not passed and window.closed

    from drover.desktop_screen.screen_test import ScreenTest

    assert (
        ScreenTest.element(
            "[1] window\n[22] button Sample other\n[7] button Press to finish the test",
            "Press to finish the test",
        )
        == "7"
    )
    assert (
        ScreenTest.element("[1] window\n[2] button Sample other", "Press to finish the test")
        is None
    )
    assert ScreenTest.element("button Press to finish the test", "Press to finish the test") is None
    assert ScreenTest.element(None, "Press to finish the test") is None


def test_checks_and_readiness_and_fix_links() -> None:
    ready = screen_platform_report(
        ScreenFacts("windows", 1, r"C:\Users\sample\AppData\Local\Drover", True)
    )
    assert ready.readiness is ScreenReadiness.READY
    assert [check.kind for check in ready.checks] == [
        ScreenCheckKind.WINDOWS_SESSION,
        ScreenCheckKind.DRIVER_FOLDER,
    ]
    session0 = screen_platform_report(ScreenFacts("windows", 0, r"C:\Users\sample\Driver", True))
    assert session0.readiness is ScreenReadiness.NO_DESKTOP_SESSION
    protected = screen_platform_report(
        ScreenFacts(
            "windows",
            1,
            r"C:\Program Files\WindowsApps\Sample.Drover_1.0\driver",
            True,
        )
    )
    assert protected.readiness is ScreenReadiness.PROTECTED_FOLDER
    protected2 = screen_platform_report(
        ScreenFacts("windows", 1, r"C:\Users\sample\Microsoft\windowsapps\driver", True)
    )
    assert protected2.readiness is ScreenReadiness.PROTECTED_FOLDER
    assert (
        screen_platform_report(
            ScreenFacts("windows", 1, r"C:\Users\sample\driver", False)
        ).readiness
        is ScreenReadiness.NOT_IN_THIS_BUILD
    )
    assert (
        screen_platform_report(
            ScreenFacts("macos", 1, "/Users/sample/Library/Drover", True)
        ).readiness
        is ScreenReadiness.NOT_IN_THIS_BUILD
    )
    assert (
        screen_platform_report(
            ScreenFacts("linux", 1, "/home/sample/.local/share/Drover", False)
        ).readiness
        is ScreenReadiness.NOT_IN_THIS_BUILD
    )
    assert not protected2.says(ready)
    assert ready.says(
        screen_platform_report(
            ScreenFacts("windows", 1, r"C:\Users\sample\AppData\Local\Drover", True)
        )
    )

    # A condition that can never pass outweighs a missing permission.
    mixed = ScreenReport(
        (
            ScreenCheck(ScreenCheckKind.MAC_ACCESSIBILITY, ScreenFinding.ACCESSIBILITY_MISSING),
            ScreenCheck(ScreenCheckKind.MAC_BUILD, ScreenFinding.UNSIGNED_BUILD),
        )
    )
    assert mixed.readiness is ScreenReadiness.UNSIGNED_BUILD
    assert (
        ScreenReport(
            (
                ScreenCheck(
                    ScreenCheckKind.MAC_SCREEN_RECORDING,
                    ScreenFinding.SCREEN_RECORDING_NEEDS_RESTART,
                ),
            )
        ).readiness
        is ScreenReadiness.RESTART_NEEDED
    )
    assert screen_fix_link("macos", (14, 0), ScreenFix.ACCESSIBILITY_SETTINGS) == (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
    )
    assert screen_fix_link("macos", (14, 0), ScreenFix.SCREEN_RECORDING_SETTINGS) == (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
    )
    assert screen_fix_link("macos", (13, 6), ScreenFix.ACCESSIBILITY_SETTINGS) is None
    assert screen_fix_link("windows", (10, 0, 26100), ScreenFix.ACCESSIBILITY_SETTINGS) is None
    assert screen_fix_link("macos", (14, 0), ScreenFix.NONE) is None


def test_linux_desktop_detection_and_session_reports() -> None:
    def env(values: dict[str, str]) -> Any:
        return lambda name: values.get(name)

    assert LinuxDesktop.detect(env({})) == LinuxDesktop()
    assert LinuxDesktop.detect(env({"XDG_SESSION_TYPE": "x11"})).session == "x11"
    assert LinuxDesktop.detect(env({"XDG_SESSION_TYPE": "wayland"})).session == "wayland"
    assert LinuxDesktop.detect(env({"WAYLAND_DISPLAY": "wayland-0"})).session == "wayland"
    assert LinuxDesktop.detect(env({"DISPLAY": ":0"})).session == "x11"
    assert LinuxDesktop.detect(env({"DISPLAY": ":0", "SWAYSOCK": "/run/sway"})).desktop == "sway"
    assert (
        LinuxDesktop.detect(
            env({"XDG_SESSION_TYPE": "x11", "HYPRLAND_INSTANCE_SIGNATURE": "x"})
        ).desktop
        == "hyprland"
    )
    assert (
        LinuxDesktop.detect(env({"XDG_SESSION_TYPE": "x11", "NIRI_SOCKET": "x"})).desktop == "niri"
    )
    gnome = LinuxDesktop.detect(
        env({"XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"})
    )
    assert gnome.desktop == "gnome"
    assert gnome.named == "X11 on GNOME"
    assert (
        LinuxDesktop.detect(
            env({"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "KDE"})
        ).named
        == "Wayland on KDE Plasma"
    )
    long_name = LinuxDesktop.detect(
        env({"XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": "!!!" + "A" * 40})
    )
    assert len(long_name.desktop) <= 24
    assert long_name.named == f"X11 on {'a' * 24}"
    assert LinuxDesktop.detect(env({"XDG_SESSION_TYPE": "x11"})).named == "X11"

    x11 = screen_platform_report(
        ScreenFacts(
            "linux",
            1,
            "/home/sample/driver",
            True,
            linux=LinuxDesktop("x11", "gnome"),
            accessibility=LinuxAccessibility.RUNNING,
        )
    )
    assert x11.readiness is ScreenReadiness.READY
    assert [(check.kind, check.finding, check.detail) for check in x11.checks] == [
        (ScreenCheckKind.LINUX_SESSION, ScreenFinding.PASSED, "X11 on GNOME"),
        (ScreenCheckKind.LINUX_ACCESSIBILITY, ScreenFinding.PASSED, None),
    ]
    not_running = screen_platform_report(
        ScreenFacts(
            "linux",
            1,
            "/home/sample/driver",
            True,
            linux=LinuxDesktop("x11", "gnome"),
            accessibility=LinuxAccessibility.NOT_RUNNING,
        )
    )
    assert not_running.readiness is ScreenReadiness.MISSING_PERMISSION
    assert not_running.checks[1].finding is ScreenFinding.ACCESSIBILITY_NOT_RUNNING
    not_installed = screen_platform_report(
        ScreenFacts(
            "linux",
            1,
            "/home/sample/driver",
            True,
            linux=LinuxDesktop("x11", "gnome"),
            accessibility=LinuxAccessibility.NOT_INSTALLED,
        )
    )
    assert not_installed.checks[1].finding is ScreenFinding.ACCESSIBILITY_NOT_INSTALLED
    wayland = screen_platform_report(
        ScreenFacts(
            "linux",
            1,
            "/home/sample/driver",
            True,
            linux=LinuxDesktop("wayland", "gnome"),
        )
    )
    assert wayland.readiness is ScreenReadiness.DESKTOP_NOT_SUPPORTED
    assert [(check.kind, check.finding) for check in wayland.checks] == [
        (ScreenCheckKind.LINUX_SESSION, ScreenFinding.DESKTOP_NOT_SUPPORTED)
    ]
    no_session = screen_platform_report(ScreenFacts("linux", 1, "/home/sample/driver", True))
    assert no_session.readiness is ScreenReadiness.DESKTOP_NOT_SUPPORTED
    assert no_session.checks[0].finding is ScreenFinding.NO_SESSION


async def test_driver_screen_source_probes_and_fixes(tmp_path: Path) -> None:
    accessibility = [LinuxAccessibility.NOT_RUNNING]
    turned_on = 0
    opened: list[str] = []

    async def accessibility_probe() -> LinuxAccessibility:
        return accessibility[0]

    async def turn_on() -> None:
        nonlocal turned_on
        turned_on += 1
        accessibility[0] = LinuxAccessibility.RUNNING

    async def open_url(url: str) -> None:
        opened.append(url)

    probes = ScreenProbes(accessibility_probe, turn_on)
    pin = DriverPin.read()
    store = DriverStore(pin, "linux-x64", tmp_path / "driver")
    source = DriverScreenSource(
        pin,
        store,
        system=default_screen_system(),
        stop_key=FakeStopKey(works=False),
        client_version="1.2.3",
        facts=lambda: ScreenFacts(
            "linux",
            1,
            str(store.version_folder),
            True,
            linux=LinuxDesktop("x11", "gnome"),
        ),
        probes=probes,
        open_url=open_url,
    )
    report = await source.check()
    assert report.readiness is ScreenReadiness.MISSING_PERMISSION
    assert report.checks[1].finding is ScreenFinding.ACCESSIBILITY_NOT_RUNNING
    await source.fix(ScreenFix.TURN_ON_ACCESSIBILITY)
    assert turned_on == 1
    report2 = await source.check()
    assert report2.readiness is ScreenReadiness.READY
    assert report2.checks[1].finding is ScreenFinding.PASSED

    mac_source = DriverScreenSource(
        pin,
        store,
        system=source.system,
        stop_key=None,
        client_version="1.2.3",
        facts=lambda: ScreenFacts(
            "macos",
            1,
            "/Users/sample/Library/Drover",
            True,
            version=(14, 0),
        ),
        open_url=open_url,
    )
    assert not mac_source.esc_stops
    await mac_source.fix(ScreenFix.ACCESSIBILITY_SETTINGS)
    assert opened == [
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
    ]
    await mac_source.fix(ScreenFix.SCREEN_RECORDING_SETTINGS)
    assert len(opened) == 2
    source.dispose()
    mac_source.dispose()


async def test_connector_tracks_opt_in_and_rejects_other_pairings(tmp_path: Path) -> None:
    host = _host(FakeSource(), MemorySettingsStore(), tmp_path)
    await host.open(USER_A)
    bridge = DesktopConnector(host, CALLER.connector)
    caller = ConnectorCaller(CALLER.connector, "Laptop", "Owner")
    request = {"run": RUN_A, "conversation": TALK_A, "bot": "Helper"}
    assert await bridge.offered() is None
    await host.set_allowed(True)
    assert await bridge.offered() is not None
    assert not (await bridge.execute("screen_windows", request, caller)).is_error
    assert (
        await bridge.execute("screen_windows", request, ConnectorCaller("other", "Laptop", "Owner"))
    ).is_error
    await host.set_allowed(False)
    assert await bridge.offered() is None
    assert (await bridge.execute("screen_windows", request, caller)).is_error


async def test_a_driver_that_ends_is_started_again_once(tmp_path: Path) -> None:
    source = FakeSource()
    host = _host(source, MemorySettingsStore(), tmp_path)
    reconnected: list[int] = []

    async def reconnect() -> None:
        reconnected.append(1)

    host.reconnect = reconnect
    await host.open(USER_A)
    await host.set_allowed(True)
    assert reconnected == [1]
    first, before = source.started[0], host.jobs
    assert before is not None
    # The driver ends while a click is on its way. Nobody knows whether the click landed.
    held, on_its_way = asyncio.Event(), asyncio.Event()

    async def breaks(call: Call) -> None:
        if call.name == "click":
            on_its_way.set()
            await held.wait()
            raise DriverFailedError("The sample driver ended.")

    first.on_action = breaks
    await before.do("screen_windows", _windows_job(), CALLER)
    click = asyncio.create_task(before.do("screen_click", _click_job(), CALLER))
    await _wait_until(lambda: host.state.asking)
    host.answer(host.state.asking[0].id, ScreenAppAnswer.ALLOW_ONCE)
    await on_its_way.wait()
    first.end()
    await _wait_until(lambda: len(source.started) == 2 and host.jobs is not before)
    second, after = source.started[1], host.jobs
    assert after is not None and host.state.problem is None
    held.set()
    assert (await click).result == {"error": FAILED_SENTENCE}
    await _wait_until(lambda: first.disposed)
    assert second.actions == [] and not second.disposed
    # The connection stays as it is, with the job that still had to answer.
    assert reconnected == [1]

    # What the bot knew and was allowed before is gone.
    unlisted = await after.do("screen_click", _click_job(), CALLER)
    assert not _done(unlisted) and not host.state.asking and second.actions == []
    await after.do("screen_windows", _windows_job(), CALLER)
    again = asyncio.create_task(after.do("screen_click", _click_job(), CALLER))
    await _wait_until(lambda: host.state.asking)
    host.answer(host.state.asking[0].id, ScreenAppAnswer.ALLOW_ONCE)
    assert _done(await again)

    second.end()
    await _wait_until(lambda: host.jobs is None)
    assert host.state.problem == DRIVER_ENDED_SENTENCE and len(source.started) == 2
    await host.fix(ScreenFix.TRY_AGAIN)
    assert host.jobs is not None and host.state.problem is None
    source.started[2].end()
    await _wait_until(lambda: len(source.started) == 4 and host.jobs is not None)
    assert host.state.problem is None


async def test_a_paused_screen_stays_paused_with_a_new_driver(tmp_path: Path) -> None:
    source = FakeSource()
    host = _host(source, MemorySettingsStore(), tmp_path)
    await host.open(USER_A)
    await host.set_allowed(True)
    before = host.jobs
    host.pause()
    source.started[0].end()
    await _wait_until(lambda: host.jobs is not before)
    assert host.jobs is not None and host.jobs.paused and host.state.paused


async def test_a_driver_that_cannot_be_started_again_is_a_problem(tmp_path: Path) -> None:
    source = FakeSource()
    host = _host(source, MemorySettingsStore(), tmp_path)
    await host.open(USER_A)
    await host.set_allowed(True)
    source.fails_to_start = True
    source.started[0].end()
    await _wait_until(lambda: host.jobs is None)
    assert host.state.problem == DRIVER_START_FAILED_SENTENCE and source.started[0].disposed

    # One that starts and gives no size does not work either.
    source.fails_to_start = False
    source.next_screen = FakeScreen()
    source.next_screen.ended = True
    await host.fix(ScreenFix.TRY_AGAIN)
    assert host.jobs is None and source.next_screen.disposed
    assert host.state.problem == DRIVER_START_FAILED_SENTENCE


async def test_a_driver_that_does_not_answer_keeps_the_computer_connected(tmp_path: Path) -> None:
    source = FakeSource()
    host = _host(source, MemorySettingsStore(), tmp_path)
    await host.open(USER_A)
    await host.set_allowed(True)
    bridge = DesktopConnector(host, CALLER.connector)
    offered = await bridge.offered()
    source.started[0].ended = True
    assert offered is not None and await bridge.offered() == offered


@pytest.mark.parametrize(
    ("kind", "finding", "named"),
    [
        (
            ScreenCheckKind.MAC_SCREEN_RECORDING,
            ScreenFinding.SCREEN_RECORDING_MISSING,
            "Screen Recording",
        ),
        (
            ScreenCheckKind.MAC_ACCESSIBILITY,
            ScreenFinding.ACCESSIBILITY_MISSING,
            "Accessibility",
        ),
    ],
)
async def test_a_permission_that_the_person_took_back_ends_the_sharing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: ScreenCheckKind,
    finding: ScreenFinding,
    named: str,
) -> None:
    now = [1_000.0]
    clock = SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr("drover.desktop_screen.host.time", clock)
    source = FakeSource()
    source.report = ScreenReport((ScreenCheck(kind, ScreenFinding.PASSED),))
    host = _host(source, MemorySettingsStore(), tmp_path, system="macos")
    await host.open(USER_A)
    await host.set_allowed(True)
    bridge = DesktopConnector(host, CALLER.connector)
    caller = ConnectorCaller(CALLER.connector, "Laptop", "Owner")

    async def checks_after(seconds: float, *, failed: bool) -> int:
        now[0] += seconds
        source.checks = 0
        if failed:
            host.look_at_permissions(after_a_failure=True)
        else:
            await bridge.execute("screen_windows", _windows_job(), caller)
        await asyncio.sleep(0.02)
        return source.checks

    assert await checks_after(0, failed=False) == 1
    assert await checks_after(29, failed=False) == 0
    assert await checks_after(2, failed=False) == 1
    assert await checks_after(4, failed=True) == 0
    source.report = ScreenReport((ScreenCheck(kind, finding),))
    assert await checks_after(2, failed=True) >= 2
    await _wait_until(lambda: host.jobs is None)
    assert host.state.problem == taken_permission_sentence(named) and named in host.state.problem
    assert source.started[0].disposed and await bridge.offered() is None

    # It is shared again when the person gives the permission and starts it.
    source.report = ScreenReport((ScreenCheck(kind, ScreenFinding.PASSED),))
    await host.set_allowed(True)
    assert host.jobs is not None and host.state.problem is None


@pytest.mark.parametrize(("system", "checks"), [("macos", 1), ("windows", 0), ("linux", 0)])
async def test_a_job_that_failed_looks_at_the_permissions_soon_and_only_on_a_mac(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str, checks: int
) -> None:
    now = [1_000.0]
    clock = SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr("drover.desktop_screen.host.time", clock)
    source = FakeSource()
    host = _host(source, MemorySettingsStore(), tmp_path, system=system)
    await host.open(USER_A)
    await host.set_allowed(True)
    bridge = DesktopConnector(host, CALLER.connector)
    caller = ConnectorCaller(CALLER.connector, "Laptop", "Owner")
    seen: list[int] = []
    broken = AsyncMock(side_effect=DriverFailedError("The sample driver gave no answer."))
    for answers in (source.started[0].windows, broken):
        monkeypatch.setattr(source.started[0], "windows", answers)
        source.checks = 0
        await bridge.execute("screen_windows", _windows_job(), caller)
        await asyncio.sleep(0.02)
        seen.append(source.checks)
        now[0] += 6
    assert seen == [checks, checks]
