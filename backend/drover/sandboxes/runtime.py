"""Sandbox lifecycle with short tenant transactions and provider calls outside them."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import struct
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from weakref import WeakValueDictionary

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.policy import Policy
from drover.runs.screen import HANDOVERS
from drover.sandboxes.contracts import SandboxInput
from drover.sandboxes.holds import (
    HOLDS,
    TAKEN,
    HoldRefusal,
    Outcome,
    PointerHolds,
    PointerOwner,
    Press,
)
from drover.sandboxes.limits import sandbox_file_bytes
from drover.sandboxes.locks import COMMANDS, SandboxBusyError
from drover.sandboxes.protocol import (
    Command,
    Handle,
    HeldButtonsError,
    Picture,
    SandboxGoneError,
    SandboxProvider,
    SecretPayload,
    Spec,
)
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
        self._created: set[UUID] = set()

    def _scope(self) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(self._space, self._user))

    async def status(self, bot_id: UUID) -> dict[str, object]:
        async with self._scope().begin() as work:
            bot, owner = await _bot_and_owner(work, bot_id)
            live = await _live(work, owner["id"])
            newest = await work.connection.fetchrow(
                "SELECT * FROM sandboxes WHERE owner_bot_id=$1 ORDER BY id DESC LIMIT 1",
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
                "hold": None,
                "pauseKeepsProcesses": (
                    self._provider.capabilities.pause_keeps_processes if self._provider else True
                ),
                "pausedByPersonAt": live["paused_by_person_at"] if live else None,
            }

    async def pause(self, bot_id: UUID) -> dict[str, object]:
        row, handle = await self._existing(bot_id)
        if row is None or handle is None:
            return await self.status(bot_id)
        async with sandbox_operation(self._pool, self._space, row["id"]):
            await self._admit_power(bot_id, row["id"])
            await self._let_go_first(row["id"], _NOT_PAUSED)
            await self._call(self._provider_required().pause(handle))
            await self._finish_power(row["id"], "paused", "sandbox.paused", paused=True)
        return await self.status(bot_id)

    async def resume(self, bot_id: UUID) -> dict[str, object]:
        row, handle = await self._existing(bot_id)
        if row is None or handle is None:
            return await self.status(bot_id)
        idle = await self._idle(bot_id)
        async with sandbox_operation(self._pool, self._space, row["id"]):
            await self._admit_power(bot_id, row["id"])
            resumed = await self._call(self._provider_required().resume(handle, idle))
            await self._replace_handle(row, resumed, "running", "sandbox.resumed")
            if row["state"] != "running" or resumed.was_paused:
                # What a pause kept held is let go of before the gate is given back.
                await self._holds.release_each(self._space, row["id"])
        return await self.status(bot_id)

    async def restart(self, bot_id: UUID) -> dict[str, object]:
        row, handle = await self._existing(bot_id)
        if row is None or handle is None:
            return await self.status(bot_id)
        idle = await self._idle(bot_id)
        async with sandbox_operation(self._pool, self._space, row["id"]):
            await self._admit_power(bot_id, row["id"])
            await self._let_go_first(row["id"], _NOT_RESTARTED)
            restarted = await self._call(self._provider_required().restart(handle, idle))
            await self._replace_handle(row, restarted, "running", "sandbox.restarted")
        return await self.status(bot_id)

    async def rebuild(self, bot_id: UUID) -> dict[str, object]:
        await self.turn_off(bot_id, action="sandbox.rebuilt")
        await self._acquire(bot_id, create=True)
        return await self.status(bot_id)

    async def turn_off(
        self, bot_id: UUID, *, action: str = "sandbox.turned_off"
    ) -> dict[str, object]:
        row, handle = await self._existing(bot_id)
        if row is None or handle is None:
            return await self.status(bot_id)
        async with sandbox_operation(self._pool, self._space, row["id"]):
            await self._admit_power(bot_id, row["id"])
            # Destroying the display is what resets it: let go as far as possible, refuse nothing.
            await self._holds.release_each(self._space, row["id"])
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
                await work.commit()
        return await self.status(bot_id)

    async def screen(self, bot_id: UUID, *, wake: bool) -> Picture:
        row, handle = await self._acquire(bot_id, create=False)
        if row is None or handle is None:
            raise SandboxRefusal(
                409, "This bot has no sandbox yet. Run a command in the terminal to start one."
            )
        if not self._provider_required().capabilities.desktop:
            raise SandboxRefusal(409, "This server's sandbox provider does not offer a screen.")
        async with sandbox_operation(self._pool, self._space, row["id"]):
            if self._of_a_run:
                await self._let_go_for_bot(row["id"])
            if row["state"] == "paused":
                if not wake:
                    raise SandboxRefusal(409, "The sandbox is paused.")
                handle = await self._call(
                    self._provider_required().resume(handle, await self._idle(bot_id))
                )
                await self._replace_handle(row, handle, "running", None)
            if self._of_a_run:
                handle = replace(handle, for_bot=True)
            picture = await self._call(self._provider_required().screen(handle))
            _validate_picture(picture, maximum=min(_MAX_PICTURE, sandbox_file_bytes(self._policy)))
            await self._used(row["id"])
        return picture

    async def _held_screen(self, call: UUID) -> tuple[UUID, Handle] | None:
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
            return row["id"], await self._handle(work, row)

    @asynccontextmanager
    async def handback(self, call: UUID) -> AsyncIterator[None]:
        """Hold the same cross-process gate as desktop input until the decision commits."""
        screen = await self._held_screen(call)
        if screen is None:
            yield
            return
        async with sandbox_operation(self._pool, self._space, screen[0]):
            current = await self._held_screen(call)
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
            # The outermost subtree owner is shared by every subtree bot below it.
            # A handback through any of them invalidates queued input on this screen.
            pending = await work.connection.fetch(
                """SELECT c.id FROM tool_calls c JOIN runs r ON r.id=c.run_id
                   JOIN bots b ON b.id=r.bot_id
                   WHERE c.status='pending_approval' AND c.tool_name=ANY($2::text[])
                     AND (b.id=$1 OR ($3 AND b.sandbox_policy='subtree' AND EXISTS (
                        SELECT 1 FROM bot_ancestors path
                        WHERE path.descendant_bot_id=b.id AND path.ancestor_bot_id=$1)))
                   ORDER BY c.id""",
                owner["id"],
                list(HANDOVERS),
                owner["sandbox_policy"] == "subtree",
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
            if row["state"] == "paused":
                handle = await self._call(
                    self._provider_required().resume(handle, await self._idle(bot_id))
                )
                await self._replace_handle(row, handle, "running", None)
            await self._call(self._provider_required().input(replace(handle, for_bot=True), action))
            await self._audit_action(row["id"], "sandbox.input", {"input": body.kind})
            await self._used(row["id"])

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
            if not await self._is_free(handle, button):
                raise HoldRefusal(TAKEN)
            holds.lifted(self._space, sandbox, button)
            holds.admit(self._space, sandbox, button, owner)
        woken = row["state"] == "paused"
        if woken:
            handle = await self._call(
                self._provider_required().resume(handle, await self._idle(bot_id))
            )
            await self._replace_handle(row, handle, "running", None)
        await holds.release_due(self._space, sandbox, refuse=not lift)
        if woken:
            # Waking waited on the provider, so the person's role is read once more before
            # anything is sent. An input that woke nothing was checked a moment ago, and a
            # second read would only cost every move a transaction.
            after = await self._still_allowed(bot_id, sandbox)
            if after.sandbox != sandbox or after.pending != before.pending:
                raise SandboxRefusal(409, _CHANGED)
        provider = self._provider_required()

        async def send(sent: Mapping[str, object]) -> None:
            await self._call(provider.input(handle, sent))
            await self._audit_action(sandbox, "sandbox.input", {"input": kind})
            await self._used(sandbox)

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
        else:
            await send(action)
            if lift:
                holds.lifted(self._space, sandbox, button)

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

    async def _is_free(self, handle: Handle, button: str) -> bool:
        """Whether the sandbox itself records no press of the button. A provider that cannot
        say, or does not answer, leaves the button with the session noted as holding it."""
        try:
            await self._call(
                self._provider_required().input(handle, {"kind": "free", "button": button})
            )
        except SandboxRefusal:
            return False
        return True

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
        result = await self.execute(
            bot_id,
            Command("/bin/bash", ("-l", "-c", command), timeout),
        )
        return {
            "exitStatus": None if result.timed_out else result.exit_code,
            "stdout": result.stdout.decode("utf-8", "replace"),
            "stderr": result.stderr.decode("utf-8", "replace"),
            "truncated": result.truncated,
            "timedOut": result.timed_out,
            "newSandbox": result.new_sandbox,
        }

    async def execute(
        self,
        bot_id: UUID,
        request: Command,
        *,
        output_limit: int = _MAX_OUTPUT,
    ) -> RawSandboxResult:
        """Run one already-structured command with bounded raw output."""
        if not 1 <= output_limit <= _MAX_LIMIT:
            raise SandboxRefusal(400, "The sandbox output limit is invalid.")
        row, handle = await self._acquire(bot_id, create=True)
        if row is None or handle is None:
            raise SandboxRefusal(409, "The sandbox could not be made.")
        stdout = bytearray()
        stderr = bytearray()
        truncated = timed_out = False
        exit_code: int | None = None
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
        async with sandbox_operation(self._pool, self._space, row["id"], screen=False):
            # The screen's gate is held only while this looks at what is held and wakes the
            # sandbox, never for the length of the command.
            async with sandbox_lock(self._space, row["id"]):
                if self._of_a_run:
                    await self._let_go_for_bot(row["id"])
                if row["state"] == "paused":
                    handle = await self._call(
                        self._provider_required().resume(handle, await self._idle(bot_id))
                    )
                    await self._replace_handle(row, handle, "running", None)
            sent = replace(handle, for_bot=True) if self._of_a_run else handle
            try:
                async with asyncio.timeout(timeout + 5):
                    async for output in self._provider_required().run(sent, bounded):
                        if output.stream == "stdout":
                            truncated |= _append(stdout, output.data, output_limit)
                        elif output.stream == "stderr":
                            truncated |= _append(stderr, output.data, output_limit)
                        elif output.stream == "exit":
                            exit_code = output.exit_code
                            timed_out = output.timed_out
            except TimeoutError:
                timed_out = True
            except HeldButtonsError as held:
                raise HeldForBot from held
            except Exception as error:
                raise SandboxRefusal(
                    409, "The sandbox provider could not complete the command."
                ) from error
            await self._audit_action(row["id"], "sandbox.command", None)
            await self._used(row["id"])
        token = handle.access_token.encode()
        if token:
            stdout = bytearray(bytes(stdout).replace(token, b"[secret]"))
            stderr = bytearray(bytes(stderr).replace(token, b"[secret]"))
        return RawSandboxResult(
            bytes(stdout),
            bytes(stderr),
            exit_code,
            timed_out,
            truncated,
            row["id"] in self._created,
        )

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
            try:
                await self._call(
                    self._provider_required().secret_input(
                        handle,
                        SecretPayload(value, x, y, bool(arguments["submit"])),
                    )
                )
            except BaseException:
                await self._expire_secret(tool_call_id)
                raise
            async with self._scope().begin() as work:
                current = await work.connection.fetchrow(
                    "SELECT * FROM tool_calls WHERE id=$1 FOR UPDATE", tool_call_id
                )
                if current is None or current["status"] != "claimed":
                    raise SandboxRefusal(409, "This secret request is no longer waiting.")
                await work.connection.execute(
                    """UPDATE tool_calls SET status='completed',result=$2::jsonb,is_error=false,
                    finished_at=now() WHERE id=$1""",
                    tool_call_id,
                    json.dumps({"typed": True}),
                )
                await _append_secret_events(work, current, self._user)
                await _audit(
                    work,
                    self._space,
                    self._user,
                    "sandbox.secret_input",
                    bot_id,
                    {"tool_call_id": str(tool_call_id), "outcome": "typed"},
                    target_kind="bot",
                )
                await work.connection.execute("SELECT pg_notify('drover_runs','')")
                await work.commit()

    async def _expire_secret(self, tool_call_id: UUID) -> None:
        async with self._scope().begin() as work:
            await work.connection.execute(
                """UPDATE tool_calls SET status='completed',result=$2::jsonb,is_error=false,
                finished_at=now() WHERE id=$1 AND status='claimed'""",
                tool_call_id,
                json.dumps({"typed": False, "note": "The value was not confirmed typed."}),
            )
            await work.commit()

    async def _acquire(
        self, bot_id: UUID, *, create: bool
    ) -> tuple[asyncpg.Record | None, Handle | None]:
        provider = self._provider_required()
        async with self._scope().begin() as work:
            bot, owner = await _bot_and_owner(work, bot_id)
            if bot["sandbox_policy"] == "none":
                raise SandboxRefusal(409, "This bot does not have a sandbox.")
            live = await _live(work, owner["id"])
            if live is not None:
                handle = await self._handle(work, live)
                settings = _settings(owner)
            else:
                handle = None
                settings = None
        if live is not None and handle is not None and settings is not None:
            return await self._apply_network(live, handle, settings)
        if not create:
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
            if live is not None:
                ready = (live, await self._handle(work, live), _settings(owner))
            else:
                settings = _settings(owner)
                identifier = uuid4()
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
        return row, made

    async def _apply_network(
        self,
        row: asyncpg.Record,
        handle: Handle,
        settings: Mapping[str, object],
    ) -> tuple[asyncpg.Record, Handle]:
        provider = self._provider_required()
        spec = self._spec(row["id"], row["owner_bot_id"], settings)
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
        if not row["access_secret_id"] or not row["provider_sandbox_id"]:
            raise SandboxRefusal(409, "The sandbox is still starting.")
        token = await self._vault.reveal(work, self._space, row["access_secret_id"], _TOKEN_KIND)
        return Handle(row["provider_sandbox_id"], self._space, row["owner_bot_id"], token)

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
        idle = settings.get("idleTimeoutMinutes")
        idle_minutes = int(idle) if type(idle) is int else 15
        idle_minutes = max(
            1, min(idle_minutes, _limit(self._policy.values["MaxSandboxIdleMinutes"]))
        )
        cpu = settings.get("cpu") if provider.capabilities.cpu_at_create else None
        memory = settings.get("memoryMb") if provider.capabilities.memory_at_create else None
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
        hosts = settings.get("allowedHosts")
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
            idle_minutes * 60,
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
        self, row: asyncpg.Record, handle: Handle, state: str, action: str | None
    ) -> None:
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
                paused_by_person_at=NULL,last_used_at=now() WHERE id=$1""",
                row["id"],
                state,
                handle.provider_id,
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

    async def _used(self, identifier: UUID) -> None:
        async with self._scope().begin() as work:
            await work.connection.execute(
                "UPDATE sandboxes SET last_used_at=now(),paused_by_person_at=NULL WHERE id=$1",
                identifier,
            )
            await work.commit()

    async def _audit_action(
        self, identifier: UUID, action: str, data: dict[str, object] | None
    ) -> None:
        async with self._scope().begin() as work:
            await _audit(work, self._space, self._user, action, identifier, data)
            await work.commit()

    async def _idle(self, bot_id: UUID) -> int:
        async with self._scope().begin() as work:
            _, owner = await _bot_and_owner(work, bot_id)
            settings = _settings(owner)
            minutes = settings.get("idleTimeoutMinutes")
            value = int(minutes) if type(minutes) is int else 15
            return max(1, min(value, _limit(self._policy.values["MaxSandboxIdleMinutes"]))) * 60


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
    space's own scope: never through a bot or the person who pressed, whose role may be gone."""
    scope = TenantScope(pool.raw_pool, TenantContext(space_id=press.space_id))
    async with scope.begin() as work:
        row = await work.connection.fetchrow(
            "SELECT * FROM sandboxes WHERE id=$1", press.sandbox_id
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
    handle = Handle(row["provider_sandbox_id"], press.space_id, row["owner_bot_id"], token)
    expires = row["expires_at"]
    if row["state"] != "running" or expires is None or expires <= datetime.now(UTC):
        # A running row is sent the release at once. Any other (paused, creating, expired,
        # retiring) is asked about at the provider first, which wakes nothing: a press may
        # have woken a sandbox its row still calls paused, and a retiring one may not have
        # been destroyed yet.
        try:
            state = await provider.describe(handle)
        except SandboxGoneError:
            return "gone"
        except Exception as failure:  # noqa: BLE001 - a provider that cannot say is asked again.
            _LOG.info("A held sandbox could not be described: %s", type(failure).__name__)
            return "unreachable"
        if state != "running":
            return "gone" if state == "gone" else "unreachable"
    try:
        # Only a button the sandbox still records as pressed is lifted: see the adapter.
        await provider.input(handle, {"kind": "up", "button": press.button, "recorded": True})
    except SandboxGoneError:
        # The provider no longer has it (a retiring sandbox already destroyed, or one removed
        # under the server): the display went with it, so there is nothing left to let go of.
        return "gone"
    return "released"


async def _bot_and_owner(work: TenantWork, bot_id: UUID) -> tuple[asyncpg.Record, asyncpg.Record]:
    bot = await work.connection.fetchrow(
        """SELECT *,sandbox_settings::text sandbox_settings_text FROM bots
        WHERE id=$1 AND status<>'removed'""",
        bot_id,
    )
    if bot is None:
        raise SandboxRefusal(404, "This bot is not here.")
    owner_id = bot_id
    if bot["sandbox_policy"] == "subtree":
        found = await work.connection.fetchval(
            """SELECT ancestor.id FROM bot_ancestors path
            JOIN bots ancestor ON ancestor.id=path.ancestor_bot_id
            WHERE path.descendant_bot_id=$1 AND ancestor.sandbox_policy='subtree'
            ORDER BY path.distance DESC LIMIT 1""",
            bot_id,
        )
        if found:
            owner_id = found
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
    return await work.connection.fetchrow(
        """SELECT * FROM sandboxes WHERE owner_bot_id=$1
        AND state IN ('creating','running','paused')""",
        owner,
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
        query += " FOR UPDATE OF call,run,root"
    row = await work.connection.fetchrow(
        query,
        tool_call_id,
    )
    if row is None:
        raise SandboxRefusal(404, "This secret request is not here.")
    if (
        row["status"] != status
        or not str(row["tool_name"]).endswith("computer.ask_secret")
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


async def _append_secret_events(work: TenantWork, call: asyncpg.Record, user_id: UUID) -> None:
    root = call["run_id"]
    run = await work.connection.fetchrow("SELECT root_run_id FROM runs WHERE id=$1", call["run_id"])
    if run is None:
        raise RuntimeError("The secret call's run disappeared.")
    root = run["root_run_id"]
    await work.connection.execute(
        """UPDATE runs SET status_reason='awaiting_approval' WHERE id=$1
        AND NOT EXISTS(SELECT 1 FROM tool_calls pending
          WHERE pending.run_id=$1 AND pending.id<>$2 AND pending.status='pending_approval'
          AND (pending.tool_name LIKE '%computer.ask_secret'
               OR pending.tool_name LIKE '%computer.handover'))""",
        call["run_id"],
        call["id"],
    )
    for kind, data in (
        (
            "tool.approved",
            {"toolCallId": str(call["id"]), "decidedByUserId": str(user_id)},
        ),
        (
            "tool.completed",
            {
                "toolCallId": str(call["id"]),
                "status": "completed",
                "isError": False,
                "result": json.dumps({"typed": True}),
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
