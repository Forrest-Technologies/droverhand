"""System checks and readiness for offering this computer's screen.

Port of the pure parts of ScreenPlatform.cs, LinuxDesktop.cs, IScreenSource.cs,
ScreenFixLinks.cs and IThisComputer.cs (presentation enums/state).
"""

from __future__ import annotations

import os
import platform as platform_module
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import ClassVar

from drover.desktop_screen.allowed_apps import AllowedApps
from drover.desktop_screen.sentences import (
    ACCESSIBILITY_MISSING_SENTENCE,
    ACCESSIBILITY_OFF_SENTENCE,
    LOCK_NOT_KNOWN_SENTENCE,
    MAC_SESSION_SENTENCE,
    MACOS_TOO_OLD_SENTENCE,
    NO_SCREEN_SUPPORT_SENTENCE,
    NO_SESSION_SENTENCE,
    PROTECTED_FOLDER_SENTENCE,
    SCREEN_LOCKED_SENTENCE,
    UNSIGNED_BUILD_SENTENCE,
    WAYLAND_SENTENCE,
    WINDOWS_SERVICE_SENTENCE,
    libraries_sentence,
)


class LinuxAccessibility(StrEnum):
    RUNNING = "running"
    NOT_RUNNING = "not_running"
    NOT_INSTALLED = "not_installed"


class ScreenReadiness(StrEnum):
    NOT_IN_THIS_BUILD = "not_in_this_build"
    READY = "ready"
    MISSING_PERMISSION = "missing_permission"
    RESTART_NEEDED = "restart_needed"
    UNSIGNED_BUILD = "unsigned_build"
    DESKTOP_NOT_SUPPORTED = "desktop_not_supported"
    NO_DESKTOP_SESSION = "no_desktop_session"
    PROTECTED_FOLDER = "protected_folder"


class ScreenCheckKind(StrEnum):
    DRIVER = "driver"
    WINDOWS_SESSION = "windows_session"
    DRIVER_FOLDER = "driver_folder"
    MAC_BUILD = "mac_build"
    MAC_ACCESSIBILITY = "mac_accessibility"
    MAC_SCREEN_RECORDING = "mac_screen_recording"
    LINUX_SESSION = "linux_session"
    LINUX_ACCESSIBILITY = "linux_accessibility"
    LINUX_PORTAL = "linux_portal"
    LINUX_LIBRARIES = "linux_libraries"
    SCREEN_LOCK = "screen_lock"


class ScreenFinding(StrEnum):
    PASSED = "passed"
    NOT_CHECKED_YET = "not_checked_yet"
    CHECKING = "checking"
    DRIVER_FAILED = "driver_failed"
    NO_DESKTOP_SESSION = "no_desktop_session"
    PROTECTED_FOLDER = "protected_folder"
    UNSIGNED_BUILD = "unsigned_build"
    SYSTEM_TOO_OLD = "system_too_old"
    ACCESSIBILITY_MISSING = "accessibility_missing"
    SCREEN_RECORDING_MISSING = "screen_recording_missing"
    SCREEN_RECORDING_NEEDS_RESTART = "screen_recording_needs_restart"
    NO_SESSION = "no_session"
    DESKTOP_NOT_SUPPORTED = "desktop_not_supported"
    ACCESSIBILITY_NOT_RUNNING = "accessibility_not_running"
    ACCESSIBILITY_NOT_INSTALLED = "accessibility_not_installed"
    PORTAL_NOT_RUNNING = "portal_not_running"
    LIBRARIES_MISSING = "libraries_missing"
    SCREEN_LOCKED = "screen_locked"
    LOCK_NOT_KNOWN = "lock_not_known"


class ScreenFix(StrEnum):
    NONE = "none"
    TRY_AGAIN = "try_again"
    RESTART = "restart"
    ACCESSIBILITY_SETTINGS = "accessibility_settings"
    SCREEN_RECORDING_SETTINGS = "screen_recording_settings"
    TURN_ON_ACCESSIBILITY = "turn_on_accessibility"


class ScreenSelfTest(StrEnum):
    NOT_RUN = "not_run"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"


class ScreenFreedom(StrEnum):
    EVERY_APP = "EveryApp"
    GUARDED_APPS = "GuardedApps"
    ANY_KEYS = "AnyKeys"
    ANY_TEXT = "AnyText"


class LinuxDesktopSession(StrEnum):
    X11 = "x11"
    WAYLAND = "wayland"


