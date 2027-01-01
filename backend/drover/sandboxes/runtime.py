"""Sandbox lifecycle with short tenant transactions and provider calls outside them."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import struct
import time
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from weakref import WeakValueDictionary

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.git.command import GitCommandAccess, GitCommands, scrub
from drover.ids import uuid7
from drover.policy import Policy
from drover.runs.screen import HANDOVERS, SECRET_REQUESTS, release_screen
from drover.sandboxes.contracts import SandboxInput
from drover.sandboxes.desktop import DISPLAY
from drover.sandboxes.holds import (
    HOLDS,
    TAKEN,
    HoldRefusal,
    Outcome,
    PointerHolds,
    PointerOwner,
    Press,
)
from drover.sandboxes.limits import sandbox_file_bytes, sandbox_retention
from drover.sandboxes.locks import COMMANDS, SandboxBusyError
from drover.sandboxes.protocol import (
    Command,
    Entry,
    Handle,
    HeldButtonsError,
    LetGo,
    Picture,
    SandboxGoneError,
    SandboxPathMissingError,
    SandboxProvider,
    SandboxWakeCheck,
    SecretPayload,
    Spec,
)
from drover.sandboxes.transcript import TOKEN_MARK, LiveTranscript, OnOutput
from drover.threads.handoff import dotnet_json
from drover.vault import Vault

_LOG = logging.getLogger(__name__)

_SHARED = UUID(int=0)
_TOKEN_KIND = "sandbox_token"  # noqa: S105 - vault discriminator, not a credential
_LOCK_SEED = 0x44524F564552000B
_PNG = b"\x89PNG\r\n\x1a\n"
_MAX_OUTPUT = 256 * 1024
_MAX_PICTURE = 16 * 1024 * 1024
_MAX_LIMIT = 2_147_483_647
_MAX_TYPED = 2000
_POWER_TIMEOUT = 60
_NO_SESSION = UUID(int=0)
_CHANGED = "The screen changed while this input was waiting."
_ROLE_LOST = frozenset({403, 404})
_NOT_PAUSED = (
    "A mouse button on this screen could not be let go of, so it was not paused. "
    "Try again or rebuild it."
)
_NOT_RESTARTED = (
    "A mouse button on this screen could not be let go of, so nothing was stopped. "
    "Try again or rebuild it."
)
_MOVED = "The bot's sandbox changed while this was under way, so nothing was done. Try again."
_HELD_FOR_BOT = (
    "A mouse button a person pressed on this sandbox's screen could not be let go of, "
    "so nothing was done. Try again in a moment; an owner or admin can let go of it or "
    "rebuild the sandbox from the bot's sandbox page."
)
# The server's own record of the buttons people hold, which nothing in a sandbox can change.
# Every write rides on a statement the path makes anyway, so no input and no bot call waits on a
# further round trip. It is read only on the rare paths that must not take the sandbox's word:
# another session's press of a held button, and a deadline's release. A press counts while it
# is younger than the sandbox's own fallback timer (75 seconds). A row goes when its button is
# let go of: by a person, by a deadline, by a hand-back or the sandbox's end, or by a bot's call
# for exactly the buttons its sandbox reports that call lifting.
# Every use also keeps the sandbox for its idle time from now ($2 seconds), or longer when an
# earlier use asked for longer: the sweep pauses a sandbox only once that time has passed.
_USED = """UPDATE sandboxes SET last_used_at=now(),paused_by_person_at=NULL,
    expires_at=GREATEST(expires_at,now()+make_interval(secs=>$2)) WHERE id=$1"""
_USED_PRESSED = """WITH pressed AS (INSERT INTO sandbox_pointer_holds
    (space_id,sandbox_id,button,user_id,session_id,pressed_at) VALUES($3,$1,$4,$5,$6,now())
    ON CONFLICT (space_id,sandbox_id,button) DO UPDATE SET user_id=EXCLUDED.user_id,
    session_id=EXCLUDED.session_id,pressed_at=EXCLUDED.pressed_at)
    UPDATE sandboxes SET last_used_at=now(),paused_by_person_at=NULL,
    expires_at=GREATEST(expires_at,now()+make_interval(secs=>$2)) WHERE id=$1"""
# A person's lift ($3 one button) and a bot call's report of what it let go of ($3 those).
_USED_LIFTED = """WITH lifted AS (DELETE FROM sandbox_pointer_holds
    WHERE sandbox_id=$1 AND button=ANY($3::text[]))
    UPDATE sandboxes SET last_used_at=now(),paused_by_person_at=NULL,
    expires_at=GREATEST(expires_at,now()+make_interval(secs=>$2)) WHERE id=$1"""
# A use that asked the provider for longer than the idle time gives the rest back.
_GIVEN_BACK = """UPDATE sandboxes SET expires_at=now()+make_interval(secs=>$2)
    WHERE id=$1 AND state='running'"""
_HOLDER = """SELECT user_id,session_id FROM sandbox_pointer_holds
    WHERE sandbox_id=$1 AND button=$2 AND pressed_at > now() - interval '75 seconds'"""
# A deadline's read. With the command lock its own it takes the row as it reads it: nothing
# else can press meanwhile, and the press remembers what the row said (``Press.recorded``).
_RELEASING = """SELECT s.*,EXISTS(SELECT 1 FROM sandbox_pointer_holds h WHERE h.sandbox_id=s.id
    AND h.button=$2 AND h.user_id=$3 AND h.session_id=$4
    AND h.pressed_at > now() - interval '75 seconds') AS recorded_press
    FROM sandboxes s WHERE s.id=$1"""
_RELEASING_IDLE = """WITH taken AS (DELETE FROM sandbox_pointer_holds h WHERE h.sandbox_id=$1
    AND h.button=$2 AND h.user_id=$3 AND h.session_id=$4
    RETURNING h.pressed_at > now() - interval '75 seconds' AS counts)
    SELECT s.*,COALESCE((SELECT bool_or(counts) FROM taken),false) AS recorded_press
    FROM sandboxes s WHERE s.id=$1"""
_RELEASED = "DELETE FROM sandbox_pointer_holds WHERE sandbox_id=$1 AND button=$2"
_HOLDS_GONE = "DELETE FROM sandbox_pointer_holds WHERE sandbox_id=$1"
_KEY_NAMES = frozenset(
    {
        "alt",
        "alt_left",
        "alt_right",
        "backspace",
        "caps_lock",
        "ctrl",
        "control",
        "ctrl_left",
        "ctrl_right",
        "delete",
        "down",
        "end",
        "enter",
        "escape",
        "esc",
        "home",
        "insert",
        "left",
        "menu",
        "page_down",
        "page_up",
        "right",
        "shift",
        "shift_left",
        "shift_right",
        "space",
        "super",
        "tab",
        "up",
        "minus",
        "equal",
        "period",
        "comma",
        "slash",
        *(f"f{number}" for number in range(1, 13)),
        *"abcdefghijklmnopqrstuvwxyz0123456789",
    }
)
_LOCKS: WeakValueDictionary[tuple[UUID, UUID], asyncio.Lock] = WeakValueDictionary()
# The sandboxes whose command lock this task holds, so a release it makes knows no command runs.
# Timers start their releases in a fresh context, so they never inherit it.
_COMMANDS_HELD: ContextVar[frozenset[UUID]] = ContextVar(
    "drover_commands_held", default=frozenset()
)
# The provider deadlines this process set last, by sandbox: (provider id, seconds kept, when).
# A use within ``_EXTENSION_WINDOW`` of one that asked for at least as long asks for nothing,
# as the reference server reuses its extensions.
_EXTENDED: dict[tuple[UUID, UUID], tuple[str, int, float]] = {}
_EXTENSION_WINDOW = 10.0
_EXTENDED_KEPT = 4096
_COMMAND_MARGIN = 60


@dataclass(frozen=True, slots=True)
class RawSandboxResult:
    stdout: bytes
    stderr: bytes
    exit_code: int | None
    timed_out: bool
    truncated: bool
    new_sandbox: bool


def sandbox_lock(space_id: UUID, identifier: UUID) -> asyncio.Lock:
    """The gate of one sandbox's screen in this process.

    Everything that sends a screen an event, or reads or changes what is noted as held on it,
    runs under it: a person's input, the power controls, a hand-back, and the timed release of
    a held button. It is not the command lock. A long command holds the command lock and not
    this, so a button's deadline never waits behind a command.
    """
    key = (space_id, identifier)
    lock = _LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _LOCKS[key] = lock
    return lock


class SandboxRefusal(ValueError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class HeldForBot(SandboxRefusal):
    """A bot's call did nothing because a person's mouse button could not be let go of."""

    def __init__(self) -> None:
        super().__init__(409, _HELD_FOR_BOT)


class SandboxFileRefusal(SandboxRefusal):
    """A file call refused in a sentence of this server's own, which the bot is told in full."""


class SandboxBusy(SandboxRefusal):
    """Too many commands hold or wait for the sandbox. The sentence is the server's own."""

    def __init__(self, message: str) -> None:
        super().__init__(409, message)


@asynccontextmanager
async def sandbox_operation(
    pool: DatabasePool,
    space_id: UUID,
    identifier: UUID,
    *,
    secret_run: UUID | None = None,
    screen: bool = True,
    idle_only: bool = False,
) -> AsyncIterator[None]:
    """Hold the sandbox's command lock, within its bounds, and with it the screen's gate.

    ``screen=False`` is for a command that may run for minutes: it takes the screen's gate
    itself, for the moment it needs it.
    """
    async with AsyncExitStack() as stack:
        try:
            await stack.enter_async_context(
                COMMANDS.hold(
                    pool, space_id, identifier, secret_run=secret_run, idle_only=idle_only
                )
            )
        except SandboxBusyError as busy:
            raise SandboxBusy(str(busy)) from None
        held = _COMMANDS_HELD.set(_COMMANDS_HELD.get() | {identifier})
        stack.callback(_COMMANDS_HELD.reset, held)
        if screen:
            await stack.enter_async_context(sandbox_lock(space_id, identifier))
        yield


@dataclass(frozen=True, slots=True)
class ControlState:
    sandbox: UUID | None
    state: str | None
    handle_version: str | None
    pending: tuple[UUID, ...]


