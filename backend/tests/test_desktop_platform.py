"""Platform composition is checked without opening a real desktop."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from drover.desktop_screen import platform_host, posix_host
from drover.desktop_screen.checks import ScreenReadiness
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.driver_source import NoStopKey
from drover.desktop_screen.driver_store import DriverStore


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
