import asyncio
import ipaddress
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import cast

import pytest

from drover.engine_gate.server import REFUSAL_SENTENCE, GateServer
from drover.engine_gate.service import GateService
from drover.engine_gate.settings import GateAddresses, GateSettings

NAME = "drover-" + "a" * 32


def container() -> bytes:
    return json.dumps(
        {
            "Image": "image:test",
            "User": "user",
            "Cmd": ["sleep", "1"],
            "Env": [],
            "Labels": {"drover.managed": "true"},
            "HostConfig": {
                "Memory": 1024,
                "MemorySwap": 1024,
                "NanoCpus": 1_000_000_000,
                "PidsLimit": 32,
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges"],
                "ReadonlyRootfs": True,
                "NetworkMode": "none",
                "Privileged": False,
                "Mounts": [{"Type": "volume", "Source": NAME, "Target": "/home/user"}],
                "RestartPolicy": {"Name": "no"},
            },
        },
        separators=(",", ":"),
    ).encode()


def post(target: str, body: bytes, extra_headers: bytes = b"") -> bytes:
    return (
        f"POST {target} HTTP/1.1\r\nHost: gate\r\nContent-Length: {len(body)}\r\n".encode()
        + extra_headers
        + b"\r\n"
        + body
    )


async def read_request(reader: asyncio.StreamReader) -> tuple[bytes, bytes]:
    head = await reader.readuntil(b"\r\n\r\n")
    length = 0
    for line in head.decode("latin-1").split("\r\n"):
        if line.casefold().startswith("content-length:"):
            length = int(line.partition(":")[2].strip())
    return head, await reader.readexactly(length)


async def exchange(
    request: bytes,
    upstream_handler: Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]],
) -> bytes:
    upstream_server = await asyncio.start_server(upstream_handler, "127.0.0.1", 0)
    upstream_port = cast(tuple[str, int], upstream_server.sockets[0].getsockname())[1]

    async def open_upstream() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        return await asyncio.open_connection("127.0.0.1", upstream_port)

    gate = GateServer(GateSettings(images=("image:test",)), open_upstream)

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await gate.serve(reader, writer, "127.0.0.1")
        finally:
            await GateServer.finish(reader, writer)
            writer.close()
            await writer.wait_closed()

    gate_server = await asyncio.start_server(serve, "127.0.0.1", 0)
    gate_port = cast(tuple[str, int], gate_server.sockets[0].getsockname())[1]
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", gate_port)
        writer.write(request)
        await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()
        answer = await asyncio.wait_for(reader.read(), timeout=3)
        writer.close()
        await writer.wait_closed()
        return answer
    finally:
        gate_server.close()
        upstream_server.close()
        await gate_server.wait_closed()
        await upstream_server.wait_closed()


async def test_allowed_request_is_forwarded_once_with_body_unchanged() -> None:
    seen: asyncio.Future[tuple[bytes, bytes]] = asyncio.get_running_loop().create_future()

    async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        seen.set_result(await read_request(reader))
        writer.write(b"HTTP/1.1 201 Created\r\nContent-Length: 2\r\n\r\n{}")
        await writer.drain()
        writer.close()

    body = container()
    answer = await exchange(post(f"/containers/create?name={NAME}", body), upstream)
    head, forwarded_body = await seen

    assert head.startswith(f"POST /containers/create?name={NAME} HTTP/1.1\r\n".encode())
    assert b"Connection: close" in head
    assert forwarded_body == body
    assert answer.startswith(b"HTTP/1.1 201") and answer.endswith(b"{}")


@pytest.mark.parametrize(
    "raw_request",
    [
        b"POST /containers/create HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
        b"POST /containers/create HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\n{}",
        b"GET http://engine/_ping HTTP/1.1\r\n\r\n",
        b"GET /_ping HTTP/2\r\n\r\n",
        b"POST /_ping HTTP/1.1\r\nContent-Length: 99999999\r\n\r\n",
    ],
)
async def test_ambiguous_requests_get_fixed_refusal(raw_request: bytes) -> None:
    async def no_upstream(_: asyncio.StreamReader, __: asyncio.StreamWriter) -> None:
        raise AssertionError("A refused request reached the upstream server")

    answer = await exchange(raw_request, no_upstream)

    assert answer.startswith(b"HTTP/1.1 403")
    assert answer.endswith(REFUSAL_SENTENCE.encode())


