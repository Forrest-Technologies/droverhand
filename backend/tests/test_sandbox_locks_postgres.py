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
from drover.sandboxes.protocol import Command, Handle, SandboxGoneError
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

    async def wait_for_refusal(expected: str) -> float:
        started = time.monotonic()
        with pytest.raises(SandboxBusyError) as refused:
            async with locks.hold(app_pool, space, sandbox):
                pytest.fail("The holder never let go.")
        assert str(refused.value) == expected
        return time.monotonic() - started

    async with locks.hold(app_pool, space, sandbox):
        waiter = asyncio.create_task(wait_for_refusal(_STILL_BUSY))
        await asyncio.sleep(0)  # Let the waiter enter the queue.
        assert locks.queued(sandbox) == 2
        assert await wait_for_refusal(_QUEUE_FULL) < 0.2
        # The waiter held no session while it queued, and its wait ended at the bound.
        assert locks.held == 1
        assert 0.25 <= await waiter < 5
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


class FailingProvider(RecordingProvider):
    """Fails each power control of one sandbox."""

    failing = ""
    failure: Exception = OSError("synthetic")

    async def pause(self, handle: Handle) -> None:
        if handle.provider_id == self.failing:
            raise self.failure
        await super().pause(handle)

    async def destroy(self, handle: Handle) -> None:
        if handle.provider_id == self.failing:
            raise self.failure
        await super().destroy(handle)


async def test_a_sandbox_that_cannot_be_destroyed_waits_an_hour_and_the_others_go_on(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, caplog: pytest.LogCaptureFixture
) -> None:
    provider = FailingProvider()
    owner, _, space, bot, vault, first = await _started(database, app_pool, provider)
    retire = "UPDATE sandboxes SET state='retiring',retire_after=now(),expires_at=NULL"
    await database.execute(retire)
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    await database.execute(retire)
    # The sweep takes them in the order they were made, so the failing one comes first.
    provider.failing = await database.fetchval(
        "SELECT provider_sandbox_id FROM sandboxes WHERE id=$1", first
    )
    sweeper = SandboxSweeper(app_pool, app_pool, vault, provider)
    assert await sweeper.sweep() == 1
    rows = await database.fetch(
        """SELECT state,access_secret_id IS NOT NULL AS token,
                  retire_after BETWEEN now()+interval '55 minutes' AND now()+interval '65 minutes'
                    AS later
             FROM sandboxes ORDER BY id"""
    )
    assert [tuple(row) for row in rows] == [("retiring", True, True), ("destroyed", False, None)]
    assert str(first) in caplog.text and "OSError" in caplog.text
    assert "synthetic" not in caplog.text
    assert await sweeper.sweep() == 0

    provider.failing = ""
    await database.execute("UPDATE sandboxes SET retire_after=now() WHERE id=$1", first)
    assert await sweeper.sweep() == 1
    assert await database.fetchval("SELECT count(*) FROM sandboxes WHERE state='destroyed'") == 2


async def test_an_idle_sandbox_the_provider_lost_makes_way_for_a_new_one(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = FailingProvider()
    owner, _, space, bot, vault, lost = await _started(database, app_pool, provider)
    provider.failing = await database.fetchval("SELECT provider_sandbox_id FROM sandboxes")
    provider.failure = SandboxGoneError("The sandbox no longer exists.")
    await database.execute("UPDATE sandboxes SET expires_at=now()")
    assert await SandboxSweeper(app_pool, app_pool, vault, provider).sweep() == 1
    row = await database.fetchrow("SELECT state,access_secret_id FROM sandboxes WHERE id=$1", lost)
    assert row is not None and tuple(row) == ("destroyed", None)
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    assert await database.fetchval("SELECT count(*) FROM sandboxes WHERE state='running'") == 1


async def test_a_sandbox_of_another_provider_is_never_named_to_this_one(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, caplog: pytest.LogCaptureFixture
) -> None:
    provider = FailingProvider()
    _, _, _, _, vault, sandbox = await _started(database, app_pool, provider)
    provider.failing = await database.fetchval("SELECT provider_sandbox_id FROM sandboxes")
    provider.failure = SandboxGoneError("The sandbox no longer exists.")
    sweeper = SandboxSweeper(app_pool, app_pool, vault, provider)
    await database.execute("UPDATE sandboxes SET provider='another',expires_at=now()")
    assert await sweeper.sweep() == 0
    assert await database.fetchval("SELECT state FROM sandboxes") == "running"

    provider.failure = AssertionError("The provider was asked about another's sandbox.")
    # Its token is not needed, so one that no longer opens is no obstacle.
    await database.execute("UPDATE secrets SET ciphertext='\\x00' WHERE kind='sandbox_token'")
    await database.execute("UPDATE sandboxes SET state='retiring',retire_after=now()")
    assert await sweeper.sweep() == 1
    row = await database.fetchrow("SELECT state,access_secret_id FROM sandboxes")
    assert row is not None and tuple(row) == ("destroyed", None)
    assert f"Sandbox {sandbox} was made by another" in caplog.text


async def test_a_failed_start_shows_whatever_the_ids_of_older_sandboxes_are(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = FailingProvider()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    await database.execute(
        "UPDATE sandboxes SET state='destroyed',provider_sandbox_id='',access_secret_id=NULL"
    )
    await database.execute(
        """INSERT INTO sandboxes(id,space_id,owner_bot_id,policy,provider,provider_sandbox_id,state)
           SELECT $2,space_id,owner_bot_id,policy,provider,'older','destroyed'
             FROM sandboxes WHERE id=$1""",
        sandbox,
        UUID("ffffffff-ffff-4fff-bfff-ffffffffffff"),
    )
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    assert (await runtime.status(bot))["startFailed"] is True


async def test_a_creation_a_stopped_server_left_behind_is_cleared_after_ten_minutes(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = FailingProvider()
    _, _, _, _, vault, sandbox = await _started(database, app_pool, provider)
    await database.execute(
        """UPDATE sandboxes SET state='creating',provider_sandbox_id='',access_secret_id=NULL,
           expires_at=NULL"""
    )
    sweeper = SandboxSweeper(app_pool, app_pool, vault, provider)
    assert await sweeper.sweep() == 0
    # Its age is in its id, a version 7 UUID: the first 48 bits are milliseconds.
    assert sandbox.version == 7
    old = UUID(int=sandbox.int - ((11 * 60 * 1000) << 80))
    await database.execute("UPDATE sandboxes SET id=$1", old)
    assert await sweeper.sweep() == 1
    assert await database.fetchval("SELECT state FROM sandboxes") == "destroyed"
