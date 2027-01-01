"""Live run event streams share one read per wake and end when access ends."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
import uvicorn
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fixed_authentication import FixedAuthentication
from test_database_pool import test_dsn
from test_runs_postgres import Seed, _problem_handler, _promote_other_member, _seed

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import SESSIONS_ENDED_CHANNEL, Accounts
from drover.data import DatabasePool
from drover.data.pool import PoolBusyError
from drover.http import Problem, Stopping
from drover.runs import UserSignal, feed, publish_user_signal, repository, routes, run_routes
from drover.runs.repository import Runs
from drover.runs.signals import (
    RUN_CHANNEL,
    USER_CHANNEL,
    Notifications,
    user_signal_payload,
)

type Reads = dict[str, int]


def _app(pool: DatabasePool, auth: Authentication) -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(Problem, _problem_handler)  # type: ignore[arg-type]
    app.include_router(run_routes(auth, pool))
    return app


@asynccontextmanager
async def _served(app: FastAPI) -> AsyncIterator[str]:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(64)
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
    serving = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        server.should_exit = True
        await serving
        listener.close()


class Stream:
    """One client of the event stream, reading frames as they arrive."""

    def __init__(self) -> None:
        self.frames: list[dict[str, str]] = []
        self.comments = 0
        self.arrived = asyncio.Event()
        self.ended = asyncio.Event()

    async def follow(self, client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> None:
        try:
            async with client.stream("GET", url, headers=headers) as reply:
                assert reply.status_code == 200
                fields: dict[str, str] = {}
                async for line in reply.aiter_lines():
                    if line.startswith(":"):
                        self.comments += 1
                    elif line:
                        name, _, value = line.partition(": ")
                        fields[name] = value
                    elif fields:
                        self.frames.append(fields)
                        fields = {}
                        self.arrived.set()
        finally:
            self.ended.set()

    def ids(self) -> list[int]:
        return [int(frame["id"]) for frame in self.frames]

    async def until(self, count: int) -> None:
        while len(self.frames) < count:
            self.arrived.clear()
            await self.arrived.wait()


async def _append(
    database: asyncpg.Connection[Any],
    seed: Seed,
    kind: str = "message.delta",
    *,
    thread_id: UUID | None = None,
    status: str | None = None,
) -> int:
    """Commit one event the way the worker does, and announce it."""
    async with database.transaction():
        seq = await database.fetchval(
            """UPDATE runs SET last_event_seq = last_event_seq + 1,
                      status = COALESCE($2::varchar, status)
                WHERE id = $1 RETURNING last_event_seq""",
            seed.run_id,
            status,
        )
        await database.execute(
            """INSERT INTO run_events
                   (space_id, root_run_id, seq, run_id, thread_id, audience_user_id, type, data)
               SELECT $1, $2, $3, $2, id, audience_user_id, $5, $6::jsonb
                 FROM threads WHERE id = $4""",
            seed.space_id,
            seed.run_id,
            seq,
            thread_id or seed.thread_id,
            kind,
            json.dumps({"n": seq}),
        )
        await database.execute("SELECT pg_notify($1, $2)", RUN_CHANNEL, seed.run_id.hex)
    return int(seq)


def _count_reads(monkeypatch: pytest.MonkeyPatch) -> Reads:
    """Count shared tree reads and a watcher's own reads of the table separately."""
    reads: Reads = {"tree": 0, "own": 0}
    tree_page = Runs.tree_page
    event_page = Runs.event_page

    async def counted_tree(self: Runs, *args: Any) -> Any:
        reads["tree"] += 1
        return await tree_page(self, *args)

    async def counted_event(self: Runs, *args: Any) -> Any:
        reads["own"] += 1
        reads["tree"] -= 1
        return await event_page(self, *args)

    monkeypatch.setattr(Runs, "tree_page", counted_tree)
    monkeypatch.setattr(Runs, "event_page", counted_event)
    return reads


async def _share_with_everyone(database: asyncpg.Connection[Any], seed: Seed) -> None:
    everyone = UUID(int=0)
    await database.execute(
        "UPDATE threads SET audience_user_id = $1 WHERE id = $2", everyone, seed.thread_id
    )
    await database.execute(
        "UPDATE run_events SET audience_user_id = $1 WHERE root_run_id = $2",
        everyone,
        seed.run_id,
    )


