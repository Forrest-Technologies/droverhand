from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from typing import Any, cast
from uuid import uuid4

import pytest

from drover.engine_gate import bodies
from drover.engine_gate.server import GateServer
from drover.engine_gate.settings import GateSettings
from drover.sandboxes.docker_adapter import (
    DockerAdapterError,
    DockerSandboxProvider,
    DockerSettings,
    EngineGateTransport,
    EngineReply,
    _desktop_command,
    docker_provider_from_environment,
)
from drover.sandboxes.protocol import Command, Spec


class FakeEngineGate:
    def __init__(self) -> None:
        self.container: dict[str, Any] | None = None
        self.volume: dict[str, Any] | None = None
        self.requests: list[tuple[str, str, Mapping[str, object] | None]] = []
        self.exec_id = "a" * 64

    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply:
        self.requests.append((method, path, body))
        if method == "GET" and "/containers/" in path and path.endswith("/json"):
            return EngineReply(
                200 if self.container else 404,
                json.dumps(self.container or {}).encode(),
            )
        if method == "POST" and path.endswith("/volumes/create"):
            assert body is not None
            self.volume = {"Labels": body["Labels"]}
            return EngineReply(201, b"{}")
        if method == "GET" and "/volumes/" in path:
            return EngineReply(
                200 if self.volume else 404,
                json.dumps(self.volume or {}).encode(),
            )
        if method == "POST" and "/containers/create?name=" in path:
            assert body is not None
            self.container = {
                "Config": {"Labels": body["Labels"]},
                "State": {"Running": False},
            }
            return EngineReply(201, b'{"Id":"container"}')
        if method == "POST" and path.endswith(("/start", "/restart?t=10")):
            assert self.container is not None
            self.container["State"] = {"Running": True}
            return EngineReply(204, b"")
        if method == "POST" and path.endswith("/stop?t=10"):
            assert self.container is not None
            self.container["State"] = {"Running": False}
            return EngineReply(204, b"")
        if method == "POST" and path.endswith("/exec"):
            return EngineReply(201, json.dumps({"Id": self.exec_id}).encode())
        if method == "GET" and path.endswith(f"/exec/{self.exec_id}/json"):
            return EngineReply(200, b'{"ExitCode":0}')
        if method == "DELETE" and "/containers/" in path:
            self.container = None
            return EngineReply(204, b"")
        if method == "DELETE" and "/volumes/" in path:
            self.volume = None
            return EngineReply(204, b"")
        raise AssertionError((method, path, body))

    async def hijack(
        self, path: str, body: Mapping[str, object], stdin: bytes | None
    ) -> AsyncIterator[bytes]:
        assert path.endswith(f"/exec/{self.exec_id}/start")
        assert body == {"Detach": False, "Tty": False}
        assert stdin is None
        data = b"synthetic output"
        yield bytes([1, 0, 0, 0]) + len(data).to_bytes(4, "big") + data


class RefusingCreateGate(FakeEngineGate):
    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply:
        if method == "POST" and "/containers/create?name=" in path:
            self.requests.append((method, path, body))
            return EngineReply(500, b"refused")
        return await super().request(method, path, body)


class AmbiguousCreateGate(FakeEngineGate):
    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply:
        if method == "POST" and "/containers/create?name=" in path:
            await super().request(method, path, body)
            raise DockerAdapterError("synthetic lost response")
        return await super().request(method, path, body)


async def test_docker_adapter_uses_only_gate_allowlisted_shapes() -> None:
    gate = FakeEngineGate()
    provider = DockerSandboxProvider(gate, DockerSettings(desktop_image=""))
    space, group, key = uuid4(), uuid4(), uuid4()
    spec = Spec(space, group, key, "off", (), None, False, 2, 512, 300)
    handle = await provider.create(spec)
    assert handle.provider_id == "drover-" + key.hex
    create = next(body for method, path, body in gate.requests if "/containers/create" in path)
    assert create is not None
    encoded = json.dumps(create, separators=(",", ":")).encode()
    assert bodies.container_create(encoded, handle.provider_id, GateSettings()) is None

    output = [item async for item in provider.run(handle, Command("printf", ("ok",), 10))]
    assert [(item.stream, item.data, item.exit_code) for item in output] == [
        ("stdout", b"synthetic output", None),
        ("exit", b"", 0),
    ]
    exec_body = next(body for method, path, body in gate.requests if path.endswith("/exec"))
    assert exec_body is not None
    assert bodies.exec_create(json.dumps(exec_body).encode(), GateSettings()) is None

    await provider.pause(handle)
    resumed = await provider.resume(handle, 300)
    assert resumed.was_paused
    await provider.destroy(handle)
    assert gate.container is None


