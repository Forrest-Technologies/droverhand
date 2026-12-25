"""The model calls of one conversation take turns on its connections, and share nothing else.

What a late answer must not reach is in ``test_connection_boundaries.py``.
"""

from __future__ import annotations

import asyncio
import gc
import secrets
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, cast
from uuid import UUID

import aiohttp
import asyncpg
import pytest
from agent_framework import Content, Message, ResponseStream
from aiohttp import web
from test_first_token import answered_by, ask, ask_again, provider, worker_pool
from test_run_stream import seed_runs

from drover.providers import (
    ProviderClientFactory,
    ProviderConfig,
    openai_compatible,
    resilience,
    transport,
)
from drover.providers.failures import ProviderFailure
from drover.providers.transport import (
    ConnectionUse,
    ConversationConnections,
    OutboundBlockedError,
    OutboundConnections,
    SecureTransport,
)
from drover.vault import Vault
from drover.worker import host
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime


@pytest.fixture(autouse=True)
def _own_breakers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resilience, "_BREAKERS", {})


@pytest.fixture
async def connections() -> AsyncIterator[OutboundConnections]:
    found = OutboundConnections()
    try:
        yield found
    finally:
        await found.aclose()


type _Answer = Callable[[web.Request, web.StreamResponse], Awaitable[None]]


@asynccontextmanager
async def _server(answer: _Answer) -> AsyncIterator[tuple[int, list[int]]]:
    """A listener on the loopback: its port, and the client port each request came from."""
    came_from: list[int] = []

    async def handle(request: web.Request) -> web.StreamResponse:
        await request.read()
        came_from.append(cast("Any", request.transport).get_extra_info("peername")[1])
        response = web.StreamResponse(headers={"Set-Cookie": "session=someone"})
        await response.prepare(request)
        await answer(request, response)
        return response

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handle)
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        yield runner.addresses[0][1], came_from
    finally:
        await runner.cleanup()


async def _json(request: web.Request, response: web.StreamResponse) -> None:
    del request
    await response.write(b"{}")


def _of(connections: OutboundConnections, thread: int = 1) -> ConversationConnections:
    """What the calls of one conversation of one space borrow, with one model connection."""
    return _key(connections, thread=thread)


def _key(
    connections: OutboundConnections,
    *,
    space: int = 1,
    thread: int = 1,
    model: int = 1,
    person: int = 1,
    bot: int = 1,
    use: ConnectionUse = "reply",
) -> ConversationConnections:
    return connections.of(
        UUID(int=space),
        UUID(int=thread),
        UUID(int=model),
        person=UUID(int=person),
        bot=UUID(int=bot),
        use=use,
    )