async def _private_thread(database: asyncpg.Connection[Any], seed: Seed, audience: UUID) -> UUID:
    thread_id = uuid4()
    await database.execute(
        """INSERT INTO threads (id, space_id, audience_user_id, bot_id, owner_user_id, origin)
           SELECT $1, space_id, $2, bot_id, $2, 'delegation' FROM threads WHERE id = $3""",
        thread_id,
        audience,
        seed.thread_id,
    )
    return thread_id


async def _settle(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110 - plain counters have no event to wait on.
            await asyncio.sleep(0.01)


async def test_watchers_of_one_run_share_one_read_per_wake(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database, status="running")
    await _share_with_everyone(database, seed)
    reads = _count_reads(monkeypatch)
    users = [seed.user_id, seed.other_user_id]
    identities = {user: Identity(user, uuid4(), "stamp") for user in users}

    class PerHeader(FixedAuthentication):
        async def require(self, request: Any) -> Identity:
            return identities[UUID(request.headers["x-user"])]

    app = _app(app_pool, PerHeader(identities[seed.user_id], app_pool))
    url = f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events"
    streams = [Stream() for _ in range(10)]
    async with _served(app) as origin, httpx.AsyncClient(base_url=origin) as client:
        tasks = [
            asyncio.create_task(stream.follow(client, url, {"x-user": str(users[index % 2])}))
            for index, stream in enumerate(streams)
        ]
        try:
            async with asyncio.timeout(10):
                for stream in streams:
                    await stream.until(1)
                # Every watcher has replayed and is live before the counting starts.
                await _settle(lambda: reads["own"] == len(streams))
                await asyncio.sleep(0.2)
                before = dict(reads)
                for expected in (2, 3, 4):
                    assert await _append(database, seed) == expected
                    for stream in streams:
                        await stream.until(expected)
                wakes = reads["tree"] - before["tree"]
                assert reads["own"] == before["own"]
                await _append(database, seed, "run.completed", status="completed")
                await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()

    # One shared read per wake, not one per watcher.
    assert wakes <= 3
    for stream in streams:
        assert stream.ids() == [1, 2, 3, 4, 5]
        assert stream.frames[-1]["event"] == "run.completed"
        assert json.loads(stream.frames[1]["data"]) == {
            "seq": 2,
            "runId": str(seed.run_id),
            "type": "message.delta",
            "data": '{"n": 2}',
            "createdAt": json.loads(stream.frames[1]["data"])["createdAt"],
        }


@pytest.mark.parametrize("reader_first", [True, False])
async def test_a_watcher_never_receives_another_persons_private_event(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    reader_first: bool,
) -> None:
    seed = await _seed(database, status="running")
    await _share_with_everyone(database, seed)
    private = await _private_thread(database, seed, seed.user_id)
    identities = {
        user: Identity(user, uuid4(), "stamp") for user in (seed.user_id, seed.other_user_id)
    }

    class PerHeader(FixedAuthentication):
        async def require(self, request: Any) -> Identity:
            return identities[UUID(request.headers["x-user"])]

    reads = _count_reads(monkeypatch)
    app = _app(app_pool, PerHeader(identities[seed.user_id], app_pool))
    url = f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events"
    owner, other = Stream(), Stream()
    order = [(owner, seed.user_id), (other, seed.other_user_id)]
    if not reader_first:
        order.reverse()
    async with _served(app) as origin, httpx.AsyncClient(base_url=origin) as client:
        tasks = []
        for stream, user in order:
            tasks.append(asyncio.create_task(stream.follow(client, url, {"x-user": str(user)})))
            await stream.until(1)
        await _settle(lambda: reads["own"] == 2)
        async with asyncio.timeout(10):
            await _append(database, seed)
            await _append(database, seed, thread_id=private)
            await _append(database, seed)
            await _append(database, seed, "run.completed", status="completed")
            await asyncio.gather(*tasks)

    assert owner.ids() == [1, 2, 3, 4, 5]
    assert other.ids() == [1, 2, 4, 5]


async def _signed_in(database: asyncpg.Connection[Any], seed: Seed) -> Identity:
    stamp = await database.fetchval("SELECT security_stamp FROM users WHERE id=$1", seed.user_id)
    identity = Identity(seed.user_id, uuid4(), stamp)
    await database.execute(
        """INSERT INTO user_sessions (id, user_id, created_at, last_seen_at)
           VALUES ($1, $2, now(), now())""",
        identity.session_id,
        seed.user_id,
    )
    return identity


async def _open_stream(
    app_pool: DatabasePool, seed: Seed, identity: Identity
) -> tuple[FastAPI, dict[str, str]]:
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, Authentication(Accounts(app_pool), tickets))
    return app, {"Authorization": "Bearer " + tickets.issue("access", identity)}


