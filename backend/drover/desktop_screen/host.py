"""This computer's screen as the desktop host offers it to every space's connector.

Port of Drover.Native/Platforms/Desktop/Screen/DesktopScreen.cs. One DesktopScreenHost owns
the per-person switches and freedoms, the apps always allowed, the prompt queue and the one
ScreenJobs handed to every ConnectorLoop. Turning the screen on is the only time the source
is asked to request system permissions; turning it off announces the change and lets the
screen go after the host has asked its connectors to start again without it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Protocol

from drover.desktop_screen.allowed_apps import AllowedApps
from drover.desktop_screen.checks import (
    NOT_IN_THIS_BUILD,
    ScreenAppRequest,
    ScreenCheck,
    ScreenCheckKind,
    ScreenFinding,
    ScreenFix,
    ScreenFreedom,
    ScreenReadiness,
    ScreenReport,
    ScreenSelfTest,
    ScreenState,
    allowed_screen_apps,
    current_system,
)
from drover.desktop_screen.constants import WHOLE_SCREEN_ID
from drover.desktop_screen.driver_source import ScreenSource
from drover.desktop_screen.errors import ScreenStartError
from drover.desktop_screen.jobs import ANSWER_WAIT_SECONDS, MAX_QUEUE_TIME_SECONDS, ScreenJobs
from drover.desktop_screen.limits import ScreenChoices, ScreenLimits
from drover.desktop_screen.models import (
    ScreenAppAnswer,
    ScreenAppQuestion,
)
from drover.desktop_screen.overlay import Overlay
from drover.desktop_screen.screen import Screen
from drover.desktop_screen.screen_test import OpenTestWindow, ScreenTest
from drover.desktop_screen.sentences import DRIVER_START_FAILED_SENTENCE

_LOGGER = logging.getLogger(__name__)
SETTINGS_KEY = "drover.connector.screen"
# How often a screen that is used is checked for a permission that was taken back.
PERMISSIONS_EVERY_SECONDS = 30.0
PERMISSIONS_AFTER_A_FAILURE_SECONDS = 5.0
DRIVER_ENDED_SENTENCE = (
    "The screen component stopped working again, so this screen is not shared anymore. Start "
    "sharing again. If that does not help, restart this computer."
)
_TAKEN_PERMISSIONS = {
    ScreenFinding.ACCESSIBILITY_MISSING: "Accessibility",
    ScreenFinding.SCREEN_RECORDING_MISSING: "Screen Recording",
}
_BLOCKED_WHEN_OFF = frozenset(
    {
        ScreenReadiness.NOT_IN_THIS_BUILD,
        ScreenReadiness.UNSIGNED_BUILD,
        ScreenReadiness.DESKTOP_NOT_SUPPORTED,
        ScreenReadiness.NO_DESKTOP_SESSION,
        ScreenReadiness.PROTECTED_FOLDER,
    }
)


class SettingsStore(Protocol):
    async def get(self, key: str) -> str | None: ...

    async def set(self, key: str, value: str) -> None: ...


class MemorySettingsStore:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def set(self, key: str, value: str) -> None:
        self.values[key] = value


@dataclass(frozen=True, slots=True)
class _Kept:
    user_id: str = ""
    allowed: bool = False
    take_over: bool = False
    freedoms: tuple[ScreenFreedom, ...] = ()


@dataclass(slots=True)
class _Waiting:
    request: ScreenAppRequest
    question: ScreenAppQuestion
    answer: asyncio.Future[ScreenAppAnswer]


def taken_permission_sentence(permission: str) -> str:
    return (
        f"macOS no longer gives DroverHand the {permission} permission, so this screen is not "
        "shared anymore. In System Settings, open Privacy & Security and turn on DroverHand under "
        f"{permission}. Then start sharing again."
    )


ChangedCallback = Callable[[], None]
ReconnectCallback = Callable[[], Awaitable[None]]
RestartCallback = Callable[[], Awaitable[None]]


class DesktopScreenHost:
    SETTINGS_KEY = SETTINGS_KEY

    def __init__(
        self,
        source: ScreenSource,
        storage: SettingsStore,
        apps_file: str | Path | None = None,
        *,
        logger: logging.Logger | None = None,
        open_test_window: OpenTestWindow | None = None,
        restart: RestartCallback | None = None,
        system: str | None = None,
        answer_wait: float = 60.0,
        session_idle: float = 120.0,
        watch_every: float = 0.08,
        max_queue_time: float = 90.0,
        overlay: Callable[[], Overlay] | None = None,
    ) -> None:
        self._source = source
        self._storage = storage
        self._logger = logger or _LOGGER
        self._always = AllowedApps(apps_file, self._logger)
        self._open_test_window = open_test_window
        self._restart = restart
        self._system = system or current_system()
        self._answer_wait = answer_wait
        self._session_idle = session_idle
        self._watch_every = watch_every
        self._max_queue_time = max_queue_time
        self._overlay = overlay
        self._lock = threading.RLock()
        self._changing = asyncio.Lock()
        self._callbacks: list[ChangedCallback] = []
        self._asking: list[_Waiting] = []
        self._person: str | None = None
        self._kept = _Kept()
        self._report = NOT_IN_THIS_BUILD
        self._self_test = ScreenSelfTest.NOT_RUN
        self._screen: Screen | None = None
        self._jobs: ScreenJobs | None = None
        self._problem: str | None = None
        self._starting = False
        # Whether the driver ended by itself since the person turned the screen on.
        self._ended_once = False
        self._recovering: asyncio.Task[None] | None = None
        self._permissions_task: asyncio.Task[None] | None = None
        self._permissions_at = -math.inf
        self.reconnect: ReconnectCallback | None = None

    # -- public state and events -------------------------------------------------

    @property
    def jobs(self) -> ScreenJobs | None:
        with self._lock:
            return self._jobs

    @property
    def state(self) -> ScreenState:
        with self._lock:
            status = self._jobs.status if self._jobs is not None else None
            return ScreenState(
                readiness=self._report.readiness,
                allowed=self._kept.allowed,
                take_over=self._kept.take_over,
                apps=allowed_screen_apps(self._always),
                in_use=status.active if status is not None else False,
                paused=status.paused if status is not None else False,
                bot=status.bot if status is not None else None,
                app=status.app if status is not None else None,
                asking=tuple(waiting.request for waiting in self._asking),
                esc_stops=self._source.esc_stops,
                problem=self._problem,
                starting=self._starting,
                freedoms=self._freedoms(self._kept),
                checks=self._checks_locked(),
                system=self._system,
                self_test=self._self_test,
            )

    def add_changed(self, callback: ChangedCallback) -> None:
        with self._lock:
            self._callbacks.append(callback)

    def remove_changed(self, callback: ChangedCallback) -> None:
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    # -- person's actions --------------------------------------------------------

    async def open(self, user_id: str) -> None:
        text = await self._storage.get(SETTINGS_KEY)
        parsed = self._parse_kept(text)
        ready = await self._source.check()
        with self._lock:
            self._person = user_id
            self._kept = (
                parsed
                if parsed is not None and parsed.user_id == user_id
                else _Kept(user_id=user_id)
            )
            self._report = ready
        await self._apply()

    async def close(self) -> None:
        with self._lock:
            self._person = None
            self._kept = _Kept()
        await self._apply()

    async def check(self) -> None:
        ready = await self._source.check()
        with self._lock:
            if self._report.says(ready):
                return
            self._report = ready
        await self._apply()

    async def fix(self, fix: ScreenFix) -> None:
        if fix is ScreenFix.NONE:
            return
        if fix is ScreenFix.TRY_AGAIN:
            with self._lock:
                self._problem = None
                self._ended_once = False
            await self._apply()
            return
        if fix is ScreenFix.RESTART:
            if self._restart is not None:
                await self._restart()
            return
        await self._source.fix(fix)
        await self.check()

    async def test(self) -> None:
        with self._lock:
            if (
                self._screen is None
                or self._self_test is ScreenSelfTest.RUNNING
                or (self._jobs is not None and self._jobs.status.active)
            ):
                return
            tested = self._screen
            self._self_test = ScreenSelfTest.RUNNING
        self._announce()
        passed = False
        try:
            if self._open_test_window is not None:
                passed = await ScreenTest.run(tested, self._open_test_window, logger=self._logger)
        except Exception as error:  # noqa: BLE001 - host boundary hides vendor text
            self._logger.warning("The screen's self-test failed (%s).", type(error).__name__)
        with self._lock:
            self._self_test = ScreenSelfTest.PASSED if passed else ScreenSelfTest.FAILED
        self._announce()

    async def set_allowed(self, allowed: bool) -> None:
        ready = await self._source.check()
        with self._lock:
            if self._person is None:
                return
            self._report = ready
            allowed = allowed and ready.readiness not in _BLOCKED_WHEN_OFF
            self._problem = None
            self._ended_once = False
            changed = replace(self._kept, allowed=allowed)
            self._kept = changed
        await self._keep(changed)
        if allowed:
            await self._source.request()
        await self._apply()

    async def set_take_over(self, allowed: bool) -> None:
        with self._lock:
            if self._person is None:
                return
            changed = replace(self._kept, take_over=allowed)
            self._kept = changed
            if self._jobs is not None:
                self._jobs.take_over = allowed
        await self._keep(changed)
        self._announce()

    async def set_freedom(self, freedom: ScreenFreedom, allowed: bool) -> None:
        with self._lock:
            if self._person is None:
                return
            freedoms = [held for held in self._freedoms(self._kept) if held is not freedom]
            if allowed:
                freedoms.append(freedom)
            canonical = tuple(held for held in ScreenFreedom if held in set(freedoms))
            changed = replace(self._kept, freedoms=canonical)
            self._kept = changed
            if self._jobs is not None:
                self._jobs.choices = self._choices(changed)
        await self._keep(changed)
        self._announce()

    def pause(self) -> None:
        jobs = self.jobs
        if jobs is not None:
            jobs.pause()

    def resume(self) -> None:
        jobs = self.jobs
        if jobs is not None:
            jobs.resume()

    def remove_app(self, app_id: str) -> None:
        if self._always.remove(app_id):
            self._announce()

    def answer(self, request_id: str, choice: ScreenAppAnswer | None) -> None:
        with self._lock:
            index = next(
                (
                    index
                    for index, waiting in enumerate(self._asking)
                    if waiting.request.id == request_id
                ),
                -1,
            )
            if index < 0:
                return
            waiting = self._asking.pop(index)
        future = waiting.answer
        if choice is None or not isinstance(choice, ScreenAppAnswer):
            self._resolve_future(future, None)
        else:
            self._resolve_future(future, choice)
        self._announce()

    def dispose(self) -> None:
        with self._lock:
            ending = self._jobs
            ended = self._screen
            self._jobs = None
            self._screen = None
            self._self_test = ScreenSelfTest.NOT_RUN
            tasks = (self._recovering, self._permissions_task)
        for task in tasks:
            if task is not None and not task.get_loop().is_closed():
                task.cancel()
        if ending is not None:
            ending.remove_changed(self._tell)
            ending.dispose()
        self._drop_asking()
        if ended is not None:
            ended.close()
        self._source.dispose()

    # -- starting and stopping ---------------------------------------------------

    async def _apply(self) -> None:
        async with self._changing:
            with self._lock:
                wanted = (
                    self._person is not None
                    and self._kept.allowed
                    and self._report.readiness is ScreenReadiness.READY
                    and self._problem is None
                )
                running = self._jobs is not None
            if wanted and not running:
                await self._start()
            elif not wanted and running:
                await self._stop()
        self._announce()

    async def _start(self) -> None:
        """Starts a driver. It takes the place of the one before, if there is one."""
        with self._lock:
            self._starting = True
        self._announce()
        started: Screen | None = None
        try:
            started = await self._source.start(self.pause)
            made = self._new_jobs(started)
            await made.offered()
        except BaseException as error:
            if started is not None:
                await started.aclose()
            if not isinstance(error, Exception):
                raise
            self._logger.warning(
                "This computer's screen could not be started (%s).", type(error).__name__
            )
            with self._lock:
                self._problem = (
                    str(error)
                    if isinstance(error, ScreenStartError)
                    else DRIVER_START_FAILED_SENTENCE
                )
            return
        finally:
            with self._lock:
                self._starting = False
        with self._lock:
            if self._jobs is not None and self._jobs.paused:
                made.pause()
            made.add_changed(self._tell)
            made.take_over = self._kept.take_over
            made.choices = self._choices(self._kept)
            replaces = self._jobs is not None
            self._screen = started
            self._jobs = made
            self._problem = None
        started.when_ended(partial(self._driver_ended, started))
        if not replaces:
            await self._reconnected()

    def _new_jobs(self, screen: Screen) -> ScreenJobs:
        return ScreenJobs(
            screen,
            limits=ScreenLimits.for_platform(self._system),
            allowed=self._always,
            ask=self._ask,
            answer_wait=self._answer_wait,
            session_idle=self._session_idle,
            watch_every=self._watch_every,
            max_queue_time=self._max_queue_time,
            logger=self._logger,
            overlay=None if self._overlay is None else self._overlay(),
        )

    def _driver_ended(self, screen: Screen) -> None:
        with self._lock:
            if self._screen is screen:
                self._recovering = asyncio.get_running_loop().create_task(self._recover(screen))

    async def _recover(self, screen: Screen) -> None:
        """Starts the driver again after it ended by itself, but only once."""
        self._logger.warning("The screen driver ended by itself.")
        async with self._changing:
            with self._lock:
                if self._screen is not screen:
                    return
                before = self._jobs
                again, self._ended_once = self._ended_once, True
                if again:
                    self._problem = DRIVER_ENDED_SENTENCE
            if not again:
                await self._start()
            if self._problem is not None:
                await self._stop()
                before = None
        self._announce()
        if before is None:
            return
        # The windows, elements and approvals of before belong to the jobs of before.
        before.remove_changed(self._tell)
        self._drop_asking()
        try:
            # A job that runs says itself how far it came, which a disposed one does not.
            await before.ended(MAX_QUEUE_TIME_SECONDS + ANSWER_WAIT_SECONDS)
        finally:
            before.dispose()
            await screen.aclose()
        # The end of a driver lets go of the stop key.
        self._tell()

    def look_at_permissions(self, *, after_a_failure: bool) -> None:
        """macOS lets a person take a permission back at any time and tells nobody."""
        if self._system != "macos":
            return
        waited = time.monotonic() - self._permissions_at
        if waited < (
            PERMISSIONS_AFTER_A_FAILURE_SECONDS if after_a_failure else PERMISSIONS_EVERY_SECONDS
        ) or (self._permissions_task is not None and not self._permissions_task.done()):
            return
        self._permissions_at = time.monotonic()
        self._permissions_task = asyncio.create_task(self._find_taken_permission())

    async def _find_taken_permission(self) -> None:
        try:
            ready = await self._source.check()
            if self._taken_permission(ready) is not None:
                # An answer that did not come in time looks the same, so it is asked twice.
                ready = await self._source.check()
        except OSError as error:
            self._logger.info("The permissions could not be read (%s).", type(error).__name__)
            return
        taken = self._taken_permission(ready)
        with self._lock:
            if taken is None or self._jobs is None:
                return
            self._report = ready
            self._problem = taken_permission_sentence(taken)
        await self._apply()

    @staticmethod
    def _taken_permission(ready: ScreenReport) -> str | None:
        names = (_TAKEN_PERMISSIONS.get(check.finding) for check in ready.checks)
        return next(filter(None, names), None)

    async def _stop(self) -> None:
        with self._lock:
            ending = self._jobs
            ended = self._screen
            self._jobs = None
            self._screen = None
            self._self_test = ScreenSelfTest.NOT_RUN
        self._source.hold(False)
        await self._reconnected()
        if ending is not None:
            ending.remove_changed(self._tell)
            ending.dispose()
        self._drop_asking()
        try:
            if ending is not None:
                # It may still have a menu to close, and it needs the driver for that.
                await ending.ended()
        finally:
            if ended is not None:
                await ended.aclose()

    def _checks_locked(self) -> tuple[ScreenCheck, ...]:
        if not self._report.offered:
            return ()
        if self._starting:
            finding = ScreenFinding.CHECKING
        elif self._jobs is not None:
            finding = ScreenFinding.PASSED
        elif self._problem is not None:
            finding = ScreenFinding.DRIVER_FAILED
        else:
            finding = ScreenFinding.NOT_CHECKED_YET
        return (*self._report.checks, ScreenCheck(ScreenCheckKind.DRIVER, finding))

    @staticmethod
    def _freedoms(kept: _Kept) -> tuple[ScreenFreedom, ...]:
        return tuple(freedom for freedom in ScreenFreedom if freedom in kept.freedoms)

    @staticmethod
    def _choices(kept: _Kept) -> ScreenChoices:
        freedoms = set(kept.freedoms)
        return ScreenChoices(
            ask_for_each_app=ScreenFreedom.EVERY_APP not in freedoms,
            refuse_apps=ScreenFreedom.GUARDED_APPS not in freedoms,
            refuse_keys=ScreenFreedom.ANY_KEYS not in freedoms,
            refuse_text=ScreenFreedom.ANY_TEXT not in freedoms,
        )

    async def _reconnected(self) -> None:
        if self.reconnect is not None:
            await self.reconnect()

    async def _keep(self, kept: _Kept) -> None:
        await self._storage.set(
            SETTINGS_KEY,
            json.dumps(
                {
                    "userId": kept.user_id,
                    "allowed": kept.allowed,
                    "takeOver": kept.take_over,
                    "freedoms": [freedom.value for freedom in kept.freedoms],
                },
                separators=(",", ":"),
            ),
        )

    def _parse_kept(self, text: str | None) -> _Kept | None:
        if not text:
            return None
        try:
            raw: object = json.loads(text)
        except ValueError as error:
            self._logger.warning(
                "The kept screen switches could not be read (%s).",
                type(error).__name__,
            )
            return None
        if not isinstance(raw, dict):
            return None
        user_id = raw.get("userId")
        allowed = raw.get("allowed")
        take_over = raw.get("takeOver")
        freedoms_raw = raw.get("freedoms")
        if not isinstance(user_id, str):
            user_id = ""
        known = {freedom.value: freedom for freedom in ScreenFreedom}
        freedoms: list[ScreenFreedom] = []
        if isinstance(freedoms_raw, list):
            for name in freedoms_raw:
                if isinstance(name, str) and name in known and known[name] not in freedoms:
                    freedoms.append(known[name])
        canonical = tuple(freedom for freedom in ScreenFreedom if freedom in freedoms)
        return _Kept(
            user_id,
            allowed is True,
            take_over is True,
            canonical,
        )

    def _tell(self) -> None:
        with self._lock:
            jobs = self._jobs
        held = jobs is not None and jobs.status.active and not jobs.status.paused
        self._source.hold(held)
        self._announce()

    async def _ask(self, question: ScreenAppQuestion) -> ScreenAppAnswer:
        loop = asyncio.get_running_loop()
        request = ScreenAppRequest(
            uuid.uuid4().hex,
            question.bot,
            question.app,
            bool(question.app_id) and question.app_id != WHOLE_SCREEN_ID,
        )
        waiting = _Waiting(request, question, loop.create_future())
        with self._lock:
            self._asking.append(waiting)
        self._announce()
        try:
            return await waiting.answer
        finally:
            with self._lock:
                if waiting in self._asking:
                    self._asking.remove(waiting)

    def _drop_asking(self) -> None:
        with self._lock:
            asking = list(self._asking)
            self._asking.clear()
        for waiting in asking:
            self._resolve_future(waiting.answer, None)

    @staticmethod
    def _resolve_future(
        future: asyncio.Future[ScreenAppAnswer], value: ScreenAppAnswer | None
    ) -> None:
        if future.done():
            return
        loop = future.get_loop()

        def resolve() -> None:
            if future.done():
                return
            if value is None:
                future.cancel()
            else:
                future.set_result(value)

        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if current is loop:
            resolve()
        elif loop.is_running():
            loop.call_soon_threadsafe(resolve)
        else:
            resolve()

    def _announce(self) -> None:
        with self._lock:
            callbacks = list(self._callbacks)
        for callback in callbacks:
            try:
                callback()
            except Exception as error:  # noqa: BLE001 - host callback must not break jobs
                self._logger.warning(
                    "Telling the app the screen changed failed (%s).",
                    type(error).__name__,
                )