@dataclass(frozen=True, slots=True)
class LinuxDesktop:
    session: str = ""
    desktop: str = ""

    X11: ClassVar[str] = "x11"
    WAYLAND: ClassVar[str] = "wayland"

    @property
    def named(self) -> str:
        kind = {"x11": "X11", "wayland": "Wayland"}.get(self.session, "")
        if not kind or not self.desktop:
            return kind
        return f"{kind} on {_DESKTOP_NAMES.get(self.desktop, self.desktop)}"

    @classmethod
    def detect(cls, variable: Callable[[str], str | None]) -> LinuxDesktop:
        said = (variable("XDG_SESSION_TYPE") or "").strip().lower()
        if said in ("x11", "wayland"):
            session = said
        elif variable("WAYLAND_DISPLAY"):
            session = "wayland"
        elif variable("DISPLAY"):
            session = "x11"
        else:
            session = ""
        if not session:
            return NONE_LINUX_DESKTOP
        return cls(session, _desktop_of(variable))


NONE_LINUX_DESKTOP = LinuxDesktop()

_DESKTOP_NAMES = {
    "gnome": "GNOME",
    "kde": "KDE Plasma",
    "sway": "Sway",
    "hyprland": "Hyprland",
    "niri": "niri",
    "labwc": "labwc",
    "xfce": "Xfce",
    "cinnamon": "Cinnamon",
    "mate": "MATE",
    "lxqt": "LXQt",
    "lxde": "LXDE",
    "budgie": "Budgie",
    "pantheon": "Pantheon",
    "cosmic": "COSMIC",
    "unity": "Unity",
    "i3": "i3",
}
_SOCKETS = (
    ("SWAYSOCK", "sway"),
    ("HYPRLAND_INSTANCE_SIGNATURE", "hyprland"),
    ("NIRI_SOCKET", "niri"),
)
_DESKTOP_VARIABLES = ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION")
_LONGEST_NAME = 24


def _desktop_of(variable: Callable[[str], str | None]) -> str:
    for socket, desktop in _SOCKETS:
        if variable(socket):
            return desktop
    parts: list[str] = []
    for name in _DESKTOP_VARIABLES:
        for part in (variable(name) or "").split(":"):
            short = _short_desktop(part.strip())
            if short:
                parts.append(short)
    for part in parts:
        if part in _DESKTOP_NAMES:
            return part
    return parts[0] if parts else ""


def _short_desktop(name: str) -> str:
    lower = name.lower()
    if "plasma" in lower or lower == "kde":
        return "kde"
    if lower.startswith("gnome"):
        return "gnome"
    if "cinnamon" in lower:
        return "cinnamon"
    if lower.startswith("sway"):
        return "sway"
    kept = "".join(
        character
        for character in lower
        if character.isascii() and (character.isalnum() or character == "-")
    )
    return kept[:_LONGEST_NAME]


@dataclass(frozen=True, slots=True)
class ScreenCheck:
    kind: ScreenCheckKind
    finding: ScreenFinding
    detail: str | None = None

    @property
    def passed(self) -> bool:
        return self.finding is ScreenFinding.PASSED


@dataclass(frozen=True, slots=True)
class ScreenReport:
    checks: tuple[ScreenCheck, ...] = ()
    offered: bool = True

    @property
    def readiness(self) -> ScreenReadiness:
        if not self.offered:
            return ScreenReadiness.NOT_IN_THIS_BUILD
        found = {_readiness_of(check.finding) for check in self.checks}
        for candidate in (
            ScreenReadiness.NO_DESKTOP_SESSION,
            ScreenReadiness.PROTECTED_FOLDER,
            ScreenReadiness.UNSIGNED_BUILD,
            ScreenReadiness.DESKTOP_NOT_SUPPORTED,
            ScreenReadiness.MISSING_PERMISSION,
            ScreenReadiness.RESTART_NEEDED,
        ):
            if candidate in found:
                return candidate
        return ScreenReadiness.READY

    def says(self, other: ScreenReport) -> bool:
        return self.offered == other.offered and self.checks == other.checks


NOT_IN_THIS_BUILD = ScreenReport((), offered=False)