class SandboxRuntime:
    def __init__(
        self,
        pool: DatabasePool,
        vault: Vault,
        provider: SandboxProvider | None,
        policy: Policy,
        space_id: UUID,
        user_id: UUID,
        holds: PointerHolds | None = None,
        *,
        of_a_run: bool = False,
        git: GitCommands | None = None,
    ) -> None:
        self._holds = HOLDS if holds is None else holds
        # A run's work is the bot itself: it never acts on a screen with a person's button down.
        self._of_a_run = of_a_run
        self._pool = pool
        self._vault = vault
        self._provider = provider
        self._policy = policy
        self._space = space_id
        self._user = user_id
        self._git = git
        self._created: set[UUID] = set()
        # Each sandbox's idle time, read with its row by ``_acquire``.
        self._idles: dict[UUID, int] = {}

    def _scope(self) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(self._space, self._user))

    async def status(self, bot_id: UUID) -> dict[str, object]:
        async with self._scope().begin() as work:
            bot, owner = await _bot_and_owner(work, bot_id)
            live = await _live(work, owner["id"])
            newest = await work.connection.fetchrow(
                # Only a version 7 id tells its age, and older rows can have another version.
                """SELECT * FROM sandboxes WHERE owner_bot_id=$1
                ORDER BY substr(id::text,15,1)='7' DESC,id DESC LIMIT 1""",
                owner["id"],
            )
            replacing = await work.connection.fetchval(
                """SELECT EXISTS(SELECT 1 FROM sandboxes WHERE owner_bot_id=$1
                AND state='retiring' AND retire_after<=now())""",
                owner["id"],
            )
            working = await work.connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM runs WHERE bot_id=$1 AND status='running')",
                bot_id,
            )
            settings = _settings(owner)
            available = self._provider is not None
            offered = bool(
                available
                and self._provider
                and self._provider.capabilities.desktop
                and self._policy.enabled("AllowDesktopSandboxes")
            )
            has_sandbox = bot["sandbox_policy"] != "none"
            state = _state(live, bool(replacing)) if has_sandbox else "none"
            held = live if has_sandbox and live and live["hold_run"] else None
            return {
                "available": available,
                "hasSandbox": has_sandbox,
                "state": state,
                "lastUsedAt": live["last_used_at"] if live else None,
                "desktop": bool(settings.get("desktop")) and offered and has_sandbox,
                "botWorking": bool(working) if has_sandbox else False,
                "desktopOffered": offered,
                "startFailed": bool(
                    has_sandbox
                    and live is None
                    and not replacing
                    and newest
                    and not newest["provider_sandbox_id"]
                    and newest["state"] == "destroyed"
                ),
                "hold": None
                if held is None
                else {
                    "runId": str(held["hold_run"]),
                    "forYou": held["hold_user"] == self._user,
                    "since": held["hold_since"],
                },
                "pauseKeepsProcesses": (
                    self._provider.capabilities.pause_keeps_processes if self._provider else True
                ),
                "pausedByPersonAt": live["paused_by_person_at"] if live else None,
                "terminal": bool(self._provider and self._provider.capabilities.terminal),
            }

    async def pause(self, bot_id: UUID) -> dict[str, object]:
        row, handle = await self._existing(bot_id)
        if row is None or handle is None:
            return await self.status(bot_id)
        async with sandbox_operation(self._pool, self._space, row["id"]):
            await self._admit_power(bot_id, row["id"])
            await self._let_go_first(row["id"], _NOT_PAUSED)
            _forget_extension(self._space, row["id"])
            await self._call(self._provider_required().pause(handle))
            await self._finish_power(row["id"], "paused", "sandbox.paused", paused=True)
        return await self.status(bot_id)

    async def resume(self, bot_id: UUID) -> dict[str, object]:
        row, handle = await self._acquire(bot_id, create=False, wake=True)
        if row is None or handle is None:
            return await self.status(bot_id)
        idle = await self._idle(bot_id)
        async with sandbox_operation(self._pool, self._space, row["id"]):
            await self._admit_power(bot_id, row["id"])
            asked = datetime.now(UTC)
            resumed = await self._call(self._provider_required().resume(handle, idle))
            await self._replace_handle(
                row, resumed, "running", "sandbox.resumed", asked + timedelta(seconds=idle)
            )
            _remember_extension(self._space, row["id"], resumed.provider_id, idle)
            if row["state"] != "running" or resumed.was_paused:
                # What a pause kept held is let go of before the gate is given back.
                await self._holds.release_each(self._space, row["id"])
        return await self.status(bot_id)

    async def restart(self, bot_id: UUID) -> dict[str, object]:
        row, handle = await self._acquire(bot_id, create=False, wake=True)
        if row is None or handle is None:
            return await self.status(bot_id)
        idle = await self._idle(bot_id)
        async with sandbox_operation(self._pool, self._space, row["id"]):
            await self._admit_power(bot_id, row["id"])
            await self._let_go_first(row["id"], _NOT_RESTARTED)
            asked = datetime.now(UTC)
            restarted = await self._call(self._provider_required().restart(handle, idle))
            await self._replace_handle(
                row, restarted, "running", "sandbox.restarted", asked + timedelta(seconds=idle)
            )
            _remember_extension(self._space, row["id"], restarted.provider_id, idle)
        return await self.status(bot_id)

    async def rebuild(self, bot_id: UUID) -> dict[str, object]:
        await self.turn_off(bot_id, action="sandbox.rebuilt")
        await self._acquire(bot_id, create=True)
        return await self.status(bot_id)

    async def turn_off(
        self, bot_id: UUID, *, action: str = "sandbox.turned_off"
    ) -> dict[str, object]:
        row, handle = await self._acquire(bot_id, create=False, end_action=action)
        if row is None or handle is None:
            return await self.status(bot_id)
        async with sandbox_operation(self._pool, self._space, row["id"]):
            await self._admit_power(bot_id, row["id"])
            # Destroying the display is what resets it: let go as far as possible, refuse nothing.
            await self._holds.release_each(self._space, row["id"])
            _forget_extension(self._space, row["id"])
            await self._call(self._provider_required().destroy(handle))
            self._holds.forget(self._space, row["id"])
            async with self._scope().begin() as work:
                current = await work.connection.fetchrow(
                    "SELECT * FROM sandboxes WHERE id=$1 FOR UPDATE", row["id"]
                )
                if current and current["state"] in {"creating", "running", "paused"}:
                    await work.connection.execute(
                        """UPDATE sandboxes SET state='destroyed',retire_after=NULL,
                        expires_at=NULL,paused_by_person_at=NULL,access_secret_id=NULL WHERE id=$1""",
                        row["id"],
                    )
                    if current["access_secret_id"]:
                        await work.connection.execute(
                            "DELETE FROM secrets WHERE id=$1 AND kind=$2",
                            current["access_secret_id"],
                            _TOKEN_KIND,
                        )
                    await _audit(work, self._space, self._user, action, row["id"])
                # The display went with the sandbox, and so did every button held on it.
                await work.connection.execute(_HOLDS_GONE, row["id"])
                await work.commit()
        return await self.status(bot_id)

    async def screen(self, bot_id: UUID, *, wake: bool) -> Picture:
        row, handle = await self._acquire(bot_id, create=False, wake=wake)
        if row is None or handle is None:
            raise SandboxRefusal(
                409, "This bot has no sandbox yet. Run a command in the terminal to start one."
            )
        if not self._provider_required().capabilities.desktop:
            raise SandboxRefusal(409, "This server's sandbox provider does not offer a screen.")
        async with sandbox_operation(self._pool, self._space, row["id"]):
            if self._of_a_run:
                await self._let_go_for_bot(row["id"])
            if await self._needs_wake(row, handle):
                if not wake:
                    raise SandboxRefusal(409, "The sandbox is paused.")
                handle = await self._wake(row, handle, self._idle_for(row["id"]))
            if self._of_a_run:
                handle = replace(handle, for_bot=True)
            picture, _ = await asyncio.gather(
                self._call(self._provider_required().screen(handle)),
                self._keep_alive(row["id"], handle, self._idle_for(row["id"])),
            )
            _validate_picture(picture, maximum=min(_MAX_PICTURE, sandbox_file_bytes(self._policy)))
            await self._used_by(row["id"], picture.let_go if self._of_a_run else ())
        return picture

    async def watch_open(self, bot_id: UUID) -> tuple[UUID, Handle]:
        """A running sandbox screen for watching. Never makes, resumes, or wakes one."""
        if not self._provider_required().capabilities.desktop:
            raise SandboxRefusal(409, "This server's sandbox provider does not offer a screen.")
        if not self._policy.enabled("AllowDesktopSandboxes"):
            raise SandboxRefusal(409, "This server does not offer desktop sandboxes.")
        async with self._scope().begin() as work:
            role = await work.connection.fetchval(
                "SELECT role FROM memberships WHERE user_id=$1 AND space_id=$2",
                self._user,
                self._space,
            )
            if role is None:
                raise SandboxRefusal(404, "This bot is not here.")
            if role not in {"owner", "admin"}:
                raise SandboxRefusal(
                    403, "Owners and admins of this space use its bots' sandboxes."
                )
            _, owner = await _bot_and_owner(work, bot_id)
            if not _settings(owner).get("desktop"):
                raise SandboxRefusal(409, "The desktop is off for this sandbox.")
            live = await _live(work, owner["id"])
            if live is None:
                raise SandboxRefusal(409, "This bot has no sandbox yet.")
            if live["state"] == "paused" or (
                live["expires_at"] is not None and live["expires_at"] <= datetime.now(UTC)
            ):
                raise SandboxRefusal(409, "The sandbox is paused.")
            if live["state"] != "running":
                raise SandboxRefusal(409, "This bot has no running sandbox screen.")
            handle = await self._handle(work, live)
            self._idles[live["id"]] = self._idle_of(_settings(owner))
            return live["id"], handle

    async def watch_may_control(self, bot_id: UUID) -> None:
        sandbox, _ = await self.watch_open(bot_id)
        async with self._scope().begin() as work:
            _, owner = await _bot_and_owner(work, bot_id)
            live = await _live(work, owner["id"])
            if live is None or live["id"] != sandbox:
                raise SandboxRefusal(409, "The sandbox is paused.")
            if live["hold_run"] and live["hold_user"] != self._user:
                raise SandboxRefusal(409, "The sandbox screen is held for another task.")

    async def watch_capture(self, handle: Handle) -> Picture:
        picture = await self._call(self._provider_required().screen(handle))
        _validate_picture(picture, maximum=min(_MAX_PICTURE, sandbox_file_bytes(self._policy)))
        return picture

    async def watch_keep(self, sandbox: UUID, handle: Handle) -> None:
        await self._keep_alive(sandbox, handle, self._idle_for(sandbox))
        async with self._scope().begin() as work:
            await work.connection.execute(
                """UPDATE sandboxes SET expires_at=GREATEST(expires_at,now()+make_interval(secs=>$2))
                   WHERE id=$1 AND state='running'""",
                sandbox,
                self._idle_for(sandbox),
            )
            await work.commit()

    async def note_stream_control(self, sandbox: UUID) -> None:
        await self._audit_action(sandbox, "sandbox.input", {"input": "stream"})

    async def _held_screen(self, call: UUID, *, taking: bool = False) -> tuple[UUID, Handle] | None:
        """The screen a waiting hand-back would return. ``taking`` also deletes the server's
        record of the buttons held on it, which the hand-back then lets go of."""
        async with self._scope().begin() as work:
            bot_id = await work.connection.fetchval(
                """SELECT r.bot_id FROM tool_calls c JOIN runs r ON r.id=c.run_id
                   JOIN runs root ON root.id=r.root_run_id JOIN threads t ON t.id=c.thread_id
                   JOIN memberships m ON m.space_id=r.space_id AND m.user_id=$2
                   WHERE c.id=$1 AND c.tool_name=ANY($3::text[]) AND c.status='pending_approval'
                     AND (r.principal_user_id=$2 OR m.role IN ('owner','admin'))
                     AND root.status='waiting' AND root.cancel_requested_at IS NULL
                     AND r.cancel_requested_at IS NULL""",
                call,
                self._user,
                list(HANDOVERS),
            )
            if not bot_id:
                return None
            _, owner = await _bot_and_owner(work, bot_id)
            row = await _live(work, owner["id"])
            if row is None:
                return None
            if row["state"] != "running":
                raise SandboxRefusal(409, "The sandbox is not running.")
            handle = await self._handle(work, row)
            if taking:
                await work.connection.execute(_HOLDS_GONE, row["id"])
                await work.commit()
            return row["id"], handle

    @asynccontextmanager
    async def handback(self, call: UUID) -> AsyncIterator[None]:
        """Hold the same cross-process gate as desktop input until the decision commits."""
        screen = await self._held_screen(call)
        if screen is None:
            yield
            return
        async with sandbox_operation(self._pool, self._space, screen[0]):
            # A press this process notes keeps what the deleted row said, should this fail.
            self._holds.taken(self._space, screen[0])
            current = await self._held_screen(call, taking=True)
            if current is None or current[0] != screen[0]:
                raise SandboxRefusal(409, "This call is no longer waiting for an answer.")
            try:
                await self._call(
                    self._provider_required().input(current[1], {"kind": "release_held"})
                )
            except SandboxRefusal as error:
                raise SandboxRefusal(
                    409,
                    "A mouse button on this screen could not be let go of, so the screen was not handed back. "
                    "Try again, or rebuild the sandbox.",
                ) from error
            # That let go of every button on the display, whoever pressed it.
            self._holds.forget(self._space, current[0])
            yield

    async def _control_state(self, bot_id: UUID) -> ControlState:
        async with self._scope().begin() as work:
            role = await work.connection.fetchval(
                "SELECT role FROM memberships WHERE user_id=$1 AND space_id=$2",
                self._user,
                self._space,
            )
            if role is None:
                # No longer in the space: the same answer as a bot that is not there.
                raise SandboxRefusal(404, "This bot is not here.")
            if role not in {"owner", "admin"}:
                raise SandboxRefusal(
                    403, "Owners and admins of this space use its bots' sandboxes."
                )
            _, owner = await _bot_and_owner(work, bot_id)
            # A restart can reuse the provider ID. Replacing the handle rewrites
            # its secret, whereas ordinary pointer activity updates only last_used_at.
            live = await work.connection.fetchrow(
                """SELECT s.id,s.state,k.xmin::text AS handle_version
                   FROM sandboxes s LEFT JOIN secrets k ON k.id=s.access_secret_id
                   WHERE s.owner_bot_id=$1 AND s.state IN ('creating','running','paused')""",
                owner["id"],
            )
            # A handback through any bot that shares this sandbox invalidates queued input
            # on its screen.
            pending = await work.connection.fetch(
                """SELECT c.id FROM tool_calls c JOIN runs r ON r.id=c.run_id
                   JOIN bots b ON b.id=r.bot_id
                   WHERE c.status='pending_approval' AND c.tool_name=ANY($2::text[])
                     AND sandbox_owner(b.id)=$1
                   ORDER BY c.id""",
                owner["id"],
                list(HANDOVERS),
            )
            return ControlState(
                live["id"] if live else None,
                live["state"] if live else None,
                live["handle_version"] if live else None,
                tuple(r["id"] for r in pending),
            )

    async def input(
        self,
        bot_id: UUID,
        body: SandboxInput,
        *,
        operator: bool = False,
        session: UUID | None = None,
        viewer: UUID | None = None,
    ) -> None:
        """One desktop action. A person's (``operator``) passes the held-button rules of its
        screen under the sandbox's gate; a bot's first lets go of what a person holds there."""
        action = _input_action(body)
        before = await self._control_state(bot_id) if operator else None
        row, handle = await self._acquire(bot_id, create=False)
        if row is None or handle is None:
            raise SandboxRefusal(
                409, "This bot has no sandbox yet. Run a command in the terminal to start one."
            )
        async with sandbox_operation(self._pool, self._space, row["id"]):
            if before is not None:
                await self._require_screen_viewer(row, viewer)
                owner = PointerOwner(self._user, session or _NO_SESSION)
                try:
                    await self._operator_input(bot_id, body, action, row, handle, before, owner)
                except HoldRefusal as refused:
                    raise SandboxRefusal(409, str(refused)) from refused
                finally:
                    # A deadline that passed during this work is kept the moment it ends.
                    await self._holds.release_due(self._space, row["id"], refuse=False)
                return
            await self._let_go_for_bot(row["id"])
            if await self._needs_wake(row, handle):
                handle = await self._wake(row, handle, self._idle_for(row["id"]))
            let_go, _ = await asyncio.gather(
                self._call(self._provider_required().input(replace(handle, for_bot=True), action)),
                self._keep_alive(row["id"], handle, self._idle_for(row["id"])),
            )
            await self._audit_action(row["id"], "sandbox.input", {"input": body.kind})
            await self._used_by(row["id"], let_go or ())

    async def _operator_input(
        self,
        bot_id: UUID,
        body: SandboxInput,
        action: dict[str, object],
        row: asyncpg.Record,
        handle: Handle,
        before: ControlState,
        owner: PointerOwner,
    ) -> None:
        """A person's input with its sandbox's gate held, in the reference server's order:
        due buttons are let go of, the held-button rules and the person's role are checked
        before the sandbox is woken, and a press is noted before its command is sent."""
        holds, sandbox = self._holds, row["id"]
        kind, button = body.kind, body.button or "left"
        lift, press = kind == "up", kind in {"down", "drag"}
        await holds.release_due(self._space, sandbox, refuse=False)
        # Another session's press may be out of date: a bot's call from the worker process
        # lets go of it in the sandbox, where this process cannot see. The sandbox is asked
        # once the person's role is read again, and only for a press that would be refused.
        contested = (
            press
            and row["state"] == "running"
            and holds.is_taken(self._space, sandbox, button, owner)
        )
        if contested:
            holds.refuse_stuck(self._space, sandbox)
        elif press:
            holds.admit(self._space, sandbox, button, owner)
        elif not lift:
            # Letting go is never refused: it is how a stuck button is let go of by a person.
            holds.refuse_stuck(self._space, sandbox)
        if not lift:
            holds.refuse_due(self._space, sandbox)
        current = await self._still_allowed(bot_id, sandbox)
        if before.sandbox != sandbox or current != before:
            raise SandboxRefusal(409, _CHANGED)
        if contested:
            if not await self._is_free(sandbox, button, owner):
                raise HoldRefusal(TAKEN)
            holds.lifted(self._space, sandbox, button)
            holds.admit(self._space, sandbox, button, owner)
        woken = await self._needs_wake(row, handle)
        if woken:
            handle = await self._wake(row, handle, self._idle_for(sandbox))
        await holds.release_due(self._space, sandbox, refuse=not lift)
        if woken:
            # Waking waited on the provider, so the person's role is read once more before
            # anything is sent. An input that woke nothing was checked a moment ago, and a
            # second read would only cost every move a transaction.
            after = await self._still_allowed(bot_id, sandbox)
            if after.sandbox != sandbox or after.pending != before.pending:
                raise SandboxRefusal(409, _CHANGED)
        provider = self._provider_required()

        async def send(sent: Mapping[str, object], noted: str = _USED, *values: object) -> None:
            await asyncio.gather(
                self._call(provider.input(handle, sent)),
                self._keep_alive(sandbox, handle, self._idle_for(sandbox)),
            )
            await self._audit_action(sandbox, "sandbox.input", {"input": kind})
            await self._used(sandbox, noted, *values)

        if press:
            held = holds.register(
                self._space,
                sandbox,
                button,
                owner,
                handle.provider_id,
                self._releaser(),
                self._gate(sandbox),
            )
            try:
                if kind == "down":
                    await send(
                        action, _USED_PRESSED, self._space, button, owner.user_id, owner.session_id
                    )
                else:
                    await send(action)
            except BaseException:
                # Failed, cancelled, or not recorded: the button may be down, so it is let go
                # of on the exact sandbox that was pressed before the failure goes on.
                await _finish(holds.release_held(held, lambda: self._let_go(handle, button)))
                raise
            holds.settle(held, stays_down=kind == "down")
        elif kind == "move":
            at = holds.now()
            kept = holds.held_by(self._space, sandbox, owner)
            await send({**action, "held": list(kept)} if kept else action)
            holds.renew(self._space, sandbox, owner, at)
        elif lift:
            await send(action, _USED_LIFTED, [button])
            holds.lifted(self._space, sandbox, button)
        else:
            await send(action)

    async def _require_screen_viewer(self, row: asyncpg.Record, viewer: UUID | None) -> None:
        """Snapshot input cannot name a viewer, so a live lease refuses it. Stream input
        must be the socket that holds the unexpired lease."""
        from drover.sandboxes.screen_control import HELD, ControlLost

        async with self._scope().begin() as work:
            holder = await work.connection.fetchval(
                """SELECT viewer_id FROM sandbox_screen_controls
                   WHERE sandbox_id=$1 AND expires_at > now()""",
                row["id"],
            )
            await work.commit()
        if viewer is None:
            if holder is not None:
                raise SandboxRefusal(409, HELD)
        elif holder != viewer:
            raise ControlLost

    async def _still_allowed(self, bot_id: UUID, sandbox: UUID) -> ControlState:
        """Whether the person still may, read with the gate held. When they may not, every
        button they hold on this screen is let go of before the input is refused."""
        try:
            return await self._control_state(bot_id)
        except SandboxRefusal as refused:
            if refused.status in _ROLE_LOST:
                await self._holds.release_owned(self._space, sandbox, self._user)
            raise

    async def _admit_power(self, bot_id: UUID, sandbox: UUID) -> None:
        """The role was read before the gate was waited for. With the gate held it is read
        again, with the check that the bot still reaches the sandbox that was gated, before
        anything is let go of: a control refused here changes nothing, and held buttons stay
        with their records, whose deadlines let go of them."""
        if (await self._control_state(bot_id)).sandbox != sandbox:
            raise SandboxRefusal(409, _MOVED)

    async def _let_go_first(self, sandbox: UUID, refusal: str) -> None:
        """Pausing and restarting keep or reuse the display, so a button still down would stay
        down: every held button is let go of first, and the control is refused when one cannot
        be. Called with the sandbox's gate held."""
        if self._holds.is_held_on(self._space, sandbox) and not await self._holds.release_each(
            self._space, sandbox
        ):
            raise SandboxRefusal(409, refusal)

    async def _let_go_for_bot(self, sandbox: UUID) -> None:
        """A bot never works on a display with a person's button down. What this process
        noted is let go of here, with its failures counted, and the call is refused when one
        cannot be. Bots run in the worker, which noted nothing: there the sandbox's own record
        decides, inside the bot's call (``Handle.for_bot``), at no further round trip. Called
        with the sandbox's gate held."""
        if self._holds.is_held_on(self._space, sandbox) and not await self._holds.release_each(
            self._space, sandbox
        ):
            raise HeldForBot

    async def _is_free(self, sandbox: UUID, button: str, owner: PointerOwner) -> bool:
        """Whether the server records no other session's press of the button since a bot's
        call last let go of every button. The sandbox is not asked: its own record of a press
        is the sandbox's to forge, remove or wedge. Called with the sandbox's gate held."""
        async with self._scope().begin() as work:
            holder = await work.connection.fetchrow(_HOLDER, sandbox, button)
        return holder is None or (holder["user_id"], holder["session_id"]) == (
            owner.user_id,
            owner.session_id,
        )

    async def _let_go(self, handle: Handle, button: str) -> Outcome:
        await self._call(self._provider_required().input(handle, {"kind": "up", "button": button}))
        return "released"

    def _gate(self, sandbox: UUID) -> Callable[[], AbstractAsyncContextManager[None]]:
        # A button's deadline takes the screen's gate and no command lock: it waits on no
        # command, and on no bound a command can fill.
        space = self._space
        return lambda: sandbox_lock(space, sandbox)

    def _releaser(self) -> Callable[[Press], Awaitable[Outcome]]:
        pool, vault, provider = self._pool, self._vault, self._provider_required()

        async def release(press: Press) -> Outcome:
            return await _release_press(pool, vault, provider, press)

        return release

    async def release_held_by_person(self) -> None:
        """The person may no longer use this space's sandboxes: what they hold is let go of now."""
        await self._holds.release_held_by(self._space, self._user)

    async def run(self, bot_id: UUID, command: str) -> dict[str, object]:
        _validate_command(command)
        timeout = min(300, _limit(self._policy.values["MaxSandboxCommandSeconds"]))
        access, delivered = await self._person_git(bot_id)
        result = await self.execute(
            bot_id,
            Command(
                "/bin/bash",
                ("-l", "-c", command),
                timeout,
                environment=access.environment,
            ),
            also=delivered,
        )
        stdout = scrub(result.stdout, delivered, cut=result.truncated)
        stderr = scrub(result.stderr, delivered, cut=result.truncated)
        return {
            "exitStatus": None if result.timed_out else result.exit_code,
            "stdout": stdout.decode("utf-8", "replace"),
            "stderr": stderr.decode("utf-8", "replace"),
            "truncated": result.truncated,
            "timedOut": result.timed_out,
            "newSandbox": result.new_sandbox,
        }

    async def _person_git(self, bot_id: UUID) -> tuple[GitCommandAccess, tuple[str, ...]]:
        """Git credentials for a person's command in this bot's sandbox.

        Access is the bot's, read for the person who sent the command. The host is asked
        only after that transaction has closed.
        """
        git = self._git
        if git is None:
            return GitCommandAccess(), ()
        async with self._scope().begin() as work:
            bot, _owner = await _bot_and_owner(work, bot_id)
            if bot["sandbox_policy"] == "none":
                raise SandboxRefusal(409, "This bot does not have a sandbox.")
            granted = await git.load_granted(
                work.connection, self._vault, self._space, bot_id, self._user
            )
        access = await git.for_command(self._space, bot_id, granted)
        return access, git.delivered(self._space, bot_id)

    async def execute(
        self,
        bot_id: UUID,
        request: Command,
        *,
        output_limit: int = _MAX_OUTPUT,
        on_output: OnOutput | None = None,
        secrets: Sequence[str] = (),
        also: Sequence[str] = (),
    ) -> RawSandboxResult:
        """Run one already-structured command with bounded raw output.

        ``on_output`` is handed the output as it comes, as text scrubbed of ``secrets`` (read
        again as values join them when they are the run's ``Secrets``), ``also`` and the
        sandbox's access token (transcript.py). It is awaited inside the read loop, so it must
        only queue the text; the result is the same with or without it."""
        if not 1 <= output_limit <= _MAX_LIMIT:
            raise SandboxRefusal(400, "The sandbox output limit is invalid.")
        row, handle = await self._acquire(bot_id, create=True)
        if row is None or handle is None:
            raise SandboxRefusal(409, "The sandbox could not be made.")
        stdout = bytearray()
        stderr = bytearray()
        truncated = timed_out = False
        exit_code: int | None = None
        let_go: LetGo = ()
        timeout = min(
            request.timeout_seconds,
            300,
            _limit(self._policy.values["MaxSandboxCommandSeconds"]),
        )
        bounded = Command(
            request.program,
            request.arguments,
            timeout,
            request.stdin,
            request.working_directory,
            request.environment,
        )
        # Kept for the whole command and a minute more, as the reference server asks.
        keep = max(self._idle_for(row["id"]), timeout + _COMMAND_MARGIN)
        async with sandbox_operation(self._pool, self._space, row["id"], screen=False):
            # The screen's gate is held only while this looks at what is held and wakes the
            # sandbox, never for the length of the command.
            async with sandbox_lock(self._space, row["id"]):
                if self._of_a_run:
                    await self._let_go_for_bot(row["id"])
                if await self._needs_wake(row, handle):
                    handle = await self._wake(row, handle, keep)
            sent = replace(handle, for_bot=True) if self._of_a_run else handle
            live = (
                LiveTranscript(secrets, on_output, token=handle.access_token, also=also)
                if on_output is not None
                else None
            )
            # The provider keeps the sandbox for the whole command, beside its start.
            kept = asyncio.ensure_future(self._keep_alive(row["id"], handle, keep))
            try:
                async with asyncio.timeout(timeout + 5):
                    async for output in self._provider_required().run(sent, bounded):
                        if output.stream == "stdout":
                            truncated |= _append(stdout, output.data, output_limit)
                            if live is not None:
                                await live.take("stdout", output.data)
                        elif output.stream == "stderr":
                            truncated |= _append(stderr, output.data, output_limit)
                            if live is not None:
                                await live.take("stderr", output.data)
                        elif output.stream == "exit":
                            exit_code = output.exit_code
                            timed_out = output.timed_out
                        elif output.stream == "let_go":
                            let_go = (*let_go, *output.buttons)
            except TimeoutError:
                timed_out = True
            except HeldButtonsError as held:
                raise HeldForBot from held
            except Exception as error:
                raise SandboxRefusal(
                    409, "The sandbox provider could not complete the command."
                ) from error
            finally:
                await kept
            if live is not None:
                await live.finish()
            await self._audit_action(row["id"], "sandbox.command", None)
            await self._used_by(row["id"], let_go)
            await self._give_back(row["id"], handle, keep)
        token = handle.access_token.encode()
        if token:
            mark = TOKEN_MARK.encode()
            stdout = bytearray(bytes(stdout).replace(token, mark))
            stderr = bytearray(bytes(stderr).replace(token, mark))
        return RawSandboxResult(
            bytes(stdout),
            bytes(stderr),
            exit_code,
            timed_out,
            truncated,
            row["id"] in self._created,
        )

    # Files (ReadFile, WriteBytes and ListFiles of the reference server's broker)

    async def read_text(
        self, bot_id: UUID, path: str, max_bytes: int, secrets: Sequence[str] = ()
    ) -> tuple[str | None, int, bool]:
        """ReadFile: the file as text with the sandbox's access token and ``secrets`` scrubbed,
        or ``None`` when it is not UTF-8 text (or holds a NUL byte); its size; and whether the
        sandbox is new."""
        data, new, token = await self._read(bot_id, path, max_bytes)
        if b"\0" in data:
            return None, len(data), new
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None, len(data), new
        text = scrub(data, [token, *secrets]).decode("utf-8", "replace")
        return text, len(data), new

    async def copy_out(self, bot_id: UUID, path: str, max_bytes: int) -> tuple[bytes, bool]:
        """CopyOut: the file's bytes as they are, refused when they hold the sandbox's access
        token, for a bot sharing the file into its conversation."""
        data, new, token = await self._read(bot_id, path, max_bytes)
        if token and token.encode() in data:
            raise SandboxFileRefusal(
                409, "The file holds this sandbox's access key, so it was not shared."
            )
        return data, new

    async def _read(self, bot_id: UUID, path: str, max_bytes: int) -> tuple[bytes, bool, str]:
        """The file's bytes, at most ``max_bytes``, whether the sandbox is new, and its access
        token. A read takes no command lock, as on the reference server."""
        token = ""

        async def read(handle: Handle) -> bytes:
            nonlocal token
            token = handle.access_token
            content = bytearray()
            stream = self._provider_required().read_file(handle, path)
            try:
                async for piece in stream:
                    content += piece
                    if len(content) > max_bytes:
                        raise SandboxFileRefusal(
                            409,
                            f"{path} is larger than {max_bytes} bytes, the most this server "
                            "reads from a sandbox file.",
                        )
            finally:
                await _close(stream)
            return bytes(content)

        data, new = await self._file_use(bot_id, path, read, commands=False)
        return data, new, token

    async def write_file(self, bot_id: UUID, path: str, content: bytes, max_bytes: int) -> bool:
        """Writes the file under the sandbox's command lock. True when the sandbox is new."""
        if len(content) > max_bytes:
            raise SandboxFileRefusal(
                409,
                f"The content is {len(content)} bytes; this server writes at most {max_bytes} "
                "bytes to a sandbox file.",
            )

        async def write(handle: Handle) -> None:
            await self._provider_required().write_file(handle, path, content)

        _, new = await self._file_use(bot_id, path, write, commands=True)
        return new

    async def list_files(self, bot_id: UUID, path: str) -> tuple[list[Entry], bool]:
        async def entries(handle: Handle) -> list[Entry]:
            return await self._provider_required().list_files(handle, path)

        return await self._file_use(bot_id, path, entries, commands=False)

    async def _file_use[T](
        self,
        bot_id: UUID,
        path: str,
        use: Callable[[Handle], Awaitable[T]],
        *,
        commands: bool,
    ) -> tuple[T, bool]:
        row, handle = await self._acquire(bot_id, create=True)
        if row is None or handle is None:
            raise SandboxRefusal(409, "The sandbox could not be made.")
        identifier, idle = row["id"], self._idle_for(row["id"])
        async with AsyncExitStack() as stack:
            if commands:
                await stack.enter_async_context(
                    sandbox_operation(self._pool, self._space, identifier, screen=False)
                )
            if await self._needs_wake(row, handle):
                async with sandbox_lock(self._space, identifier):
                    handle = await self._wake(row, handle, idle)
            try:
                async with asyncio.timeout(_POWER_TIMEOUT):
                    value, _ = await asyncio.gather(
                        use(handle), self._keep_alive(identifier, handle, idle)
                    )
            except SandboxRefusal:
                raise
            except TimeoutError as error:
                raise SandboxRefusal(409, "The sandbox provider did not answer in time.") from error
            except SandboxPathMissingError:
                raise SandboxFileRefusal(
                    404, f"There is no file or folder at {path} in the sandbox."
                ) from None
            except Exception as error:
                raise SandboxRefusal(
                    409, "The sandbox provider could not complete the call."
                ) from error
            await self._used(identifier)
        return value, identifier in self._created

    async def secret_card(self, bot_id: UUID, tool_call_id: UUID) -> dict[str, object]:
        async with self._scope().begin() as work:
            found = await _secret_call(work, bot_id, tool_call_id, self._user, "pending_approval")
            row = await work.connection.fetchrow(
                "SELECT * FROM sandboxes WHERE id=$1", found["sandbox_id"]
            )
            if row is None or row["state"] not in {"running", "paused"}:
                raise SandboxRefusal(409, "This secret request's sandbox is no longer available.")
            handle = await self._handle(work, row)
            arguments = _secret_arguments(found["arguments_text"])
        picture = await self._call(self._provider_required().screen(handle))
        _validate_picture(picture, maximum=min(_MAX_PICTURE, sandbox_file_bytes(self._policy)))
        return {
            "toolCallId": tool_call_id,
            "label": arguments["label"],
            "windowTitle": found["secret_window_title"],
            "origin": found["secret_origin"],
            "x": arguments["x"],
            "y": arguments["y"],
            "submit": arguments["submit"],
            "width": picture.width,
            "height": picture.height,
            "screenshot": base64.b64encode(picture.png).decode("ascii"),
        }

    async def submit_secret(
        self, bot_id: UUID, tool_call_id: UUID, value: str, x: int, y: int
    ) -> None:
        _point(x, y)
        units = _utf16_units(value)
        if (
            not value
            or units is None
            or units > _MAX_TYPED
            or any(unicodedata.category(character) == "Cc" for character in value)
        ):
            raise SandboxRefusal(400, "The field value is invalid.")
        async with self._scope().begin() as work:
            pending = await _secret_call(work, bot_id, tool_call_id, self._user, "pending_approval")
            sandbox_id = pending["sandbox_id"]
        async with sandbox_operation(
            self._pool, self._space, sandbox_id, secret_run=pending["run_id"]
        ):
            async with self._scope().begin() as work:
                found = await _secret_call(
                    work, bot_id, tool_call_id, self._user, "pending_approval", lock=True
                )
                row = await work.connection.fetchrow(
                    "SELECT * FROM sandboxes WHERE id=$1", found["sandbox_id"]
                )
                if row is None or row["state"] != "running":
                    raise SandboxRefusal(
                        409, "This secret request's sandbox is no longer available."
                    )
                handle = await self._handle(work, row)
                arguments = _secret_arguments(found["arguments_text"])
                await work.connection.execute(
                    """UPDATE tool_calls SET status='claimed',decided_by_user_id=$2,
                    decided_at=now() WHERE id=$1""",
                    tool_call_id,
                    self._user,
                )
                await work.commit()
            # SecretInputService.TypeSecret: a refusal or a cancelled request still finishes the
            # call, as not typed with the reason, and writes its events; the person is answered
            # as for a typed value.
            result: dict[str, object] = _TYPED
            cancelled: asyncio.CancelledError | None = None
            try:
                await self._call(
                    self._provider_required().secret_input(
                        handle,
                        SecretPayload(value, x, y, bool(arguments["submit"])),
                    )
                )
            except SandboxRefusal as refused:
                result = {"typed": False, "note": str(refused)}
            except asyncio.CancelledError as stopped:
                result, cancelled = _NOT_CONFIRMED, stopped
            except BaseException:
                await self._expire_secret(tool_call_id)
                raise
            try:
                async with asyncio.timeout(_FINISH_TIMEOUT):
                    await self._finish_secret(bot_id, tool_call_id, result)
            except SandboxRefusal:
                raise
            except Exception:
                await self._expire_secret(tool_call_id)
                raise
            if cancelled is not None:
                raise cancelled

    async def _finish_secret(
        self, bot_id: UUID, tool_call_id: UUID, result: dict[str, object]
    ) -> None:
        async with self._scope().begin() as work:
            await _lock_secret_runs(work, tool_call_id)
            current = await work.connection.fetchrow(
                """SELECT c.*,r.root_run_id FROM tool_calls c JOIN runs r ON r.id=c.run_id
                   WHERE c.id=$1 FOR UPDATE OF c""",
                tool_call_id,
            )
            if current is None or current["status"] != "claimed":
                raise SandboxRefusal(409, "This secret request is no longer waiting.")
            await work.connection.execute(
                """UPDATE tool_calls SET status='completed',result=$2::jsonb,is_error=false,
                finished_at=now() WHERE id=$1""",
                tool_call_id,
                json.dumps(result),
            )
            await _append_secret_events(work, current, self._user, result)
            await _audit(
                work,
                self._space,
                self._user,
                "sandbox.secret_input",
                bot_id,
                {
                    "tool_call_id": str(tool_call_id),
                    "outcome": "typed" if result is _TYPED else "refused",
                },
                target_kind="bot",
            )
            await work.connection.execute("SELECT pg_notify('drover_runs','')")
            await work.commit()

    async def _expire_secret(self, tool_call_id: UUID) -> None:
        async with self._scope().begin() as work:
            await _lock_secret_runs(work, tool_call_id)
            run = await work.connection.fetchval(
                """UPDATE tool_calls SET status='completed',result=$2::jsonb,is_error=false,
                finished_at=now() WHERE id=$1 AND status='claimed' RETURNING run_id""",
                tool_call_id,
                json.dumps(_NOT_CONFIRMED),
            )
            if run is not None:
                await release_screen(work, run, tool_call_id)
            await work.commit()

    async def _acquire(
        self, bot_id: UUID, *, create: bool, wake: bool = False, end_action: str | None = None
    ) -> tuple[asyncpg.Record | None, Handle | None]:
        provider = self._provider_required()
        async with self._scope().begin() as work:
            bot, owner = await _bot_and_owner(work, bot_id)
            if bot["sandbox_policy"] == "none":
                raise SandboxRefusal(409, "This bot does not have a sandbox.")
            live = await _live(work, owner["id"])
            if (
                live is not None
                and live["hold_run"]
                and (self._of_a_run or live["hold_user"] != self._user)
            ):
                raise SandboxRefusal(409, "The sandbox screen is held for another task.")
            if (
                live is not None
                and live["control_user"]
                and (self._of_a_run or live["control_user"] != self._user)
            ):
                raise SandboxRefusal(409, "A person has control of this screen.")
            if live is not None and live["provider"] == provider.kind:
                handle = await self._handle(work, live)
                settings = _settings(owner)
            else:
                handle = None
                settings = None
        if live is not None and handle is not None and settings is not None:
            self._idles[live["id"]] = self._idle_of(settings)
            return await self._apply_network(live, handle, settings)
        if not create and not (live is not None and (wake or end_action)):
            return None, None
        ready: tuple[asyncpg.Record, Handle, dict[str, object]] | None = None
        async with self._scope().begin() as work:
            bot, owner = await _bot_and_owner(work, bot_id)
            if bot["sandbox_policy"] == "none":
                raise SandboxRefusal(409, "This bot does not have a sandbox.")
            await work.connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1::text,$2))",
                str(owner["id"]),
                _LOCK_SEED,
            )
            live = await _live(work, owner["id"])
            if (
                live is not None
                and live["control_user"]
                and (self._of_a_run or live["control_user"] != self._user)
            ):
                raise SandboxRefusal(409, "A person has control of this screen.")
            if live is None and not create:
                return None, None
            if live is not None and live["provider"] != provider.kind:
                # A provider ID only has meaning at its issuing provider. Reserve the
                # replacement atomically, keeping the old row for normal retention.
                if (
                    live["hold_run"]
                    or live["control_user"]
                    or (self._of_a_run and live["paused_by_person_at"])
                ):
                    raise SandboxRefusal(409, "The previous sandbox is reserved by a person.")
                retired = await work.connection.fetchval(
                    """UPDATE sandboxes SET state='retiring',retire_after=now()+$2::interval
                    WHERE id=$1 AND state IN ('running','paused') AND provider=$3
                    RETURNING true""",
                    live["id"],
                    sandbox_retention(self._policy),
                    live["provider"],
                )
                if not retired:
                    raise SandboxRefusal(409, "The sandbox is still starting.")
                if end_action:
                    await _audit(work, self._space, self._user, end_action, live["id"])
                    await work.commit()
                    return None, None
                live = None
            if live is not None:
                ready = (live, await self._handle(work, live), _settings(owner))
            else:
                settings = _settings(owner)
                # The sweep reads a creation's age from its id (sys.sandboxes_to_sweep).
                identifier = uuid7()
                await work.connection.execute(
                    """INSERT INTO sandboxes
                    (id,space_id,owner_bot_id,policy,provider,provider_sandbox_id,state)
                    VALUES($1,$2,$3,$4,$5,'','creating')""",
                    identifier,
                    self._space,
                    owner["id"],
                    owner["sandbox_policy"],
                    provider.kind,
                )
                spec = self._spec(identifier, owner["id"], settings)
                await work.commit()
        if ready is not None:
            self._idles[ready[0]["id"]] = self._idle_of(ready[2])
            return await self._apply_network(*ready)
        try:
            made = await self._call(provider.create(spec))
            _check_handle(made, self._space, owner["id"])
            if not made.provider_id or len(made.provider_id) > 200:
                raise SandboxRefusal(409, "The sandbox provider returned an invalid sandbox.")
        except BaseException:
            await self._creation_failed(identifier)
            raise
        try:
            async with self._scope().begin() as work:
                current = await work.connection.fetchrow(
                    "SELECT * FROM sandboxes WHERE id=$1 FOR UPDATE", identifier
                )
                if current is None or current["state"] != "creating":
                    raise SandboxRefusal(409, "The bot's sandbox changed while this was under way.")
                secret_id = await self._vault.store(
                    work,
                    self._space,
                    self._user,
                    _TOKEN_KIND,
                    made.access_token,
                    private=False,
                )
                expires = datetime.now(UTC) + timedelta(seconds=spec.idle_seconds)
                row = await work.connection.fetchrow(
                    """UPDATE sandboxes SET provider_sandbox_id=$2,state='running',
                    access_secret_id=$3,last_used_at=now(),expires_at=$4,applied_network=$5::jsonb
                    WHERE id=$1 RETURNING *""",
                    identifier,
                    made.provider_id,
                    secret_id,
                    expires,
                    json.dumps({"access": spec.network, "allowedHosts": list(spec.allowed_hosts)}),
                )
                await work.commit()
        except BaseException as failure:
            if not await self._compensate_created(identifier, made):
                failure.add_note(
                    "The provider resource could not be removed or recorded for a later sweep."
                )
            raise
        if row is None:
            raise RuntimeError("Sandbox creation was not persisted.")
        self._created.add(identifier)
        self._idles[identifier] = spec.idle_seconds
        _remember_extension(self._space, identifier, made.provider_id, spec.idle_seconds)
        return row, made

    async def _apply_network(
        self,
        row: asyncpg.Record,
        handle: Handle,
        settings: Mapping[str, object],
    ) -> tuple[asyncpg.Record, Handle]:
        provider = self._provider_required()
        spec = self._spec(row["id"], row["owner_bot_id"], settings)
        handle = replace(handle, recovery_spec=spec)
        wanted = {"access": spec.network, "allowedHosts": list(spec.allowed_hosts)}
        current = row["applied_network"]
        if isinstance(current, str):
            try:
                current = json.loads(current)
            except json.JSONDecodeError:
                current = None
        if current == wanted:
            return row, handle
        if not provider.capabilities.can_lock_egress:
            if spec.network != "off":
                raise SandboxRefusal(409, "This sandbox provider cannot enforce that network.")
            return row, handle
        changed = await self._call(
            provider.set_network_policy(handle, spec.network, spec.allowed_hosts)
        )
        _check_handle(changed, self._space, row["owner_bot_id"])
        async with self._scope().begin() as work:
            updated = await work.connection.fetchrow(
                """UPDATE sandboxes SET applied_network=$2::jsonb
                   WHERE id=$1 AND provider_sandbox_id=$3
                     AND state IN ('running','paused') RETURNING *""",
                row["id"],
                json.dumps(wanted),
                row["provider_sandbox_id"],
            )
            await work.commit()
        if updated is None:
            raise SandboxRefusal(409, "The bot's sandbox changed while this was under way.")
        return updated, changed

    async def _existing(self, bot_id: UUID) -> tuple[asyncpg.Record | None, Handle | None]:
        return await self._acquire(bot_id, create=False)

    async def _handle(self, work: TenantWork, row: asyncpg.Record) -> Handle:
        if row["provider"] != self._provider_required().kind:
            raise SandboxRefusal(409, "The sandbox provider has changed.")
        if not row["access_secret_id"] or not row["provider_sandbox_id"]:
            raise SandboxRefusal(409, "The sandbox is still starting.")
        token = await self._vault.reveal(work, self._space, row["access_secret_id"], _TOKEN_KIND)
        return Handle(
            row["provider_sandbox_id"],
            self._space,
            row["owner_bot_id"],
            token,
            stored_key=row["id"],
        )

    def _spec(self, identifier: UUID, owner: UUID, settings: Mapping[str, object]) -> Spec:
        provider = self._provider_required()
        network = str(settings.get("network") or "off")
        if network not in {"off", "allowlist", "open"}:
            raise SandboxRefusal(409, "The bot has an invalid sandbox network setting.")
        if network == "open" and not self._policy.enabled("AllowOpenSandboxNetwork"):
            raise SandboxRefusal(409, "This server does not allow open sandbox network access.")
        if network not in provider.capabilities.networks:
            raise SandboxRefusal(
                409, "This server's sandbox provider does not allow that network setting."
            )
        desktop = bool(settings.get("desktop"))
        if desktop and (
            not provider.capabilities.desktop or not self._policy.enabled("AllowDesktopSandboxes")
        ):
            raise SandboxRefusal(409, "This server does not offer desktop sandboxes.")
        cpu = settings.get("cpu") if provider.capabilities.cpu_at_create else None
        memory = (
            settings.get("memoryMb", settings.get("memory_mb"))
            if provider.capabilities.memory_at_create
            else None
        )
        size = settings.get("size")
        named = {
            "small": (1, 1024),
            "standard": (2, 2048),
            "large": (4, 8192),
        }.get(size if isinstance(size, str) else "")
        if named:
            cpu, memory = named
            if not provider.capabilities.cpu_at_create:
                cpu = None
            if not provider.capabilities.memory_at_create:
                memory = None
        if type(cpu) is int and cpu > _limit(self._policy.values["MaxSandboxCpu"]):
            cpu = None
        if type(memory) is int and memory > _limit(self._policy.values["MaxSandboxMemoryMb"]):
            memory = None
        hosts = settings.get("allowedHosts", settings.get("allowed_hosts"))
        return Spec(
            self._space,
            owner,
            identifier,
            network,
            tuple(str(host) for host in hosts) if isinstance(hosts, list) else (),
            None,
            desktop,
            cpu if type(cpu) is int else None,
            memory if type(memory) is int else None,
            self._idle_of(settings),
            # SandboxBroker.cs: a desktop sandbox's programs draw on its display.
            dict(DISPLAY) if desktop else {},
        )

    async def _call[T](self, operation: Awaitable[T]) -> T:
        try:
            async with asyncio.timeout(_POWER_TIMEOUT):
                return await operation
        except TimeoutError as error:
            raise SandboxRefusal(409, "The sandbox provider did not answer in time.") from error
        except SandboxRefusal:
            raise
        except HeldButtonsError as held:
            raise HeldForBot from held
        except Exception as error:
            raise SandboxRefusal(
                409, "The sandbox provider could not complete the request."
            ) from error

    async def ready_person_sandbox(
        self, bot_id: UUID, *, create: bool, wake: bool
    ) -> tuple[asyncpg.Record, Handle]:
        """The live sandbox a person may use, created or resumed the way a command is."""
        row, handle = await self._acquire(bot_id, create=create, wake=wake)
        if row is None or handle is None:
            raise SandboxRefusal(
                409, "This bot has no sandbox yet. Run a command in the terminal to start one."
            )
        if wake and await self._needs_wake(row, handle):
            handle = await self._wake(row, handle, self._idle_for(row["id"]))
        return row, handle

    def idle_seconds_for(self, sandbox_id: UUID) -> int:
        return self._idle_for(sandbox_id)

    def _provider_required(self) -> SandboxProvider:
        if self._provider is None:
            raise SandboxRefusal(
                409,
                "No sandbox provider is set up on this server. The server's operator adds one.",
            )
        return self._provider

    async def _creation_failed(self, identifier: UUID) -> None:
        async with self._scope().begin() as work:
            await work.connection.execute(
                """UPDATE sandboxes SET state='destroyed',retire_after=NULL
                WHERE id=$1 AND state='creating'""",
                identifier,
            )
            await work.commit()

    async def _compensate_created(self, identifier: UUID, handle: Handle) -> bool:
        try:
            await self._call(self._provider_required().destroy(handle))
        except BaseException:  # noqa: BLE001 - preserve a durable retry after any failed cleanup.
            try:
                async with self._scope().begin() as work:
                    current = await work.connection.fetchrow(
                        "SELECT * FROM sandboxes WHERE id=$1 FOR UPDATE", identifier
                    )
                    if current is None or current["state"] != "creating":
                        return False
                    secret_id = await self._vault.store(
                        work,
                        self._space,
                        self._user,
                        _TOKEN_KIND,
                        handle.access_token,
                        private=False,
                    )
                    await work.connection.execute(
                        """UPDATE sandboxes SET provider_sandbox_id=$2,access_secret_id=$3,
                        state='retiring',retire_after=now() WHERE id=$1 AND state='creating'""",
                        identifier,
                        handle.provider_id,
                        secret_id,
                    )
                    await work.commit()
                return True
            except BaseException:  # noqa: BLE001 - caller records that recovery also failed.
                return False
        try:
            await self._creation_failed(identifier)
        except BaseException:  # noqa: BLE001 - provider is gone; stale row is swept later.
            return True
        return True

    async def _replace_handle(
        self,
        row: asyncpg.Record,
        handle: Handle,
        state: str,
        action: str | None,
        kept_until: datetime,
    ) -> None:
        """Records the provider's new handle. The row's pause time moves to ``kept_until`` (the
        moment the provider was asked plus the time it was asked for), only ever later: another
        use may have asked for longer meanwhile (SandboxBroker.AdvanceAfterApply)."""
        _check_handle(handle, self._space, row["owner_bot_id"])
        async with self._scope().begin() as work:
            current = await work.connection.fetchrow(
                "SELECT * FROM sandboxes WHERE id=$1 FOR UPDATE", row["id"]
            )
            if current is None or current["provider_sandbox_id"] != row["provider_sandbox_id"]:
                raise SandboxRefusal(409, "The bot's sandbox changed while this was under way.")
            ciphertext = self._vault.seal(
                self._space, current["access_secret_id"], _SHARED, _TOKEN_KIND, handle.access_token
            )
            await work.connection.execute(
                "UPDATE secrets SET ciphertext=$2 WHERE id=$1 AND kind=$3",
                current["access_secret_id"],
                ciphertext,
                _TOKEN_KIND,
            )
            await work.connection.execute(
                """UPDATE sandboxes SET state=$2,provider_sandbox_id=$3,
                paused_by_person_at=NULL,last_used_at=now(),
                expires_at=GREATEST(expires_at,$4) WHERE id=$1""",
                row["id"],
                state,
                handle.provider_id,
                kept_until,
            )
            if action:
                await _audit(work, self._space, self._user, action, row["id"])
            await work.commit()

    async def _finish_power(
        self, identifier: UUID, state: str, action: str, *, paused: bool
    ) -> None:
        async with self._scope().begin() as work:
            await work.connection.execute(
                """UPDATE sandboxes SET state=$2,paused_by_person_at=CASE WHEN $3 THEN now()
                ELSE NULL END WHERE id=$1""",
                identifier,
                state,
                paused,
            )
            await _audit(work, self._space, self._user, action, identifier)
            await work.commit()

    async def _used(
        self,
        identifier: UUID,
        statement: str = _USED,
        *arguments: object,
        keep: int | None = None,
    ) -> None:
        """Marks the sandbox used and kept for ``keep`` seconds (its idle time by default), with
        any change to the record of held buttons that the input made folded into the same
        statement."""
        seconds = self._idle_for(identifier) if keep is None else keep
        async with self._scope().begin() as work:
            await work.connection.execute(statement, identifier, float(seconds), *arguments)
            await work.commit()

    async def _used_by(self, identifier: UUID, let_go: LetGo, *, keep: int | None = None) -> None:
        """Marks the sandbox used after a call that may have let go of buttons people held:
        exactly those its sandbox reported, so a sandbox that says nothing deletes nothing."""
        if let_go:
            await self._used(identifier, _USED_LIFTED, list(dict.fromkeys(let_go)), keep=keep)
        else:
            await self._used(identifier, keep=keep)

    async def _audit_action(
        self, identifier: UUID, action: str, data: dict[str, object] | None
    ) -> None:
        async with self._scope().begin() as work:
            await _audit(work, self._space, self._user, action, identifier, data)
            await work.commit()

    async def _idle(self, bot_id: UUID) -> int:
        async with self._scope().begin() as work:
            _, owner = await _bot_and_owner(work, bot_id)
            return self._idle_of(_settings(owner))

    def _idle_of(self, settings: Mapping[str, object]) -> int:
        minutes = settings.get("idleTimeoutMinutes", settings.get("idle_timeout_minutes"))
        value = int(minutes) if type(minutes) is int else 15
        return max(1, min(value, _limit(self._policy.values["MaxSandboxIdleMinutes"]))) * 60

    def _idle_for(self, identifier: UUID) -> int:
        return self._idles.get(identifier, 15 * 60)

    async def _needs_wake(self, row: asyncpg.Record, handle: Handle) -> bool:
        if row["state"] == "paused":
            return True
        provider = self._provider_required()
        return (
            handle.recovery_spec is not None
            and isinstance(provider, SandboxWakeCheck)
            and await self._call(provider.needs_wake(handle))
        )

    async def _wake(self, row: asyncpg.Record, handle: Handle, keep: int) -> Handle:
        """A paused sandbox resumed for ``keep`` seconds, which sets the provider's deadline."""
        asked = datetime.now(UTC)
        resumed = await self._call(self._provider_required().resume(handle, keep))
        await self._replace_handle(row, resumed, "running", None, asked + timedelta(seconds=keep))
        _remember_extension(self._space, row["id"], resumed.provider_id, keep)
        return resumed

    async def _keep_alive(self, identifier: UUID, handle: Handle, keep: int) -> None:
        """Moves the deadline of a provider that pauses sandboxes on its own (``pauses_on_own``)
        to ``keep`` seconds from now, unless a use in the last ten seconds asked for as long. It
        runs beside the call it is for, so a use waits on no extra round trip. A failure is
        logged: the call it is for answers for the sandbox itself."""
        provider = self._provider_required()
        if not provider.capabilities.pauses_on_own or _extended(
            self._space, identifier, handle.provider_id, keep
        ):
            return
        try:
            await self._call(provider.keep_alive(handle, keep))
        except Exception as failure:  # noqa: BLE001 - the use itself reports a lost sandbox.
            _LOG.warning(
                "Sandbox %s was not kept for its idle time: %s", identifier, type(failure).__name__
            )
            return
        _remember_extension(self._space, identifier, handle.provider_id, keep)

    async def _give_back(self, identifier: UUID, handle: Handle, kept: int) -> None:
        """After a use that asked for longer than the idle time, the sandbox goes back to its
        idle time, when nobody else waits for its command lock (which the caller holds)."""
        idle = self._idle_for(identifier)
        provider = self._provider_required()
        if (
            kept <= idle
            or not provider.capabilities.pauses_on_own
            or COMMANDS.queued(identifier) > 1
        ):
            return
        try:
            await self._call(provider.keep_alive(handle, idle))
        except Exception as failure:  # noqa: BLE001 - it stays up for the longer time.
            _LOG.warning(
                "Sandbox %s stays up for the time its use asked for: %s",
                identifier,
                type(failure).__name__,
            )
            return
        _remember_extension(self._space, identifier, handle.provider_id, idle)
        async with self._scope().begin() as work:
            await work.connection.execute(_GIVEN_BACK, identifier, float(idle))
            await work.commit()


