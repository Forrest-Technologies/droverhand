"""Platform composition is checked without opening a real desktop."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from drover.desktop_screen import platform_host, posix_host
from drover.desktop_screen.checks import ScreenFacts, ScreenFinding, ScreenFix, ScreenReadiness
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.driver_source import NoStopKey
from drover.desktop_screen.driver_store import DriverStore
from drover.desktop_screen.host import DesktopScreenHost, MemorySettingsStore


async def test_wayland_never_starts_the_pinned_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("DROVER_CONNECTOR_HOME", str(tmp_path))
    monkeypatch.setattr(platform_host, "current_system", lambda: "linux")
    monkeypatch.setattr(DriverPin, "this_system", staticmethod(lambda: "linux-x64"))
    start = AsyncMock()
    monkeypatch.setattr(DriverStore, "ready", start)
    host = platform_host.create_host()
    try:
        await host.open("test")
        await host.set_allowed(True)
        assert host.state.readiness is ScreenReadiness.DESKTOP_NOT_SUPPORTED
        assert host.jobs is None
        start.assert_not_called()
    finally:
        host.dispose()


async def test_macos_requires_signed_host_session_and_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin = DriverPin.read()
    monkeypatch.setattr(posix_host, "stop_key", lambda **kwargs: NoStopKey())
    monkeypatch.setattr(platform_host, "can_start_checked", lambda: True)
    source = platform_host._source("macos", pin, DriverStore(pin, "macos", tmp_path))
    signed = AsyncMock(return_value=False)
    monkeypatch.setattr(platform_host, "_signed_runtime", signed)
    assert (await source.check()).readiness is ScreenReadiness.UNSIGNED_BUILD
    signed.return_value = True
    active = AsyncMock(return_value=False)
    permission = AsyncMock(return_value=False)
    probes = posix_host.MacScreenProbes(permission, permission, active, AsyncMock(), AsyncMock())
    monkeypatch.setattr(posix_host, "macos_probes", lambda: probes)
    assert (await source.check()).readiness is ScreenReadiness.NO_DESKTOP_SESSION
    active.return_value = True
    assert (await source.check()).readiness is ScreenReadiness.MISSING_PERMISSION
    permission.return_value = True
    assert (await source.check()).readiness is ScreenReadiness.READY
    source.dispose()


async def test_an_old_macos_is_named_before_any_prompt_or_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin = DriverPin.read()
    monkeypatch.setattr(posix_host, "stop_key", lambda **kwargs: NoStopKey())
    monkeypatch.setattr(platform_host, "can_start_checked", lambda: False)
    asked, started = AsyncMock(), AsyncMock()
    probes = posix_host.MacScreenProbes(asked, asked, asked, asked, asked)
    monkeypatch.setattr(posix_host, "macos_probes", lambda: probes)
    monkeypatch.setattr(DriverStore, "ready", started)
    source = platform_host._source("macos", pin, DriverStore(pin, "macos", tmp_path))
    host = DesktopScreenHost(source, MemorySettingsStore(), tmp_path / "apps")
    try:
        await host.open("test")
        await host.set_allowed(True)
        assert host.state.checks[0].finding is ScreenFinding.SYSTEM_TOO_OLD
        assert host.state.readiness is ScreenReadiness.DESKTOP_NOT_SUPPORTED
        assert host.jobs is None
        asked.assert_not_called()
        started.assert_not_called()
    finally:
        host.dispose()


async def test_macos_asks_for_each_missing_permission_and_opens_its_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin = DriverPin.read()
    monkeypatch.setattr(posix_host, "stop_key", lambda **kwargs: NoStopKey())
    monkeypatch.setattr(platform_host, "can_start_checked", lambda: True)
    monkeypatch.setattr(platform_host, "_signed_runtime", AsyncMock(return_value=True))
    opened = AsyncMock()
    monkeypatch.setattr(platform_host, "_open_settings", opened)
    fresh = AsyncMock(return_value=False)
    accessibility, recording = AsyncMock(return_value=True), AsyncMock(return_value=False)
    ask_accessibility, ask_recording = AsyncMock(), AsyncMock()
    probes = posix_host.MacScreenProbes(
        accessibility, recording, AsyncMock(return_value=True), ask_accessibility, ask_recording
    )
    monkeypatch.setattr(posix_host, "macos_probes", lambda: probes)
    monkeypatch.setattr(
        posix_host,
        "screen_facts",
        lambda *_args, **_kwargs: ScreenFacts("macos", 1, "", True, (25, 0)),
    )
    source = platform_host._source("macos", pin, DriverStore(pin, "macos", tmp_path), fresh)

    assert (await source.check()).readiness is ScreenReadiness.MISSING_PERMISSION
    await source.request()
    ask_accessibility.assert_not_awaited()
    ask_recording.assert_awaited_once()

    # This process still has the old answer. A new process has the current one.
    fresh.return_value = True
    assert (await source.check()).readiness is ScreenReadiness.READY
    await source.request()
    ask_recording.assert_awaited_once()

    # The same goes for a permission that the person took back.
    recording.return_value, fresh.return_value = True, False
    assert (await source.check()).readiness is ScreenReadiness.MISSING_PERMISSION

    await source.fix(ScreenFix.SCREEN_RECORDING_SETTINGS)
    assert [call.args for call in opened.await_args_list] == [
        ("x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",)
    ]
    source.dispose()


async def test_macos_setup_asks_for_one_permission_and_always_opens_its_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened, accessibility, recording = AsyncMock(), AsyncMock(), AsyncMock()
    probe = AsyncMock(return_value=False)
    probes = posix_host.MacScreenProbes(probe, probe, probe, accessibility, recording)
    monkeypatch.setattr(posix_host, "macos_probes", lambda: probes)
    monkeypatch.setattr(platform_host, "_open_settings", opened)

    await platform_host.ask_mac_permission(ScreenFix.ACCESSIBILITY_SETTINGS)
    accessibility.assert_awaited_once()
    recording.assert_not_awaited()
    await platform_host.ask_mac_permission(ScreenFix.SCREEN_RECORDING_SETTINGS)
    await platform_host.ask_mac_permission(ScreenFix.SCREEN_RECORDING_SETTINGS)
    accessibility.assert_awaited_once()
    assert [call.args[0].rpartition("?")[2] for call in opened.await_args_list] == [
        "Privacy_Accessibility",
        "Privacy_ScreenCapture",
        "Privacy_ScreenCapture",
    ]


async def test_the_signature_is_checked_until_it_is_good(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform_host, "_SIGNED", set())
    codes = [1, 0]
    started = 0

    async def start(*_command: str, **_pipes: int) -> SimpleNamespace:
        nonlocal started
        code = codes[started]
        started += 1
        return SimpleNamespace(returncode=code, wait=AsyncMock(return_value=code))

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    assert not await platform_host._signed_runtime()
    assert await platform_host._signed_runtime() and started == 2
    assert await platform_host._signed_runtime() and started == 2
