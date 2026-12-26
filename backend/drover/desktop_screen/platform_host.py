"""Build the local screen host on explicit interactive opt-in."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from drover.connector_cli.store import default_config_folder
from drover.desktop_screen.checks import (
    NOT_IN_THIS_BUILD,
    ScreenCheck,
    ScreenCheckKind,
    ScreenFinding,
    ScreenFix,
    ScreenReport,
    current_system,
    screen_fix_link,
)
from drover.desktop_screen.codec import as_jpeg, as_png
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.driver_process import DriverProcess
from drover.desktop_screen.driver_source import DriverScreenSource
from drover.desktop_screen.driver_store import DriverStore
from drover.desktop_screen.errors import ScreenStartError
from drover.desktop_screen.host import DesktopScreenHost, MemorySettingsStore
from drover.desktop_screen.macos_spawn import (
    NotPinnedError,
    TooOldError,
    can_start_checked,
    start_checked,
)
from drover.desktop_screen.overlay import OverlayProcess, own_command
from drover.desktop_screen.programs import create_opening
from drover.desktop_screen.sentences import DRIVER_NOT_CONFIRMED_SENTENCE, MACOS_TOO_OLD_SENTENCE

if TYPE_CHECKING:
    from drover.desktop_screen.posix_host import MacScreenProbes


ScreenRecordingProbe = Callable[[], Awaitable[bool]]
# An open setup asks each second. What runs already cannot lose its signature, but a check that did
# not end in time can pass later.
_SIGNED: set[Path] = set()


def create_host(
    screen_recording: ScreenRecordingProbe | None = None,
    overlay: Sequence[str] | None = None,
) -> DesktopScreenHost:
    """Keep screen sharing and local app approvals scoped to this invocation.

    ``screen_recording`` asks macOS from a new process, because macOS keeps the first answer it
    gave a process. ``overlay`` starts the program that draws a bot's pointer and marks.
    """
    pin = DriverPin.read()
    system = current_system()
    store = DriverStore(pin, pin.this_system(), default_config_folder() / "screen-driver")
    source = _source(system, pin, store, screen_recording)
    command = own_command() if overlay is None else overlay
    return DesktopScreenHost(
        source, MemorySettingsStore(), system=system, overlay=lambda: OverlayProcess(command)
    )


def _source(
    system: str,
    pin: DriverPin,
    store: DriverStore,
    screen_recording: ScreenRecordingProbe | None = None,
) -> DriverScreenSource:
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

        source = DriverScreenSource(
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
        if system == "linux":
            return source
        return _MacSource(
            source.pin,
            source.store,
            source.system,
            source.stop_key,
            source.client_version,
            facts=source.facts,
            open_url=_open_settings,
            screen_recording=screen_recording,
        )
    from drover.connector_cli.errors import ConnectorRefusedError

    raise ConnectorRefusedError("Screen sharing is unavailable on this desktop.")


async def _signed_runtime() -> bool:
    program = await asyncio.to_thread(Path(sys.executable).resolve)
    if program in _SIGNED:
        return True
    try:
        process = await asyncio.create_subprocess_exec(
            "/usr/bin/codesign",
            "--verify",
            "--strict",
            "-R=anchor apple generic",
            str(program),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return False
    try:
        if await asyncio.wait_for(process.wait(), 5) != 0:
            return False
    except TimeoutError:
        return False
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    _SIGNED.add(program)
    return True


async def _open_settings(url: str) -> None:
    process = await asyncio.create_subprocess_exec(
        "/usr/bin/open",
        url,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(process.wait(), 5)
    except TimeoutError:
        process.kill()
        await process.wait()


@dataclass(frozen=True, slots=True)
class _MacSource(DriverScreenSource):
    screen_recording: ScreenRecordingProbe | None = None

    async def check(self) -> ScreenReport:
        if self.store.artifact is None:
            return NOT_IN_THIS_BUILD
        return await mac_report(self.screen_recording)

    async def request(self) -> None:
        """Shows the system's own prompt for each missing permission. macOS shows each one once."""
        from drover.desktop_screen.posix_host import macos_probes

        probes = macos_probes()
        if not await probes.accessibility():
            await probes.request_accessibility()
        if not await _records(probes, self.screen_recording):
            await probes.request_screen_recording()

    async def _launch(self, program: str) -> DriverProcess:
        """The driver uses the screen as this app, so what runs must be the pinned program."""
        artifact = self.store.artifact
        arguments, switches = self.pin.launch(artifact)
        environment = DriverProcess.build_environment(switches, self.inherited)
        hashes = artifact.code_hashes if artifact is not None else ()
        try:
            process, reader, writer = await start_checked(program, arguments, environment, hashes)
        except NotPinnedError:
            raise ScreenStartError(DRIVER_NOT_CONFIRMED_SENTENCE) from None
        except TooOldError:
            raise ScreenStartError(MACOS_TOO_OLD_SENTENCE) from None
        return DriverProcess(reader, writer, process, self.logger)


async def mac_report(screen_recording: ScreenRecordingProbe | None = None) -> ScreenReport:
    """What this Mac still needs before it can offer its screen. It asks the person nothing."""
    from drover.desktop_screen.posix_host import macos_probes

    # First, so that nobody gives permissions or downloads a driver for nothing.
    if not can_start_checked():
        return _mac_build(ScreenFinding.SYSTEM_TOO_OLD)
    if not await _signed_runtime():
        return _mac_build(ScreenFinding.UNSIGNED_BUILD)
    probes = macos_probes()
    if not await probes.session_active():
        return _mac_build(ScreenFinding.NO_DESKTOP_SESSION)
    accessibility = await probes.accessibility()
    recording = await _records(probes, screen_recording)
    return ScreenReport(
        (
            ScreenCheck(ScreenCheckKind.MAC_BUILD, ScreenFinding.PASSED),
            ScreenCheck(
                ScreenCheckKind.MAC_ACCESSIBILITY,
                ScreenFinding.PASSED if accessibility else ScreenFinding.ACCESSIBILITY_MISSING,
            ),
            ScreenCheck(
                ScreenCheckKind.MAC_SCREEN_RECORDING,
                ScreenFinding.PASSED if recording else ScreenFinding.SCREEN_RECORDING_MISSING,
            ),
        )
    )


async def ask_mac_permission(page: ScreenFix) -> None:
    """Asks macOS for one permission, then opens the settings page that holds its switch.

    The request puts the app in the list on that page. macOS shows its own prompt at most once, so
    the page opens each time.
    """
    from drover.desktop_screen.posix_host import macos_probes

    probes = macos_probes()
    if page is ScreenFix.ACCESSIBILITY_SETTINGS:
        await probes.request_accessibility()
    elif page is ScreenFix.SCREEN_RECORDING_SETTINGS:
        await probes.request_screen_recording()
    # The screen needs a later version than the first one with these pages.
    if link := screen_fix_link("macos", (14, 4), page):
        await _open_settings(link)


async def _records(probes: MacScreenProbes, screen_recording: ScreenRecordingProbe | None) -> bool:
    """A new process knows also of a permission that the person took back."""
    return await (screen_recording or probes.screen_recording)()


def _mac_build(finding: ScreenFinding) -> ScreenReport:
    return ScreenReport((ScreenCheck(ScreenCheckKind.MAC_BUILD, finding),))
