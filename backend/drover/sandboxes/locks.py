"""The lock that keeps one sandbox from being changed under a command, and its bounds.

The same bounds as the reference server's ``SandboxCommandLocks``: a waiter queues in this
process and holds no database session; the sessions that are held are few, however much one
space asks for; and every wait ends, with a sentence the person or the model can read.

The lock itself is a session advisory lock, so that the API and the worker processes keep each
other out. Its sessions come from a small pool of their own, never from the pool requests use:
a command may hold its session for five minutes.
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

import asyncpg

from drover.data import DatabasePool
from drover.runs.screen import RUN_CLAIM_SEED

_LOG = logging.getLogger(__name__)
_COMMAND_SEED = 0x44524F564552000B


@dataclass(frozen=True, slots=True)
class CommandLimits:
    max_held: int = 24
    """Command locks held at once in this process. Each holds one database session."""
    max_held_per_space: int = 8
    """Command locks one space holds at once, so one space cannot take every session."""
    max_queued_per_sandbox: int = 16
    """The holder and the waiters of one sandbox. A waiter holds no database session."""
    wait_for_turn: float = 30.0
    """Seconds a waiter queues in this process, and again for another process's lock."""


class SandboxBusyError(Exception):
    """A command was not admitted: too many already hold or wait for the sandbox."""


class _Turn:
    __slots__ = ("lock", "queued")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.queued = 0


class CommandLocks:
    def __init__(self, limits: CommandLimits | None = None) -> None:
        self.limits = limits or CommandLimits()
        self._turns: dict[UUID, _Turn] = {}
        self._held = 0
        self._held_per_space: dict[UUID, int] = {}
        self._sessions: weakref.WeakKeyDictionary[
            DatabasePool, asyncio.Future[asyncpg.Pool[asyncpg.Record]]
        ] = weakref.WeakKeyDictionary()

    @property
    def held(self) -> int:
        return self._held

    def queued(self, sandbox: UUID) -> int:
        turn = self._turns.get(sandbox)
        return turn.queued if turn else 0

    @asynccontextmanager
    async def hold(
        self,
        pool: DatabasePool,
        space: UUID,
        sandbox: UUID,
        *,
        secret_run: UUID | None = None,
        idle_only: bool = False,
    ) -> AsyncIterator[None]:
        """Hold the sandbox's command lock until the provider call is over.

        Raises ``SandboxBusyError`` when a bound is reached, before any session is taken.
        ``idle_only`` takes the lock only when nothing holds or waits for it, without waiting:
        for work that only tidies up and leaves a sandbox in use alone.
        """
        wait = 0.0 if idle_only else self.limits.wait_for_turn
        turn = self._take_turn(sandbox, idle_only)
        try:
            try:
                async with asyncio.timeout(wait):
                    await turn.lock.acquire()
            except TimeoutError:
                raise self._busy(
                    "This sandbox is still busy with another command. Try again in a moment.",
                    quiet=idle_only,
                ) from None
            try:
                self._reserve(space)
                try:
                    async with self._session(pool, wait) as connection:
                        await self._lock(connection, sandbox, secret_run, wait, idle_only)
                        yield
                finally:
                    self._release(space)
            finally:
                turn.lock.release()
        finally:
            turn.queued -= 1
            if not turn.queued and self._turns.get(sandbox) is turn:
                del self._turns[sandbox]

    def _take_turn(self, sandbox: UUID, idle_only: bool) -> _Turn:
        turn = self._turns.get(sandbox)
        if turn is None:
            turn = self._turns[sandbox] = _Turn()
        if idle_only and turn.queued:
            raise self._busy("This sandbox is busy with another command.", quiet=True)
        if turn.queued >= self.limits.max_queued_per_sandbox:
            if not turn.queued:
                del self._turns[sandbox]
            raise self._busy(
                "Too many commands are waiting for this sandbox. Try again in a moment."
            )
        turn.queued += 1
        return turn

    def _reserve(self, space: UUID) -> None:
        mine = self._held_per_space.get(space, 0)
        if self._held >= self.limits.max_held or mine >= self.limits.max_held_per_space:
            raise self._busy(
                "The server is running as many sandbox commands as it allows. "
                "Try again in a moment."
            )
        self._held += 1
        self._held_per_space[space] = mine + 1

    def _release(self, space: UUID) -> None:
        self._held -= 1
        if self._held_per_space[space] <= 1:
            del self._held_per_space[space]
        else:
            self._held_per_space[space] -= 1

    @asynccontextmanager
    async def _session(
        self, pool: DatabasePool, wait: float
    ) -> AsyncIterator[asyncpg.pool.PoolConnectionProxy[asyncpg.Record]]:
        sessions = await self._sessions_of(pool)
        try:
            connection = await sessions.acquire(timeout=max(wait, 5.0))
        except TimeoutError:
            raise self._busy(
                "The server is running as many sandbox commands as it allows. "
                "Try again in a moment."
            ) from None
        try:
            yield connection
        finally:
            # Giving the session back resets it: every advisory lock it holds is released and
            # its lock_timeout returns to the default, in the one statement a release costs.
            # asyncpg finishes that even when this task is cancelled meanwhile.
            await sessions.release(connection)

    async def _sessions_of(self, pool: DatabasePool) -> asyncpg.Pool[asyncpg.Record]:
        found = self._sessions.get(pool)
        if found is None or (found.done() and (found.cancelled() or found.exception())):
            found = asyncio.ensure_future(pool.side_pool(self.limits.max_held))
            self._sessions[pool] = found
        return await asyncio.shield(found)

    async def _lock(
        self,
        connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        sandbox: UUID,
        secret_run: UUID | None,
        wait: float,
        idle_only: bool,
    ) -> None:
        # The bound is the session's lock_timeout, set in the statement that takes the lock: a
        # lock another process holds ends the wait on the database side, with no poll loop and
        # no second round trip. Zero would turn the bound off, so the shortest is 1 ms.
        bound = f"{max(1, int(wait * 1000))}ms"
        try:
            await connection.execute(
                "SELECT set_config('lock_timeout',$3,false),"
                "pg_advisory_lock(hashtextextended($1::text,$2))",
                str(sandbox),
                _COMMAND_SEED,
                bound,
                timeout=wait + 10,
            )
            if secret_run:
                # sys.claim_runs probes this run-specific lock before it recovers an
                # interrupted secret input. It is kept across the external call.
                await connection.execute(
                    "SELECT pg_advisory_lock_shared(hashtextextended($1::text,$2))",
                    str(secret_run),
                    RUN_CLAIM_SEED,
                    timeout=wait + 10,
                )
        except asyncpg.exceptions.LockNotAvailableError:
            raise self._busy(
                "This sandbox is still busy with another command. Try again in a moment.",
                quiet=idle_only,
            ) from None

    @staticmethod
    def _busy(message: str, *, quiet: bool = False) -> SandboxBusyError:
        if not quiet:
            _LOG.warning("A sandbox lock was refused because the bounds are reached: %s", message)
        return SandboxBusyError(message)


COMMANDS = CommandLocks()
