"""One worker's model calls share its connections, and nothing else."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, cast

import aiohttp
import asyncpg
import pytest
from agent_framework import Content, Message, ResponseStream
from aiohttp import web
from test_first_token import answered_by, ask, provider, worker_pool
from test_run_stream import seed_runs

from drover.providers import (
    ProviderClientFactory,
    ProviderConfig,
    openai_compatible,
    resilience,
    transport,
)
from drover.providers.failures import ProviderFailure
from drover.providers.transport import OutboundBlockedError, OutboundConnections, SecureTransport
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


async def test_runs_of_two_spaces_share_a_connection_and_no_credential_or_cookie(
    database: asyncpg.Connection, connections: OutboundConnections
) -> None:
    vault = Vault([secrets.token_bytes(32)])
    keys = [secrets.token_urlsafe(16) for _ in range(2)]
    async with provider() as model, worker_pool(database, []) as pool:
        for key in keys:
            seed = await seed_runs(database, 0)
            await answered_by(database, pool, seed, vault, model.origin, key)
            run = await ask(database, seed)
            runtime = Runtime(pool, vault)
            runtime.connections = connections
            assert await Runner(pool, runtime.execute).run_one()
            assert (
                await database.fetchval("SELECT status FROM runs WHERE id=$1", run) == "completed"
            )

    assert [headers["Authorization"] for _, headers in model.requests] == [
        f"Bearer {key}" for key in keys
    ]
    # The provider set a cookie with every answer.
    assert not [headers for _, headers in model.requests if "Cookie" in headers]
    assert len(model.connections) == 1, "the second run paid for no connection of its own"


async def test_a_connection_to_a_private_address_is_not_lent_where_those_are_refused(
    connections: OutboundConnections,
) -> None:
    async with _server(_json) as (port, came_from):
        origin = f"http://localhost:{port}"
        async with SecureTransport(
            origin, allow_private_network=True, connections=connections
        ) as allowed:
            assert (await allowed.request_json("GET", "/")).status == 200
        async with SecureTransport(
            origin, allow_private_network=False, connections=connections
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
            "https://example.invalid", allow_private_network=allow, connections=connections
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
        settings: dict[str, Any] = {"allow_private_network": True, "connections": connections}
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
        connections,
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
            f"http://127.0.0.1:{port}", allow_private_network=True, connections=connections
        )
        await client.request_json("GET", "/")
        connector = client._session.connector
        await client.aclose()
        assert connector is not None and not connector.closed, "a run's end leaves them open"
        await connections.aclose()
        assert connector.closed
        with pytest.raises(RuntimeError):
            connections.guarded_connector(True)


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
            opened.append(runtime.connections.guarded_connector(False))
            stopping.set()
            try:
                await asyncio.Event().wait()
            finally:
                assert not opened[0].closed, "a run may still use them as it stops"

        monkeypatch.setattr(runtime, "serve", runs)
        async with asyncio.timeout(60):
            await host.serve(runtime, stopping)
    assert opened[0].closed