def _readiness_of(finding: ScreenFinding) -> ScreenReadiness:
    if finding in (
        ScreenFinding.NO_DESKTOP_SESSION,
        ScreenFinding.SCREEN_LOCKED,
        ScreenFinding.LOCK_NOT_KNOWN,
    ):
        return ScreenReadiness.NO_DESKTOP_SESSION
    if finding is ScreenFinding.PROTECTED_FOLDER:
        return ScreenReadiness.PROTECTED_FOLDER
    if finding is ScreenFinding.UNSIGNED_BUILD:
        return ScreenReadiness.UNSIGNED_BUILD
    if finding in (
        ScreenFinding.NO_SESSION,
        ScreenFinding.DESKTOP_NOT_SUPPORTED,
        ScreenFinding.SYSTEM_TOO_OLD,
        ScreenFinding.LIBRARIES_MISSING,
    ):
        return ScreenReadiness.DESKTOP_NOT_SUPPORTED
    if finding is ScreenFinding.SCREEN_RECORDING_NEEDS_RESTART:
        return ScreenReadiness.RESTART_NEEDED
    if finding in (
        ScreenFinding.ACCESSIBILITY_MISSING,
        ScreenFinding.SCREEN_RECORDING_MISSING,
        ScreenFinding.ACCESSIBILITY_NOT_RUNNING,
        ScreenFinding.ACCESSIBILITY_NOT_INSTALLED,
        ScreenFinding.PORTAL_NOT_RUNNING,
    ):
        return ScreenReadiness.MISSING_PERMISSION
    return ScreenReadiness.READY


@dataclass(frozen=True, slots=True)
class ScreenFacts:
    system: str
    session: int
    driver_folder: str
    has_driver: bool
    version: tuple[int, ...] = (0, 0)
    linux: LinuxDesktop = NONE_LINUX_DESKTOP
    accessibility: LinuxAccessibility = LinuxAccessibility.RUNNING


@dataclass(frozen=True, slots=True)
class ScreenProbes:
    accessibility: Callable[[], Awaitable[LinuxAccessibility]]
    turn_on_accessibility: Callable[[], Awaitable[None]]


def screen_platform_report(facts: ScreenFacts) -> ScreenReport:
    if not facts.has_driver:
        return NOT_IN_THIS_BUILD
    if facts.system == "windows":
        return ScreenReport(
            (
                ScreenCheck(
                    ScreenCheckKind.WINDOWS_SESSION,
                    ScreenFinding.NO_DESKTOP_SESSION
                    if facts.session == 0
                    else ScreenFinding.PASSED,
                ),
                ScreenCheck(
                    ScreenCheckKind.DRIVER_FOLDER,
                    ScreenFinding.PROTECTED_FOLDER
                    if is_under_windows_apps(facts.driver_folder)
                    else ScreenFinding.PASSED,
                ),
            )
        )
    if facts.system == "linux":
        return _linux_report(facts)
    return NOT_IN_THIS_BUILD


async def platform_report(facts: ScreenFacts, probes: ScreenProbes | None) -> ScreenReport:
    """The report with the accessibility service, which only an X11 session is asked about."""
    if (
        probes is not None
        and facts.system == "linux"
        and facts.has_driver
        and facts.linux.session == LinuxDesktop.X11
    ):
        facts = replace(facts, accessibility=await probes.accessibility())
    return screen_platform_report(facts)


def _linux_report(facts: ScreenFacts) -> ScreenReport:
    session = {
        LinuxDesktop.X11: ScreenFinding.PASSED,
        LinuxDesktop.WAYLAND: ScreenFinding.DESKTOP_NOT_SUPPORTED,
    }.get(facts.linux.session, ScreenFinding.NO_SESSION)
    checks = [
        ScreenCheck(
            ScreenCheckKind.LINUX_SESSION,
            session,
            facts.linux.named if facts.linux.named else None,
        )
    ]
    if session is ScreenFinding.PASSED:
        accessibility = {
            LinuxAccessibility.RUNNING: ScreenFinding.PASSED,
            LinuxAccessibility.NOT_RUNNING: ScreenFinding.ACCESSIBILITY_NOT_RUNNING,
            LinuxAccessibility.NOT_INSTALLED: ScreenFinding.ACCESSIBILITY_NOT_INSTALLED,
        }.get(facts.accessibility, ScreenFinding.ACCESSIBILITY_NOT_INSTALLED)
        checks.append(ScreenCheck(ScreenCheckKind.LINUX_ACCESSIBILITY, accessibility))
    return ScreenReport(tuple(checks))


def lock_check(locked: bool | None) -> ScreenCheck:
    """``None`` is a desktop that does not say. No bot may use its screen either."""
    finding = {
        True: ScreenFinding.SCREEN_LOCKED,
        False: ScreenFinding.PASSED,
        None: ScreenFinding.LOCK_NOT_KNOWN,
    }[locked]
    return ScreenCheck(ScreenCheckKind.SCREEN_LOCK, finding)