async def _close(stream: AsyncIterator[bytes]) -> None:
    close = getattr(stream, "aclose", None)
    if close is not None:
        await close()


def _extended(space: UUID, identifier: UUID, provider_id: str, keep: int) -> bool:
    found = _EXTENDED.get((space, identifier))
    return (
        found is not None
        and found[0] == provider_id
        and found[1] >= keep
        and time.monotonic() - found[2] < _EXTENSION_WINDOW
    )


def _remember_extension(space: UUID, identifier: UUID, provider_id: str, keep: int) -> None:
    _EXTENDED.pop((space, identifier), None)
    if len(_EXTENDED) >= _EXTENDED_KEPT:
        del _EXTENDED[next(iter(_EXTENDED))]
    _EXTENDED[(space, identifier)] = (provider_id, keep, time.monotonic())


def _forget_extension(space: UUID, identifier: UUID) -> None:
    _EXTENDED.pop((space, identifier), None)


async def _finish[T](work: Awaitable[T]) -> T:
    """Runs to its end even when the request that started it is cancelled meanwhile."""
    task = asyncio.ensure_future(work)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


async def _release_press(
    pool: DatabasePool, vault: Vault, provider: SandboxProvider, press: Press
) -> Outcome:
    """Lets go of a button on the physical sandbox it was pressed on, read by its row in the
    space's own scope: never through a bot or the person who pressed, whose role may be gone.

    A command may be running in the sandbox, from either process: a bot's may be dragging with
    a button its sandbox let go of for it. So the release takes the sandbox's command lock when
    nothing holds or waits for it, without waiting, and lifts a press the server records whatever
    the sandbox says. While a command runs it lifts only what the sandbox still records, which a
    bot's own drag never is; a recorded press the sandbox no longer has waits for the command to
    end (``waiting``). A bot's call never waits for it."""
    if press.sandbox_id in _COMMANDS_HELD.get():
        return await _release_with(pool, vault, provider, press, idle=True)
    try:
        async with COMMANDS.hold(pool, press.space_id, press.sandbox_id, idle_only=True):
            return await _release_with(pool, vault, provider, press, idle=True)
    except SandboxBusyError:
        return await _release_with(pool, vault, provider, press, idle=False)