def test_docker_factory_is_disabled_without_gate_and_injectable_for_tests() -> None:
    assert docker_provider_from_environment(lambda _: None) is None
    gate = FakeEngineGate()
    assert docker_provider_from_environment(lambda _: None, transport=gate) is not None


async def test_refused_container_create_removes_its_owned_volume() -> None:
    gate = RefusingCreateGate()
    provider = DockerSandboxProvider(gate, DockerSettings(desktop_image=""))
    spec = Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)

    with pytest.raises(DockerAdapterError):
        await provider.create(spec)

    assert gate.volume is None


async def test_ambiguous_container_create_recovers_the_matching_container() -> None:
    gate = AmbiguousCreateGate()
    provider = DockerSandboxProvider(gate, DockerSettings(desktop_image=""))
    spec = Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)

    handle = await provider.create(spec)

    assert handle.provider_id == "drover-" + spec.idempotency_key.hex
    assert gate.container is not None and gate.container["State"] == {"Running": True}


def test_pointer_hold_has_process_independent_safety_release() -> None:
    down = _desktop_command({"kind": "down", "x": 10, "y": 20, "button": "left"})
    up = _desktop_command({"kind": "up", "x": 11, "y": 21, "button": "left"})

    assert down.program == "/bin/bash"
    assert "sleep 15" in down.arguments[1]
    assert "/run/drover/pointer-$3.pid" in down.arguments[1]
    assert up.timeout_seconds == 10
    assert "kill --" in up.arguments[1]


async def test_adapter_requests_cross_the_real_gate_policy() -> None:
    seen: list[tuple[str, bytes]] = []

    async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head, body = await _read_request(reader)
        first = head.partition(b"\r\n")[0].decode("ascii")
        seen.append((first, body))
        if first.startswith("GET /v1.47/containers/"):
            status, response = "404 Not Found", b"{}"
        elif first.startswith("GET /_ping"):
            status, response = "200 OK", b"OK"
        elif "/volumes/create " in first:
            status, response = "201 Created", b"{}"
        elif "/containers/create?name=" in first:
            status, response = "201 Created", b'{"Id":"container"}'
        elif first.endswith("/start HTTP/1.1"):
            status, response = "204 No Content", b""
        else:
            raise AssertionError(first)
        writer.write(
            f"HTTP/1.1 {status}\r\nContent-Length: {len(response)}\r\nConnection: close\r\n\r\n".encode()
            + response
        )
        await writer.drain()
        writer.close()

    upstream_server = await asyncio.start_server(upstream, "127.0.0.1", 0)
    upstream_port = cast(tuple[str, int], upstream_server.sockets[0].getsockname())[1]

    async def open_upstream() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        return await asyncio.open_connection("127.0.0.1", upstream_port)

    gate = GateServer(GateSettings(), open_upstream)
    gate_server = await _serve_gate(gate)
    gate_port = cast(tuple[str, int], gate_server.sockets[0].getsockname())[1]
    provider = DockerSandboxProvider(
        EngineGateTransport(f"http://127.0.0.1:{gate_port}"),
        DockerSettings(desktop_image=""),
    )
    try:
        await provider.check()
        await provider.create(Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300))
    finally:
        await provider.close()
        gate_server.close()
        upstream_server.close()
        await gate_server.wait_closed()
        await upstream_server.wait_closed()

    first, container = next(item for item in seen if "/containers/create?name=" in item[0])
    name = first.partition("?name=")[2].partition(" ")[0]
    assert bodies.container_create(container, name, GateSettings()) is None


async def _read_request(reader: asyncio.StreamReader) -> tuple[bytes, bytes]:
    head = await reader.readuntil(b"\r\n\r\n")
    length = 0
    for line in head.decode("latin-1").split("\r\n"):
        if line.casefold().startswith("content-length:"):
            length = int(line.partition(":")[2].strip())
    return head, await reader.readexactly(length)


async def _serve_gate(gate: GateServer) -> asyncio.Server:
    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await gate.serve(reader, writer, "127.0.0.1")
        finally:
            await GateServer.finish(reader, writer)
            writer.close()
            await writer.wait_closed()

    return await asyncio.start_server(serve, "127.0.0.1", 0)