async def test_version_prefix_does_not_bypass_body_checks() -> None:
    body = json.loads(container())
    body["HostConfig"]["Privileged"] = True

    async def no_upstream(_: asyncio.StreamReader, __: asyncio.StreamWriter) -> None:
        raise AssertionError("A refused request reached the upstream server")

    answer = await exchange(
        post(f"/v1.45/containers/create?name={NAME}", json.dumps(body).encode()),
        no_upstream,
    )

    assert answer.startswith(b"HTTP/1.1 403")


async def test_unknown_route_forwards_only_the_first_request() -> None:
    seen: asyncio.Future[tuple[bytes, bytes]] = asyncio.get_running_loop().create_future()

    async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        seen.set_result(await read_request(reader))
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK")
        await writer.drain()
        writer.close()

    second = post(f"/containers/create?name={NAME}", container())
    answer = await exchange(b"GET /_ping HTTP/1.1\r\nHost: gate\r\n\r\n" + second, upstream)
    head, forwarded_body = await seen

    assert head.startswith(b"GET /_ping HTTP/1.1")
    assert forwarded_body == b""
    assert answer.endswith(b"OK")


async def test_exec_101_relays_extra_input_and_output() -> None:
    seen_input: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()

    async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head, body = await read_request(reader)
        assert b"Connection: Upgrade" in head and body == b'{"Detach":false}'
        writer.write(b"HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n")
        await writer.drain()
        seen_input.set_result(await reader.readexactly(5))
        writer.write(b"OUTPUT")
        await writer.drain()
        writer.close()

    body = b'{"Detach":false}'
    request = post(
        "/exec/" + "b" * 64 + "/start",
        body,
        b"Connection: Upgrade\r\nUpgrade: tcp\r\n",
    )
    answer = await exchange(request + b"INPUT", upstream)

    assert await seen_input == b"INPUT"
    assert answer.startswith(b"HTTP/1.1 101") and answer.endswith(b"OUTPUT")


async def test_exec_non_101_does_not_relay_trailing_request() -> None:
    rest: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()

    async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await read_request(reader)
        writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.write_eof()
        rest.set_result(await asyncio.wait_for(reader.read(), timeout=1))
        writer.close()

    body = b'{"Detach":false}'
    request = post(
        "/exec/" + "b" * 64 + "/start",
        body,
        b"Connection: Upgrade\r\nUpgrade: tcp\r\n",
    )
    answer = await exchange(
        request + post(f"/containers/create?name={NAME}", container()), upstream
    )

    assert answer.startswith(b"HTTP/1.1 404")
    assert await rest == b""


async def test_address_cache_accepts_only_resolved_peer() -> None:
    addresses = GateAddresses(("server",), 2375, "proxy:2375")
    addresses._known = frozenset({ipaddress.ip_address("127.0.0.1")})
    addresses._asked = datetime.now(UTC)

    assert await addresses.is_allowed("127.0.0.1")
    assert not await addresses.is_allowed("127.0.0.2")
    assert not await addresses.is_allowed(None)


class _FakeWriter:
    def __init__(self) -> None:
        self.closed = False

    def get_extra_info(self, name: str) -> tuple[str, int] | None:
        return ("127.0.0.1", 1234) if name == "peername" else None

    def close(self) -> None:
        self.closed = True

    def can_write_eof(self) -> bool:
        return True

    def write_eof(self) -> None:
        return None

    async def drain(self) -> None:
        return None

    async def wait_closed(self) -> None:
        return None


async def test_connection_ceiling_drops_without_serving(caplog: pytest.LogCaptureFixture) -> None:
    async def never_open() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        raise AssertionError("The gate should not serve an over-limit connection")

    addresses = GateAddresses(("server",), 2375, "proxy:2375")
    addresses._known = frozenset({ipaddress.ip_address("127.0.0.1")})
    addresses._asked = datetime.now(UTC)
    service = GateService(GateServer(GateSettings(), never_open), addresses)
    service._active = service.max_connections
    fake = _FakeWriter()

    with caplog.at_level(logging.WARNING):
        await service._accept(asyncio.StreamReader(), cast(asyncio.StreamWriter, fake))

    assert fake.closed
    assert "dropped a connection" in caplog.text


class _BlockingAddresses(GateAddresses):
    def __init__(self) -> None:
        super().__init__(("server",), 2375, "proxy:2375")
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

    async def is_allowed(self, peer: str | None) -> bool:
        self.calls += 1
        self.entered.set()
        await self.release.wait()
        return peer == "127.0.0.1"