async def _release_with(
    pool: DatabasePool, vault: Vault, provider: SandboxProvider, press: Press, *, idle: bool
) -> Outcome:
    scope = TenantScope(pool.raw_pool, TenantContext(space_id=press.space_id))
    async with scope.begin() as work:
        # The server's record of the press rides on the read the release makes anyway.
        row = await work.connection.fetchrow(
            _RELEASING_IDLE if idle else _RELEASING,
            press.sandbox_id,
            press.button,
            press.owner.user_id,
            press.owner.session_id,
        )
        if (
            row is None
            or row["state"] == "destroyed"
            or row["provider"] != provider.kind
            or (press.provider_id and row["provider_sandbox_id"] != press.provider_id)
        ):
            return "gone"
        if not row["access_secret_id"] or not row["provider_sandbox_id"]:
            return "unreachable"
        token = await vault.reveal(work, press.space_id, row["access_secret_id"], _TOKEN_KIND)
        await work.commit()
    recorded = press.recorded or bool(row["recorded_press"])
    if idle:
        # The row is gone with this read: a retry after a failed lift lifts as this one does.
        press.recorded = recorded
    handle = Handle(row["provider_sandbox_id"], press.space_id, row["owner_bot_id"], token)
    expires = row["expires_at"]
    if row["state"] != "running" or expires is None or expires <= datetime.now(UTC):
        # A running row is sent the release at once. Any other (paused, creating, expired,
        # retiring) is asked about at the provider first, which wakes nothing: a press may
        # have woken a sandbox its row still calls paused, and a retiring one may not have
        # been destroyed yet.
        try:
            state = (await provider.describe(handle)).state
        except SandboxGoneError:
            return "gone"
        except Exception as failure:  # noqa: BLE001 - a provider that cannot say is asked again.
            _LOG.info("A held sandbox could not be described: %s", type(failure).__name__)
            return "unreachable"
        if state != "running":
            return "gone" if state == "gone" else "unreachable"
    # With no command running, a press the server records is lifted whatever the sandbox says,
    # so a marker the sandbox removed or forged cannot keep the button down. Otherwise only a
    # button the sandbox still records is lifted (see the adapter).
    forced = idle and recorded
    lift: dict[str, object] = {"kind": "up", "button": press.button}
    if not forced:
        lift["recorded"] = True
    try:
        lifted = await provider.input(handle, lift)
    except SandboxGoneError:
        # The provider no longer has it (a retiring sandbox already destroyed, or one removed
        # under the server): the display went with it, so there is nothing left to let go of.
        return "gone"
    if forced or not recorded:
        return "released"
    if lifted and press.button in lifted:
        # Lifted beside a running command: the row goes in a statement of its own, the one
        # cost of this rare path, so another person's press is not refused for it.
        async with scope.begin() as work:
            await work.connection.execute(_RELEASED, press.sandbox_id, press.button)
            await work.commit()
        return "released"
    return "waiting"


