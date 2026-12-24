"""What the API process takes at once, how long it makes a request wait, and how it stops."""

from __future__ import annotations

import asyncio
import logging
import resource
import secrets
import socket
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
import uvicorn
import uvloop
import websockets.asyncio.client
import websockets.exceptions
from cryptography.fernet import Fernet
from fastapi import FastAPI
from h11._connection import DEFAULT_MAX_INCOMPLETE_EVENT_SIZE
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from test_database_pool import test_dsn
from test_run_feed import Stream, _Hog, _signed_in, _small_pool
from test_runs_postgres import Seed, _seed
from uvicorn.protocols.http.h11_impl import H11Protocol

from drover import __main__ as entry
from drover.accounts.credentials import Identity, Tickets
from drover.accounts.routes import Authentication
from drover.app import create_app
from drover.claude_runner import RunnerOptions
from drover.claude_runner import __main__ as runner
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.data.pool import PoolBusyError
from drover.runs.repository import Runs
from drover.startup import MAX_CONNECTIONS, ListeningServer, connection_limit, server_config
from drover.vault import Vault


@asynccontextmanager
async def _served(app: FastAPI, **server: Any) -> AsyncIterator[tuple[str, ListeningServer]]:
    """The app behind the server the API process runs, on a port of its own."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(64)
    config = server_config(app, {}, server.pop("connections", MAX_CONNECTIONS))
    config.log_config = None
    served = ListeningServer(config, lambda _: None, **server)
    serving = asyncio.create_task(served.serve(sockets=[listener]))
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}", served
    finally:
        served.should_exit = True
        await serving
        listener.close()


def _api(pool: DatabasePool, **options: Any) -> tuple[FastAPI, Callable[[Identity], str]]:
    tickets = Tickets([Fernet.generate_key()])
    return create_app(
        pool, tickets, **options
    ), lambda who: f"Bearer {tickets.issue('access', who)}"


def _streams(seed: Seed) -> tuple[str, str]:
    space = f"/api/spaces/{seed.space_id}"
    return f"{space}/runs/{seed.run_id}/events", f"{space}/stream"


# region The connection limit and live streams


def test_the_server_takes_far_more_connections_than_open_tabs_reach() -> None:
    config = server_config(FastAPI(), {}, MAX_CONNECTIONS)

    assert config.limit_concurrency == MAX_CONNECTIONS >= 4096


@pytest.mark.parametrize(
    ("soft", "hard", "raised_to", "connections"),
    [
        (1024, 1_048_576, 5120, 4096),
        (1_048_576, 1_048_576, None, 4096),
        (resource.RLIM_INFINITY, resource.RLIM_INFINITY, None, 4096),
        (256, resource.RLIM_INFINITY, 5120, 4096),
        # A limit that only fits the connections is raised for the files beside them.
        (4352, 1_048_576, 5120, 4096),
        # As much headroom as the hard limit leaves, then fewer connections.
        (1024, 4600, 4600, 4096),
        (1024, 4096, 4096, 3840),
        (1024, 1024, None, 768),
    ],
)
def test_the_connection_limit_fits_the_files_the_process_may_open(
    soft: int,
    hard: int,
    raised_to: int | None,
    connections: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    changed: list[tuple[int, int]] = []
    monkeypatch.setattr(resource, "getrlimit", lambda _: (soft, hard))
    monkeypatch.setattr(resource, "setrlimit", lambda _, limits: changed.append(limits))

    assert connection_limit() == connections
    assert changed == ([] if raised_to is None else [(raised_to, hard)])


def test_a_refused_raise_of_the_open_files_limit_keeps_what_the_process_has(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(_: int, limits: tuple[int, int]) -> None:
        raise ValueError("not allowed")

    monkeypatch.setattr(resource, "getrlimit", lambda _: (1024, resource.RLIM_INFINITY))
    monkeypatch.setattr(resource, "setrlimit", refuse)

    assert connection_limit() == 768


async def test_live_streams_cannot_take_every_connection(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database, status="running")
    app, bearer = _api(app_pool, max_streams=2)
    headers = {"Authorization": bearer(await _signed_in(database, seed))}
    run_stream, signal_stream = _streams(seed)
    async with (
        _served(app, connections=16) as (origin, _),
        httpx.AsyncClient(base_url=origin, timeout=5) as client,
    ):
        assert (await client.get("/health/live")).status_code == 200
        async with (
            client.stream("GET", run_stream, headers=headers) as first,
            client.stream("GET", signal_stream, headers=headers) as second,
        ):
            assert (first.status_code, second.status_code) == (200, 200)

            for url in (run_stream, signal_stream):
                refused = await client.get(url, headers=headers)
                # The client tries a stream answered 503 again.
                assert refused.status_code == 503
                assert refused.headers["content-type"] == "application/problem+json"
            assert (await client.get("/health/live")).status_code == 200

        # The place of a stream that was left is free again.
        await _opens(client, signal_stream, headers)


async def _opens(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> None:
    """A live stream is answered, at once or as soon as a place has been given back."""
    async with asyncio.timeout(30):
        while True:
            async with client.stream("GET", url, headers=headers) as reply:
                if reply.status_code == 200:
                    return
                assert reply.status_code == 503
            await asyncio.sleep(0.05)


async def test_a_stream_refused_for_want_of_a_place_costs_the_database_nothing(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database, status="running")
    app, bearer = _api(app_pool, max_streams=1)
    headers = {"Authorization": bearer(await _signed_in(database, seed))}
    run_stream, signal_stream = _streams(seed)
    signing_in, signed_in = asyncio.Event(), asyncio.Event()
    asked: list[str] = []
    require_member, event_page = Authentication.require_member, Runs.event_page

    async def held(self: Authentication, request: Any, space: UUID) -> Any:
        asked.append("member")
        signing_in.set()
        await signed_in.wait()
        return await require_member(self, request, space)

    async def counted(self: Runs, *args: Any) -> Any:
        asked.append("events")
        return await event_page(self, *args)

    monkeypatch.setattr(Authentication, "require_member", held)
    monkeypatch.setattr(Runs, "event_page", counted)
    async with (
        _served(app) as (origin, _),
        httpx.AsyncClient(base_url=origin, timeout=30) as client,
    ):
        # The one place is taken while the first request is still being signed in.
        first = asyncio.create_task(_opens(client, signal_stream, headers))
        try:
            async with asyncio.timeout(30):
                await signing_in.wait()
                for url in (run_stream, signal_stream):
                    refused = await client.get(url, headers=headers)
                    assert refused.status_code == 503
                    assert refused.headers["content-type"] == "application/problem+json"
            assert asked == ["member"]
        finally:
            signed_in.set()
            await first


async def test_a_place_taken_for_a_request_that_opens_no_stream_is_given_back(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database, status="running")
    app, bearer = _api(app_pool, max_streams=1)
    headers = {"Authorization": bearer(await _signed_in(database, seed))}
    run_stream, signal_stream = _streams(seed)
    elsewhere = f"/api/spaces/{uuid4()}/stream"
    no_such_run = f"/api/spaces/{seed.space_id}/runs/{uuid4()}/events"
    async with (
        _served(app) as (origin, _),
        httpx.AsyncClient(base_url=origin, timeout=30) as client,
    ):
        for url, sent, status in (
            (signal_stream, {}, 401),
            (run_stream, {}, 401),
            (elsewhere, headers, 404),
            (no_such_run, headers, 404),
            (f"{run_stream}?after=x", headers, 400),
            (f"{run_stream}?after=-1", headers, 400),
        ):
            assert (await client.get(url, headers=sent)).status_code == status, url

        async def busy(self: Runs, *args: Any) -> Any:
            raise PoolBusyError("No database connection came free in time.")

        with monkeypatch.context() as patched:
            patched.setattr(Runs, "event_page", busy)
            assert (await client.get(run_stream, headers=headers)).status_code == 503

        async with client.stream("GET", signal_stream, headers=headers) as open_stream:
            assert open_stream.status_code == 200
            assert (await client.get(run_stream, headers=headers)).status_code == 503
        await _opens(client, run_stream, headers)


# endregion


# region Stopping


async def test_open_streams_end_when_the_server_is_told_to_stop(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database, status="running")
    app, bearer = _api(app_pool)
    headers = {"Authorization": bearer(await _signed_in(database, seed))}
    run_stream, signal_stream = _streams(seed)
    run, signals = Stream(), Stream()
    async with (
        _served(app, stopping=app.state.stopping) as (origin, served),
        httpx.AsyncClient(base_url=origin, timeout=20) as client,
    ):
        following = [
            asyncio.create_task(run.follow(client, run_stream, headers)),
            asyncio.create_task(signals.follow(client, signal_stream, headers)),
        ]
        async with asyncio.timeout(5):
            await run.until(1)
            await asyncio.sleep(0.2)
            served.should_exit = True
            # Each body is completed, not cut off, so both reads end without an error.
            await asyncio.gather(*following)


async def test_a_stream_opened_while_the_server_stops_ends_at_once(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database, status="running")
    app, bearer = _api(app_pool)
    headers = {"Authorization": bearer(await _signed_in(database, seed))}
    app.state.stopping.ask()
    async with _served(app) as (origin, _), httpx.AsyncClient(base_url=origin) as client:
        async with asyncio.timeout(5):
            for url in _streams(seed):
                reply = await client.get(url, headers=headers)
                assert reply.status_code == 200
                assert reply.content == b""


# endregion


# region WebSockets and the parser


async def test_no_web_socket_frame_is_compressed() -> None:
    async def accept(
        scope: Mapping[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.accept"})
            await receive()

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    config = server_config(accept, {}, MAX_CONNECTIONS)
    config.log_config, config.lifespan = None, "off"
    served = uvicorn.Server(config)
    serving = asyncio.create_task(served.serve(sockets=[listener]))
    try:
        url = f"ws://127.0.0.1:{listener.getsockname()[1]}/"
        # This client offers per-message deflate, as browsers do.
        async with asyncio.timeout(5), websockets.asyncio.client.connect(url) as client:
            assert client.request is not None and client.response is not None
            assert "permessage-deflate" in client.request.headers["Sec-WebSocket-Extensions"]
            assert "Sec-WebSocket-Extensions" not in client.response.headers
    finally:
        served.should_exit = True
        await serving
        listener.close()


def test_the_api_parses_http_with_h11_whatever_else_is_installed() -> None:
    config = server_config(FastAPI(), {}, MAX_CONNECTIONS)

    # Named, not left to uvicorn's "auto", which takes httptools when it finds it.
    assert config.http == "h11"
    config.load()
    assert config.http_protocol_class is H11Protocol


def test_the_claude_runner_parses_http_with_h11(monkeypatch: pytest.MonkeyPatch) -> None:
    served: list[dict[str, Any]] = []
    monkeypatch.setattr(RunnerOptions, "from_environment", lambda: object())
    monkeypatch.setattr(runner, "create_app", lambda _: FastAPI())
    monkeypatch.setattr(uvicorn, "run", lambda app, **settings: served.append(settings))

    runner.main()

    assert [settings["http"] for settings in served] == ["h11"]


async def test_a_header_block_past_the_limit_is_refused_before_it_ends(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    app, _ = _api(app_pool)
    async with _served(app) as (origin, _):
        reader, writer = await _connect(origin)
        try:
            # No blank line: the block never ends, so a parser with no limit keeps reading it.
            # One byte past the limit, so the server has read all of it when it closes.
            endless = b"GET /health/live HTTP/1.1\r\nHost: x\r\nX-Endless: "
            writer.write(endless.ljust(DEFAULT_MAX_INCOMPLETE_EVENT_SIZE + 1, b"a"))
            async with asyncio.timeout(30):
                await writer.drain()
                answer = await _read_to_close(reader)
        finally:
            writer.close()

    assert answer.startswith(b"HTTP/1.1 400 ")


async def test_a_post_that_offers_another_protocol_keeps_its_body() -> None:
    received: list[bytes] = []

    async def keep(
        scope: Mapping[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        received.append((await receive())["body"])
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    config = server_config(keep, {}, MAX_CONNECTIONS)
    config.log_config, config.lifespan = None, "off"
    served = uvicorn.Server(config)
    serving = asyncio.create_task(served.serve(sockets=[listener]))
    try:
        reader, writer = await _connect(f"http://127.0.0.1:{listener.getsockname()[1]}")
        writer.write(
            b"POST / HTTP/1.1\r\nHost: x\r\nContent-Length: 5\r\n"
            b"Connection: Upgrade\r\nUpgrade: h2c\r\n\r\nhello"
        )
        async with asyncio.timeout(30):
            await reader.readuntil(b"\r\n\r\n")
        writer.close()
    finally:
        served.should_exit = True
        await serving
        listener.close()

    assert received == [b"hello"]


async def _connect(origin: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    address = urlsplit(origin)
    return await asyncio.open_connection(address.hostname, address.port)


async def _read_to_close(reader: asyncio.StreamReader) -> bytes:
    """Everything the server sends before it closes. It may close with a reset, having left
    bytes it was sent unread."""
    answer = bytearray()
    try:
        while part := await reader.read(65536):
            answer.extend(part)
    except ConnectionResetError:
        pass
    return bytes(answer)


# endregion


# region The event loop


@pytest.mark.parametrize("installed", [True, False])
def test_the_process_runs_on_uvloop_where_it_is_installed(
    installed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran_on: list[asyncio.AbstractEventLoop] = []

    async def run() -> int:
        ran_on.append(asyncio.get_running_loop())
        return 0

    monkeypatch.setattr(entry, "run", run)
    monkeypatch.setattr(entry, "accept_reference_names", lambda _: None)
    monkeypatch.setattr(entry, "require_settings", lambda _: None)
    if not installed:
        monkeypatch.setitem(sys.modules, "uvloop", None)

    assert entry.main() == 0
    if installed:
        assert isinstance(ran_on[0], uvloop.Loop)
    else:
        # Which loop asyncio then makes is its own affair: no factory is handed to it.
        assert entry._loop_factory() is None


# endregion


# region The database pool


async def test_a_request_that_waits_too_long_for_a_connection_is_answered_503(
    database: asyncpg.Connection[Any],
) -> None:
    name = str(await database.fetchval("SELECT current_database()"))
    pool = await DatabasePool.open(test_dsn(name), max_size=1, acquire_timeout_seconds=0.2)
    try:
        app, _ = _api(pool)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://localhost") as client:
            async with pool.acquire(), asyncio.timeout(5):
                busy = await client.get("/api/setup")
                assert busy.status_code == 503
                assert busy.headers["content-type"] == "application/problem+json"
                scope = TenantScope(pool.raw_pool, TenantContext(user_id=uuid4()))
                with pytest.raises(PoolBusyError):
                    async with scope.begin():
                        pass
            # A refused wait leaves nothing behind: the connection is handed out again.
            async with scope.begin() as work:
                assert await work.connection.fetchval("SELECT 1") == 1
                await work.commit()
            assert (await client.get("/api/setup")).status_code != 503
    finally:
        await pool.close()


class _Sent:
    """Records what the app sends on a WebSocket."""

    def __init__(self, app: ASGIApp, sent: list[Message]) -> None:
        self.app, self.sent = app, sent

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def record(message: Message) -> None:
            self.sent.append(message)
            await send(message)

        await self.app(scope, receive, record if scope["type"] == "websocket" else send)


async def test_a_socket_opened_while_the_pool_is_busy_is_told_to_try_again(
    database: asyncpg.Connection[Any], caplog: pytest.LogCaptureFixture
) -> None:
    seed = await _seed(database)
    identity = await _signed_in(database, seed)
    async with _small_pool(database, 1) as pool:
        app, bearer = _api(pool, vault=Vault([secrets.token_bytes(32)]))
        sent: list[Message] = []
        app.add_middleware(_Sent, sent=sent)
        hog = _Hog(pool)
        path = f"/api/spaces/{seed.space_id}/bots/{uuid4()}/sandbox/terminals/any/stream"
        async with _served(app) as (origin, served):
            try:
                async with asyncio.timeout(30):
                    while not served.started:  # noqa: ASYNC110 - uvicorn has no event for it.
                        await asyncio.sleep(0.01)
                    await hog.take(1)
                    with pytest.raises(websockets.exceptions.InvalidStatus) as refused:
                        await websockets.asyncio.client.connect(
                            origin.replace("http", "ws", 1) + path,
                            additional_headers={"Authorization": bearer(identity)},
                        )
            finally:
                await hog.give_back()

    # 1013 is "try again later". uvicorn answers a socket closed before it is accepted with 403.
    assert [(message["type"], message.get("code")) for message in sent] == [
        ("websocket.close", 1013)
    ]
    assert refused.value.response.status_code == 403
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []


async def test_a_search_that_finds_no_connection_free_is_not_called_too_long(
    database: asyncpg.Connection[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database)
    identity = await _signed_in(database, seed)
    require_member = Authentication.require_member
    async with _small_pool(database, 1) as pool:
        app, bearer = _api(pool)
        hog = _Hog(pool)

        async def then_busy(self: Authentication, request: Any, space: UUID) -> Any:
            member = await require_member(self, request, space)
            await hog.take(1)  # The search's own transaction finds nothing free.
            return member

        monkeypatch.setattr(Authentication, "require_member", then_busy)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://localhost") as client:
            try:
                async with asyncio.timeout(30):
                    reply = await client.post(
                        f"/api/spaces/{seed.space_id}/threads/search",
                        headers={"Authorization": bearer(identity)},
                        json={"query": "hello"},
                    )
            finally:
                await hog.give_back()

    assert reply.status_code == 503
    assert reply.json()["title"] == "The server is busy. Try again in a moment."


async def test_a_timeout_that_was_not_the_wait_for_a_connection_is_not_called_busy(
    database: asyncpg.Connection[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    name = str(await database.fetchval("SELECT current_database()"))
    pool = await DatabasePool.open(test_dsn(name), max_size=1, acquire_timeout_seconds=5)
    try:

        async def unreachable(self: object, timeout: float | None) -> None:  # noqa: ASYNC109 - stands in for asyncpg's method.
            raise TimeoutError("connecting took too long")

        monkeypatch.setattr(asyncpg.Pool, "_acquire", unreachable)
        with pytest.raises(TimeoutError) as refused:
            async with pool.acquire():
                pass
        assert not isinstance(refused.value, PoolBusyError)
    finally:
        monkeypatch.undo()
        await pool.close()


async def test_the_api_pool_is_large_and_keeps_its_statements_prepared(
    database: asyncpg.Connection[Any],
) -> None:
    name = str(await database.fetchval("SELECT current_database()"))
    pool = await DatabasePool.open(test_dsn(name))
    try:
        assert pool.raw_pool.get_max_size() == 20
        async with pool.acquire() as connection:
            for number in range(300):
                await connection.fetchval(f"SELECT {number:d}")
            kept = await connection.fetchval("SELECT count(*) FROM pg_prepared_statements")
        assert kept > 300
    finally:
        await pool.close()


# endregion


# region Opening a run's stream


async def _child_run(database: asyncpg.Connection[Any], seed: Seed) -> UUID:
    child = uuid4()
    await database.execute(
        """INSERT INTO runs (id, space_id, thread_id, bot_id, principal_user_id, trigger,
                             parent_run_id, root_run_id, depth, status, tainted, attempt,
                             last_event_seq)
           SELECT $1, space_id, thread_id, bot_id, principal_user_id, 'delegation',
                  id, id, 1, 'running', false, 0, 0
             FROM runs WHERE id = $2""",
        child,
        seed.run_id,
    )
    return child


async def test_opening_a_stream_with_events_reads_the_run_once(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database)
    checked: list[UUID] = []
    can_watch = Runs.can_watch

    async def counted(self: Runs, space: UUID, user: UUID, run: UUID) -> bool:
        checked.append(run)
        return await can_watch(self, space, user, run)

    monkeypatch.setattr(Runs, "can_watch", counted)
    app, bearer = _api(app_pool)
    headers = {"Authorization": bearer(await _signed_in(database, seed))}
    run_stream, _ = _streams(seed)
    async with _served(app) as (origin, _), httpx.AsyncClient(base_url=origin) as client:
        async with asyncio.timeout(5):
            replay = await client.get(run_stream, headers=headers)

    assert replay.status_code == 200
    assert replay.text.startswith("id: 1\n")
    assert checked == []


async def test_a_run_that_may_not_be_watched_is_answered_404_before_any_stream(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database, status="running")
    child = await _child_run(database, seed)
    app, bearer = _api(app_pool)
    owner = await _signed_in(database, seed)
    stamp = await database.fetchval(
        "SELECT security_stamp FROM users WHERE id=$1", seed.other_user_id
    )
    other = Identity(seed.other_user_id, uuid4(), stamp)
    await database.execute(
        """INSERT INTO user_sessions (id, user_id, created_at, last_seen_at)
           VALUES ($1, $2, now(), now())""",
        other.session_id,
        seed.other_user_id,
    )
    runs = f"/api/spaces/{seed.space_id}/runs"
    async with _served(app) as (origin, _), httpx.AsyncClient(base_url=origin) as client:
        async with asyncio.timeout(5):
            for identity, run in (
                (other, seed.run_id),  # Another person's private thread.
                (owner, uuid4()),  # No such run.
                (owner, child),  # Not the root of its tree.
            ):
                reply = await client.get(
                    f"{runs}/{run}/events", headers={"Authorization": bearer(identity)}
                )
                assert reply.status_code == 404, run


async def test_a_quiet_run_with_nothing_to_replay_still_opens(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    app, bearer = _api(app_pool)
    headers = {"Authorization": bearer(await _signed_in(database, seed))}
    run_stream, _ = _streams(seed)
    async with _served(app) as (origin, _), httpx.AsyncClient(base_url=origin) as client:
        async with asyncio.timeout(5):
            reply = await client.get(f"{run_stream}?after=1", headers=headers)

    assert (reply.status_code, reply.content) == (200, b"")


# endregion
