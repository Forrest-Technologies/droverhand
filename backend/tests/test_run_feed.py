"""Live run event streams share one read per wake and end when access ends."""

from __future__ import annotations

import asyncio
import json
import secrets
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
import uvicorn
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fixed_authentication import FixedAuthentication
from test_runs_postgres import Seed, _problem_handler, _seed

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import SESSIONS_ENDED_CHANNEL, Accounts
from drover.data import DatabasePool
from drover.http import Problem
from drover.runs import UserSignal, feed, publish_user_signal, run_routes
from drover.runs.repository import Runs
from drover.runs.signals import RUN_CHANNEL, Notifications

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