class _ImmediateGate:
    def __init__(self) -> None:
        self.calls = 0

    async def serve(
        self,
        _reader: asyncio.StreamReader,
        _writer: asyncio.StreamWriter,
        _peer: str,
    ) -> None:
        self.calls += 1


async def test_slot_is_reserved_before_blocked_dns_and_released_after_cleanup() -> None:
    addresses = _BlockingAddresses()
    gate = _ImmediateGate()
    service = GateService(cast(GateServer, gate), addresses)
    service.max_connections = 1
    first_reader = asyncio.StreamReader()
    first_reader.feed_eof()
    first_writer = _FakeWriter()
    second_writer = _FakeWriter()

    first = asyncio.create_task(
        service._accept(first_reader, cast(asyncio.StreamWriter, first_writer))
    )
    await addresses.entered.wait()
    await service._accept(asyncio.StreamReader(), cast(asyncio.StreamWriter, second_writer))

    assert second_writer.closed
    assert addresses.calls == 1
    assert gate.calls == 0
    addresses.release.set()
    await first
    assert first_writer.closed
    assert gate.calls == 1
    assert service._active == 0


async def test_header_and_body_share_one_read_deadline() -> None:
    opened = False

    async def open_upstream() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        nonlocal opened
        opened = True
        raise AssertionError("A timed-out request must not open upstream")

    gate = GateServer(GateSettings(images=("image:test",)), open_upstream)
    gate.read_limit = 0.05

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await gate.serve(reader, writer, "127.0.0.1")
        await GateServer.finish(reader, writer)
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = cast(tuple[str, int], server.sockets[0].getsockname())[1]
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        body = container()
        head, _, _ = post(f"/containers/create?name={NAME}", body).partition(b"\r\n\r\n")
        await asyncio.sleep(0.03)
        writer.write(head + b"\r\n\r\n")
        await writer.drain()
        await asyncio.sleep(0.03)
        writer.write(body)
        await writer.drain()
        writer.write_eof()
        await asyncio.wait_for(reader.read(), timeout=1)
        writer.close()
        await writer.wait_closed()
    finally:
        server.close()
        await server.wait_closed()

    assert not opened


async def _refused(raw_request: bytes) -> bytes:
    async def no_upstream(_: asyncio.StreamReader, __: asyncio.StreamWriter) -> None:
        raise AssertionError("A refused request reached the upstream server")

    return await exchange(raw_request, no_upstream)


def _privileged() -> bytes:
    body = json.loads(container())
    body["HostConfig"]["Privileged"] = True
    return json.dumps(body).encode()


@pytest.mark.parametrize(
    "target",
    [
        "/containers/%63reate?name={name}",
        "/containers/creat%65?name={name}",
        "/%63ontainers/create?name={name}",
        "/containers%2Fcreate?name={name}",
        "/containers/./create?name={name}",
        "/containers/x/../create?name={name}",
        "//containers/create?name={name}",
        "/containers//create?name={name}",
        "/containers/create/?name={name}",
        "/containers/create;x?name={name}",
        "/containers/create#x?name={name}",
        "/containers\\create?name={name}",
        "/v1/containers/create?name={name}",
        "/v1.2.3/containers/create?name={name}",
        "/v./containers/create?name={name}",
        "/v1.45/v1.45/containers/create?name={name}",
        "/V1.45/containers/create?name={name}",
        "/Containers/Create?name={name}",
        "/v1.45/containers/%63reate?name={name}",
        "/v1%2E45/containers/create?name={name}",
    ],
)
async def test_no_other_spelling_of_the_create_path_skips_the_body_rules(target: str) -> None:
    answer = await _refused(post(target.format(name=NAME), _privileged()))

    assert answer.startswith(b"HTTP/1.1 403")
    assert answer.endswith(REFUSAL_SENTENCE.encode())


