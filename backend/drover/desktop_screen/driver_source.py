"""ScreenSource protocol, stop-key protocol, and the pinned-driver screen source.

Port of Drover.Native/Platforms/Desktop/Screen/IScreenSource.cs, DriverScreenSource.cs and
StopKey.cs. The platform modules provide native registration where supported.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from drover.desktop_screen.checks import (
    LinuxDesktop,
    ScreenFacts,
    ScreenFix,
    ScreenProbes,
    ScreenReport,
    read_screen_facts,
    screen_fix_link,
    screen_platform_report,
)
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.driver_process import DriverProcess
from drover.desktop_screen.driver_screen import CuaDriverScreen, ScreenSystem
from drover.desktop_screen.driver_store import DriverStore
from drover.desktop_screen.screen import Screen

_LOGGER = logging.getLogger(__name__)

START_LIMIT_SECONDS = 30.0


class StopKey(Protocol):
    @property
    def works(self) -> bool: ...

    @property
    def pressed(self) -> Callable[[], None] | None: ...

    @pressed.setter
    def pressed(self, stop: Callable[[], None] | None) -> None: ...

    def hold(self, held: bool) -> None: ...

    def dispose(self) -> None: ...


class NoStopKey:
    """A system with no stop-key registration: EscStops is false and the card names Pause."""

    def __init__(self) -> None:
        self._pressed: Callable[[], None] | None = None
        self.held: list[bool] = []

    @property
    def works(self) -> bool:
        return False

    @property
    def pressed(self) -> Callable[[], None] | None:
        return self._pressed

    @pressed.setter
    def pressed(self, stop: Callable[[], None] | None) -> None:
        self._pressed = stop

    def hold(self, held: bool) -> None:
        self.held.append(held)

    def dispose(self) -> None:
        return None


class ScreenSource(Protocol):
    @property
    def esc_stops(self) -> bool: ...

    async def check(self) -> ScreenReport: ...

    async def request(self) -> None: ...

    async def fix(self, fix: ScreenFix) -> None: ...

    async def start(self, stop: Callable[[], None]) -> Screen: ...

    def hold(self, held: bool) -> None: ...

    def dispose(self) -> None: ...


ProcessFactory = Callable[[str, DriverPin], Awaitable[DriverProcess]]
OpenUrl = Callable[[str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class DriverScreenSource:
    pin: DriverPin
    store: DriverStore
    system: ScreenSystem
    stop_key: StopKey | None
    client_version: str
    logger: logging.Logger | None = None
    facts: Callable[[], ScreenFacts] | None = None
    inherited: Sequence[str] | None = None
    open_url: OpenUrl | None = None
    probes: ScreenProbes | None = None
    process_factory: ProcessFactory | None = None

    @property
    def esc_stops(self) -> bool:
        return bool(self.stop_key is not None and self.stop_key.works)

    def _facts(self) -> ScreenFacts:
        if self.facts is not None:
            return self.facts()
        return read_screen_facts(
            driver_folder=str(self.store.version_folder),
            has_driver=self.store.artifact is not None,
        )

    async def check(self) -> ScreenReport:
        here = self._facts()
        if (
            self.probes is not None
            and here.system == "linux"
            and here.has_driver
            and here.linux.session == LinuxDesktop.X11
        ):
            accessibility = await self.probes.accessibility()
            here = ScreenFacts(
                here.system,
                here.session,
                here.driver_folder,
                here.has_driver,
                here.version,
                here.linux,
                accessibility,
            )
        return screen_platform_report(here)

    async def request(self) -> None:
        return None

    async def fix(self, fix: ScreenFix) -> None:
        if fix is ScreenFix.TURN_ON_ACCESSIBILITY:
            if self.probes is not None:
                await self.probes.turn_on_accessibility()
            return
        here = self._facts()
        page = screen_fix_link(here.system, here.version, fix)
        if self.open_url is None or page is None:
            return
        try:
            await self.open_url(page)
        except (OSError, ValueError, RuntimeError, NotImplementedError) as error:
            logger = self.logger or _LOGGER
            logger.warning(
                "The system's settings page for %s could not be opened (%s).",
                fix.value,
                type(error).__name__,
            )

    async def start(self, stop: Callable[[], None]) -> Screen:
        program = await self.store.ready()
        if self.process_factory is not None:
            driver = await self.process_factory(program, self.pin)
        else:
            driver = await self._launch(program)
        try:
            await driver.initialize(self.client_version, START_LIMIT_SECONDS)
        except BaseException:
            await driver.aclose()
            raise
        if self.stop_key is not None:
            self.stop_key.pressed = stop

        def on_end() -> None:
            self.hold(False)

        return CuaDriverScreen(driver, self.system, on_end)

    async def _launch(self, program: str) -> DriverProcess:
        arguments, environment = self.pin.launch(self.store.artifact)
        return await DriverProcess.start(
            program,
            arguments,
            environment,
            logger=self.logger or _LOGGER,
            inherited=self.inherited,
        )

    def hold(self, held: bool) -> None:
        if self.stop_key is not None:
            self.stop_key.hold(held)

    def dispose(self) -> None:
        if self.stop_key is not None:
            self.stop_key.dispose()