_OBSTACLES = {
    ScreenFinding.SYSTEM_TOO_OLD: MACOS_TOO_OLD_SENTENCE,
    ScreenFinding.UNSIGNED_BUILD: UNSIGNED_BUILD_SENTENCE,
    ScreenFinding.NO_DESKTOP_SESSION: WINDOWS_SERVICE_SENTENCE,
    ScreenFinding.PROTECTED_FOLDER: PROTECTED_FOLDER_SENTENCE,
    ScreenFinding.NO_SESSION: NO_SESSION_SENTENCE,
    ScreenFinding.DESKTOP_NOT_SUPPORTED: WAYLAND_SENTENCE,
    ScreenFinding.ACCESSIBILITY_NOT_RUNNING: ACCESSIBILITY_OFF_SENTENCE,
    ScreenFinding.ACCESSIBILITY_NOT_INSTALLED: ACCESSIBILITY_MISSING_SENTENCE,
    ScreenFinding.SCREEN_LOCKED: SCREEN_LOCKED_SENTENCE,
    ScreenFinding.LOCK_NOT_KNOWN: LOCK_NOT_KNOWN_SENTENCE,
}


def screen_obstacle(report: ScreenReport) -> str | None:
    """The first thing that stands in the way of sharing this screen, and what to do about it.

    A missing permission of macOS is not one: the app leads through those.
    """
    if not report.offered:
        return NO_SCREEN_SUPPORT_SENTENCE
    for check in report.checks:
        if check.finding is ScreenFinding.LIBRARIES_MISSING:
            return libraries_sentence(check.detail or "a system library")
        if (
            check.kind is ScreenCheckKind.MAC_BUILD
            and check.finding is ScreenFinding.NO_DESKTOP_SESSION
        ):
            return MAC_SESSION_SENTENCE
        if sentence := _OBSTACLES.get(check.finding):
            return sentence
    return None


def is_under_windows_apps(folder: str) -> bool:
    return any(part.casefold() == "windowsapps" for part in re.split(r"[\\/]", folder))


def screen_fix_link(system: str, version: tuple[int, ...], fix: ScreenFix) -> str | None:
    if system != "macos" or version < (14, 0):
        return None
    if fix is ScreenFix.ACCESSIBILITY_SETTINGS:
        return "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
    if fix is ScreenFix.SCREEN_RECORDING_SETTINGS:
        return "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
    return None


def current_system() -> str:
    system = platform_module.system().lower()
    if system == "windows":
        return "windows"
    if system == "darwin":
        return "macos"
    if system == "linux":
        return "linux"
    return system


def current_version() -> tuple[int, ...]:
    parts = []
    for part in platform_module.release().split("."):
        digits = "".join(character for character in part if character.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) or (0, 0)


def read_screen_facts(
    *,
    system: str | None = None,
    session: int = 1,
    driver_folder: str,
    has_driver: bool,
    variable: Callable[[str], str | None] | None = None,
) -> ScreenFacts:
    chosen = system or current_system()
    env = variable or os.environ.get
    linux = LinuxDesktop.detect(env) if chosen == "linux" else NONE_LINUX_DESKTOP
    return ScreenFacts(
        chosen,
        session,
        driver_folder,
        has_driver,
        current_version() if chosen == "windows" or chosen == "macos" else (0, 0),
        linux,
    )


@dataclass(frozen=True, slots=True)
class AllowedScreenApp:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class ScreenAppRequest:
    id: str
    bot: str
    app: str
    can_remember: bool = False


@dataclass(frozen=True, slots=True)
class ScreenState:
    readiness: ScreenReadiness
    allowed: bool
    take_over: bool
    apps: tuple[AllowedScreenApp, ...]
    in_use: bool = False
    paused: bool = False
    bot: str | None = None
    app: str | None = None
    asking: tuple[ScreenAppRequest, ...] = ()
    esc_stops: bool = False
    problem: str | None = None
    starting: bool = False
    freedoms: tuple[ScreenFreedom, ...] = ()
    checks: tuple[ScreenCheck, ...] = ()
    system: str | None = None
    self_test: ScreenSelfTest = ScreenSelfTest.NOT_RUN


def allowed_screen_apps(allowed: AllowedApps) -> tuple[AllowedScreenApp, ...]:
    from drover.desktop_screen.names import shown

    return tuple(AllowedScreenApp(app.id, shown(app.name, app.id)) for app in allowed.list())
