"""The run dispatcher: concurrent slots, wakes, claim fencing, lease watching and stopping.

Ported from the reference run engine's tests. Waits are released by the test or bounded by
a deadline that only a failure reaches; nothing passes by sleeping.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from conftest import connect_test_database
from cryptography.fernet import Fernet
from stored_replies import stores_replies
from test_run_stream import Seed, Timers, deltas, events, queue_run, seed_runs, until

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.agents.events import AgentEvent, RunFinished, TextDelta, UsageRecorded
from drover.app import create_app
from drover.data import DatabasePool, TenantWork
from drover.data.pool import API_POOL_SIZE, pool_size, worker_pool_size
from drover.limits import Selection
from drover.providers.failures import ProviderError
from drover.worker import dispatch
from drover.worker import execute as execute_module
from drover.worker import stream as stream_module
from drover.worker.dispatch import Dispatcher, RunSignal
from drover.worker.execute import LeaseWatch, Runner
from drover.worker.feed import MemoryFeed
from drover.worker.host import periodic, supervised
from drover.worker.ledger import (
    Claim,
    Claimed,
    LeaseState,
    claim_next,
    claim_runs,
    notify,
    write_event,
)
from drover.worker.meter import MeteredUsage
from drover.worker.options import RunOptions

DEADLINE = 30


async def settled(condition: Callable[[], Awaitable[bool]]) -> None:
    """Wait for real workers under load: bounded by the caller's DEADLINE, not a count of checks.

    ``until`` allows a fixed number of checks, which a slow runner can use up while several
    runs are still writing well inside the deadline.
    """
    for _ in iter(int, 1):  # until the caller's timeout
        if await condition():
            return
        await asyncio.sleep(0.01)


async def second_pool(
    database: asyncpg.Connection, size: int = 8, command_timeout: float | None = None
) -> asyncpg.Pool:
    """Another process's pool on the same database."""
    name = str(await database.fetchval("SELECT current_database()"))

    async def connect(*args: object, **kwargs: object) -> asyncpg.Connection:
        return await connect_test_database(name, command_timeout=command_timeout)

    async def setup(connection: asyncpg.pool.PoolConnectionProxy) -> None:
        await connection.execute("SET ROLE drover_app")

    return await asyncpg.create_pool(connect=connect, setup=setup, min_size=1, max_size=size)


async def stop(task: asyncio.Task[Any]) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def statuses(database: asyncpg.Connection) -> list[str]:
    return [row["status"] for row in await database.fetch("SELECT status FROM runs ORDER BY id")]


def test_run_options_mirror_the_reference_defaults_and_settings() -> None:
    assert RunOptions() == RunOptions(
        workers=8,
        poll_interval=5.0,
        claim_retry_delay=2.0,
        watch_interval=1.0,
        lease_renew_interval=15.0,
        delta_flush_interval=0.1,
        delta_flush_characters=512,
        summary_wanted_for_days=30,
    )
    assert RunOptions.load({}) == RunOptions()
    loaded = RunOptions.load({"Runs__Workers": "3", "Runs__PollSeconds": "0.5"})
    assert (loaded.workers, loaded.poll_interval) == (3, 0.5)
    assert RunOptions.load({"Runs__Workers": "0"}).workers == 0
    assert RunOptions.load({"Runs__SummaryWantedForDays": "0"}).summary_wanted_for_days == 0
    for bad in (
        {"Runs__Workers": "-1"},
        {"Runs__Workers": "many"},
        {"Runs__PollSeconds": "0"},
        {"Runs__SummaryWantedForDays": "-1"},
    ):
        with pytest.raises(ValueError, match="Runs__|run engine"):
            RunOptions.load(bad)


def test_pool_sizes_cover_the_configured_workers() -> None:
    assert worker_pool_size(8) == 24
    assert pool_size({}, API_POOL_SIZE) == 20
    assert pool_size({}, worker_pool_size(RunOptions().workers)) == 24
    assert pool_size({"Database__MaxPoolSize": "40"}, 10) == 40
    for bad in ("1", "0", "many", "5000"):
        with pytest.raises(ValueError, match="Database__MaxPoolSize"):
            pool_size({"Database__MaxPoolSize": bad}, 10)


async def test_run_signal_collapses_wakes_and_times_out() -> None:
    signal = RunSignal()
    signal.wake()
    signal.wake()
    async with asyncio.timeout(DEADLINE):
        await signal.wait(3600)
    waiting = asyncio.create_task(signal.wait(3600))
    await asyncio.sleep(0)
    assert not waiting.done(), "one wait consumed both wakes"
    signal.wake()
    async with asyncio.timeout(DEADLINE):
        await waiting
    await signal.wait(0.001)


async def test_the_dispatcher_runs_at_most_its_workers_at_once_and_refills_free_slots(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database, 5)
    active: set[UUID] = set()
    peak = 0
    three_running, release = asyncio.Event(), asyncio.Event()

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        nonlocal peak
        active.add(claim.run)
        peak = max(peak, len(active))
        if len(active) == 3:
            three_running.set()
        await release.wait()
        active.discard(claim.run)
        yield TextDelta("Done", None)
        yield RunFinished("completed")

    options = RunOptions(workers=3, poll_interval=3600)
    dispatcher = Dispatcher(app_pool, Runner(app_pool, stores_replies(execute), options=options))
    task = asyncio.create_task(dispatcher.run())
    async with asyncio.timeout(DEADLINE):
        await three_running.wait()
        # Free slots are filled without waiting for the poll: the others stay queued until then.
        assert sorted(await statuses(database)) == ["queued", "queued", *["running"] * 3]
        assert dispatcher.running == 3
        assert await database.fetchval("SELECT count(DISTINCT lease_owner) FROM runs") == 1
        release.set()

        async def all_done() -> bool:
            return await statuses(database) == ["completed"] * 5

        await until(all_done)
    await stop(task)
    assert peak == 3
    assert dispatcher.running == 0