async def _bot_and_owner(work: TenantWork, bot_id: UUID) -> tuple[asyncpg.Record, asyncpg.Record]:
    bot = await work.connection.fetchrow(
        """SELECT *,sandbox_settings::text sandbox_settings_text,
        sandbox_owner(id) AS sandbox_owner_id FROM bots
        WHERE id=$1 AND status<>'removed'""",
        bot_id,
    )
    if bot is None:
        raise SandboxRefusal(404, "This bot is not here.")
    owner_id = bot["sandbox_owner_id"]
    owner = (
        bot
        if owner_id == bot_id
        else await work.connection.fetchrow(
            """SELECT *,sandbox_settings::text sandbox_settings_text FROM bots WHERE id=$1""",
            owner_id,
        )
    )
    if owner is None:
        raise SandboxRefusal(404, "This bot is not here.")
    return bot, owner


async def _live(work: TenantWork, owner: UUID) -> asyncpg.Record | None:
    # Runs expose the reservation across the space. Tool calls are audience-private.
    # release_screen changes the reason atomically with the last answer.
    return await work.connection.fetchrow(
        """SELECT s.*,h.hold_run,h.hold_user,h.hold_since,c.user_id AS control_user,
                  c.viewer_id AS control_viewer
           FROM sandboxes s
           LEFT JOIN LATERAL (
             SELECT r.root_run_id AS hold_run,r.principal_user_id AS hold_user,
                    r.waiting_since AS hold_since
             FROM runs r JOIN bots b ON b.id=r.bot_id
             WHERE r.status='waiting' AND r.status_reason='awaiting_takeover'
               AND r.cancel_requested_at IS NULL
               AND sandbox_owner(b.id)=s.owner_bot_id
             ORDER BY r.waiting_since NULLS FIRST,r.id LIMIT 1
           ) h ON true
           LEFT JOIN sandbox_screen_controls c
             ON c.sandbox_id=s.id AND c.expires_at > now()
           WHERE s.owner_bot_id=$1 AND s.state IN ('creating','running','paused')""",
        owner,
    )


