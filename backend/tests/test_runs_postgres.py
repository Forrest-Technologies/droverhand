from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from anyio import CancelScope
from fastapi import FastAPI, Request
from fixed_authentication import FixedAuthentication
from starlette.responses import JSONResponse

from drover.accounts.credentials import Identity
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.runs import UserSignal, feed, publish_run_changed, publish_user_signal, run_routes
from drover.runs.repository import Runs
from drover.runs.signals import RUN_CHANNEL, USER_CHANNEL, Notifications, signal_users


@dataclass(frozen=True, slots=True)
class Seed:
    space_id: UUID
    user_id: UUID
    other_user_id: UUID
    thread_id: UUID
    run_id: UUID
    event_type: str


async def _seed(database: asyncpg.Connection[Any], *, status: str = "completed") -> Seed:
    seed = Seed(uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "run.completed")
    connection_id, bot_id, message_id = uuid4(), uuid4(), uuid4()
    await database.executemany(
        """
        INSERT INTO users (
            id, user_name, normalized_user_name, email, normalized_email, email_confirmed,
            security_stamp, concurrency_stamp, phone_number_confirmed, two_factor_enabled,
            lockout_enabled, access_failed_count)
        VALUES (
            $1, $2::varchar, upper($2::varchar), $3::varchar, upper($3::varchar),
            true, $4, $5, false, false, false, 0)
        """,
        [
            (seed.user_id, "runner", "runner@example.test", uuid4().hex, uuid4().hex),
            (
                seed.other_user_id,
                "other",
                "other@example.test",
                uuid4().hex,
                uuid4().hex,
            ),
        ],
    )
    await database.execute(
        "INSERT INTO spaces (id, kind, name, slug) VALUES ($1, 'shared', 'Runs', $2)",
        seed.space_id,
        f"runs-{seed.space_id.hex}",
    )
    await database.executemany(
        "INSERT INTO memberships (id, space_id, user_id, role) VALUES ($1, $2, $3, $4)",
        [
            (uuid4(), seed.space_id, seed.user_id, "owner"),
            (uuid4(), seed.space_id, seed.other_user_id, "member"),
        ],
    )
    await database.execute(
        """
        INSERT INTO model_connections
            (id, space_id, name, kind, auth_kind, credential_scope, status)
        VALUES ($1, $2, 'Test', 'openai', 'none', 'space', 'ready')
        """,
        connection_id,
        seed.space_id,
    )
    await database.execute(
        """
        INSERT INTO bots
            (id, space_id, name, handle, description_for_bots, instructions,
             model_connection_id, model, sandbox_policy, status, depth)
        VALUES ($1, $2, 'Runner', 'runner', '', '', $3, 'test', 'none', 'active', 0)
        """,
        bot_id,
        seed.space_id,
        connection_id,
    )
    await database.execute(
        """
        INSERT INTO threads
            (id, space_id, audience_user_id, bot_id, owner_user_id, origin)
        VALUES ($1, $2, $3, $4, $3, 'chat')
        """,
        seed.thread_id,
        seed.space_id,
        seed.user_id,
        bot_id,
    )
    await database.execute(
        """
        INSERT INTO messages
            (id, space_id, audience_user_id, thread_id, position, role, author_user_id, parts)
        VALUES ($1, $2, $3, $4, 1, 'user', $3, $5::jsonb)
        """,
        message_id,
        seed.space_id,
        seed.user_id,
        seed.thread_id,
        json.dumps(
            [{"type": "text", "text": "  "}, {"type": "text", "text": "Please run this\nignored"}]
        ),
    )
    await database.execute(
        """
        INSERT INTO runs
            (id, space_id, thread_id, bot_id, principal_user_id, trigger,
             trigger_message_id, root_run_id, depth, status, tainted, attempt,
             last_event_seq, usage, started_at, finished_at)
        VALUES
            ($1, $2, $3, $4, $5, 'message', $6, $1, 0, $7::varchar, false, 1, 1,
             '{"input_tokens":3,"output_tokens":5,"cached_tokens":1,"cost":0.25}',
             now(), CASE WHEN $7::varchar = 'completed' THEN now() END)
        """,
        seed.run_id,
        seed.space_id,
        seed.thread_id,
        bot_id,
        seed.user_id,
        message_id,
        status,
    )
    await database.execute(
        """
        INSERT INTO run_events
            (space_id, root_run_id, seq, run_id, thread_id, audience_user_id, type, data)
        VALUES ($1, $2, 1, $2, $3, $4, $5, '{"ok":true}')
        """,
        seed.space_id,
        seed.run_id,
        seed.thread_id,
        seed.user_id,
        seed.event_type,
    )
    return seed