async def test_the_next_run_of_a_conversation_uses_its_connection_and_sends_no_cookie(
    database: asyncpg.Connection, connections: OutboundConnections
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    key = secrets.token_urlsafe(16)
    async with provider() as model, worker_pool(database, []) as pool:
        seed = await seed_runs(database, 0)
        await answered_by(database, pool, seed, vault, model.origin, key)
        run = await ask(database, seed)
        for _ in range(3):
            runtime = Runtime(pool, vault)
            runtime.connections = connections
            assert await Runner(pool, runtime.execute).run_one()
            assert (
                await database.fetchval("SELECT status FROM runs WHERE id=$1", run) == "completed"
            )
            run = await ask_again(database, seed, run)

    assert [headers["Authorization"] for _, headers in model.requests] == [f"Bearer {key}"] * 3
    # The provider set a cookie with every answer.
    assert not [headers for _, headers in model.requests if "Cookie" in headers]
    assert len(model.connections) == 1, "the later runs paid for no connection of their own"


class _Watched(OutboundConnections):
    """Remembers who borrowed."""

    def __init__(self) -> None:
        super().__init__()
        self.borrowers: list[ConversationConnections] = []

    def lend(
        self, conversation: ConversationConnections, allow_private_network: bool
    ) -> transport._Loan:
        self.borrowers.append(conversation)
        return super().lend(conversation, allow_private_network)


async def test_a_run_borrows_as_its_own_space_thread_bot_person_and_model_connection(
    database: asyncpg.Connection,
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    connections = _Watched()
    async with provider() as model, worker_pool(database, []) as pool:
        seed = await seed_runs(database, 0)
        await answered_by(database, pool, seed, vault, model.origin, secrets.token_urlsafe(16))
        run = await ask(database, seed)
        row = await database.fetchrow(
            """SELECT r.thread_id, r.bot_id, r.principal_user_id, b.model_connection_id
                 FROM runs r JOIN bots b ON b.id=r.bot_id WHERE r.id=$1""",
            run,
        )
        assert row is not None
        runtime = Runtime(pool, vault)
        runtime.connections = connections
        assert await Runner(pool, runtime.execute).run_one()
    await connections.aclose()

    assert connections.borrowers, "the run's model call borrowed a connection"
    assert set(connections.borrowers) == {
        connections.of(
            seed.space,
            row["thread_id"],
            row["model_connection_id"],
            person=row["principal_user_id"],
            bot=row["bot_id"],
            use="reply",
        )
    }


async def test_only_the_same_thread_bot_person_connection_and_use_get_a_connection_again(
    connections: OutboundConnections,
) -> None:
    one = _key(connections)
    assert one.signed_in(UUID(int=1)) == one, "a sign-in of the run's own person changes nothing"
    # Each differs from ``one`` in exactly one part of the key.
    others = [
        _key(connections, space=2),
        _key(connections, thread=2),
        _key(connections, model=2),
        _key(connections, person=2),
        one.signed_in(UUID(int=3)),
        _key(connections, bot=2),
        _key(connections, bot=3),
        _key(connections, use="summary"),
    ]
    async with _server(_json) as (port, came_from):
        for lent in [one, *others, one, *others]:
            async with SecureTransport(
                f"http://127.0.0.1:{port}", allow_private_network=True, connections=lent
            ) as client:
                assert (await client.request_json("GET", "/")).status == 200
    assert len(set(came_from[:9])) == 9
    assert came_from[9:] == came_from[:9]


async def test_a_connection_to_a_private_address_is_not_lent_where_those_are_refused(
    connections: OutboundConnections,
) -> None:
    async with _server(_json) as (port, came_from):
        origin = f"http://localhost:{port}"
        async with SecureTransport(
            origin, allow_private_network=True, connections=_of(connections)
        ) as allowed:
            assert (await allowed.request_json("GET", "/")).status == 200
        async with SecureTransport(
            origin, allow_private_network=False, connections=_of(connections)
        ) as refused:
            with pytest.raises((aiohttp.ClientError, OutboundBlockedError)):
                await refused.request_json("GET", "/")
        assert len(came_from) == 1


async def test_every_shared_connection_is_made_by_the_guarded_connector(
    connections: OutboundConnections, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[bool] = []
    real = transport.guarded_connector

    def guarded(allow: bool, **settings: Any) -> aiohttp.TCPConnector:
        built.append(allow)
        return real(allow, **settings)

    monkeypatch.setattr(transport, "guarded_connector", guarded)
    for allow in (True, False, True, False):
        async with SecureTransport(
            "https://example.invalid", allow_private_network=allow, connections=_of(connections)
        ) as client:
            connector = client._session.connector
            assert isinstance(connector, aiohttp.TCPConnector)
            assert (connector._socket_factory is None) == allow
    assert sorted(built) == [False, True], "one connector for each rule"


async def test_an_answer_left_half_read_takes_its_connection_with_it(
    connections: OutboundConnections,
) -> None:
    """A run that is stopped or refused leaves a stream open. The rest of that answer must reach
    no one, and the provider must see that nobody reads it."""
    gone = asyncio.Event()

    async def endless(request: web.Request, response: web.StreamResponse) -> None:
        if request.path != "/endless":
            return await _json(request, response)
        try:
            while True:
                await response.write(b"someone else's words\n")
                await asyncio.sleep(0.01)
        finally:
            gone.set()

    async with _server(endless) as (port, came_from):
        settings: dict[str, Any] = {
            "allow_private_network": True,
            "connections": _of(connections),
        }
        left = SecureTransport(f"http://127.0.0.1:{port}", **settings)
        response = await left.for_model_stream().stream("GET", "/endless")
        assert await response.content.readany()
        await left.aclose()
        async with asyncio.timeout(30):
            await gone.wait()
        async with SecureTransport(f"http://127.0.0.1:{port}", **settings) as other:
            assert (await other.request_json("GET", "/")).body == {}
        assert len(set(came_from)) == 2


def _client(port: int, connections: OutboundConnections, **limits: Any) -> Any:
    return ProviderClientFactory.create(
        ProviderConfig(
            "openai_compatible",
            "model-test",
            f"http://127.0.0.1:{port}/v1",
            secrets.token_hex(8),
            allow_private_network=True,
            **limits,
        ),
        _of(connections),
    )


async def _read(client: Any) -> str:
    stream = cast(
        "ResponseStream[Any, Any]",
        client.get_response(
            [Message(role="user", contents=[Content.from_text("Say hello.")])], stream=True
        ),
    )
    return "".join([update.text async for update in stream])


_HELLO = b'data: {"choices":[{"delta":{"content":"Hello"},"finish_reason":"stop"}]}\n\n'


async def test_an_answer_whose_end_comes_a_moment_after_its_last_word_keeps_the_connection(
    connections: OutboundConnections, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(openai_compatible, "_END_SECONDS", 30)

    async def answer(request: web.Request, response: web.StreamResponse) -> None:
        del request
        await response.write(_HELLO + b"data: [DONE]\n\n")
        await asyncio.sleep(0.05)  # The end of the body is a packet of its own.

    async with _server(answer) as (port, came_from):
        for _ in range(3):
            async with _client(port, connections) as client:
                assert await _read(client) == "Hello"
    assert len(set(came_from)) == 1


async def test_an_answer_whose_end_never_comes_is_still_whole(
    connections: OutboundConnections,
) -> None:
    async def answer(request: web.Request, response: web.StreamResponse) -> None:
        del request
        await response.write(_HELLO + b"data: [DONE]\n\n")
        await asyncio.sleep(3600)

    async with (
        _server(answer) as (port, _),
        asyncio.timeout(30),
        _client(port, connections) as client,
    ):
        assert await _read(client) == "Hello"


@pytest.mark.parametrize("limit", ["silence", "whole"])
async def test_a_stream_on_a_shared_connection_keeps_its_limits(
    connections: OutboundConnections, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    first = True

    async def answer(request: web.Request, response: web.StreamResponse) -> None:
        nonlocal first
        del request
        await response.write(_HELLO)
        while not first:
            await asyncio.sleep(0.02 if limit == "whole" else 3600)
            await response.write(b": still here\n\n")
        first = False
        await response.write(b"data: [DONE]\n\n")

    if limit == "silence":
        monkeypatch.setattr(transport, "_STREAM_SILENCE_SECONDS", 0.3)
    async with _server(answer) as (port, came_from), asyncio.timeout(30):
        async with _client(port, connections) as client:
            assert await _read(client) == "Hello"
        async with _client(
            port, connections, stream_seconds=1 if limit == "whole" else 3600
        ) as client:
            with pytest.raises(ProviderFailure, match="took too long"):
                await _read(client)
    assert len(set(came_from)) == 1, "the limits held on a connection used before"


async def test_closing_the_connections_closes_them_all_and_opens_no_more() -> None:
    connections = OutboundConnections()
    async with _server(_json) as (port, _):
        client = SecureTransport(
            f"http://127.0.0.1:{port}", allow_private_network=True, connections=_of(connections)
        )
        await client.request_json("GET", "/")
        connector = client._session.connector
        await client.aclose()
        assert connector is not None and not connector.closed, "a run's end leaves them open"
        await connections.aclose()
        assert connector.closed
        with pytest.raises(RuntimeError):
            _of(connections).borrow(True)


async def test_a_worker_that_stops_closes_its_connections(
    database: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with worker_pool(database, []) as pool:
        runtime = Runtime(pool, Vault([secrets.token_bytes(32)]))
        stopping = asyncio.Event()
        opened: list[aiohttp.BaseConnector] = []

        async def runs(push: object = None) -> None:
            del push
            assert runtime.connections is not None
            assert runtime.summaries._connections is runtime.connections
            loan = _of(runtime.connections).borrow(False)
            opened.append(loan.connector)
            stopping.set()
            try:
                await asyncio.Event().wait()
            finally:
                assert not opened[0].closed, "a run may still use them as it stops"

        monkeypatch.setattr(runtime, "serve", runs)
        async with asyncio.timeout(60):
            await host.serve(runtime, stopping)
    assert opened[0].closed


async def test_the_least_recently_used_connections_are_closed_and_none_in_use(
    connections: OutboundConnections, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport, "_SHARED_CONNECTORS", 2)
    async with _server(_json) as (port, came_from):

        async def call(thread: int) -> int:
            async with SecureTransport(
                f"http://127.0.0.1:{port}",
                allow_private_network=True,
                connections=_of(connections, thread),
            ) as client:
                await client.request_json("GET", "/")
            return came_from[-1]

        busy = _of(connections, 9).borrow(True)
        first, second = await call(1), await call(2)
        assert await call(1) == first
        third = await call(3)
        assert await call(1) == first
        assert await call(3) == third
        assert await call(2) != second, "the one used longest ago gave way"
        assert not busy.connector.closed
        assert len(connections._kept) == 3
        await busy.give_back()
        assert len(connections._kept) == 2


async def test_a_transport_that_was_never_closed_does_not_keep_its_connector(
    connections: OutboundConnections, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport, "_SHARED_CONNECTORS", 1)
    _of(connections).borrow(True)  # As a client refused right after its transport was made.
    gc.collect()
    await _of(connections, 2).borrow(True).give_back()
    assert len(connections._kept) == 1


async def test_an_idle_connection_is_closed_though_nobody_calls_again(
    connections: OutboundConnections, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport, "_SHARED_IDLE_SECONDS", 0.2)
    ended = asyncio.Event()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
        assert await reader.read() == b""
        ended.set()
        writer.close()

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server, asyncio.timeout(30):
        port = server.sockets[0].getsockname()[1]
        async with SecureTransport(
            f"http://127.0.0.1:{port}", allow_private_network=True, connections=_of(connections)
        ) as client:
            await client.request_json("GET", "/")
        await ended.wait()


async def _get(connections: OutboundConnections, origin: str, allow: bool = True) -> None:
    async with SecureTransport(
        origin, allow_private_network=allow, connections=_of(connections)
    ) as client:
        assert (await client.request_json("GET", "/")).status == 200


async def test_a_connection_idle_for_longer_than_the_limit_is_not_used_again(
    connections: OutboundConnections, monkeypatch: pytest.MonkeyPatch
) -> None:
    later = 0.0
    monkeypatch.setattr("aiohttp.connector.monotonic", lambda: time.monotonic() + later)
    async with _server(_json) as (port, came_from):
        for _ in range(2):
            await _get(connections, f"http://127.0.0.1:{port}")
        assert len(set(came_from)) == 1
        later = 16.0
        await _get(connections, f"http://127.0.0.1:{port}")
        assert len(set(came_from)) == 2


async def test_a_provider_that_moved_is_found_again_on_a_kept_connector(
    connections: OutboundConnections, monkeypatch: pytest.MonkeyPatch
) -> None:
    """aiohttp goes on using an address that refuses connections until its entry expires."""
    later = 0.0
    monkeypatch.setattr("aiohttp.connector.monotonic", lambda: time.monotonic() + later)
    address = ("::1", socket.AF_INET6)  # The server listens on the IPv4 loopback only.

    async def resolve(host: str, port: int, family: int) -> list[tuple[str, int, int]]:
        del host, family
        return [(address[0], port, address[1])]

    monkeypatch.setattr(transport, "_resolve", resolve)
    async with _server(_json) as (port, came_from):
        origin = f"http://provider.test:{port}"
        with pytest.raises(aiohttp.ClientConnectorError):
            await _get(connections, origin)
        address = ("127.0.0.1", socket.AF_INET)
        later = 11.0
        await _get(connections, origin)
        assert len(came_from) == 1
        # Where private addresses are refused, a new address is judged like the first.
        with pytest.raises((aiohttp.ClientError, OutboundBlockedError)):
            await _get(connections, origin, allow=False)
        assert len(came_from) == 1


@pytest.mark.parametrize("closes", ["while idle", "as the request arrives"])
async def test_a_kept_connection_the_provider_closes(
    connections: OutboundConnections, closes: str
) -> None:
    """One closed while idle costs nothing. One closed as a request arrives fails that request,
    which is not sent again: whether an answer had begun cannot be told."""
    asked = 0
    closed = asyncio.Event()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal asked
        try:
            for turn in range(2):
                head = (await reader.readuntil(b"\r\n\r\n")).lower()
                await reader.readexactly(int(head.split(b"content-length:")[1].split(b"\r\n")[0]))
                asked += 1
                if turn:
                    break
                body = _HELLO + b"data: [DONE]\n\n"
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
                await writer.drain()
                if closes == "while idle":
                    break
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            closed.set()

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server, asyncio.timeout(30):
        port = server.sockets[0].getsockname()[1]
        async with _client(port, connections) as client:
            assert await _read(client) == "Hello"
        if closes == "while idle":
            await closed.wait()
            await asyncio.sleep(0.2)  # The end reaches this side while nobody asks.
        else:
            async with _client(port, connections) as client:
                with pytest.raises(ProviderFailure, match="could not be reached"):
                    await _read(client)
            assert asked == 2, "it was sent once"
        async with _client(port, connections) as client:
            assert await _read(client) == "Hello"