async def _lock_secret_runs(work: TenantWork, tool_call_id: UUID) -> None:
    # Match cancellation and approval decisions: root, acting run, then the call.
    await work.connection.execute(
        """SELECT r.id FROM tool_calls c JOIN runs acting ON acting.id=c.run_id
           JOIN runs r ON r.id IN (acting.root_run_id,acting.id)
           WHERE c.id=$1 ORDER BY r.depth FOR UPDATE OF r""",
        tool_call_id,
    )


async def _secret_call(
    work: TenantWork,
    bot_id: UUID,
    tool_call_id: UUID,
    user_id: UUID,
    status: str,
    *,
    lock: bool = False,
) -> asyncpg.Record:
    query = """SELECT call.*,call.arguments::text arguments_text,run.bot_id,
        run.principal_user_id,run.status run_status,run.status_reason,
        run.cancel_requested_at,run.root_run_id,root.status root_status,
        root.cancel_requested_at root_cancel_requested_at
        FROM tool_calls call
        JOIN runs run ON run.id=call.run_id
        JOIN runs root ON root.id=run.root_run_id
        JOIN threads thread ON thread.id=call.thread_id
        WHERE call.id=$1"""
    if lock:
        await _lock_secret_runs(work, tool_call_id)
        query += " FOR UPDATE OF call"
    row = await work.connection.fetchrow(
        query,
        tool_call_id,
    )
    if row is None:
        raise SandboxRefusal(404, "This secret request is not here.")
    if (
        row["status"] != status
        or row["tool_name"] not in SECRET_REQUESTS
        or row["bot_id"] != bot_id
        or row["principal_user_id"] != user_id
        or row["run_status"] != "waiting"
        or row["root_status"] != "waiting"
        or row["status_reason"] != "awaiting_takeover"
        or row["cancel_requested_at"] is not None
        or row["root_cancel_requested_at"] is not None
        or row["sandbox_id"] is None
        or not row["secret_window_id"]
        or not row["secret_window_title"]
    ):
        raise SandboxRefusal(409, "This secret request is no longer waiting.")
    return row


