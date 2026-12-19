"""The mouse buttons people hold down on sandbox screens, so that every one is let go of.

A hold belongs to the physical sandbox (its space and row) and to the session that pressed
it. Every method marked "gate held" is called inside ``sandbox_operation`` for that sandbox,
so presses, moves, releases and power controls never interleave. The registry lives in this
API process, as the reference server's does. The provider's own timer covers a process that
dies with a button down.

Bots run in the worker process, which notes nothing. A bot's call lets go of a person's
button inside the sandbox itself and reports which buttons it lifted, whose rows in the
server's record (``sandbox_pointer_holds``, see the runtime) go with the statement the call
makes anyway. A press noted here can be out of date until its own deadline lets go of it again,
which does nothing. Meanwhile its session's moves and its lift are answered as they would be had
the record gone, and another session's press of that button reads the server's record before it
is refused. That record, not the sandbox's own marker, also decides whether a deadline lifts a
button whatever the sandbox says, and only while no command runs in the sandbox: a deadline that
falls during a command lifts only what the sandbox still records, and a recorded press the
sandbox no longer has is asked about again after the command (``waiting``), never counted as a
failure.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from contextvars import Context
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

LIMIT = 10.0
MAX_HOLD = 60.0
STUCK_PROBE = 60.0
STOP_RETRY = 1.0
MAX_FAILED_RELEASES = 6
MAX_HELD_SCREENS = 64
MAX_HELD_SCREENS_PER_SPACE = 8

STUCK = (
    "A mouse button on this screen could not be let go of, so it takes no input until it is. "
    "Let go of the button, or rebuild the sandbox."
)
STOPPING = "This server is stopping, so nothing was pressed. Try again soon."
DUE = (
    "A mouse button on this screen was due to be let go of and could not be, "
    "so nothing was sent. Try again."
)
TAKEN = "Another person is holding that mouse button on this screen."
FULL = (
    "Too many mouse buttons are held on sandbox screens right now, so nothing was pressed. "
    "Let go of one, or try again in a moment."
)

_LOG = logging.getLogger(__name__)

Outcome = Literal["released", "gone", "unreachable", "waiting"]
Screen = tuple[UUID, UUID]


class HoldRefusal(ValueError):
    """An input the held buttons on its screen do not allow, in words a person can read."""


class Cancellable(Protocol):
    def cancel(self) -> object: ...


@dataclass(frozen=True, slots=True)
class PointerOwner:
    user_id: UUID
    session_id: UUID


@dataclass(slots=True, eq=False)
class Press:
    """One button as it is held: who pressed it on which provider sandbox, and its deadlines."""

    space_id: UUID
    sandbox_id: UUID
    button: str
    owner: PointerOwner
    provider_id: str
    release: Callable[[Press], Awaitable[Outcome]]
    gate: Callable[[], AbstractAsyncContextManager[None]]
    pressed_at: float
    idle_from: float
    failures: int = 0
    failed_at: float | None = None
    recorded: bool = False
    """The server's record of the press was taken by a release that then failed, so a retry
    lifts the button as that release would have."""
    stuck: bool = False
    timer: Cancellable | None = None

    @property
    def screen(self) -> Screen:
        return self.space_id, self.sandbox_id


def _call_later(delay: float, callback: Callable[[], None]) -> Cancellable:
    # A fresh context: the release must not inherit a tenant scope from whoever armed it.
    return asyncio.get_running_loop().call_later(delay, callback, context=Context())


class PointerHolds:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        schedule: Callable[[float, Callable[[], None]], Cancellable] = _call_later,
    ) -> None:
        self._clock = clock
        self._schedule = schedule
        self._screens: dict[Screen, dict[str, Press]] = {}
        self._expiring: set[asyncio.Task[None]] = set()
        self._closed = False

    # Reading

    def is_held_on(self, space_id: UUID, sandbox_id: UUID) -> bool:
        return bool(self._screens.get((space_id, sandbox_id)))

    def held_by(self, space_id: UUID, sandbox_id: UUID, owner: PointerOwner) -> tuple[str, ...]:
        """The buttons this session keeps by moving. Gate held."""
        return tuple(
            press.button
            for press in self._presses((space_id, sandbox_id))
            if press.owner == owner and not press.stuck
        )

    def is_taken(self, space_id: UUID, sandbox_id: UUID, button: str, owner: PointerOwner) -> bool:
        """Whether this process notes another session's press of the button. Gate held."""
        held = self._screens.get((space_id, sandbox_id), {}).get(button)
        return held is not None and held.owner != owner and not held.stuck

    def refuse_stuck(self, space_id: UUID, sandbox_id: UUID) -> None:
        if any(press.stuck for press in self._presses((space_id, sandbox_id))):
            raise HoldRefusal(STUCK)

    def refuse_due(self, space_id: UUID, sandbox_id: UUID) -> None:
        """Refuses an input while a due button could not be let go of. Gate held."""
        if any(
            not press.stuck and self._is_due(press)
            for press in self._presses((space_id, sandbox_id))
        ):
            raise HoldRefusal(DUE)

    # Pressing

    def admit(self, space_id: UUID, sandbox_id: UUID, button: str, owner: PointerOwner) -> None:
        """Every check a press passes before its sandbox is woken. Gate held."""
        if self._closed:
            raise HoldRefusal(STOPPING)
        self.refuse_stuck(space_id, sandbox_id)
        existing = self._screens.get((space_id, sandbox_id), {}).get(button)
        if existing is not None:
            if existing.owner != owner:
                raise HoldRefusal(TAKEN)
            return
        self._refuse_when_full((space_id, sandbox_id))

    def register(
        self,
        space_id: UUID,
        sandbox_id: UUID,
        button: str,
        owner: PointerOwner,
        provider_id: str,
        release: Callable[[Press], Awaitable[Outcome]],
        gate: Callable[[], AbstractAsyncContextManager[None]],
    ) -> Press:
        """Notes the press just before its command is sent, with its timer armed. Gate held."""
        if self._closed:
            raise HoldRefusal(STOPPING)
        screen = (space_id, sandbox_id)
        now = self._clock()
        existing = self._screens.get(screen, {}).get(button)
        if existing is not None:
            if existing.owner != owner:
                raise HoldRefusal(TAKEN)
            existing.idle_from = now
            self._arm(existing, self._remaining(existing))
            return existing
        self._refuse_when_full(screen)
        press = Press(space_id, sandbox_id, button, owner, provider_id, release, gate, now, now)
        self._screens.setdefault(screen, {})[button] = press
        self._arm(press, self._remaining(press))
        return press

    def settle(self, press: Press, *, stays_down: bool) -> None:
        """The press worked. A drag is already over, so it is forgotten. Gate held."""
        if not stays_down:
            self._drop(press)

    def renew(self, space_id: UUID, sandbox_id: UUID, owner: PointerOwner, at: float) -> None:
        """Keeps this session's buttons from the moment its move was sent. Gate held."""
        for press in self._presses((space_id, sandbox_id)):
            if press.owner == owner and not press.stuck:
                press.idle_from = max(press.idle_from, at)
                self._arm(press, self._remaining(press))

    def now(self) -> float:
        return self._clock()

    def lifted(self, space_id: UUID, sandbox_id: UUID, button: str) -> None:
        """A person let go of the button, whoever pressed it. Gate held."""
        held = self._screens.get((space_id, sandbox_id), {}).get(button)
        if held is not None:
            self._drop(held)

    def taken(self, space_id: UUID, sandbox_id: UUID) -> None:
        """The server's record of every press on the screen was deleted before they were let
        go of: a later release of one lifts it as a recorded press. Gate held."""
        for press in self._presses((space_id, sandbox_id)):
            press.recorded = True

    def forget(self, space_id: UUID, sandbox_id: UUID) -> None:
        """The display was destroyed or every button on it was let go of: its holds go."""
        for press in self._presses((space_id, sandbox_id)):
            self._drop(press)

    # Letting go

    async def release_held(
        self,
        press: Press,
        let_go: Callable[[], Awaitable[Outcome]] | None = None,
    ) -> bool:
        """Lets go of one press and forgets it only when that worked. Gate held."""
        try:
            outcome = await (press.release(press) if let_go is None else let_go())
        except Exception as failure:  # noqa: BLE001 - any failed release is counted and retried.
            _LOG.warning(
                "Letting go of a mouse button on sandbox %s failed; the failure was %s",
                press.sandbox_id,
                type(failure).__name__,
            )
        else:
            if outcome in {"released", "gone"}:
                self._drop(press)
                return True
            if outcome == "waiting":
                # A command runs in the sandbox: asked again after the wait, with no failure.
                if self._is_current(press):
                    self._arm(press, LIMIT)
                return False
        self._fail(press)
        return False

    async def release_due(self, space_id: UUID, sandbox_id: UUID, *, refuse: bool) -> None:
        """Lets go of every press past a deadline, so no input runs after it. Gate held."""
        for press in self._presses((space_id, sandbox_id)):
            if self._is_ready(press):
                await self._release_within(press)
        if refuse:
            self.refuse_due(space_id, sandbox_id)

    async def release_each(self, space_id: UUID, sandbox_id: UUID) -> bool:
        """Lets go of every press on the screen. True when none is held any more. Gate held."""
        for press in self._presses((space_id, sandbox_id)):
            await self.release_held(press)
        return not self.is_held_on(space_id, sandbox_id)

    async def release_owned(self, space_id: UUID, sandbox_id: UUID, user_id: UUID) -> None:
        """Lets go of what a person who lost the role holds on this screen. Gate held."""
        for press in self._presses((space_id, sandbox_id)):
            if press.owner.user_id == user_id and not await self._release_within(press):
                _LOG.warning(
                    "A mouse button on sandbox %s held by a person without the role "
                    "was not let go of",
                    press.sandbox_id,
                )

    async def release_held_by(self, space_id: UUID, user_id: UUID) -> None:
        """Lets go of every button the person holds in the space, each under its gate."""
        held = [
            presses
            for screen, presses in self._screens.items()
            if screen[0] == space_id
            and any(press.owner.user_id == user_id for press in presses.values())
        ]
        for presses in held:
            first = next(iter(presses.values()), None)
            if first is None:
                continue
            async with first.gate():
                await self.release_owned(space_id, first.sandbox_id, user_id)

    async def quiet(self) -> None:
        """Completes when every release a timer started has ended. For tests."""
        while self._expiring:
            await asyncio.gather(*self._expiring, return_exceptions=True)

    async def stop(self) -> None:
        """Takes no more presses and lets go of what is held, within ``LIMIT`` seconds."""
        if self._closed:
            return
        self._closed = True
        try:
            async with asyncio.timeout(LIMIT), asyncio.TaskGroup() as group:
                for presses in list(self._screens.values()):
                    first = next(iter(presses.values()), None)
                    if first is not None:
                        group.create_task(self._release_on_stop(first))
                for expiry in list(self._expiring):
                    group.create_task(_ended(expiry))
        except TimeoutError:
            _LOG.error(
                "Letting go of held mouse buttons was still running after %s seconds "
                "as the server stopped",
                LIMIT,
            )
        for presses in self._screens.values():
            for press in presses.values():
                _LOG.error(
                    "A mouse button on sandbox %s was still held when the server stopped",
                    press.sandbox_id,
                )
                self._disarm(press)

    def reopen(self) -> None:
        """Takes presses again: the host that stopped this registry has started once more."""
        self._closed = False

    async def reset(self) -> None:
        """Forgets everything and takes presses again. For tests."""
        for expiry in list(self._expiring):
            expiry.cancel()
        await asyncio.gather(*self._expiring, return_exceptions=True)
        for presses in self._screens.values():
            for press in presses.values():
                self._disarm(press)
        self._screens.clear()
        self._closed = False

    # Internals

    def _presses(self, screen: Screen) -> list[Press]:
        return list(self._screens.get(screen, {}).values())

    def _is_current(self, press: Press) -> bool:
        return self._screens.get(press.screen, {}).get(press.button) is press

    def _refuse_when_full(self, screen: Screen) -> None:
        if self._screens.get(screen):
            return
        holding = [key for key, presses in self._screens.items() if presses]
        if (
            len(holding) >= MAX_HELD_SCREENS
            or sum(key[0] == screen[0] for key in holding) >= MAX_HELD_SCREENS_PER_SPACE
        ):
            raise HoldRefusal(FULL)

    def _remaining(self, press: Press) -> float:
        now = self._clock()
        return max(0.0, min(LIMIT - (now - press.idle_from), MAX_HOLD - (now - press.pressed_at)))

    def _is_due(self, press: Press) -> bool:
        now = self._clock()
        return press.stuck or now - press.idle_from >= LIMIT or now - press.pressed_at >= MAX_HOLD

    def _is_ready(self, press: Press) -> bool:
        """Due, and not within the wait after a release of it failed, which its timer ends."""
        return (
            not press.stuck
            and self._is_due(press)
            and (press.failed_at is None or self._clock() - press.failed_at >= LIMIT)
        )

    def _disarm(self, press: Press) -> None:
        if press.timer is not None:
            press.timer.cancel()
            press.timer = None

    def _arm(self, press: Press, due: float) -> None:
        self._disarm(press)
        if not self._closed:
            press.timer = self._schedule(due, lambda: self._expire(press))

    def _drop(self, press: Press) -> None:
        if not self._is_current(press):
            return
        self._disarm(press)
        presses = self._screens[press.screen]
        del presses[press.button]
        if not presses:
            del self._screens[press.screen]

    def _fail(self, press: Press) -> None:
        if not self._is_current(press):
            return
        press.failures += 1
        press.failed_at = self._clock()
        if not press.stuck and press.failures >= MAX_FAILED_RELEASES:
            _LOG.error(
                "A mouse button on sandbox %s could not be let go of after %s tries",
                press.sandbox_id,
                press.failures,
            )
            press.stuck = True
        self._arm(press, STUCK_PROBE if press.stuck else LIMIT)

    async def _release_within(self, press: Press) -> bool:
        try:
            async with asyncio.timeout(LIMIT):
                return await self.release_held(press)
        except TimeoutError:
            _LOG.warning(
                "Letting go of a mouse button on sandbox %s ran out of time; it is tried again",
                press.sandbox_id,
            )
            self._fail(press)
            return False

    def _expire(self, press: Press) -> None:
        press.timer = None
        if self._closed or not self._is_current(press):
            return
        expiry = asyncio.get_running_loop().create_task(self._run_expiry(press))
        self._expiring.add(expiry)
        expiry.add_done_callback(self._expiring.discard)

    async def _run_expiry(self, press: Press) -> None:
        try:
            await self._release_expired(press)
        except Exception as failure:  # noqa: BLE001 - a timer's release must end; it is tried again.
            _LOG.error(
                "Letting go of a mouse button on sandbox %s ended with %s",
                press.sandbox_id,
                type(failure).__name__,
            )
            if self._is_current(press) and press.timer is None:
                self._fail(press)

    async def _release_expired(self, press: Press) -> None:
        async with AsyncExitStack() as stack:
            try:
                async with asyncio.timeout(LIMIT):
                    await stack.enter_async_context(press.gate())
            except TimeoutError:
                # Work that holds the gate lets go of due buttons as it leaves: ask again later.
                _LOG.info(
                    "Sandbox %s was busy, so a held mouse button is asked about again",
                    press.sandbox_id,
                )
                if self._is_current(press):
                    self._arm(press, LIMIT)
                return
            if self._closed or not self._is_current(press):
                return
            if not self._is_due(press):
                # Kept since the timer was set: it gets a timer for what is left.
                self._arm(press, self._remaining(press))
                return
            _LOG.info(
                "A mouse button held on sandbox %s is being let go of at its time limit",
                press.sandbox_id,
            )
            await self._release_within(press)

    async def _release_on_stop(self, first: Press) -> None:
        async with first.gate():
            while True:
                held = self._presses(first.screen)
                if not held:
                    return
                async with asyncio.TaskGroup() as group:
                    for press in held:
                        group.create_task(self.release_held(press))
                if self.is_held_on(*first.screen):
                    await asyncio.sleep(STOP_RETRY)


async def _ended(task: asyncio.Task[None]) -> None:
    await asyncio.gather(task, return_exceptions=True)


HOLDS = PointerHolds()
