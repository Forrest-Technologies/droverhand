"""Build the local screen host on explicit interactive opt-in."""

import asyncio
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path

from drover.connector_cli.store import default_config_folder
from drover.desktop_screen.checks import (
    NOT_IN_THIS_BUILD,
    ScreenCheck,
    ScreenCheckKind,
    ScreenFinding,
    ScreenReport,
    current_system,
)
from drover.desktop_screen.codec import as_jpeg, as_png
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.driver_source import DriverScreenSource
from drover.desktop_screen.driver_store import DriverStore
from drover.desktop_screen.host import DesktopScreenHost, MemorySettingsStore
from drover.desktop_screen.programs import create_opening


def create_host() -> DesktopScreenHost:
    """Keep screen sharing and local app approvals scoped to this invocation."""
    pin = DriverPin.read()
    system = current_system()
    store = DriverStore(pin, pin.this_system(), default_config_folder() / "screen-driver")
    source = _source(system, pin, store)
    return DesktopScreenHost(source, MemorySettingsStore(), system=system)


def _source(system: str, pin: DriverPin, store: DriverStore) -> DriverScreenSource:
    if system == "windows":
        from drover.desktop_screen.windows_host import WindowsStopKey, screen_facts, screen_system

        return DriverScreenSource(
            pin,
            store,
            replace(
                screen_system(), as_png=as_png, as_jpeg=as_jpeg, opening=create_opening(system)
            ),
            WindowsStopKey(),
            "0.1.0",
            facts=partial(screen_facts, str(store.version_folder), store.artifact is not None),
        )
    if system in {"macos", "linux"}:
        from drover.desktop_screen import posix_host

        source_type = _MacSource if system == "macos" else DriverScreenSource
        return source_type(
            pin,
            store,
            replace(
                posix_host.screen_system(system=system),
                as_png=as_png,
                as_jpeg=as_jpeg,
                opening=create_opening(system),
            ),
            posix_host.stop_key(system=system),
            "0.1.0",
            facts=partial(
                posix_host.screen_facts,
                str(store.version_folder),
                store.artifact is not None,
                system=system,
            ),
            probes=posix_host.screen_probes(system=system),
        )
    from drover.connector_cli.errors import ConnectorRefusedError

    raise ConnectorRefusedError("Screen sharing is unavailable on this desktop.")


async def _signed_runtime() -> bool:
    try:
        process = await asyncio.create_subprocess_exec(
            "/usr/bin/codesign",
            "--verify",
            "--strict",
            "-R=anchor apple generic",
            str(await asyncio.to_thread(Path(sys.executable).resolve)),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return False
    try:
        return await asyncio.wait_for(process.wait(), 5) == 0
    except TimeoutError:
        return False
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


class _MacSource(DriverScreenSource):
    async def check(self) -> ScreenReport:
        from drover.desktop_screen.posix_host import macos_probes

        if self.store.artifact is None:
            return NOT_IN_THIS_BUILD
        if not await _signed_runtime():
            return ScreenReport(
                (ScreenCheck(ScreenCheckKind.MAC_BUILD, ScreenFinding.UNSIGNED_BUILD),)
            )
        probes = macos_probes()
        if not await probes.session_active():
            return ScreenReport(
                (ScreenCheck(ScreenCheckKind.MAC_BUILD, ScreenFinding.NO_DESKTOP_SESSION),)
            )
        return ScreenReport(
            (
                ScreenCheck(ScreenCheckKind.MAC_BUILD, ScreenFinding.PASSED),
                ScreenCheck(
                    ScreenCheckKind.MAC_ACCESSIBILITY,
                    ScreenFinding.PASSED
                    if await probes.accessibility()
                    else ScreenFinding.ACCESSIBILITY_MISSING,
                ),
                ScreenCheck(
                    ScreenCheckKind.MAC_SCREEN_RECORDING,
                    ScreenFinding.PASSED
                    if await probes.screen_recording()
                    else ScreenFinding.SCREEN_RECORDING_MISSING,
                ),
            )
        )