async def test_a_queued_run_wakes_an_idle_dispatcher_through_the_notification(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database, 0)
    ran = asyncio.Event()

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        ran.set()
        yield RunFinished("completed")

    # The poll would find it in an hour, so only the notification can.
    options = RunOptions(poll_interval=3600)
    dispatcher = Dispatcher(app_pool, Runner(app_pool, stores_replies(execute), options=options))
    task = asyncio.create_task(dispatcher.run())
    try:

        async def listening() -> bool:
            return bool(
                await database.fetchval(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                    "AND pid<>pg_backend_pid() AND wait_event='ClientRead' AND query LIKE 'LISTEN%'"
                )
            )

        async with asyncio.timeout(DEADLINE):
            await until(listening)
            await queue_run(database, seed, notify=True)
            await ran.wait()
    finally:
        await stop(task)


async def test_the_poll_finds_a_run_whose_notification_was_lost(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database, 0)
    ran = asyncio.Event()

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        ran.set()
        yield RunFinished("completed")

    options = RunOptions(poll_interval=0.02)
    task = asyncio.create_task(
        Dispatcher(app_pool, Runner(app_pool, stores_replies(execute), options=options)).run()
    )
    try:
        await queue_run(database, seed, notify=False)
        async with asyncio.timeout(DEADLINE):
            await ran.wait()
    finally:
        await stop(task)


async def test_two_workers_on_one_database_never_run_the_same_run(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database, 0)
    other = DatabasePool(await second_pool(database))
    executions: list[tuple[UUID, str]] = []

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        executions.append((claim.run, claim.owner))
        await asyncio.sleep(0)
        yield TextDelta("Mine", None)
        yield RunFinished("completed")

    options = RunOptions(workers=3, poll_interval=0.02)
    first = Dispatcher(app_pool, Runner(app_pool, stores_replies(execute), options=options))
    second = Dispatcher(other, Runner(other, stores_replies(execute), options=options))
    assert first.worker_id != second.worker_id
    tasks = [asyncio.create_task(first.run()), asyncio.create_task(second.run())]
    try:
        runs = [await queue_run(database, seed, notify=True) for _ in range(24)]

        async def all_done() -> bool:
            return await statuses(database) == ["completed"] * 24

        async with asyncio.timeout(DEADLINE):
            await settled(all_done)
    finally:
        for task in tasks:
            await stop(task)
        await other.close()

    assert sorted(run for run, _ in executions) == sorted(runs), "each run executed exactly once"
    assert {owner for _, owner in executions} <= {first.worker_id, second.worker_id}
    assert await database.fetchval("SELECT max(attempt) FROM runs") == 0
    for run in runs:
        found = await events(database, run)
        assert [kind for kind, _ in found] == [
            "run.started",
            "step.started",
            "message.delta",
            "message.completed",
            "run.completed",
        ]
    # sys.claim_runs hands a run to one caller: two claims at once never return the same id.
    more = [await queue_run(database, seed) for _ in range(10)]
    batches = await asyncio.gather(
        *(claim_runs(app_pool, f"worker-{index}", 4) for index in range(4))
    )
    claimed = [item.run for batch in batches for item in batch]
    assert len(claimed) == len(set(claimed)) == 10 and set(claimed) == set(more)


async def test_events_are_gapless_with_several_runs_writing_at_once(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database, 6)
    pieces = [f"chunk {index} {'x' * 300} " for index in range(40)]

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        for piece in pieces:
            await asyncio.sleep(0)
            yield TextDelta(piece, None)
        yield RunFinished("completed")

    runner = Runner(
        app_pool, stores_replies(execute), options=RunOptions(workers=6), sleep=Timers().sleep
    )
    task = asyncio.create_task(Dispatcher(app_pool, runner).run())
    try:

        async def all_done() -> bool:
            return await statuses(database) == ["completed"] * 6

        async with asyncio.timeout(DEADLINE):
            await settled(all_done)
    finally:
        await stop(task)

    for run in seed.runs:
        found = await events(database, run)  # asserts the sequence is gapless
        texts = deltas(found)
        assert len(texts) > 1, "the output was long enough for several chunks"
        assert all(len(text) < 512 + 320 for text in texts), "a chunk is flushed at the size limit"
        assert "".join(texts) == "".join(pieces)
        times = await database.fetch(
            "SELECT created_at FROM run_events WHERE root_run_id=$1 ORDER BY seq", run
        )
        assert times == sorted(times, key=lambda row: row["created_at"])


