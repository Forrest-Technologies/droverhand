"""A connection that arrives on an address inside the sandbox range is dropped before it is read.

Ports tests/Drover.Server.Tests/Sandboxes/SandboxNetworkGuardTests.cs and adds the socket-level
checks the connection guard needs: nothing is answered, over HTTP or a WebSocket upgrade.
"""

import asyncio
import socket
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

import pytest
import uvicorn
import uvloop
from uvicorn.protocols.http.h11_impl import H11Protocol

from drover.sandboxes.host import guarded_range
from drover.sandboxes.network_guard import SandboxRange, guard_connections
from drover.startup import ListeningServer


@pytest.mark.parametrize(
    ("local", "goes_on"),
    [
        ("10.213.4.9", False),
        ("::ffff:10.213.200.1", False),
        ("10.214.0.1", True),
        ("172.18.0.3", True),
        ("127.0.0.1", True),
        ("::1", True),
        # A local address that cannot be read is no proof of being outside the range.
        ("not-an-address", False),
        ("/run/drover.sock", False),
    ],
)
def test_only_a_request_on_an_address_outside_the_range_goes_on(local: str, goes_on: bool) -> None:
    sandboxes = SandboxRange("10.213.0.0/16")

    assert sandboxes.admits(local) is goes_on
    # The second answer comes from the table and is the same.
    assert sandboxes.admits(local) is goes_on


def test_a_range_that_is_not_a_private_ipv4_block_stops_the_server() -> None:
    for block in ("", "10.213.0.1/16", "8.8.0.0/16", "fd00::/64", "10.213.0.0/30"):
        with pytest.raises(ValueError, match="subnet"):
            SandboxRange(block)


def test_nothing_is_added_where_no_sandbox_range_exists() -> None:
    assert guard_connections(H11Protocol, None) is H11Protocol
    # No Docker adapter, or no egress proxy for a sandbox network to reach: no range.
    assert guarded_range({}, has_provider=True) is None
    assert guarded_range({"DROVER_EGRESS_PORT": "8081"}, has_provider=False) is None
    block = guarded_range({"DROVER_EGRESS_PORT": "8081"}, has_provider=True)
    assert block is not None
    assert not block.admits("10.213.0.1")
    custom = guarded_range(
        {"DROVER_EGRESS_PORT": "8081", "DROVER_SANDBOX_SUBNET": " 172.30.0.0/16 "},
        has_provider=True,
    )
    assert custom is not None
    assert custom.admits("10.213.0.1")
    assert not custom.admits("172.30.9.9")


class _Transport(asyncio.Transport):
    def __init__(self, local: object) -> None:
        super().__init__({"sockname": local, "peername": ("203.0.113.9", 4000)})
        self.aborted = False

    def abort(self) -> None:
        self.aborted = True


class _Recorder(asyncio.Protocol):
    def __init__(self, **_: Any) -> None:
        self.calls: list[str] = []

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.calls.append("made")

    def connection_lost(self, exc: Exception | None) -> None:
        self.calls.append("lost")


@pytest.mark.parametrize(
    ("local", "goes_on"),
    [
        (("10.213.4.9", 8080), False),
        (("::ffff:10.213.200.1", 8080, 0, 0), False),
        (("172.18.0.3", 8080), True),
        (("127.0.0.1", 8080), True),
        # As in the reference, a connection with no local network address (a Unix socket) is on
        # no sandbox network.
        (None, True),
        ("/run/drover.sock", True),
    ],
)
def test_a_refused_connection_never_reaches_the_server_protocol(
    local: object, goes_on: bool, caplog: pytest.LogCaptureFixture
) -> None:
    guarded = guard_connections(_Recorder, SandboxRange("10.213.0.0/16"))
    protocol = guarded()
    transport = _Transport(local)

    protocol.connection_made(transport)
    protocol.connection_lost(None)

    assert transport.aborted is not goes_on
    assert protocol.calls == (["made", "lost"] if goes_on else [])
    dropped = [r for r in caplog.records if "sandbox network address was dropped" in r.message]
    assert len(dropped) == (0 if goes_on else 1)
    # The log never repeats an address a sandbox chose.
    assert all("203.0.113.9" not in r.getMessage() for r in dropped)


async def _app(
    scope: Mapping[str, Any],
    receive: Callable[[], Awaitable[dict[str, Any]]],
    send: Callable[[dict[str, Any]], Awaitable[None]],
) -> None:
    if scope["type"] == "lifespan":
        while (await receive())["type"] != "lifespan.shutdown":
            await send({"type": "lifespan.startup.complete"})
        await send({"type": "lifespan.shutdown.complete"})
        return
    assert scope["type"] == "http"
    await send({"type": "http.response.start", "status": 204, "headers": []})
    await send({"type": "http.response.body", "body": b""})


@asynccontextmanager
async def _serving(block: str, http: str) -> AsyncIterator[int]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("0.0.0.0", 0))  # noqa: S104 - the wildcard bind is the case the guard exists for
    config = uvicorn.Config(_app, log_config=None, access_log=False, http=http)
    config.load()
    config.http_protocol_class = guard_connections(config.http_protocol_class, SandboxRange(block))
    listening: asyncio.Future[list[tuple[str, int]]] = asyncio.get_running_loop().create_future()
    server = ListeningServer(config, listening.set_result)
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        # The server reports the address it really listens on, as the setup announcement needs.
        assert await asyncio.wait_for(listening, 10) == [("0.0.0.0", listener.getsockname()[1])]  # noqa: S104
        yield listener.getsockname()[1]
    finally:
        server.should_exit = True
        await task


async def _exchange(port: int, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(request)
        try:
            await writer.drain()
            return await asyncio.wait_for(reader.read(), 5)
        except ConnectionError:
            return b""
    finally:
        writer.close()


_GET = b"GET /health/live HTTP/1.1\r\nHost: drover\r\nConnection: close\r\n\r\n"
_UPGRADE = (
    b"GET /api/spaces/x/calls HTTP/1.1\r\nHost: drover\r\nConnection: Upgrade\r\n"
    b"Upgrade: websocket\r\nSec-WebSocket-Version: 13\r\n"
    b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
)


async def _refused_and_answered(http: str) -> None:
    # A forwarded address is never read: only the address the connection really arrived on.
    forged = _GET.replace(b"\r\n\r\n", b"\r\nX-Forwarded-For: 8.8.8.8\r\n\r\n")
    async with _serving("127.0.0.0/8", http) as port:
        assert await _exchange(port, _GET) == b""
        assert await _exchange(port, forged) == b""
        assert await _exchange(port, _UPGRADE) == b""
    async with _serving("10.213.0.0/16", http) as port:
        assert (await _exchange(port, _GET)).startswith(b"HTTP/1.1 204")


# The server parses with httptools and runs on uvloop where they are installed, else as before.
@pytest.mark.parametrize("loop", [asyncio.new_event_loop, uvloop.new_event_loop])
@pytest.mark.parametrize("http", ["h11", "httptools"])
def test_a_request_and_a_socket_upgrade_on_a_sandbox_address_get_no_answer_at_all(
    http: str, loop: Callable[[], asyncio.AbstractEventLoop]
) -> None:
    asyncio.run(_refused_and_answered(http), loop_factory=loop)