async def test_signing_out_ends_a_quiet_stream_at_once(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database, status="running")
    identity = await _signed_in(database, seed)
    app, headers = await _open_stream(app_pool, seed, identity)
    url = f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events"
    stream = Stream()
    async with _served(app) as origin, httpx.AsyncClient(base_url=origin) as client:
        following = asyncio.create_task(stream.follow(client, url, headers))
        async with asyncio.timeout(5):
            await stream.until(1)
            await asyncio.sleep(0.2)
            # The reference checks at once when a session of the person ends on its server.
            # Here the announcement reaches every server through the database.
            await Accounts(app_pool).end(identity)
            await following

    assert stream.ids() == [1]
    assert stream.comments == 0


async def test_a_session_ended_elsewhere_ends_the_stream_by_the_next_check(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(feed, "HEARTBEAT_SECONDS", 0.3)
    monkeypatch.setattr(feed, "CHECK_SECONDS", 0.3)
    seed = await _seed(database, status="running")
    identity = await _signed_in(database, seed)
    app, headers = await _open_stream(app_pool, seed, identity)
    url = f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events"
    stream = Stream()
    async with _served(app) as origin, httpx.AsyncClient(base_url=origin) as client:
        following = asyncio.create_task(stream.follow(client, url, headers))
        async with asyncio.timeout(5):
            await stream.until(1)
            # Ended without an announcement, as by a server that shares no listener. The
            # reference finds out at the first write once its check interval has passed.
            await database.execute("DELETE FROM user_sessions WHERE id=$1", identity.session_id)
            await following

    assert stream.ids() == [1]
    assert stream.comments == 0


async def test_removed_membership_ends_the_stream_by_the_next_check(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(feed, "HEARTBEAT_SECONDS", 0.3)
    monkeypatch.setattr(feed, "CHECK_SECONDS", 0.3)
    seed = await _seed(database, status="running")
    await _promote_other_member(database, seed)
    identity = await _signed_in(database, seed)
    app, headers = await _open_stream(app_pool, seed, identity)
    url = f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events"
    stream = Stream()
    async with _served(app) as origin, httpx.AsyncClient(base_url=origin) as client:
        following = asyncio.create_task(stream.follow(client, url, headers))
        async with asyncio.timeout(5):
            await stream.until(1)
            await database.execute(
                "DELETE FROM memberships WHERE user_id=$1 AND space_id=$2",
                seed.user_id,
                seed.space_id,
            )
            await asyncio.sleep(0.5)
            await _append(database, seed)
            await following

    # The reference never checks membership again; here the next check ends the stream.
    assert stream.ids() == [1]


async def test_quiet_stream_sends_comment_heartbeats_and_the_tree_is_released(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(feed, "HEARTBEAT_SECONDS", 0.2)
    seed = await _seed(database, status="running")
    app = _app(app_pool, FixedAuthentication(Identity(seed.user_id, uuid4(), "stamp"), app_pool))
    url = f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events"
    stream = Stream()
    async with _served(app) as origin, httpx.AsyncClient(base_url=origin) as client:
        following = asyncio.create_task(stream.follow(client, url, {"Last-Event-ID": "0"}))
        async with asyncio.timeout(5):
            await stream.until(1)
            await _settle(lambda: stream.comments >= 2)
            # A notification can be lost; the quiet tree still reads the table. The run's end and
            # its last event commit together, as a worker writes them: the reader takes every
            # number up to the run's last as committed, so two commits would let it end between.
            async with database.transaction():
                await database.execute(
                    "UPDATE runs SET status='completed', last_event_seq=2 WHERE id=$1",
                    seed.run_id,
                )
                await database.execute(
                    """INSERT INTO run_events
                       (space_id, root_run_id, seq, run_id, thread_id, audience_user_id, type, data)
                       VALUES ($1, $2, 2, $2, $3, $4, 'run.completed', '{}')""",
                    seed.space_id,
                    seed.run_id,
                    seed.thread_id,
                    seed.user_id,
                )
            await following

    assert stream.ids() == [1, 2]
    assert app_pool.raw_pool.get_size() == app_pool.raw_pool.get_idle_size()


async def test_a_watcher_behind_the_buffer_reads_the_table_itself(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database, status="running")
    runs = Runs(app_pool)
    feeds = feed.RunFeeds(runs, Notifications(app_pool), capacity=2)
    async with feeds.join(seed.space_id, seed.user_id, seed.run_id) as watcher:
        watcher.seen = 0
        events, _, last_event = await runs.event_page(seed.space_id, seed.user_id, seed.run_id, 0)
        watcher.seen = events[-1].seq
        watcher.live(last_event)
        assert watcher.take() == []
        async with asyncio.timeout(5):
            for _ in range(2):
                watcher.signal.clear()
                await _append(database, seed)
                await watcher.signal.wait()
            assert [frame.split(b"\n")[0] for frame in watcher.take() or []] == [
                b"id: 2",
                b"id: 3",
            ]
            # Three more while this watcher reads nothing: the oldest leaves the buffer.
            for _ in range(3):
                watcher.signal.clear()
                await _append(database, seed)
                await watcher.signal.wait()
        assert watcher.take() is None
    assert feeds.trees == 0


async def test_a_cursor_ahead_of_the_run_does_not_move_the_shared_reader(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database, status="running")
    reads = _count_reads(monkeypatch)
    app = _app(app_pool, FixedAuthentication(Identity(seed.user_id, uuid4(), "stamp"), app_pool))
    url = f"/api/spaces/{seed.space_id}/runs/{seed.run_id}/events"
    ahead, behind = Stream(), Stream()
    async with _served(app) as origin, httpx.AsyncClient(base_url=origin) as client:
        tasks = [asyncio.create_task(ahead.follow(client, url, {"Last-Event-ID": "999"}))]
        await _settle(lambda: reads["own"] == 1)
        tasks.append(asyncio.create_task(behind.follow(client, url, {})))
        async with asyncio.timeout(10):
            await behind.until(1)
            await _settle(lambda: reads["own"] == 2)
            await asyncio.sleep(0.2)
            await _append(database, seed)
            await behind.until(2)
            assert reads["own"] == 2
            await _append(database, seed, "run.completed", status="completed")
            await behind.until(3)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    assert behind.ids() == [1, 2, 3]
    assert ahead.ids() == []


async def test_the_last_watcher_leaving_mid_read_lets_the_read_end_its_transaction(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database, status="running")
    tree_page = Runs.tree_page
    entered = asyncio.Event()
    finished: list[bool] = []

    async def slow(self: Runs, space: UUID, user: UUID, root: UUID, after: int) -> Any:
        # A read still in its transaction when the last watcher leaves.
        async with self._scope(space, user).begin() as work:
            entered.set()
            await work.connection.execute("SELECT pg_sleep(0.3)")
            await work.commit()
        finished.append(True)
        return await tree_page(self, space, user, root, after)

    loop = asyncio.get_running_loop()
    reported: list[str] = []
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _, context: reported.append(str(context.get("message"))))
    try:
        runs = Runs(app_pool)
        feeds = feed.RunFeeds(runs, Notifications(app_pool))
        async with feeds.join(seed.space_id, seed.user_id, seed.run_id) as watcher:
            monkeypatch.setattr(Runs, "tree_page", slow)
            watcher.live(1)
            async with asyncio.timeout(5):
                await entered.wait()
        await asyncio.sleep(0.1)
    finally:
        loop.set_exception_handler(previous)

    assert finished == [True]
    assert not [message for message in reported if "active transaction" in message]
    assert feeds.trees == 0
    assert app_pool.raw_pool.get_size() == app_pool.raw_pool.get_idle_size()


async def test_signal_stream_checks_access_by_interval_not_per_signal(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database)
    identity = await _signed_in(database, seed)
    checks: list[bool] = []
    check_session = Accounts.check_session

    async def counted(self: Accounts, *args: Any, **kwargs: Any) -> Any:
        checks.append(True)
        return await check_session(self, *args, **kwargs)

    monkeypatch.setattr(Accounts, "check_session", counted)
    app, headers = await _open_stream(app_pool, seed, identity)
    stream = Stream()
    async with _served(app) as origin, httpx.AsyncClient(base_url=origin) as client:
        following = asyncio.create_task(
            stream.follow(client, f"/api/spaces/{seed.space_id}/stream", headers)
        )
        async with asyncio.timeout(5):
            await _settle(lambda: len(checks) == 1)
            await asyncio.sleep(0.2)
            for _ in range(3):
                await publish_user_signal(
                    app_pool,
                    seed.space_id,
                    seed.user_id,
                    UserSignal(kind="run.finished", runId=seed.run_id),
                )
            await stream.until(3)
            # Only the request's own check so far: the stream checks again after its interval.
            assert len(checks) == 1
            await Accounts(app_pool).end(identity)
            await following

    assert [frame["event"] for frame in stream.frames] == ["run.finished"] * 3
    assert stream.frames[0]["data"] == f'{{"kind":"run.finished","runId":"{seed.run_id}"}}'
    assert len(checks) == 2


async def test_every_way_sessions_end_is_announced_only_once_committed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    heard: asyncio.Queue[str] = asyncio.Queue()

    def listen(_: object, __: int, ___: str, payload: object) -> None:
        heard.put_nowait(str(payload))

    await database.add_listener(SESSIONS_ENDED_CHANNEL, listen)
    try:
        service = Accounts(app_pool)
        email = f"{uuid4()}@example.test"
        first, second, third = (secrets.token_urlsafe(24) for _ in range(3))
        person = await service.create_first(email, "Sample", first)
        expected = person.user_id.hex

        with pytest.raises(Problem):
            await service.change_password(person, second, third)
        changed = await service.change_password(person, first, second)
        code = await service.issue_reset(email)
        assert code
        with pytest.raises(Problem):
            await service.redeem_reset(email, code[::-1], third)
        code = await service.issue_reset(email)
        assert code
        await service.redeem_reset(email, code, third)
        signed_in = await service.sign_in(email, third, None)
        assert signed_in
        await service.end(signed_in)

        async with asyncio.timeout(5):
            announced = [await heard.get() for _ in range(3)]
        await asyncio.sleep(0.2)
    finally:
        await database.remove_listener(SESSIONS_ENDED_CHANNEL, listen)

    # The password change, the reset and the sign-out. Refused attempts roll back unheard.
    assert announced == [expected] * 3
    assert heard.empty()
    assert not await service.current(changed)


async def test_a_watcher_who_can_no_longer_see_the_run_does_not_end_the_others() -> None:
    gone, staying, root = uuid4(), uuid4(), uuid4()
    readers: list[UUID] = []
    read_by_staying = asyncio.Event()

    class _Runs:
        async def tree_page(
            self, space: UUID, user: UUID, root_run_id: UUID, after: int
        ) -> tuple[list[Any], bool, int]:
            del space, root_run_id, after
            readers.append(user)
            if user == staying:
                read_by_staying.set()
            # tree_page's answer when the person cannot see the root run at all.
            return ([], True, 0) if user == gone else ([], False, 1)

    class _Notifications:
        @asynccontextmanager
        async def run(self, root_run_id: UUID) -> AsyncIterator[asyncio.Event]:
            del root_run_id
            yield asyncio.Event()

    feeds = feed.RunFeeds(_Runs(), _Notifications(), poll_seconds=0.01)  # type: ignore[arg-type]
    async with (
        feeds.join(uuid4(), gone, root) as first,
        feeds.join(uuid4(), staying, root) as second,
    ):
        first.live(1)
        second.live(1)
        async with asyncio.timeout(2):
            await read_by_staying.wait()
        # The person who lost access reads the table themselves and finds the run gone.
        assert first.take() is None
        assert not second.ended
        assert second.take() == []


# region A database pool with no connection to give


@asynccontextmanager
async def _small_pool(
    database: asyncpg.Connection[Any], connections: int
) -> AsyncIterator[DatabasePool]:
    """A real pool, as the runtime role, that gives up on a connection after a second."""
    name = str(await database.fetchval("SELECT current_database()"))
    dsn = test_dsn(name)
    separator = "&" if "?" in dsn else "?"
    # All opened now: opening one later would count against the second a caller waits.
    pool = await DatabasePool.open(
        f"{dsn}{separator}role=drover_app",
        min_size=connections,
        max_size=connections,
        acquire_timeout_seconds=1,
    )
    try:
        yield pool
    finally:
        await pool.close()


class _Hog:
    """Takes connections of a pool and keeps them until told to give them back."""

    def __init__(self, pool: DatabasePool) -> None:
        self._pool = pool
        self._held: list[Any] = []

    async def take(self, connections: int) -> None:
        async with asyncio.timeout(30):
            while len(self._held) < connections:
                with suppress(PoolBusyError):
                    self._held.append(await self._pool.raw_pool.acquire())

    async def give_back(self) -> None:
        while self._held:
            await self._pool.raw_pool.release(self._held.pop())


def _count_busy(monkeypatch: pytest.MonkeyPatch, kind: type, name: str) -> list[str]:
    """Each time the method found no connection free."""
    found: list[str] = []
    original = getattr(kind, name)

    async def counted(self: object, *args: Any, **options: Any) -> Any:
        try:
            return await original(self, *args, **options)
        except PoolBusyError:
            found.append(name)
            raise

    monkeypatch.setattr(kind, name, counted)
    return found


def _errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]


def _stream_urls(seed: Seed) -> dict[str, str]:
    space = f"/api/spaces/{seed.space_id}"
    return {"run": f"{space}/runs/{seed.run_id}/events", "signals": f"{space}/stream"}


def _beat_often(monkeypatch: pytest.MonkeyPatch) -> None:
    """Quiet streams write, and so check their access, five times a second."""
    monkeypatch.setattr(feed, "HEARTBEAT_SECONDS", 0.2)
    monkeypatch.setattr(routes, "_HEARTBEAT_SECONDS", 0.2)
    monkeypatch.setattr(feed, "CHECK_SECONDS", 0.2)


async def test_a_shared_read_that_finds_no_connection_free_is_made_again(
    database: asyncpg.Connection[Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    seed = await _seed(database, status="running")
    identity = await _signed_in(database, seed)
    busy = _count_busy(monkeypatch, Runs, "tree_page")
    stream = Stream()
    async with _small_pool(database, 2) as pool:
        app, headers = await _open_stream(pool, seed, identity)
        hog = _Hog(pool)
        async with (
            _served(app) as origin,
            httpx.AsyncClient(base_url=origin, timeout=60) as client,
        ):
            task = asyncio.create_task(stream.follow(client, _stream_urls(seed)["run"], headers))
            try:
                async with asyncio.timeout(90):
                    await stream.until(1)
                    # The listener holds one of the two connections, the hog the other.
                    await hog.take(1)
                    await _append(database, seed)
                    while not busy and not stream.ended.is_set():  # noqa: ASYNC110
                        await asyncio.sleep(0.05)
                    await hog.give_back()
                    await stream.until(2)
                    assert not stream.ended.is_set()
                    await _append(database, seed, "run.completed", status="completed")
                    await stream.ended.wait()
            finally:
                await hog.give_back()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    assert busy
    assert stream.ids() == [1, 2, 3]
    assert task.exception() is None
    assert _errors(caplog) == []


async def test_a_catch_up_read_that_finds_no_connection_free_is_made_again(
    database: asyncpg.Connection[Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    seed = await _seed(database, status="running")
    identity = await _signed_in(database, seed)
    await _append(database, seed)
    monkeypatch.setattr(repository, "EVENT_PAGE_SIZE", 1)
    monkeypatch.setattr(routes, "EVENT_PAGE_SIZE", 1)
    busy = _count_busy(monkeypatch, Runs, "event_page")
    stream = Stream()
    async with _small_pool(database, 2) as pool:
        hog = _Hog(pool)
        counted = Runs.event_page

        async def then_busy(self: Runs, *args: Any) -> Any:
            page = await counted(self, *args)
            monkeypatch.setattr(Runs, "event_page", counted)
            await hog.take(1)  # The listener then takes the other one.
            return page

        monkeypatch.setattr(Runs, "event_page", then_busy)
        app, headers = await _open_stream(pool, seed, identity)
        async with (
            _served(app) as origin,
            httpx.AsyncClient(base_url=origin, timeout=60) as client,
        ):
            task = asyncio.create_task(stream.follow(client, _stream_urls(seed)["run"], headers))
            try:
                async with asyncio.timeout(90):
                    while not busy and not stream.ended.is_set():  # noqa: ASYNC110
                        await asyncio.sleep(0.05)
                    await hog.give_back()
                    await stream.until(2)
                    assert not stream.ended.is_set()
                    # Ended by the run, not left mid-read for the test to cancel.
                    await _append(database, seed, "run.completed", status="completed")
                    await stream.ended.wait()
            finally:
                await hog.give_back()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    assert busy
    assert stream.ids() == [1, 2, 3]
    assert task.exception() is None
    assert _errors(caplog) == []


@pytest.mark.parametrize("kind", ["run", "signals"])
async def test_a_stream_that_cannot_listen_yet_ends_cleanly(
    database: asyncpg.Connection[Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kind: str,
) -> None:
    seed = await _seed(database, status="running")
    identity = await _signed_in(database, seed)
    async with _small_pool(database, 1) as pool:
        hog = _Hog(pool)
        # Each stream's last read before it answers; the pool is taken as soon as it is done.
        owner: type = Runs if kind == "run" else Authentication
        name = "event_page" if kind == "run" else "require_member"
        original = getattr(owner, name)

        async def then_busy(self: object, *args: Any) -> Any:
            found = await original(self, *args)
            await hog.take(1)
            return found

        monkeypatch.setattr(owner, name, then_busy)
        app, headers = await _open_stream(pool, seed, identity)
        async with (
            _served(app) as origin,
            httpx.AsyncClient(base_url=origin, timeout=60) as client,
        ):
            try:
                async with asyncio.timeout(90):
                    reply = await client.get(_stream_urls(seed)[kind], headers=headers)
            finally:
                await hog.give_back()
    assert reply.status_code == 200
    assert _errors(caplog) == []


@pytest.mark.parametrize("kind", ["run", "signals"])
async def test_a_stream_stays_open_and_silent_while_its_access_cannot_be_checked(
    database: asyncpg.Connection[Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kind: str,
) -> None:
    seed = await _seed(database, status="running")
    identity = await _signed_in(database, seed)
    _beat_often(monkeypatch)
    monkeypatch.setattr(feed, "UNDECIDED_CHECKS", 1000, raising=False)
    busy = _count_busy(monkeypatch, Authentication, "require_member")
    stream = Stream()
    async with _small_pool(database, 2) as pool:
        app, headers = await _open_stream(pool, seed, identity)
        hog = _Hog(pool)
        async with (
            _served(app) as origin,
            httpx.AsyncClient(base_url=origin, timeout=60) as client,
        ):
            url = _stream_urls(seed)[kind]
            task = asyncio.create_task(stream.follow(client, url, headers))
            try:
                async with asyncio.timeout(90):
                    while not stream.comments:  # noqa: ASYNC110
                        await asyncio.sleep(0.05)
                    await hog.take(1)
                    while not busy and not stream.ended.is_set():  # noqa: ASYNC110
                        await asyncio.sleep(0.05)
                    assert not stream.ended.is_set()
                    silent = stream.comments
                    while len(busy) < 2:  # noqa: ASYNC110
                        await asyncio.sleep(0.05)
                    assert stream.comments == silent
                    await hog.give_back()
                    while stream.comments == silent:  # noqa: ASYNC110
                        await asyncio.sleep(0.05)
                    assert not stream.ended.is_set()
            finally:
                await hog.give_back()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    assert _errors(caplog) == []


@pytest.mark.parametrize("kind", ["run", "signals"])
async def test_a_stream_whose_access_stays_unchecked_ends_cleanly(
    database: asyncpg.Connection[Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kind: str,
) -> None:
    seed = await _seed(database, status="running")
    identity = await _signed_in(database, seed)
    _beat_often(monkeypatch)
    busy = _count_busy(monkeypatch, Authentication, "require_member")
    stream = Stream()
    async with _small_pool(database, 2) as pool:
        app, headers = await _open_stream(pool, seed, identity)
        hog = _Hog(pool)
        async with (
            _served(app) as origin,
            httpx.AsyncClient(base_url=origin, timeout=60) as client,
        ):
            url = _stream_urls(seed)[kind]
            task = asyncio.create_task(stream.follow(client, url, headers))
            try:
                async with asyncio.timeout(90):
                    while not stream.comments:  # noqa: ASYNC110
                        await asyncio.sleep(0.05)
                    await hog.take(1)
                    await stream.ended.wait()
            finally:
                await hog.give_back()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    # A normal end of the body, which a client opens again from.
    assert task.exception() is None
    assert len(busy) >= 3
    assert _errors(caplog) == []


async def test_nothing_is_written_to_someone_removed_while_access_cannot_be_checked(
    database: asyncpg.Connection[Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    seed = await _seed(database, status="running")
    await _promote_other_member(database, seed)
    identity = await _signed_in(database, seed)
    monkeypatch.setattr(feed, "CHECK_SECONDS", 0.0)
    monkeypatch.setattr(feed, "UNDECIDED_CHECKS", 1000, raising=False)
    busy = _count_busy(monkeypatch, Authentication, "require_member")
    stream = Stream()

    async def signal(run: UUID) -> None:
        payload = user_signal_payload(
            seed.space_id, seed.user_id, UserSignal(kind="thread.changed", runId=run)
        )
        await database.execute("SELECT pg_notify($1, $2)", USER_CHANNEL, payload)

    async with _small_pool(database, 2) as pool:
        app, headers = await _open_stream(pool, seed, identity)
        hog = _Hog(pool)
        async with (
            _served(app) as origin,
            httpx.AsyncClient(base_url=origin, timeout=60) as client,
        ):
            url = _stream_urls(seed)["signals"]
            task = asyncio.create_task(stream.follow(client, url, headers))
            try:
                async with asyncio.timeout(90):
                    # Signals are not kept, so one is sent until the stream is listening.
                    while not stream.frames:
                        await signal(uuid4())
                        await asyncio.sleep(0.1)
                    await asyncio.sleep(1)
                    delivered = len(stream.frames)
                    await hog.take(1)
                    await database.execute(
                        "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2",
                        seed.space_id,
                        seed.user_id,
                    )
                    await signal(uuid4())
                    while not busy and not stream.ended.is_set():  # noqa: ASYNC110
                        await asyncio.sleep(0.05)
                    assert not stream.ended.is_set()
                    await hog.give_back()
                    await stream.ended.wait()
            finally:
                await hog.give_back()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    assert len(stream.frames) == delivered
    assert task.exception() is None
    assert _errors(caplog) == []


async def test_a_check_that_cannot_be_made_is_not_an_answer() -> None:
    answers: list[bool | None] = [None, None, True]

    async def check() -> bool:
        answer = answers.pop(0)
        if answer is None:
            raise PoolBusyError
        return answer

    assert await feed.Guard(check, interval=0).check()
    answers = [None] * 3 + [True]
    assert not await feed.Guard(check, interval=0).check()
    assert answers == [True]


async def test_a_stop_ends_the_wait_between_checks() -> None:
    stopping = Stopping()
    checked = asyncio.Event()

    async def check() -> bool:
        checked.set()
        raise PoolBusyError

    checking = asyncio.create_task(feed.Guard(check, interval=3600, stopping=stopping).check())
    async with asyncio.timeout(30):
        await checked.wait()
        stopping.ask()
        assert not await checking


async def test_the_reads_made_while_a_stream_opens_count_against_its_first_check() -> None:
    now = 100.0
    checks = 0

    async def check() -> bool:
        nonlocal checks
        checks += 1
        return False

    # Access was read at 100; the stream's first write comes 20 seconds later.
    guard = feed.Guard(check, interval=15, clock=lambda: now, checked=now)
    now = 120.0

    assert not await guard.may_write()
    assert checks == 1


async def test_a_reader_that_missed_a_signal_reads_what_is_queued_and_then_ends(
    app_pool: DatabasePool,
) -> None:
    space, user = uuid4(), uuid4()
    notifications = Notifications(app_pool)
    queue: asyncio.Queue[UserSignal] = asyncio.Queue(maxsize=2)
    notifications._users[(space, user)] = {queue}
    payload = user_signal_payload(space, user, UserSignal(kind="thread.changed"))

    for _ in range(4):
        notifications._on_user(None, 0, USER_CHANNEL, payload)  # type: ignore[arg-type]

    assert [queue.get_nowait().kind for _ in range(2)] == ["thread.changed"] * 2
    with pytest.raises(asyncio.QueueShutDown):
        queue.get_nowait()
    assert queue not in notifications._users[(space, user)]


# endregion