def _secret_arguments(raw: str) -> dict[str, object]:
    try:
        value = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as error:
        raise SandboxRefusal(400, "The secret request has an invalid target.") from error
    if not isinstance(value, dict):
        raise SandboxRefusal(400, "The secret request has an invalid target.")
    label, x, y, submit = value.get("label"), value.get("x"), value.get("y"), value.get("submit")
    if (
        not isinstance(label, str)
        or not label.strip()
        or len(label.encode("utf-16-le")) // 2 > 120
        or type(x) is not int
        or type(y) is not int
        or type(submit) not in {bool, type(None)}
    ):
        raise SandboxRefusal(400, "The secret request has an invalid target.")
    _point(x, y)
    return {"label": label.strip(), "x": x, "y": y, "submit": bool(submit)}


_TYPED: dict[str, object] = {"typed": True}
_NOT_CONFIRMED: dict[str, object] = {"typed": False, "note": "The value was not confirmed typed."}
# SecretInputService: the call is finished within 30 seconds of the typing ending.
_FINISH_TIMEOUT = 30


async def _append_secret_events(
    work: TenantWork, call: asyncpg.Record, user_id: UUID, result: dict[str, object]
) -> None:
    """SecretInputService.Finish: tool.approved, then ToolCompleted with the result's raw JSON as
    its preview, whole and unredacted, as the engine writes it (it holds no typed value)."""
    root = call["root_run_id"]
    await release_screen(work, call["run_id"], call["id"])
    for kind, data in (
        (
            "tool.approved",
            {"toolCallId": str(call["id"]), "decidedByUserId": str(user_id)},
        ),
        (
            "tool.completed",
            {
                "toolCallId": str(call["id"]),
                "outcome": "completed",
                "isError": False,
                "preview": dotnet_json(result),
                "durationMs": 0,
            },
        ),
    ):
        seq = await work.connection.fetchval(
            "UPDATE runs SET last_event_seq=last_event_seq+1 WHERE id=$1 RETURNING last_event_seq",
            root,
        )
        await work.connection.execute(
            """INSERT INTO run_events
            (space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
            VALUES(sys.current_space(),$1,$2,$3,$4,$5,$6,$7)""",
            root,
            seq,
            call["run_id"],
            call["thread_id"],
            call["audience_user_id"],
            kind,
            json.dumps(data),
        )