async def test_a_worker_that_stops_releases_its_run_and_the_next_one_takes_it_over_at_once(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    timers = Timers()
    paused = asyncio.Event()

    async def first(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        yield TextDelta("A ", None)
        yield TextDelta("partial ", None)
        await timers.asked(0.1)
        timers.fire(0.1)

        async def stored() -> bool:
            return bool(
                await database.fetchval(
                    "SELECT count(*)>1 FROM run_events WHERE type='message.delta'"
                )
            )

        await until(stored)
        yield TextDelta("never stored", None)
        paused.set()
        await asyncio.Event().wait()
        yield RunFinished("completed")

    options = RunOptions(poll_interval=3600)
    task = asyncio.create_task(
        Dispatcher(
            app_pool, Runner(app_pool, stores_replies(first), options=options, sleep=timers.sleep)
        ).run()
    )
    async with asyncio.timeout(DEADLINE):
        await paused.wait()
        await stop(task)

    row = await database.fetchrow(
        "SELECT status,attempt,lease_owner IS NOT NULL AS owned,lease_expires_at<now() AS lapsed FROM runs"
    )
    assert row and tuple(row) == ("running", 0, True, True), (
        "left as it is, with its lease released"
    )
    assert deltas(await events(database, seed.runs[0])) == ["A ", "partial "], (
        "the open chunk is not written"
    )

    async def second(claim: Claim) -> AsyncIterator[AgentEvent]:
        assert claim.attempt == 1
        yield TextDelta("Whole.", None)
        yield RunFinished("completed")

    task = asyncio.create_task(
        Dispatcher(
            app_pool,
            Runner(app_pool, stores_replies(second), options=options, sleep=Timers().sleep),
        ).run()
    )
    try:

        async def completed() -> bool:
            return await statuses(database) == ["completed"]

        async with asyncio.timeout(DEADLINE):
            await until(completed)
    finally:
        await stop(task)

    found = await events(database, seed.runs[0])
    assert [kind for kind, _ in found] == [
        "run.started",
        "step.started",
        "message.delta",
        "message.delta",
        "run.started",
        "step.discarded",
        "step.started",
        "message.delta",
        "message.completed",
        "run.completed",
    ]
    assert (
        await database.fetchval("SELECT parts->0->>'text' FROM messages WHERE role='assistant'")
        == "Whole."
    )


async def test_a_failed_claim_is_logged_and_retried_after_the_retry_delay(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await seed_runs(database)
    timers = Timers()
    ran = asyncio.Event()
    calls = 0
    real = claim_runs

    async def flaky(pool: DatabasePool, owner: str, limit: int) -> list[Claimed]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise KeyError("password=synthetic-secret")
        return await real(pool, owner, limit)

    monkeypatch.setattr(dispatch, "claim_runs", flaky)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        ran.set()
        yield RunFinished("completed")

    runner = Runner(app_pool, stores_replies(execute), options=RunOptions(poll_interval=0.02))
    with caplog.at_level(logging.DEBUG):
        task = asyncio.create_task(Dispatcher(app_pool, runner, sleep=timers.sleep).run())
        try:
            async with asyncio.timeout(DEADLINE):
                await timers.asked(2.0)
                assert not ran.is_set()
                timers.fire(2.0)
                await ran.wait()
        finally:
            await stop(task)
    assert "Claiming runs failed (KeyError)" in caplog.text
    assert "synthetic-secret" not in caplog.text


async def test_a_run_that_fails_unexpectedly_fails_at_once_and_does_not_end_the_dispatcher(
    database: asyncpg.Connection, app_pool: DatabasePool, caplog: pytest.LogCaptureFixture
) -> None:
    seed = await seed_runs(database, 2)
    executed: list[UUID] = []
    private = secrets.token_hex(16)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        executed.append(claim.run)
        if claim.run == seed.runs[0]:
            yield TextDelta("Partial", None)
            raise KeyError(private)
        yield RunFinished("completed")

    runner = Runner(
        app_pool, stores_replies(execute), options=RunOptions(workers=1, poll_interval=3600)
    )
    with caplog.at_level(logging.DEBUG):
        task = asyncio.create_task(Dispatcher(app_pool, runner).run())
        try:

            async def both_ended() -> bool:
                return sorted(await statuses(database)) == ["completed", "failed"]

            async with asyncio.timeout(DEADLINE):
                await settled(both_ended)
        finally:
            await stop(task)
    row = await database.fetchrow(
        "SELECT status,status_reason,error,attempt,lease_owner FROM runs WHERE id=$1", seed.runs[0]
    )
    assert row and (row["status"], row["status_reason"]) == ("failed", None)
    assert (row["attempt"], row["lease_owner"]) == (0, None)
    message = "The run failed unexpectedly. The server log has the details."
    assert json.loads(row["error"]) == {"code": "internal", "message": message}
    found = await events(database, seed.runs[0])
    assert [kind for kind, _ in found][-2:] == ["step.discarded", "run.failed"]
    assert found[-1][1]["error"] == {"kind": "internal", "message": message}
    assert sorted(executed) == sorted(seed.runs), "neither run is executed again"
    assert "KeyError" in caplog.text
    assert "in execute" in caplog.text, "the log says where it happened"
    assert private not in caplog.text
    assert private not in json.dumps(found)


async def test_a_run_left_to_its_lease_does_not_end_the_dispatcher(
    database: asyncpg.Connection, app_pool: DatabasePool, caplog: pytest.LogCaptureFixture
) -> None:
    seed = await seed_runs(database)
    executed: list[UUID] = []

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        executed.append(claim.run)
        if claim.run == seed.runs[0]:
            raise asyncpg.InterfaceError("cannot perform operation: connection is closed")
        yield RunFinished("completed")

    runner = Runner(
        app_pool, stores_replies(execute), options=RunOptions(workers=1, poll_interval=0.02)
    )
    with caplog.at_level(logging.DEBUG):
        task = asyncio.create_task(Dispatcher(app_pool, runner).run())
        try:

            async def left() -> bool:
                return "did not handle (InterfaceError)" in caplog.text

            async with asyncio.timeout(DEADLINE):
                await settled(left)
                later = await queue_run(database, seed)

                async def completed() -> bool:
                    status = await database.fetchval("SELECT status FROM runs WHERE id=$1", later)
                    return bool(status == "completed")

                await settled(completed)
            assert not task.done()
        finally:
            await stop(task)
    row = await database.fetchrow(
        "SELECT status,lease_owner,lease_expires_at>now() AS leased FROM runs WHERE id=$1",
        seed.runs[0],
    )
    assert row and row["status"] == "running"
    assert row["lease_owner"] is not None and row["leased"]
    assert executed == [seed.runs[0], later]
    assert [kind for kind, _ in await events(database, seed.runs[0])] == ["run.started"]


async def test_an_unexpected_error_as_a_run_opens_fails_it_at_once(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await seed_runs(database)

    async def broken(*_: object, **__: object) -> int:
        raise TypeError("a bug in this server")

    monkeypatch.setattr(execute_module, "place", broken)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        yield RunFinished("completed")

    assert await Runner(app_pool, stores_replies(execute)).run_one()
    assert await statuses(database) == ["failed"]
    assert [kind for kind, _ in await events(database, seed.runs[0])] == ["run.failed"]


def _wrapped(error: Exception, cause: Exception) -> Exception:
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    "failure",
    [
        asyncpg.ConnectionDoesNotExistError("connection was closed in the middle of operation"),
        asyncpg.InterfaceError("connection is closed"),
        asyncpg.AdminShutdownError("terminating connection"),
        asyncpg.TooManyConnectionsError("too many clients"),
        asyncpg.DeadlockDetectedError("deadlock detected"),
        _wrapped(LookupError(), asyncpg.ConnectionDoesNotExistError("connection was closed")),
        _wrapped(RuntimeError(), asyncpg.ConnectionDoesNotExistError("connection was closed")),
    ],
    ids=lambda failure: type(failure).__name__,
)
async def test_a_database_that_is_away_for_a_moment_leaves_the_run_to_its_lease(
    database: asyncpg.Connection, app_pool: DatabasePool, failure: Exception
) -> None:
    seed = await seed_runs(database)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        raise failure
        yield

    with pytest.raises(type(failure)):
        await Runner(app_pool, stores_replies(execute)).run_one()

    row = await database.fetchrow("SELECT status,lease_owner FROM runs WHERE id=$1", seed.runs[0])
    assert row and row["status"] == "running" and row["lease_owner"] is not None
    assert [kind for kind, _ in await events(database, seed.runs[0])] == ["run.started"]


async def test_a_migration_under_a_running_worker_leaves_the_run_to_its_next_attempt(
    database: asyncpg.Connection,
) -> None:
    seed = await seed_runs(database)
    # One connection, so the statement that ends the run is one it already knows.
    pool = DatabasePool(await second_pool(database, 1))
    migrated = False

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        nonlocal migrated
        del claim
        if not migrated:
            await database.execute("ALTER TABLE runs ADD COLUMN probe integer")
            migrated = True
        yield RunFinished("completed")

    try:
        runner = Runner(pool, stores_replies(execute))
        with pytest.raises(asyncpg.InvalidCachedStatementError):
            await runner.run_one()
        assert await statuses(database) == ["running"]

        await database.execute("UPDATE runs SET lease_expires_at=now()-interval '1 second'")
        assert await runner.run_one()
    finally:
        await pool.close()
    assert await statuses(database) == ["completed"]
    assert await database.fetchval("SELECT attempt FROM runs WHERE id=$1", seed.runs[0]) == 1


async def test_a_database_too_slow_to_end_a_run_leaves_it_to_its_lease(
    database: asyncpg.Connection,
) -> None:
    seed = await seed_runs(database)
    pool = DatabasePool(await second_pool(database, command_timeout=5))
    held = database.transaction()
    letting_go: list[asyncio.Task[None]] = []

    async def let_go() -> None:
        """Give the row up once the statement that waited for it has timed out, so that whatever
        the runner writes next is not held back."""
        for waiting in (True, False):

            async def seen(expected: bool = waiting) -> bool:
                found = await database.fetchval(
                    """SELECT EXISTS(SELECT 1 FROM pg_locks
                       WHERE NOT granted AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))"""
                )
                return bool(found == expected)

            await settled(seen)
        await held.rollback()

    async def said(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        yield TextDelta("Paid for.", None)
        yield RunFinished("completed")

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        async for event in stores_replies(said)(claim):
            if isinstance(event, RunFinished):
                # The reply is stored. Whatever ends the run waits for this row.
                await held.start()
                await database.execute("SELECT 1 FROM runs WHERE id=$1 FOR UPDATE", claim.run)
                letting_go.append(asyncio.create_task(let_go()))
            yield event

    try:
        with pytest.raises(TimeoutError):
            await Runner(pool, execute).run_one()
        async with asyncio.timeout(DEADLINE):
            await asyncio.gather(*letting_go)
    finally:
        await pool.close()
    row = await database.fetchrow("SELECT status,error FROM runs WHERE id=$1", seed.runs[0])
    assert row and (row["status"], row["error"]) == ("running", None)
    assert [kind for kind, _ in await events(database, seed.runs[0])] == [
        "run.started",
        "step.started",
        "message.delta",
    ]


async def test_a_network_error_of_anything_but_the_database_fails_the_run_at_once(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        raise ConnectionResetError("a tool server went away")
        yield

    assert await Runner(app_pool, stores_replies(execute)).run_one()
    assert await statuses(database) == ["failed"]


async def test_a_statement_given_too_few_values_fails_the_run_at_once(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        async with claim.begin(app_pool) as work:
            await work.connection.fetchval("SELECT $1::int + $2::int", 1)
        yield RunFinished("completed")

    assert await Runner(app_pool, stores_replies(execute)).run_one()
    assert await statuses(database) == ["failed"]


async def test_a_database_error_that_was_dealt_with_does_not_excuse_the_error_after_it(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        try:
            raise asyncpg.ConnectionDoesNotExistError("connection was closed")
        except asyncpg.PostgresConnectionError:
            raise KeyError("a bug in this server") from None
        yield

    assert await Runner(app_pool, stores_replies(execute)).run_one()
    assert await statuses(database) == ["failed"]


@pytest.mark.parametrize("failure", [KeyError("cleanup"), RuntimeError("cleanup")], ids=repr)
async def test_a_worker_that_stops_releases_a_run_whose_cleanup_fails(
    database: asyncpg.Connection, app_pool: DatabasePool, failure: Exception
) -> None:
    seed = await seed_runs(database)
    started = asyncio.Event()

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            raise failure
        yield

    task = asyncio.create_task(Runner(app_pool, stores_replies(execute)).run_one())
    async with asyncio.timeout(DEADLINE):
        await started.wait()
        await stop(task)

    row = await database.fetchrow(
        "SELECT status,lease_expires_at<now() AS released FROM runs WHERE id=$1", seed.runs[0]
    )
    assert row and row["status"] == "running" and row["released"]
    assert [kind for kind, _ in await events(database, seed.runs[0])] == ["run.started"]


@pytest.mark.parametrize("before", [[], ["Fine"]], ids=["first words", "a chunk"])
async def test_text_the_database_refuses_is_dropped_so_the_run_fails_at_once(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    before: list[str],
) -> None:
    seed = await seed_runs(database)

    async def refused(work: TenantWork, claim: Claim, kind: str, data: dict[str, object]) -> None:
        if data["text"] == "Refused":
            await work.connection.fetchval("SELECT 'text'::jsonb")
        await write_event(work, claim, kind, data)

    monkeypatch.setattr(stream_module, "write_event", refused)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        for text in [*before, "Refused"]:
            yield TextDelta(text, None)
        yield RunFinished("completed")

    runner = Runner(app_pool, stores_replies(execute), sleep=Timers().sleep)
    assert await runner.run_one()
    row = await database.fetchrow("SELECT status,error FROM runs WHERE id=$1", seed.runs[0])
    assert row and row["status"] == "failed"
    assert json.loads(row["error"])["code"] == "internal"
    # Refused first words take the step.started of their transaction with them.
    step = ["step.started", "message.delta", "step.discarded"] if before else []
    found = await events(database, seed.runs[0])
    assert [kind for kind, _ in found] == ["run.started", *step, "run.failed"]
    assert deltas(found) == before


async def test_a_providers_words_the_database_cannot_hold_still_fail_the_run(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        raise ProviderError("No \0 model")
        yield

    assert await Runner(app_pool, stores_replies(execute)).run_one()
    row = await database.fetchrow("SELECT status,error FROM runs WHERE id=$1", seed.runs[0])
    assert row and row["status"] == "failed"
    assert json.loads(row["error"])["message"] == "No \ufffd model"


async def test_what_an_ending_that_failed_had_written_is_written_by_the_next_one(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await seed_runs(database)
    failed = False

    async def once(work: TenantWork, claim: Claim, kind: str) -> None:
        nonlocal failed
        if not failed:
            failed = True
            raise KeyError("a bug as the run ends")
        await notify(work, claim, kind)

    monkeypatch.setattr(execute_module, "notify", once)
    call = str(uuid4())

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        yield TextDelta("Said.", None)
        assert claim.calls.store is not None
        await claim.calls.store([{"type": "text", "text": "Said."}])
        yield UsageRecorded(7, 3, 0, 0)
        claim.calls.asked.append({"toolCallId": call})
        yield RunFinished("completed")

    assert await Runner(app_pool, execute, sleep=Timers().sleep).run_one()

    assert failed
    found = await events(database, seed.runs[0])
    assert [kind for kind, _ in found] == [
        "run.started",
        "step.started",
        "message.delta",
        "message.completed",
        "step.started",
        "tool.requested",
        "usage.recorded",
        "step.discarded",
        "run.failed",
    ]
    assert found[5][1] == {"toolCallId": call}
    assert await database.fetchval("SELECT sum(input_tokens) FROM usage_records") == 7


async def test_a_reply_paid_for_through_a_connection_deleted_meanwhile_is_kept(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    tickets = Tickets([Fernet.generate_key()])
    owner = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    called = 0
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets)),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", owner)},
    ) as client:
        connections = f"/api/spaces/{space}/model-connections"
        old, new = [
            (
                await client.post(
                    connections,
                    json={
                        "kind": "openai_compatible",
                        "name": name,
                        "baseUrl": "https://models.example/v1",
                        "defaultModel": "scripted",
                    },
                )
            ).json()["id"]
            for name in ("Old", "New")
        ]
        created = await client.post(
            f"/api/spaces/{space}/bots",
            json={"name": "Worker", "instructions": "Help.", "modelConnectionId": old},
        )
        assert created.status_code == 201, created.text
        bot = created.json()["id"]
        run = await queue_run(database, Seed(space, owner.user_id, UUID(bot), ()))

        async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
            nonlocal called
            del claim
            called += 1
            yield TextDelta("Paid for.", None)
            moved = await client.put(
                f"/api/spaces/{space}/bots/{bot}/definition", json={"modelConnectionId": new}
            )
            assert moved.status_code == 200, moved.text
            deleted = await client.delete(f"{connections}/{old}")
            assert deleted.status_code == 204, deleted.text
            yield MeteredUsage(7, 3, 0, 0, Selection.create(UUID(old), "scripted", {}))
            yield RunFinished("completed")

        assert await Runner(app_pool, stores_replies(execute), sleep=Timers().sleep).run_one()

    row = await database.fetchrow("SELECT status,error FROM runs WHERE id=$1", run)
    assert row and (row["status"], row["error"]) == ("completed", None)
    assert called == 1
    used = await database.fetch("SELECT model_connection_id,model,input_tokens FROM usage_records")
    assert [tuple(record) for record in used] == [(None, "scripted", 7)]


@pytest.mark.parametrize("count", [2**63, 10**30], ids=["int64", "huge"])
async def test_a_token_count_no_column_holds_is_recorded_as_the_most_one_can_be(
    database: asyncpg.Connection, app_pool: DatabasePool, count: int
) -> None:
    seed = await seed_runs(database)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        yield TextDelta("Counted.", None)
        for _ in range(2):
            yield UsageRecorded(count, count, count, count)
        yield RunFinished("completed")

    assert await Runner(app_pool, stores_replies(execute), sleep=Timers().sleep).run_one()

    row = await database.fetchrow("SELECT status,usage FROM runs WHERE id=$1", seed.runs[0])
    assert row and row["status"] == "completed"
    most = 2**53 - 1
    used = await database.fetch(
        "SELECT input_tokens,output_tokens,cached_tokens FROM usage_records"
    )
    assert [tuple(record) for record in used] == [(most, most, most)] * 2
    assert json.loads(row["usage"])["input_tokens"] == 2 * most


@pytest.mark.parametrize("owed", ["usage", "call", "announcement"])
async def test_a_failure_that_cannot_be_written_with_what_is_owed_is_written_without_it(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    caplog: pytest.LogCaptureFixture,
    owed: str,
) -> None:
    seed = await seed_runs(database)
    model = await database.fetchval("SELECT model_connection_id FROM bots")
    called = 0

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        nonlocal called
        called += 1
        yield TextDelta("Paid", None)
        yield TextDelta(" for.", None)
        match owed:
            case "usage":
                # The column takes 200 characters.
                yield MeteredUsage(7, 3, 0, 0, Selection.create(model, "m" * 201, {}))
            case "call":
                claim.calls.asked.append({"toolCallId": str(uuid4()), "arguments": float("nan")})
            case _:
                claim.calls.announce = ("message.completed", {"message": float("nan")})
        yield RunFinished("completed")

    assert await Runner(app_pool, execute, sleep=Timers().sleep).run_one()

    row = await database.fetchrow(
        "SELECT status,error,lease_owner FROM runs WHERE id=$1", seed.runs[0]
    )
    assert row and (row["status"], row["lease_owner"]) == ("failed", None)
    assert json.loads(row["error"])["code"] == "internal"
    assert called == 1
    assert [kind for kind, _ in await events(database, seed.runs[0])] == [
        "run.started",
        "step.started",
        "message.delta",
        "step.discarded",
        "run.failed",
    ]
    assert await database.fetchval("SELECT count(*) FROM usage_records") == 0
    assert "could not be written with what it owed" in caplog.text


async def test_a_database_that_goes_away_as_a_failure_is_written_leaves_the_run_to_its_lease(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed_runs(database)
    failures: list[Exception] = [
        KeyError("a bug as the run ends"),
        asyncpg.ConnectionDoesNotExistError("connection was closed"),
    ]

    async def failing(work: TenantWork, claim: Claim, kind: str) -> None:
        raise failures.pop(0)

    monkeypatch.setattr(execute_module, "notify", failing)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        yield RunFinished("completed")

    with pytest.raises(asyncpg.ConnectionDoesNotExistError):
        await Runner(app_pool, stores_replies(execute)).run_one()
    assert not failures
    assert await statuses(database) == ["running"]


async def test_a_statement_the_database_refuses_fails_the_run_at_once(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database)

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        async with claim.begin(app_pool) as work:
            await work.connection.fetchval("SELECT missing FROM runs")
        yield RunFinished("completed")

    assert await Runner(app_pool, stores_replies(execute)).run_one()
    assert await statuses(database) == ["failed"]


async def test_a_run_that_ends_while_its_lease_is_read_is_still_followed_up(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed_runs(database)
    claim = await claim_next(app_pool)
    assert claim
    looked = asyncio.Event()
    followed: list[UUID] = []
    read = LeaseWatch.read

    async def late(watch: LeaseWatch) -> LeaseState:
        looked.set()

        async def completed() -> bool:
            return await statuses(database) == ["completed"]

        await settled(completed)
        return await read(watch)

    monkeypatch.setattr(LeaseWatch, "read", late)

    async def reply(claim: Claim) -> AsyncIterator[AgentEvent]:
        del claim
        await looked.wait()
        yield TextDelta("Done.", None)
        yield RunFinished("completed")

    async def follow(claim: Claim) -> None:
        followed.append(claim.run)

    async def at_once(_: float) -> None:
        await asyncio.sleep(0)

    runner = Runner(app_pool, stores_replies(reply), after_complete=follow, sleep=at_once)
    # The commit is seen before the run's own task has gone on from it.
    finish = runner._finish

    async def slowly(*args: Any, **kwargs: Any) -> None:
        await finish(*args, **kwargs)
        await asyncio.sleep(0.05)

    monkeypatch.setattr(runner, "_finish", slowly)
    async with asyncio.timeout(DEADLINE):
        await runner.run_claimed(claim)
    assert followed == [claim.run]


async def test_the_lease_is_read_every_tick_without_a_row_lock_and_renewed_every_fifteen_seconds(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database)
    claim = await claim_next(app_pool)
    assert claim
    clock = [100.0]
    watch = LeaseWatch(app_pool, claim, RunOptions(), lambda: clock[0])

    async def expiry() -> datetime:
        found = await database.fetchval("SELECT lease_expires_at FROM runs")
        assert isinstance(found, datetime)
        return found

    claimed_until = await expiry()
    for moment in (101.0, 107.0, 114.9):
        clock[0] = moment
        # Another transaction holds the row: a read that took a row lock would wait for it.
        async with database.transaction(), asyncio.timeout(DEADLINE):
            await database.execute("SELECT 1 FROM runs FOR UPDATE")
            assert await watch.read() == LeaseState(True, False)
    assert await expiry() == claimed_until, "no renewal before the renew interval"

    clock[0] = 115.0
    assert await watch.read() == LeaseState(True, False)
    renewed_until = await expiry()
    assert renewed_until > claimed_until
    assert await database.fetchval(
        "SELECT lease_expires_at-now() BETWEEN interval '44 seconds' AND interval '45 seconds' FROM runs"
    )

    clock[0] = 129.9
    assert await watch.read() == LeaseState(True, False)
    assert await expiry() == renewed_until, "the interval is counted from the last renewal"

    await database.execute("UPDATE runs SET cancel_requested_at=now()")
    assert await watch.read() == LeaseState(True, True)

    clock[0] = 131.0
    await database.execute("UPDATE runs SET lease_owner='another-worker',attempt=attempt+1")
    taken_until = await expiry()
    assert not (await watch.read()).held
    assert await expiry() == taken_until, "a renewal never touches another worker's lease"


async def test_a_child_is_held_while_its_root_is_and_keeps_its_own_expiry_fresh(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    root = await claim_next(app_pool)
    assert root
    child_run = await queue_run(database, seed)
    thread = await database.fetchval("SELECT thread_id FROM runs WHERE id=$1", child_run)
    await database.execute(
        """UPDATE runs SET status='running',parent_run_id=$2,root_run_id=$2,depth=1,attempt=$3,
           lease_owner=$4,lease_expires_at=now()+interval '5 seconds' WHERE id=$1""",
        child_run,
        root.run,
        root.attempt,
        root.owner,
    )
    child = replace(root, run=child_run, thread=thread, root=root.run)

    assert await child.read_lease(app_pool, renew=False) == LeaseState(True, False)
    assert await child.read_lease(app_pool, renew=True) == LeaseState(True, False)
    assert await database.fetchval(
        "SELECT lease_expires_at-now()>interval '40 seconds' FROM runs WHERE id=$1", child_run
    )
    await database.execute("UPDATE runs SET cancel_requested_at=now() WHERE id=$1", child_run)
    assert await child.read_lease(app_pool, renew=False) == LeaseState(True, True)
    await database.execute("UPDATE runs SET cancel_requested_at=now() WHERE id=$1", root.run)
    assert not (await child.read_lease(app_pool, renew=False)).held
    assert not (await child.read_lease(app_pool, renew=True)).held


async def test_a_lease_that_cannot_be_read_is_kept_until_it_would_have_lapsed(
    database: asyncpg.Connection, app_pool: DatabasePool, caplog: pytest.LogCaptureFixture
) -> None:
    await seed_runs(database)
    claim = await claim_next(app_pool)
    assert claim

    class Unreachable(DatabasePool):
        @property
        def raw_pool(self) -> asyncpg.Pool[asyncpg.Record]:
            raise OSError("postgresql://drover_app:synthetic-secret@db")

    clock = [0.0]
    watch = LeaseWatch(Unreachable(app_pool.raw_pool), claim, RunOptions(), lambda: clock[0])
    with caplog.at_level(logging.DEBUG):
        for moment in (1.0, 20.0, 44.9):
            clock[0] = moment
            assert await watch.read() == LeaseState(True, False)
        clock[0] = 45.0
        assert await watch.read() == LeaseState(False, False)
    assert "Could not read the lease" in caplog.text and "OSError" in caplog.text
    assert "synthetic-secret" not in caplog.text


async def test_a_run_that_ends_while_its_lease_waits_to_be_read_was_not_lost(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed_runs(database)
    claim = await claim_next(app_pool)
    assert claim
    timers, options = Timers(), RunOptions()
    working, finish, reading = asyncio.Event(), asyncio.Event(), asyncio.Event()
    read = LeaseWatch.read

    async def watched(watch: LeaseWatch) -> LeaseState:
        reading.set()
        return await read(watch)

    monkeypatch.setattr(LeaseWatch, "read", watched)

    async def execute(_: Claim) -> AsyncIterator[AgentEvent]:
        working.set()
        await finish.wait()
        yield RunFinished("completed")

    followed: list[UUID] = []

    async def follow(done: Claim) -> None:
        followed.append(done.run)

    async def ending() -> bool:
        return bool(
            await database.fetchval(
                """SELECT count(*) FROM pg_locks
                    WHERE NOT granted AND transactionid=pg_current_xact_id()::xid"""
            )
        )

    runner = Runner(
        app_pool,
        stores_replies(execute),
        options=options,
        sleep=timers.sleep,
        after_complete=follow,
    )
    task = asyncio.create_task(runner.run_claimed(claim))
    async with asyncio.timeout(DEADLINE):
        await working.wait()
        await timers.asked(options.watch_interval)
        async with database.transaction():
            # The run's last write waits here, holding the turn the lease is read in.
            await database.execute("SELECT 1 FROM threads FOR UPDATE")
            finish.set()
            await settled(ending)
            timers.fire(options.watch_interval)
            await reading.wait()
        await task
    assert await statuses(database) == ["completed"]
    assert followed == [claim.run]


async def test_worker_loops_survive_any_failure_and_stop_when_cancelled(
    caplog: pytest.LogCaptureFixture,
) -> None:
    timers = Timers()
    passes = 0

    async def job() -> None:
        nonlocal passes
        passes += 1
        if passes == 1:
            raise KeyError("api-key=synthetic-secret")
        if passes == 2:
            raise asyncpg.PostgresConnectionError("password=synthetic-secret")

    async def third_pass() -> bool:
        timers.fire(30)
        return passes == 3

    with caplog.at_level(logging.DEBUG):
        task = asyncio.create_task(periodic(job, 30, sleep=timers.sleep), name="cleanup")
        async with asyncio.timeout(DEADLINE):
            await until(third_pass)
        await stop(task)
    assert "Worker loop cleanup failed (KeyError)" in caplog.text
    assert "Worker loop cleanup failed (PostgresConnectionError)" in caplog.text
    assert "synthetic-secret" not in caplog.text

    async def cancelled() -> None:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await periodic(cancelled, 30, sleep=timers.sleep)


async def test_a_loop_that_ends_is_started_again(caplog: pytest.LogCaptureFixture) -> None:
    timers = Timers()
    starts = 0
    started_again = asyncio.Event()

    async def loop() -> None:
        nonlocal starts
        starts += 1
        if starts == 1:
            raise KeyError("token=synthetic-secret")
        started_again.set()
        await asyncio.Event().wait()

    async def restarted(wait: Callable[[], Awaitable[object]]) -> None:
        async with asyncio.timeout(DEADLINE):
            await timers.asked(2.0)
            timers.fire(2.0)
            await wait()

    with caplog.at_level(logging.DEBUG):
        task = asyncio.create_task(supervised(loop, sleep=timers.sleep), name="push")
        await restarted(started_again.wait)
        await stop(task)
    assert "Worker loop push ended (KeyError)" in caplog.text
    assert "synthetic-secret" not in caplog.text


async def test_run_wakes_and_job_wakes_share_one_listening_connection(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    wakes = app_pool.job_wakes
    pool = app_pool.raw_pool
    woken = asyncio.Event()
    job = UUID(int=7)

    def pinned() -> int:
        return pool.get_size() - pool.get_idle_size()

    listening = asyncio.create_task(wakes.listen_for_runs(woken.set, sleep=Timers().sleep))
    try:
        async with asyncio.timeout(DEADLINE):
            await woken.wait()  # it looks once as soon as it listens
            woken.clear()
            assert pinned() == 1
            async with wakes.listen(job, remote=True) as waiter:
                assert pinned() == 1, "the job waiter shares the run listener's connection"
                await database.execute("SELECT pg_notify('drover_connector_jobs',$1)", job.hex)
                await waiter.wait()
                assert not woken.is_set()
                await database.execute("SELECT pg_notify('drover_runs','')")
                await woken.wait()
            assert pinned() == 1, "the run listener keeps the connection after the job is done"
            with pytest.raises(RuntimeError):
                await wakes.listen_for_runs(woken.set)
    finally:
        await stop(listening)
    assert pinned() == 0


async def test_the_run_listener_reconnects_after_its_connection_drops(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    wakes = app_pool.job_wakes
    timers = Timers()
    woken = asyncio.Event()
    listening = asyncio.create_task(wakes.listen_for_runs(woken.set, sleep=timers.sleep))
    try:
        async with asyncio.timeout(DEADLINE):
            await woken.wait()
            woken.clear()
            await database.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname=current_database() AND pid<>pg_backend_pid() AND query LIKE 'LISTEN%'"
            )
            await timers.asked(5.0)
            assert not woken.is_set()
            timers.fire(5.0)
            await woken.wait()  # it looks again once it listens again
            woken.clear()
            await database.execute("SELECT pg_notify('drover_runs','')")
            await woken.wait()
    finally:
        await stop(listening)
    assert app_pool.raw_pool.get_size() == app_pool.raw_pool.get_idle_size()


# region What follows an ended run


class _Afterwards:
    """Work after each run that ends when the test lets it: what a slow summary is."""

    def __init__(self) -> None:
        self.begun: list[Claim] = []
        self.ended: list[UUID] = []
        self.cancelled: list[UUID] = []
        self.open = asyncio.Event()

    async def __call__(self, claim: Claim) -> None:
        self.begun.append(claim)
        try:
            await self.open.wait()
        except asyncio.CancelledError:
            self.cancelled.append(claim.run)
            raise
        self.ended.append(claim.run)


async def _says_done(claim: Claim) -> AsyncIterator[AgentEvent]:
    del claim
    yield TextDelta("Done", None)
    yield RunFinished("completed")


def _dispatcher(pool: DatabasePool, after: Any, workers: int) -> Dispatcher:
    options = RunOptions(workers=workers, poll_interval=3600)
    return Dispatcher(
        pool, Runner(pool, stores_replies(_says_done), options=options, after_complete=after)
    )


async def test_an_ended_run_frees_its_slot_before_its_summary_ends(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database, 2)
    after = _Afterwards()
    dispatcher = _dispatcher(app_pool, after, 1)
    task = asyncio.create_task(dispatcher.run())
    try:

        async def both_done() -> bool:
            # The worker has one slot, and the first run's summary is still being written.
            return await statuses(database) == ["completed"] * 2

        async with asyncio.timeout(DEADLINE):
            await settled(both_done)
            assert not after.ended
            after.open.set()

            async def summarized() -> bool:
                return len(after.ended) == 2

            await settled(summarized)
    finally:
        await stop(task)
    assert not after.cancelled


async def test_work_after_runs_does_not_pile_up(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database, 7)
    after = _Afterwards()
    dispatcher = _dispatcher(app_pool, after, 2)
    task = asyncio.create_task(dispatcher.run())
    try:

        async def full() -> bool:
            done = (await statuses(database)).count("completed")
            assert done <= 4 and len(after.begun) <= 2
            return done == 4 and len(after.begun) == 2

        async with asyncio.timeout(DEADLINE):
            # Two runs are followed up, and the two that ended next keep both slots.
            await settled(full)
            assert dispatcher.running == 2
            for _ in range(20):
                await asyncio.sleep(0.01)
                assert await full()
            after.open.set()

            async def summarized() -> bool:
                return len(after.ended) == 7

            await settled(summarized)
    finally:
        await stop(task)
    assert await statuses(database) == ["completed"] * 7


async def test_the_work_after_two_runs_of_one_conversation_keeps_their_order(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    [first] = seed.runs
    after = _Afterwards()
    task = asyncio.create_task(_dispatcher(app_pool, after, 3).run())
    try:

        async def done(count: int) -> bool:
            return (await statuses(database)).count("completed") == count

        async with asyncio.timeout(DEADLINE):
            await settled(lambda: done(1))
            async with database.transaction():
                second = await queue_run(database, seed, notify=True)
                await database.execute(
                    "UPDATE runs SET thread_id=(SELECT thread_id FROM runs WHERE id=$1) WHERE id=$2",
                    first,
                    second,
                )
            await settled(lambda: done(2))
            for _ in range(20):
                await asyncio.sleep(0.01)
                assert [claim.run for claim in after.begun] == [first]
            after.open.set()

            async def summarized() -> bool:
                return len(after.ended) == 2

            await settled(summarized)
    finally:
        await stop(task)
    assert after.ended == [first, second]


async def test_a_worker_that_stops_abandons_the_work_after_an_ended_run(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await seed_runs(database)
    after = _Afterwards()
    task = asyncio.create_task(_dispatcher(app_pool, after, 1).run())

    async def begun() -> bool:
        return bool(after.begun)

    async with asyncio.timeout(DEADLINE):
        await settled(begun)
        await stop(task)
    # It ended with the worker, and the run it followed is as it was: ended and held by nobody.
    assert after.cancelled == [seed.runs[0]] and not after.ended
    row = await database.fetchrow("SELECT status,lease_owner,lease_expires_at,attempt FROM runs")
    assert row and tuple(row) == ("completed", None, None, 0)


async def test_work_after_a_run_that_fails_is_logged_and_changes_nothing(
    database: asyncpg.Connection, app_pool: DatabasePool, caplog: pytest.LogCaptureFixture
) -> None:
    await seed_runs(database, 3)
    called = 0

    async def failing(claim: Claim) -> None:
        nonlocal called
        del claim
        called += 1
        # Neither the memory feed nor the summarizer expects this one.
        raise asyncpg.InterfaceError("words nobody should read: secret")

    dispatcher = _dispatcher(app_pool, failing, 1)
    task = asyncio.create_task(dispatcher.run())
    try:

        async def followed() -> bool:
            return called == 3 and dispatcher.running == 0

        async with asyncio.timeout(DEADLINE):
            await settled(followed)
    finally:
        await stop(task)
    assert await statuses(database) == ["completed"] * 3
    assert caplog.text.count("The work after run") == 3
    assert "InterfaceError" in caplog.text and "secret" not in caplog.text


async def test_memory_is_kept_when_the_summary_beside_it_fails(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await seed_runs(database)
    failed, remembered = asyncio.Event(), asyncio.Event()

    class Memory:
        async def remember(self, claim: Claim) -> None:
            del claim
            await failed.wait()
            await asyncio.sleep(0)
            remembered.set()

    async def failing(claim: Claim) -> None:
        del claim
        failed.set()
        raise asyncpg.InterfaceError("connection is closed")

    runner = Runner(
        app_pool,
        stores_replies(_says_done),
        memory=cast("MemoryFeed", Memory()),
        after_complete=failing,
    )
    assert await runner.run_one()
    assert remembered.is_set(), "nothing after a run outlives the wait for it"


# endregion
