"""The bounds of the sandbox command lock, as the reference server's SandboxCommandLocks has them."""

from __future__ import annotations

import asyncio
import time
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from cryptography.fernet import Fernet
from test_sandbox_holds_postgres import RecordingProvider, _started
from test_sandboxes_postgres import _app, _client

from drover.accounts.credentials import Tickets
from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.sandboxes import runtime as runtime_module
from drover.sandboxes.locks import COMMANDS, CommandLimits, CommandLocks, SandboxBusyError
from drover.sandboxes.protocol import Command
from drover.sandboxes.runtime import SandboxBusy, SandboxRuntime
from drover.sandboxes.sweeper import SandboxSweeper

_SEED = 0x44524F564552000B
_QUEUE_FULL = "Too many commands are waiting for this sandbox. Try again in a moment."
_STILL_BUSY = "This sandbox is still busy with another command. Try again in a moment."
_SERVER_FULL = "The server is running as many sandbox commands as it allows. Try again in a moment."
_IN_USE = "This sandbox is busy with another command."


def test_the_bounds_are_the_reference_servers() -> None:
    assert CommandLimits() == CommandLimits(24, 8, 16, 30.0)
    assert COMMANDS.limits == CommandLimits()


async def _free(database: asyncpg.Connection[Any], sandbox: UUID) -> bool:
    took = await database.fetchval(
        "SELECT pg_try_advisory_lock(hashtextextended($1::text,$2))", str(sandbox), _SEED
    )
    if took:
        await database.execute(
            "SELECT pg_advisory_unlock(hashtextextended($1::text,$2))", str(sandbox), _SEED
        )
    return bool(took)