async def _add_waiting_call(database: asyncpg.Connection[Any], seed: Seed) -> UUID:
    tool_id, call_id = uuid4(), uuid4()
    await database.execute(
        """
        INSERT INTO tools
            (id, space_id, source_kind, name, title, description, definition_hash,
             sensitivity, state, first_seen_at, last_seen_at)
        VALUES
            ($1, $2, 'builtin', 'computer.handover', 'Take over', '', 'test',
             'critical', 'available', now(), now())
        """,
        tool_id,
        seed.space_id,
    )
    await database.execute(
        """
        INSERT INTO tool_calls
            (id, space_id, audience_user_id, run_id, thread_id, tool_id, tool_name,
             arguments, status, is_error, started_at)
        VALUES
            ($1, $2, $3, $4, $5, $6, 'computer.handover', '{"reason":"help"}',
             'pending_approval', false, now())
        """,
        call_id,
        seed.space_id,
        seed.user_id,
        seed.run_id,
        seed.thread_id,
        tool_id,
    )
    await database.execute("UPDATE runs SET waiting_since = now() WHERE id = $1", seed.run_id)
    return call_id


async def _problem_handler(_: Request, problem: Problem) -> JSONResponse:
    return JSONResponse({"title": problem.title}, status_code=problem.status)


def _app(pool: DatabasePool, identity: Identity) -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(Problem, _problem_handler)  # type: ignore[arg-type]
    app.include_router(run_routes(FixedAuthentication(identity, pool), pool))
    return app