@pytest.mark.parametrize(
    "raw_request",
    [
        post(f"/containers/drover-{'a' * 32}/%65xec", b'{"Cmd":["id"],"Privileged":true}'),
        post(f"/v1/containers/drover-{'a' * 32}/exec", b'{"Cmd":["id"],"Privileged":true}'),
        post("/containers/drover/exec", b'{"Cmd":["id"]}'),
        post(f"/containers/{'b' * 64}/exec", b'{"Cmd":["id"]}'),
        post("/volumes/%63reate", b'{"Name":"x","Driver":"local"}'),
        post("/networks/%63reate", b'{"Name":"x","Driver":"host"}'),
        post(f"/networks/drover-net-{'a' * 32}/%63onnect", b'{"Container":"db"}'),
        post("/build?networkmode=host", b""),
        post("/images/create?fromImage=evil", b""),
        post("/commit?container=db", b""),
        post("/swarm/init", b"{}"),
        post("/services/create", b"{}"),
        post("/plugins/pull?remote=evil", b""),
        post("/containers/db/start", b""),
        post("/containers/db/kill", b""),
        post(f"/containers/drover-{'a' * 32}/update", b'{"Memory":0}'),
        post(f"/containers/drover-{'a' * 32}/rename?name=docker-proxy", b""),
        post(f"/containers/drover-{'a' * 32}/rename", b""),
        post("/containers/prune", b""),
        b"PUT /containers/drover-"
        + b"a" * 32
        + b"/archive?path=/ HTTP/1.1\r\nContent-Length: 0\r\n\r\n",
        b"GET /containers/db/json HTTP/1.1\r\n\r\n",
        b"GET /containers/drover-" + b"a" * 32 + b"/archive?path=/etc HTTP/1.1\r\n\r\n",
        b"GET /containers/drover-" + b"a" * 32 + b"/%6Ason HTTP/1.1\r\n\r\n",
        b"GET /secrets HTTP/1.1\r\n\r\n",
        b"GET /info HTTP/1.1\r\n\r\n",
        b"GET /events HTTP/1.1\r\n\r\n",
        b"GET /images/x/get HTTP/1.1\r\n\r\n",
        b"DELETE /containers/db?force=true HTTP/1.1\r\n\r\n",
        b"DELETE /images/x HTTP/1.1\r\n\r\n",
        b"DELETE /networks/bridge HTTP/1.1\r\n\r\n",
        b"HEAD /containers/db/archive?path=/ HTTP/1.1\r\n\r\n",
        b"PATCH /_ping HTTP/1.1\r\n\r\n",
    ],
)
async def test_a_call_the_adapter_never_makes_is_refused(raw_request: bytes) -> None:
    answer = await _refused(raw_request)

    assert answer.startswith(b"HTTP/1.1 403")
    assert answer.endswith(REFUSAL_SENTENCE.encode())


@pytest.mark.parametrize(
    "raw_request",
    [
        b"GET /_ping HTTP/1.1\r\n\r\n",
        b"GET /v1.47/containers/drover-" + b"a" * 32 + b"/json HTTP/1.1\r\n\r\n",
        b"GET /v1.47/volumes/drover-" + b"a" * 32 + b" HTTP/1.1\r\n\r\n",
        b"GET /v1.47/networks?filters=%7B%22label%22%3A%5B%22drover.managed%3Dtrue%22%5D%7D HTTP/1.1"
        + b"\r\n\r\n",
        b"GET /v1.47/networks/drover-net-" + b"a" * 32 + b" HTTP/1.1\r\n\r\n",
        b"GET /v1.47/exec/" + b"c" * 64 + b"/json HTTP/1.1\r\n\r\n",
        post(f"/v1.47/containers/drover-{'a' * 32}/start", b""),
        post(f"/v1.47/containers/drover-{'a' * 32}/stop?t=10", b""),
        post(f"/v1.47/containers/drover-{'a' * 32}/rename?name=drover-{'b' * 32}", b""),
        b"DELETE /v1.47/containers/drover-" + b"a" * 32 + b"?force=true HTTP/1.1\r\n\r\n",
        b"DELETE /v1.47/volumes/drover-" + b"a" * 32 + b" HTTP/1.1\r\n\r\n",
        b"DELETE /v1.47/networks/drover-net-" + b"a" * 32 + b" HTTP/1.1\r\n\r\n",
    ],
)
async def test_every_call_without_a_body_rule_that_the_adapter_makes_goes_on(
    raw_request: bytes,
) -> None:
    seen: asyncio.Future[tuple[bytes, bytes]] = asyncio.get_running_loop().create_future()

    async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        seen.set_result(await read_request(reader))
        writer.write(b"HTTP/1.1 204 No Content\r\n\r\n")
        await writer.drain()
        writer.close()

    answer = await exchange(raw_request, upstream)
    head, _ = await seen

    assert head.split(b"\r\n")[0] == raw_request.split(b"\r\n")[0]
    assert answer.startswith(b"HTTP/1.1 204")