async def test_the_lock_is_held_in_the_database_and_given_back(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    locks, space, sandbox = CommandLocks(), uuid4(), uuid4()
    async with locks.hold(app_pool, space, sandbox):
        assert locks.held == 1 and locks.queued(sandbox) == 1
        assert not await _free(database, sandbox)
    assert locks.held == 0 and locks.queued(sandbox) == 0
    assert await _free(database, sandbox)


async def test_a_failure_under_the_lock_gives_it_back(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    locks, space, sandbox = CommandLocks(), uuid4(), uuid4()
    with pytest.raises(OSError, match="synthetic"):
        async with locks.hold(app_pool, space, sandbox):
            raise OSError("synthetic")
    assert locks.held == 0 and locks.queued(sandbox) == 0 and await _free(database, sandbox)


async def test_one_space_at_its_cap_does_not_delay_another(app_pool: DatabasePool) -> None:
    locks = CommandLocks(CommandLimits(max_held=6, max_held_per_space=2, wait_for_turn=20.0))
    greedy, other = uuid4(), uuid4()
    async with AsyncExitStack() as stack:
        for _ in range(2):
            await stack.enter_async_context(locks.hold(app_pool, greedy, uuid4()))
        started = time.monotonic()
        with pytest.raises(SandboxBusyError, match=_SERVER_FULL):
            async with locks.hold(app_pool, greedy, uuid4()):
                pytest.fail("The space was over its cap.")
        async with locks.hold(app_pool, other, uuid4()):
            assert locks.held == 3
        assert time.monotonic() - started < 5
    assert locks.held == 0


async def test_the_server_cap_refuses_at_once(app_pool: DatabasePool) -> None:
    locks = CommandLocks(CommandLimits(max_held=2, max_held_per_space=2, wait_for_turn=20.0))
    async with AsyncExitStack() as stack:
        for _ in range(2):
            await stack.enter_async_context(locks.hold(app_pool, uuid4(), uuid4()))
        started = time.monotonic()
        with pytest.raises(SandboxBusyError, match=_SERVER_FULL):
            async with locks.hold(app_pool, uuid4(), uuid4()):
                pytest.fail("The server was at its cap.")
        assert time.monotonic() - started < 5


async def test_a_full_queue_refuses_at_once_and_a_wait_ends(app_pool: DatabasePool) -> None:
    locks = CommandLocks(CommandLimits(max_queued_per_sandbox=2, wait_for_turn=0.3))
    space, sandbox = uuid4(), uuid4()

    async def wait() -> str:
        try:
            async with locks.hold(app_pool, space, sandbox):
                return "held"
        except SandboxBusyError as busy:
            return str(busy)

    async with locks.hold(app_pool, space, sandbox):
        waiter = asyncio.create_task(wait())
        await asyncio.sleep(0.05)
        assert locks.queued(sandbox) == 2
        started = time.monotonic()
        assert await wait() == _QUEUE_FULL
        assert time.monotonic() - started < 0.2
        # The waiter held no session while it queued, and its wait ended at the bound.
        assert locks.held == 1
        assert await waiter == _STILL_BUSY
        assert 0.25 <= time.monotonic() - started < 5
        assert locks.queued(sandbox) == 1
    assert locks.queued(sandbox) == 0 and locks.held == 0


async def test_a_waiter_cancelled_in_the_queue_frees_its_place(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    locks = CommandLocks(CommandLimits(max_queued_per_sandbox=2, wait_for_turn=20.0))
    space, sandbox = uuid4(), uuid4()

    async def wait() -> None:
        async with locks.hold(app_pool, space, sandbox):
            pytest.fail("The holder never let go.")

    async with locks.hold(app_pool, space, sandbox):
        waiter = asyncio.create_task(wait())
        await asyncio.sleep(0.05)
        assert locks.queued(sandbox) == 2
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert locks.queued(sandbox) == 1 and locks.held == 1
        # The place it had is free: the next one queues instead of being told the queue is full.
        again = asyncio.create_task(wait())
        await asyncio.sleep(0.05)
        assert locks.queued(sandbox) == 2
        again.cancel()
        with pytest.raises(asyncio.CancelledError):
            await again
    assert locks.queued(sandbox) == 0 and locks.held == 0 and await _free(database, sandbox)


async def test_a_holder_cancelled_while_it_waits_for_another_process_gives_all_back(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    locks, space, sandbox = CommandLocks(CommandLimits(wait_for_turn=20.0)), uuid4(), uuid4()
    await database.execute(
        "SELECT pg_advisory_lock(hashtextextended($1::text,$2))", str(sandbox), _SEED
    )

    async def wait() -> None:
        async with locks.hold(app_pool, space, sandbox):
            pytest.fail("Another process held the lock.")

    waiter = asyncio.create_task(wait())
    await asyncio.sleep(0.3)
    assert locks.held == 1
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert locks.held == 0 and locks.queued(sandbox) == 0
    await database.execute(
        "SELECT pg_advisory_unlock(hashtextextended($1::text,$2))", str(sandbox), _SEED
    )
    # Its session did not stay in the lock's queue behind the other process.
    async with asyncio.timeout(5):
        async with locks.hold(app_pool, space, sandbox):
            pass


async def test_a_lock_another_process_keeps_ends_the_wait_with_the_busy_answer(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    locks, space, sandbox = CommandLocks(CommandLimits(wait_for_turn=0.4)), uuid4(), uuid4()
    await database.execute(
        "SELECT pg_advisory_lock(hashtextextended($1::text,$2))", str(sandbox), _SEED
    )
    started = time.monotonic()
    with pytest.raises(SandboxBusyError, match=_STILL_BUSY):
        async with locks.hold(app_pool, space, sandbox):
            pytest.fail("Another process held the lock.")
    assert 0.35 <= time.monotonic() - started < 5
    assert locks.held == 0 and locks.queued(sandbox) == 0
    # The bound was the session's, and went back with it: the next holder's session has none.
    await database.execute(
        "SELECT pg_advisory_unlock(hashtextextended($1::text,$2))", str(sandbox), _SEED
    )
    async with locks.hold(app_pool, space, sandbox):
        sessions = await locks._sessions_of(app_pool)
        async with sessions.acquire() as fresh:
            assert await fresh.fetchval("SHOW lock_timeout") == "0"


async def test_tidying_up_takes_only_an_idle_sandbox(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    locks, space, sandbox = CommandLocks(), uuid4(), uuid4()
    async with locks.hold(app_pool, space, sandbox):
        with pytest.raises(SandboxBusyError, match=_IN_USE):
            async with locks.hold(app_pool, space, sandbox, idle_only=True):
                pytest.fail("The sandbox was in use here.")
    await database.execute(
        "SELECT pg_advisory_lock(hashtextextended($1::text,$2))", str(sandbox), _SEED
    )
    started = time.monotonic()
    with pytest.raises(SandboxBusyError):
        async with locks.hold(app_pool, space, sandbox, idle_only=True):
            pytest.fail("The sandbox was in use in another process.")
    assert time.monotonic() - started < 3
    await database.execute(
        "SELECT pg_advisory_unlock(hashtextextended($1::text,$2))", str(sandbox), _SEED
    )
    async with locks.hold(app_pool, space, sandbox, idle_only=True):
        assert locks.held == 1


async def test_held_locks_and_waiters_take_nothing_from_the_request_pool(
    app_pool: DatabasePool,
) -> None:
    locks, space = CommandLocks(CommandLimits(wait_for_turn=20.0)), uuid4()
    sandboxes = [uuid4() for _ in range(6)]

    async def wait(sandbox: UUID) -> None:
        async with locks.hold(app_pool, space, sandbox):
            pytest.fail("The holder never let go.")

    async with AsyncExitStack() as stack:
        for sandbox in sandboxes:
            await stack.enter_async_context(locks.hold(app_pool, space, sandbox))
        waiters = [asyncio.create_task(wait(sandbox)) for sandbox in sandboxes for _ in range(3)]
        await asyncio.sleep(0.1)
        # Six held and eighteen queued, more than the request pool's four connections, and
        # every one of those four is still free. The waiters opened no session at all.
        raw = app_pool.raw_pool
        assert raw.get_size() - raw.get_idle_size() == 0
        assert (await locks._sessions_of(app_pool)).get_size() == 6
        async with asyncio.timeout(5):
            taken = [await stack.enter_async_context(app_pool.acquire()) for _ in range(4)]
            assert [await one.fetchval("SELECT 1") for one in taken] == [1, 1, 1, 1]
        for waiter in waiters:
            waiter.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)
    assert locks.held == 0


async def test_a_busy_sandbox_answers_a_person_409_and_tells_a_bot_without_taint(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = RecordingProvider()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    monkeypatch.setattr(runtime_module, "COMMANDS", CommandLocks(CommandLimits(wait_for_turn=0.2)))
    await database.execute(
        "SELECT pg_advisory_lock(hashtextextended($1::text,$2))", str(sandbox), _SEED
    )
    before = list(provider.log), list(provider.commands)
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    with pytest.raises(SandboxBusy) as refusal:
        await runtime.execute(bot, Command("/bin/true", (), 5))
    assert refusal.value.status == 409 and str(refusal.value) == _STILL_BUSY
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, vault, provider)
    async with _client(app, tickets, owner) as client:
        answer = await client.post(
            f"/api/spaces/{space}/bots/{bot}/sandbox/input", json={"kind": "click", "x": 1, "y": 2}
        )
    assert answer.status_code == 409 and answer.json()["title"] == _STILL_BUSY
    # Nothing reached the sandbox, and the sweeper left it alone without waiting.
    assert (list(provider.log), list(provider.commands)) == before
    started = time.monotonic()
    assert not await SandboxSweeper(app_pool, app_pool, vault, provider)._one(
        space, sandbox, _later()
    )
    assert time.monotonic() - started < 3 and provider.log == before[0]


def _later() -> datetime:
    return datetime.now(UTC) + timedelta(days=30)