async def test_repository_reads_visible_runs_events_and_hides_private_threads(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    runs = Runs(app_pool)

    page = await runs.list_runs(
        seed.space_id,
        seed.user_id,
        True,
        after=None,
        bot_id=None,
        outcome=None,
        started=None,
        waiting_for_me=False,
    )
    summary = await runs.get(seed.space_id, seed.user_id, seed.run_id)
    events, terminal, last_event = await runs.event_page(
        seed.space_id, seed.user_id, seed.run_id, 0
    )

    assert len(page.runs) == 1
    assert page.runs[0].asked == "Please run this"
    assert page.runs[0].waitingForCaller is False
    assert summary is not None
    assert summary.usage.input == 3
    assert summary.usage.cost == pytest.approx(0.25)
    assert [event.seq for event in events] == [1]
    assert events[0].data == '{"ok": true}'
    assert terminal is True
    assert last_event == 1

    hidden = await runs.list_runs(
        seed.space_id,
        seed.other_user_id,
        False,
        after=None,
        bot_id=None,
        outcome=None,
        started=None,
        waiting_for_me=False,
    )
    assert hidden.runs == []
    assert await runs.get(seed.space_id, seed.other_user_id, seed.run_id) is None
    assert not await runs.can_watch(seed.space_id, seed.other_user_id, seed.run_id)


async def test_run_routes_replay_terminal_events_and_honor_last_event_id(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    identity = Identity(seed.user_id, uuid4(), "stamp")
    transport = httpx.ASGITransport(app=_app(app_pool, identity))
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        listed = await client.get(
            f"/api/spaces/{seed.space_id}/runs?outcome=%20COMPLETED%20&started=Message"
        )
        streamed = await client.get(
            f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events?after=999",
            headers={"Last-Event-ID": "0"},
        )
        invalid = await client.get(
            f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events?after=-1"
        )
        huge = await client.get(
            f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events",
            headers={"Last-Event-ID": "9" * 1000},
        )
        duplicate = await client.get(
            f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events",
            headers=[("Last-Event-ID", "0"), ("Last-Event-ID", "1")],
        )

    assert listed.status_code == 200
    assert listed.json()["runs"][0]["id"] == str(seed.run_id)
    assert streamed.status_code == 200
    assert streamed.headers["content-type"].startswith("text/event-stream")
    assert "id: 1\nevent: run.completed\n" in streamed.text
    assert invalid.status_code == 400
    assert huge.status_code == 400
    assert duplicate.status_code == 400


async def test_terminal_replay_stops_at_last_visible_event(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    # A tail gap can remain after retention or when later descendants are private.
    await database.execute("UPDATE runs SET last_event_seq=2 WHERE id=$1", seed.run_id)
    identity = Identity(seed.user_id, uuid4(), "stamp")
    transport = httpx.ASGITransport(app=_app(app_pool, identity))
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        async with asyncio.timeout(3):
            stream = await client.get(f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events")
    assert stream.status_code == 200
    assert stream.text.count("id: ") == 1
    assert "id: 1\nevent: run.completed\n" in stream.text


async def test_waiting_calls_keep_typed_takeover_contract(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database, status="waiting")
    call_id = await _add_waiting_call(database, seed)

    waiting = await Runs(app_pool).waiting(seed.space_id, seed.user_id, True, None)

    identity = Identity(seed.user_id, uuid4(), "stamp")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(app_pool, identity)), base_url="https://test"
    ) as client:
        response = await client.get(f"/api/spaces/{seed.space_id}/runs/waiting")
        assert response.json() == waiting.model_dump(mode="json")
    assert len(waiting.calls) == 1
    assert waiting.calls[0].id == call_id
    assert waiting.calls[0].kind == "takeover"
    assert waiting.calls[0].arguments == '{"reason": "help"}'
    assert waiting.next is None
    await database.execute("UPDATE tool_calls SET arguments='null'::jsonb WHERE id=$1", call_id)
    legacy = await Runs(app_pool).waiting(seed.space_id, seed.user_id, True, None)
    assert legacy.calls[0].arguments == "{}"


async def test_postgres_notifications_are_bounded_wakeups(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    root_run_id, space_id, user_id = uuid4(), uuid4(), uuid4()
    payloads: dict[str, str] = {}
    received = asyncio.Event()

    def notified(
        connection: asyncpg.Connection[Any] | asyncpg.pool.PoolConnectionProxy[Any],
        process_id: int,
        channel: str,
        payload: object,
    ) -> None:
        del connection, process_id
        if not isinstance(payload, str):
            return
        payloads[channel] = payload
        if len(payloads) == 2:
            received.set()

    await database.add_listener(RUN_CHANNEL, notified)
    await database.add_listener(USER_CHANNEL, notified)
    try:
        await publish_run_changed(app_pool, root_run_id)
        await publish_user_signal(
            app_pool,
            space_id,
            user_id,
            UserSignal(kind="run.finished", runId=root_run_id),
        )
        await asyncio.wait_for(received.wait(), 2)
    finally:
        await database.remove_listener(RUN_CHANNEL, notified)
        await database.remove_listener(USER_CHANNEL, notified)

    assert payloads[RUN_CHANNEL] == root_run_id.hex
    signal = json.loads(payloads[USER_CHANNEL])
    assert signal == {
        "spaceId": space_id.hex,
        "userId": user_id.hex,
        "kind": "run.finished",
        "runId": str(root_run_id),
    }


async def test_active_readers_share_one_listener_connection(app_pool: DatabasePool) -> None:
    root_run_id = uuid4()
    notifications = Notifications(app_pool)
    initially_used = app_pool.raw_pool.get_size() - app_pool.raw_pool.get_idle_size()

    async with notifications.run(root_run_id) as first:
        after_first = app_pool.raw_pool.get_size() - app_pool.raw_pool.get_idle_size()
        async with notifications.run(root_run_id) as second:
            after_second = app_pool.raw_pool.get_size() - app_pool.raw_pool.get_idle_size()
            await publish_run_changed(app_pool, root_run_id)
            await asyncio.wait_for(asyncio.gather(first.wait(), second.wait()), 2)

        assert app_pool.raw_pool.get_size() - app_pool.raw_pool.get_idle_size() == after_first

    assert after_first == initially_used + 1
    assert after_second == after_first
    assert app_pool.raw_pool.get_size() - app_pool.raw_pool.get_idle_size() == initially_used


async def test_unknown_user_signal_is_never_published(app_pool: DatabasePool) -> None:
    with pytest.raises(ValueError, match="unknown"):
        await publish_user_signal(
            app_pool,
            uuid4(),
            uuid4(),
            UserSignal(kind="reconnected"),
        )


async def _promote_other_member(database: asyncpg.Connection[Any], seed: Seed) -> None:
    promoted = await database.execute(
        "UPDATE memberships SET role='owner' WHERE space_id=$1 AND user_id=$2",
        seed.space_id,
        seed.other_user_id,
    )
    assert promoted == "UPDATE 1"


async def test_signal_stream_checks_access_after_waiting(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Checked before every write, which is what a stream does once its interval has passed.
    monkeypatch.setattr(feed, "CHECK_SECONDS", 0.0)
    seed = await _seed(database)
    identity = Identity(seed.user_id, uuid4(), "stamp")

    await _promote_other_member(database, seed)

    class Queue(asyncio.Queue[UserSignal]):
        async def get(self) -> UserSignal:
            if self.empty():
                await database.execute(
                    "DELETE FROM memberships WHERE user_id=$1 AND space_id=$2",
                    seed.user_id,
                    seed.space_id,
                )
                return UserSignal(kind="thread.changed", threadId=seed.thread_id)
            return self.get_nowait()

    @asynccontextmanager
    async def signals(self: Notifications, space: UUID, user: UUID) -> AsyncIterator[Queue]:
        assert (space, user) == (seed.space_id, seed.user_id)
        queue = Queue()
        queue.put_nowait(UserSignal(kind="run.finished", runId=seed.run_id))
        yield queue

    monkeypatch.setattr(Notifications, "user", signals)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(app_pool, identity)), base_url="https://test"
    ) as client:
        async with asyncio.timeout(5):
            reply = await client.get(f"/api/spaces/{seed.space_id}/stream")
        assert reply.status_code == 200
        assert reply.headers["content-type"].startswith("text/event-stream")
        assert reply.headers["x-accel-buffering"] == "no"
        assert (
            reply.text
            == f'event: run.finished\ndata: {{"kind":"run.finished","runId":"{seed.run_id}"}}\n\n'
        )


@pytest.mark.parametrize("user_stream", [False, True])
async def test_disconnected_stream_releases_listener(
    app_pool: DatabasePool, user_stream: bool
) -> None:
    notifications = Notifications(app_pool)
    pool = app_pool.raw_pool
    stream = notifications.user(uuid4(), uuid4()) if user_stream else notifications.run(uuid4())
    with CancelScope() as scope:
        async with stream:
            scope.cancel()
            await asyncio.sleep(0)
    assert scope.cancelled_caught
    assert pool.get_size() == pool.get_idle_size()
    async with notifications.run(uuid4()) as wake:
        assert not wake.is_set()
    assert pool.get_size() == pool.get_idle_size()


async def test_a_signal_goes_to_each_person_only_if_the_work_commits(
    app_pool: DatabasePool,
) -> None:
    space, first, second = uuid4(), uuid4(), uuid4()
    undone, kept = (UserSignal(kind="thread.changed", threadId=uuid4()) for _ in range(2))
    scope = TenantScope(app_pool.raw_pool, TenantContext(space, first))
    listeners = Notifications(app_pool)
    async with (
        listeners.user(space, first) as to_first,
        listeners.user(space, second) as to_second,
        asyncio.timeout(5),
    ):
        async with scope.begin() as work:
            await signal_users(work, space, [first, second], undone)
        async with scope.begin() as work:
            await signal_users(work, space, [first, second], kept)
            await work.commit()
        assert await to_first.get() == await to_second.get() == kept
        assert to_first.empty() and to_second.empty()


async def _drop_listener(database: asyncpg.Connection[Any]) -> None:
    """End the server session that listens for run events, as a database restart would."""
    ended = await database.fetch(
        """SELECT pg_terminate_backend(pid) FROM pg_stat_activity
            WHERE datname=current_database() AND query LIKE 'LISTEN %'"""
    )
    assert len(ended) == 1


async def test_a_dropped_listener_is_replaced_and_its_readers_look_again(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    pool = app_pool.raw_pool
    listeners = Notifications(app_pool)
    root, space, user = uuid4(), uuid4(), uuid4()
    checked = asyncio.Event()
    async with (
        listeners.run(root) as wake,
        listeners.sessions_ended(user, checked.set),
        listeners.user(space, user) as signals,
    ):
        await _drop_listener(database)
        # What was announced in between is lost, so readers with a table read it again, and a
        # person's signals, which are not kept, end.
        async with asyncio.timeout(5):
            await wake.wait()
            await checked.wait()
            with pytest.raises(asyncio.QueueShutDown):
                await signals.get()

        wake.clear()
        async with listeners.user(space, user) as fresh, asyncio.timeout(5):
            signal = UserSignal(kind="thread.changed", threadId=uuid4())
            await publish_user_signal(app_pool, space, user, signal)
            assert await fresh.get() == signal
            await publish_run_changed(app_pool, root)
            await wake.wait()
    assert pool.get_size() == pool.get_idle_size()


class _Outage:
    """The pool refuses the first connections asked of it, as it does while a database restarts."""

    def __init__(self, pool: DatabasePool, refusals: int) -> None:
        self._acquire = pool.acquire
        self._refusals = refusals
        self.refused = asyncio.Event()

    def acquire(
        self,
    ) -> AbstractAsyncContextManager[asyncpg.pool.PoolConnectionProxy[asyncpg.Record]]:
        if self._refusals:
            self._refusals -= 1
            if not self._refusals:
                self.refused.set()
            raise OSError("the database is away")
        return self._acquire()


async def test_the_listener_keeps_trying_until_the_database_is_back(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = app_pool.raw_pool
    listeners = Notifications(app_pool)
    root = uuid4()
    async with listeners.run(root) as wake:
        outage = _Outage(app_pool, refusals=3)
        monkeypatch.setattr(app_pool, "acquire", outage.acquire)
        monkeypatch.setattr("drover.runs.signals.RECONNECT_SECONDS", 0.01)
        await _drop_listener(database)
        async with asyncio.timeout(5):
            await wake.wait()
            assert outage.refused.is_set()
            wake.clear()
            await publish_run_changed(app_pool, root)
            await wake.wait()
    assert pool.get_size() == pool.get_idle_size()


async def test_readers_leave_cleanly_while_the_listener_is_down(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = app_pool.raw_pool
    listeners = Notifications(app_pool)
    async with listeners.run(uuid4()):
        with monkeypatch.context() as away:
            outage = _Outage(app_pool, refusals=1)
            away.setattr(app_pool, "acquire", outage.acquire)
            await _drop_listener(database)
            async with asyncio.timeout(5):
                await outage.refused.wait()
            trying = listeners._listening_again
    assert trying is not None and trying.cancelling()
    assert pool.get_size() == pool.get_idle_size()
    async with listeners.user(uuid4(), uuid4()) as signals:
        assert signals.empty()
    assert pool.get_size() == pool.get_idle_size()


async def test_readers_leave_while_a_reconnect_hangs(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = asyncio.Event()

    @asynccontextmanager
    async def hang() -> AsyncIterator[None]:
        asked.set()
        await asyncio.Event().wait()
        yield

    monkeypatch.setattr("drover.runs.signals._ATTEMPT_SECONDS", 0.01, raising=False)
    async with asyncio.timeout(5):
        async with Notifications(app_pool).run(uuid4()):
            monkeypatch.setattr(app_pool, "acquire", hang)
            await _drop_listener(database)
            await asked.wait()
    assert app_pool.raw_pool.get_size() == app_pool.raw_pool.get_idle_size()


async def test_a_connection_lost_as_it_starts_to_listen_is_reported_as_that(
    app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    listeners = Notifications(app_pool)
    listen = asyncpg.Connection.add_listener

    async def lose(
        connection: asyncpg.Connection[asyncpg.Record], channel: str, callback: Any
    ) -> None:
        # Lose the session after the first LISTEN, while the other channels still need it.
        # Terminating it from a second session races the driver's next query with shutdown.
        await listen(connection, channel, callback)
        # Only the test login can terminate the session it opened for drover_app.
        await connection.execute("RESET ROLE; SELECT pg_terminate_backend(pg_backend_pid())")

    with monkeypatch.context() as losing:
        losing.setattr(asyncpg.Connection, "add_listener", lose)
        with pytest.raises((asyncpg.AdminShutdownError, asyncpg.ConnectionDoesNotExistError)):
            async with listeners.run(uuid4()):
                raise AssertionError("Nothing listens")
    assert app_pool.raw_pool.get_size() == app_pool.raw_pool.get_idle_size()
    root = uuid4()
    async with listeners.run(root) as wake, asyncio.timeout(5):
        await publish_run_changed(app_pool, root)
        await wake.wait()


async def test_a_signal_stream_ends_when_signals_were_missed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    listening = asyncio.Event()
    user = Notifications.user

    @asynccontextmanager
    async def announced(
        self: Notifications, space: UUID, person: UUID
    ) -> AsyncIterator[asyncio.Queue[UserSignal]]:
        async with user(self, space, person) as queue:
            listening.set()
            yield queue

    monkeypatch.setattr(Notifications, "user", announced)
    seed = await _seed(database)
    app = _app(app_pool, Identity(seed.user_id, uuid4(), "stamp"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        # The transport answers once the stream has ended.
        reading = asyncio.create_task(client.get(f"/api/spaces/{seed.space_id}/stream"))
        async with asyncio.timeout(5):
            await listening.wait()
            await _drop_listener(database)
            reply = await reading
    assert reply.status_code == 200
    assert reply.text == ""


async def test_signal_listener_routes_wire_uuids_only_to_intended_audience(
    app_pool: DatabasePool,
) -> None:
    space, user = uuid4(), uuid4()
    signal = UserSignal(kind="message.changed", threadId=uuid4(), runId=uuid4(), messageId=uuid4())
    listeners = Notifications(app_pool)
    async with (
        listeners.user(space, user) as recipient,
        listeners.user(space, uuid4()) as other_user,
        listeners.user(uuid4(), user) as other_space,
    ):
        await publish_user_signal(app_pool, space, user, signal)
        received = await asyncio.wait_for(recipient.get(), 3)
        assert received == signal
        assert set(received.model_dump()) == {"kind", "threadId", "runId", "messageId"}
        assert other_user.empty() and other_space.empty()
