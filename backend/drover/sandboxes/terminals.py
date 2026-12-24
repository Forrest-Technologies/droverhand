"""A person's interactive shell in a bot's sandbox. The shell runs only at the provider."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import Policy
from drover.sandboxes.protocol import (
    Handle,
    SandboxFailure,
    SandboxProvider,
    SandboxProviderError,
    TerminalEvent,
    TerminalProvider,
    TerminalRequest,
    TerminalSize,
)
from drover.sandboxes.runtime import SandboxRefusal, SandboxRuntime
from drover.vault import Vault

_REPLAY = 256 * 1024
_QUEUE = 256
_KEEP_EVERY = 60.0
_TOKEN_MARK = b"[secret]"
_NO_TERMINALS = "This server's sandbox provider has no terminals."
_PAUSE_NOTICE = (
    "The sandbox paused because nothing happened in this terminal. Open a terminal to resume it."
)
_MIN_COLUMNS, _MAX_COLUMNS = 20, 500
_MIN_ROWS, _MAX_ROWS = 5, 200


def terminals_of(provider: SandboxProvider | None) -> TerminalProvider | None:
    if provider is None or not provider.capabilities.terminal:
        return None
    if isinstance(provider, TerminalProvider):
        return provider
    return None


def checked_size(columns: int, rows: int) -> TerminalSize:
    if not _MIN_COLUMNS <= columns <= _MAX_COLUMNS or not _MIN_ROWS <= rows <= _MAX_ROWS:
        raise SandboxRefusal(400, "A terminal is 20 to 500 columns and 5 to 200 rows.")
    return TerminalSize(columns, rows)


class TokenScrubber:
    """Removes a secret from a byte stream, including when it is split across two pieces."""

    __slots__ = ("_hold", "_token")

    def __init__(self, token: str) -> None:
        self._token = token.encode()
        self._hold = b""

    def take(self, data: bytes) -> bytes:
        if not self._token:
            return data
        held = self._scrub(self._hold + data)
        keep = _prefix_hold(held, self._token)
        self._hold = held[-keep:] if keep else b""
        return held[:-keep] if keep else held

    def finish(self) -> bytes:
        held = self._scrub(self._hold)
        self._hold = b""
        return held

    def _scrub(self, data: bytes) -> bytes:
        return data.replace(self._token, _TOKEN_MARK) if self._token else data


def _prefix_hold(data: bytes, token: bytes) -> int:
    limit = min(len(data), len(token) - 1)
    for size in range(limit, 0, -1):
        if token.startswith(data[-size:]):
            return size
    return 0


@dataclass
class _Live:
    space_id: UUID
    sandbox_id: UUID
    bot_id: UUID
    terminal_id: str
    handle: Handle
    started_at: datetime
    idle_seconds: int
    scrubber: TokenScrubber
    replay: bytearray = field(default_factory=bytearray)
    listeners: list[asyncio.Queue[TerminalEvent | None]] = field(default_factory=list)
    pump: asyncio.Task[None] | None = None
    last_byte: float = field(default_factory=time.monotonic)
    last_keep: float = 0.0
    exit_code: int | None = None
    closed: bool = False


_LIVE: dict[tuple[UUID, UUID, str], _Live] = {}
_PENDING: dict[tuple[UUID, UUID], int] = {}
_LOCK = asyncio.Lock()


def _held(space_id: UUID, sandbox_id: UUID) -> int:
    live = sum(
        1
        for item in _LIVE.values()
        if item.space_id == space_id and item.sandbox_id == sandbox_id and not item.closed
    )
    return live + _PENDING.get((space_id, sandbox_id), 0)


def _reserve(space_id: UUID, sandbox_id: UUID) -> None:
    key = (space_id, sandbox_id)
    _PENDING[key] = _PENDING.get(key, 0) + 1


def _release(space_id: UUID, sandbox_id: UUID) -> None:
    key = (space_id, sandbox_id)
    left = _PENDING.get(key, 0) - 1
    if left > 0:
        _PENDING[key] = left
    else:
        _PENDING.pop(key, None)


async def _close_stream(stream: AsyncIterator[TerminalEvent] | None) -> None:
    if stream is None:
        return
    close = getattr(stream, "aclose", None)
    if not callable(close):
        return
    try:
        await close()
    except Exception:  # noqa: BLE001 - abandon must not hide the open failure.
        return


async def _close_provider_terminal(
    provider: TerminalProvider, handle: Handle, terminal_id: str
) -> None:
    try:
        await provider.close_terminal(handle, terminal_id)
    except Exception:  # noqa: BLE001 - abandon must not hide the open failure.
        return


async def _abandon_open(
    provider: TerminalProvider,
    handle: Handle,
    stream: AsyncIterator[TerminalEvent] | None,
    terminal_id: str | None,
) -> None:
    if terminal_id:
        await _close_provider_terminal(provider, handle, terminal_id)
    await _close_stream(stream)


class SandboxTerminals:
    def __init__(
        self,
        pool: DatabasePool,
        vault: Vault,
        provider: SandboxProvider | None,
        policy: Policy,
        space_id: UUID,
        user_id: UUID,
    ) -> None:
        self._pool = pool
        self._vault = vault
        self._provider = provider
        self._policy = policy
        self._space = space_id
        self._user = user_id
        self._runtime = SandboxRuntime(pool, vault, provider, policy, space_id, user_id)

    def _terminals(self) -> TerminalProvider:
        found = terminals_of(self._provider)
        if found is None:
            raise SandboxRefusal(409, _NO_TERMINALS)
        return found

    async def open(self, bot_id: UUID, columns: int, rows: int) -> dict[str, str]:
        size = checked_size(columns, rows)
        provider = self._terminals()
        row, handle = await self._runtime.ready_person_sandbox(bot_id, create=True, wake=True)
        limit = self._policy.limit("MaxSandboxTerminalsPerSandbox")
        sandbox_id = row["id"]
        reserved = False
        registered = False
        stream: AsyncIterator[TerminalEvent] | None = None
        started_id: str | None = None
        try:
            async with _LOCK:
                if _held(self._space, sandbox_id) >= limit:
                    raise SandboxRefusal(
                        409,
                        f"This sandbox has {limit} terminals open. Close one to open another.",
                    )
                _reserve(self._space, sandbox_id)
                reserved = True
            stream = provider.open_terminal(handle, TerminalRequest(size))
            try:
                first = await anext(stream)
            except StopAsyncIteration:
                raise SandboxRefusal(409, "The sandbox did not start a terminal.") from None
            except SandboxProviderError as error:
                raise _from_provider(error) from error
            if first.terminal_id:
                started_id = first.terminal_id
            if first.kind != "started" or not first.terminal_id:
                raise SandboxRefusal(409, "The sandbox did not start a terminal.")
            live = _Live(
                space_id=self._space,
                sandbox_id=sandbox_id,
                bot_id=bot_id,
                terminal_id=first.terminal_id,
                handle=handle,
                started_at=datetime.now(UTC),
                idle_seconds=self._runtime.idle_seconds_for(sandbox_id),
                scrubber=TokenScrubber(handle.access_token),
            )
            async with _LOCK:
                _LIVE[(self._space, sandbox_id, live.terminal_id)] = live
                _release(self._space, sandbox_id)
                reserved = False
            live.pump = asyncio.create_task(self._pump(live, stream, provider))
            registered = True
            await self._audit(sandbox_id, "sandbox.terminal_opened", {})
            return {"terminalId": live.terminal_id}
        finally:
            if not registered:
                cleanup = asyncio.create_task(_abandon_open(provider, handle, stream, started_id))
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    await cleanup
                    raise
            if reserved:
                async with _LOCK:
                    _release(self._space, sandbox_id)

    async def listed(self, bot_id: UUID) -> list[dict[str, str]]:
        provider = self._terminals()
        try:
            row, handle = await self._runtime.ready_person_sandbox(bot_id, create=False, wake=False)
        except SandboxRefusal as error:
            if error.status == 409:
                return []
            raise
        if row["state"] != "running":
            return []
        try:
            ids = await provider.list_terminals(handle)
        except SandboxProviderError as error:
            raise _from_provider(error) from error
        known = {
            live.terminal_id: live
            for live in _LIVE.values()
            if live.space_id == self._space and live.sandbox_id == row["id"] and not live.closed
        }
        answer = []
        for terminal_id in ids:
            live = known.get(terminal_id)
            started = live.started_at if live else datetime.now(UTC)
            answer.append({"terminalId": terminal_id, "startedAt": started.isoformat()})
        return answer

    async def close(self, bot_id: UUID, terminal_id: str) -> None:
        provider = self._terminals()
        try:
            row, handle = await self._runtime.ready_person_sandbox(bot_id, create=False, wake=False)
        except SandboxRefusal as error:
            if error.status == 409:
                return
            raise
        live = _LIVE.get((self._space, row["id"], terminal_id))
        started = live.started_at if live else datetime.now(UTC)
        listed = []
        try:
            listed = await provider.list_terminals(handle)
        except SandboxProviderError:
            listed = []
        existed = live is not None or terminal_id in listed
        try:
            await provider.close_terminal(handle, terminal_id)
        except SandboxProviderError as error:
            if error.failure is not SandboxFailure.NOT_FOUND:
                raise _from_provider(error) from error
        if live is not None:
            await self._finish(live, None)
        if existed:
            seconds = max(0, int((datetime.now(UTC) - started).total_seconds()))
            await self._audit(row["id"], "sandbox.terminal_closed", {"seconds": seconds})

    async def attach(
        self, bot_id: UUID, terminal_id: str
    ) -> tuple[asyncpg.Record, Handle, _Live | None]:
        self._terminals()
        row, handle = await self._runtime.ready_person_sandbox(bot_id, create=False, wake=False)
        if row["state"] != "running":
            raise SandboxRefusal(4410, _PAUSE_NOTICE)
        live = _LIVE.get((self._space, row["id"], terminal_id))
        if live is None or live.closed:
            try:
                listed = await self._terminals().list_terminals(handle)
            except SandboxProviderError as error:
                raise _from_provider(error) from error
            if terminal_id not in listed:
                raise SandboxRefusal(4410, "The terminal or the sandbox is gone.")
        return row, handle, live

    async def write(self, live: _Live, data: bytes) -> None:
        if live.closed:
            raise SandboxRefusal(4410, "The terminal or the sandbox is gone.")
        try:
            await self._terminals().write_terminal(live.handle, live.terminal_id, data)
        except SandboxProviderError as error:
            raise _from_provider(error) from error
        await self._touch(live)

    async def resize(self, live: _Live, columns: int, rows: int) -> None:
        size = checked_size(columns, rows)
        if live.closed:
            raise SandboxRefusal(4410, "The terminal or the sandbox is gone.")
        try:
            await self._terminals().resize_terminal(live.handle, live.terminal_id, size)
        except SandboxProviderError as error:
            raise _from_provider(error) from error
        await self._touch(live)

    async def still_allowed(self, bot_id: UUID) -> bool:
        try:
            await self._runtime.status(bot_id)
        except SandboxRefusal:
            return False
        async with TenantScope(
            self._pool.raw_pool, TenantContext(self._space, self._user)
        ).begin() as work:
            role = await work.connection.fetchval(
                "SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2",
                self._space,
                self._user,
            )
        return role in {"owner", "admin"}

    async def subscribe(self, live: _Live) -> AsyncIterator[TerminalEvent]:
        queue: asyncio.Queue[TerminalEvent | None] = asyncio.Queue(_QUEUE)
        if live.closed:
            # Nothing more will be said, so the reader gets what was and no wait.
            queue.put_nowait(None)
        else:
            live.listeners.append(queue)
        replayed = bytes(live.replay)
        if replayed:
            yield TerminalEvent("data", live.terminal_id, replayed)
        yield TerminalEvent("ready", live.terminal_id, data=str(len(replayed)).encode())
        try:
            while True:
                event = await queue.get()
                if event is None:
                    return
                yield event
        finally:
            if queue in live.listeners:
                live.listeners.remove(queue)

    async def _pump(
        self, live: _Live, stream: AsyncIterator[TerminalEvent], provider: TerminalProvider
    ) -> None:
        del provider
        try:
            async for event in stream:
                if event.kind == "data" and event.data:
                    clean = live.scrubber.take(event.data)
                    if clean:
                        self._remember(live, clean)
                        await self._fan(live, TerminalEvent("data", live.terminal_id, clean))
                    live.last_byte = time.monotonic()
                    await self._maybe_keep(live)
                elif event.kind == "exit":
                    rest = live.scrubber.finish()
                    if rest:
                        self._remember(live, rest)
                        await self._fan(live, TerminalEvent("data", live.terminal_id, rest))
                    live.exit_code = event.exit_code if event.exit_code is not None else 0
                    await self._fan(
                        live, TerminalEvent("exit", live.terminal_id, exit_code=live.exit_code)
                    )
                    break
        except (SandboxProviderError, asyncio.CancelledError):
            pass
        finally:
            await self._finish(live, live.exit_code)

    def _remember(self, live: _Live, data: bytes) -> None:
        live.replay.extend(data)
        extra = len(live.replay) - _REPLAY
        if extra > 0:
            del live.replay[:extra]

    async def _fan(self, live: _Live, event: TerminalEvent) -> None:
        stale: list[asyncio.Queue[TerminalEvent | None]] = []
        for queue in list(live.listeners):
            if queue.full():
                stale.append(queue)
                continue
            queue.put_nowait(event)
        for queue in stale:
            if queue in live.listeners:
                live.listeners.remove(queue)
            # The reader is behind by a full queue: its oldest item makes way for the end.
            queue.get_nowait()
            queue.put_nowait(None)
        if any(queue.full() for queue in live.listeners):
            # Output that piled up arrives with no pause: readers get a turn before any is behind.
            await asyncio.sleep(0)

    async def _finish(self, live: _Live, exit_code: int | None) -> None:
        if live.closed:
            return
        live.closed = True
        live.exit_code = exit_code
        rest = live.scrubber.finish()
        if rest:
            self._remember(live, rest)
        for queue in list(live.listeners):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(None)
        live.listeners.clear()
        async with _LOCK:
            _LIVE.pop((live.space_id, live.sandbox_id, live.terminal_id), None)
        if live.pump is not None and live.pump is not asyncio.current_task():
            live.pump.cancel()

    async def _touch(self, live: _Live) -> None:
        live.last_byte = time.monotonic()
        await self._maybe_keep(live)

    async def _maybe_keep(self, live: _Live) -> None:
        now = time.monotonic()
        if now - live.last_byte > live.idle_seconds:
            return
        if now - live.last_keep < _KEEP_EVERY:
            return
        live.last_keep = now
        provider = self._provider
        if provider is None:
            return
        try:
            if provider.capabilities.pauses_on_own:
                await provider.keep_alive(live.handle, live.idle_seconds)
            async with TenantScope(
                self._pool.raw_pool, TenantContext(self._space, self._user)
            ).begin() as work:
                await work.connection.execute(
                    """UPDATE sandboxes SET last_used_at=now(), paused_by_person_at=NULL,
                       expires_at=GREATEST(expires_at, now()+make_interval(secs=>$2)) WHERE id=$1""",
                    live.sandbox_id,
                    live.idle_seconds,
                )
                await work.commit()
        except Exception:  # noqa: BLE001 - a keep that cannot run does not end the shell.
            return

    async def _audit(self, sandbox_id: UUID, action: str, data: dict[str, object]) -> None:
        async with TenantScope(
            self._pool.raw_pool, TenantContext(self._space, self._user)
        ).begin() as work:
            await work.connection.execute(
                """INSERT INTO audit_log
                (id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                VALUES($1,$2,'user',$3,$4,'sandbox',$5,$6)""",
                uuid4(),
                self._space,
                self._user,
                action,
                sandbox_id,
                json.dumps(data),
            )
            await work.commit()


def _from_provider(error: SandboxProviderError) -> SandboxRefusal:
    if error.failure is SandboxFailure.NOT_FOUND:
        return SandboxRefusal(4410, "The terminal or the sandbox is gone.")
    if error.failure is SandboxFailure.NOT_SUPPORTED:
        return SandboxRefusal(409, _NO_TERMINALS)
    if error.failure is SandboxFailure.HANDLE_MISMATCH:
        return SandboxRefusal(404, "Not found.")
    return SandboxRefusal(409, "The sandbox provider could not complete the request.")


def reset_terminals() -> None:
    """Drops in-memory sessions. Tests use this between cases."""
    for live in list(_LIVE.values()):
        live.closed = True
        if live.pump is not None:
            live.pump.cancel()
    _LIVE.clear()
    _PENDING.clear()