def _settings(bot: asyncpg.Record) -> dict[str, object]:
    raw = bot["sandbox_settings_text"]
    value = json.loads(raw) if isinstance(raw, str) else {}
    return value if isinstance(value, dict) else {}


def _state(row: asyncpg.Record | None, replacing: bool) -> str:
    if row is None:
        return "replacing" if replacing else "none"
    if row["state"] == "creating":
        return "starting"
    if row["state"] == "paused":
        return "paused"
    expires = row["expires_at"]
    if expires is not None and expires <= datetime.now(UTC):
        return "paused"
    return "running"


def _limit(value: str) -> int:
    return 2_147_483_647 if value == "No limit" else int(value)


def _check_handle(handle: Handle, space: UUID, group: UUID) -> None:
    if handle.space_id != space or handle.group_id != group:
        raise SandboxRefusal(409, "The sandbox provider returned another tenant's sandbox.")


def _validate_command(command: str) -> None:
    if not command.strip():
        raise SandboxRefusal(400, "Type a command to run.")
    units = _utf16_units(command)
    if units is None or units > 4000:
        raise SandboxRefusal(400, "A command is at most 4000 characters.")
    if any(
        unicodedata.category(character) == "Cc" and character not in "\n\t" for character in command
    ):
        raise SandboxRefusal(
            400, "A command cannot hold control characters other than new lines and tabs."
        )


def _input_action(body: SandboxInput) -> dict[str, object]:
    if body.kind in {"click", "down", "move", "drag"}:
        _point(body.x, body.y)
    if body.kind == "up" and (body.x is not None or body.y is not None):
        _point(body.x, body.y)
    if body.kind == "drag":
        _point(body.x2, body.y2)
    if body.button not in {None, "left", "right", "middle"}:
        raise SandboxRefusal(400, "Choose left, right or middle for the mouse button.")
    if body.kind == "type":
        units = _utf16_units(body.text) if body.text is not None else None
        if (
            not body.text
            or units is None
            or units > _MAX_TYPED
            or any(
                unicodedata.category(character) == "Cc" and character not in "\n\t"
                for character in body.text
            )
        ):
            raise SandboxRefusal(400, "Text must be 1 to 2000 characters without controls.")
    if body.kind == "password":
        raise SandboxRefusal(400, "Use the secret input flow for passwords.")
    if body.kind == "key":
        keys = [key.strip().casefold() for key in body.keys or []]
        if not 1 <= len(keys) <= 5 or any(key not in _KEY_NAMES for key in keys):
            raise SandboxRefusal(400, "Give one to five supported keys to press together.")
    if body.kind == "scroll" and body.direction not in {"up", "down", "left", "right"}:
        raise SandboxRefusal(400, "Scroll up, down, left or right.")
    if body.kind == "scroll":
        amount = body.amount if body.amount is not None else 3
        if not 1 <= amount <= 20:
            raise SandboxRefusal(400, "Scroll by 1 to 20.")
        if (body.x is None) != (body.y is None):
            raise SandboxRefusal(400, "Give both x and y to scroll at a point, or neither.")
        if body.x is not None:
            _point(body.x, body.y)
    if body.kind not in {
        "click",
        "type",
        "key",
        "open_terminal",
        "scroll",
        "down",
        "move",
        "up",
        "drag",
    }:
        raise SandboxRefusal(400, "Choose a supported desktop action.")
    action = body.model_dump(exclude_none=True)
    if body.kind == "key":
        action["keys"] = [key.strip().casefold() for key in body.keys or []]
    return action


def _utf16_units(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return len(value.encode("utf-16-le")) // 2
    except UnicodeEncodeError:
        return None


def _point(x: int | None, y: int | None) -> None:
    if x is None or y is None or not 0 <= x < 1024 or not 0 <= y < 768:
        raise SandboxRefusal(400, "Choose a point on the 1024 by 768 sandbox screen.")


def _validate_picture(picture: Picture, *, maximum: int = _MAX_PICTURE) -> None:
    if (
        len(picture.png) > maximum
        or not picture.png.startswith(_PNG)
        or len(picture.png) < 24
        or struct.unpack(">II", picture.png[16:24]) != (picture.width, picture.height)
        or not 1 <= picture.width <= 8192
        or not 1 <= picture.height <= 8192
    ):
        raise SandboxRefusal(409, "The sandbox returned an invalid screen image.")


def _append(target: bytearray, value: bytes, limit: int = _MAX_OUTPUT) -> bool:
    remaining = limit - len(target)
    target.extend(value[:remaining])
    return len(value) > remaining


async def _audit(
    work: TenantWork,
    space: UUID,
    user: UUID,
    action: str,
    sandbox: UUID,
    data: dict[str, object] | None = None,
    *,
    target_kind: str = "sandbox",
) -> None:
    await work.connection.execute(
        """INSERT INTO audit_log
        (id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
        VALUES($1,$2,'user',$3,$4,$5,$6,$7)""",
        uuid4(),
        space,
        user,
        action,
        target_kind,
        sandbox,
        json.dumps(data or {}),
    )
