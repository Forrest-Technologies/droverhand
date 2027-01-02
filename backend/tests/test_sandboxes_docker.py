from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote
from uuid import UUID, uuid4

import pytest

from drover.engine_gate import bodies
from drover.engine_gate.server import GateServer
from drover.engine_gate.settings import GateSettings
from drover.sandboxes import docker_adapter
from drover.sandboxes.docker_adapter import (
    DockerAdapterError,
    DockerSandboxProvider,
    DockerSettings,
    EngineGateTransport,
    EngineReply,
    _desktop_command,
    docker_provider_from_environment,
)
from drover.sandboxes.protocol import (
    Command,
    HeldButtonsError,
    LetGo,
    Output,
    SandboxGoneError,
    SandboxInfo,
    SandboxPathMissingError,
    Spec,
)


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


class NetworkGate(FakeEngineGate):
    def __init__(self) -> None:
        super().__init__()
        self.server_id = "b" * 64
        self.networks: dict[str, dict[str, Any]] = {}

    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply:
        self.requests.append((method, path, body))
        if method == "GET" and "/containers/json?filters=" in path:
            wanted = json.loads(unquote(path.partition("filters=")[2]))
            rows = [{"Id": self.server_id}] if wanted == {"name": ["^/drover$"]} else []
            return EngineReply(200, json.dumps(rows).encode())
        if method == "GET" and "/networks?filters=" in path:
            return EngineReply(200, json.dumps(list(self.networks.values())).encode())
        if method == "GET" and "/networks/" in path:
            name = path.rsplit("/", 1)[-1]
            found = self.networks.get(name)
            return EngineReply(200 if found else 404, json.dumps(found or {}).encode())
        if method == "POST" and path.endswith("/networks/create"):
            assert body is not None
            name = cast(str, body["Name"])
            self.networks[name] = {
                "Name": name,
                "Id": uuid4().hex + uuid4().hex,
                "Driver": body["Driver"],
                "Internal": body["Internal"],
                "Labels": body["Labels"],
                "IPAM": body["IPAM"],
                "Containers": {},
            }
            return EngineReply(201, b"{}")
        if method == "POST" and path.endswith("/connect"):
            assert body is not None
            name = path.rsplit("/", 2)[-2]
            self.networks[name]["Containers"][cast(str, body["Container"])] = {}
            return EngineReply(200, b"{}")
        if method == "POST" and path.endswith("/disconnect"):
            assert body is not None
            name = path.rsplit("/", 2)[-2]
            self.networks[name]["Containers"].pop(cast(str, body["Container"]), None)
            return EngineReply(200, b"{}")
        if method == "DELETE" and "/networks/" in path:
            self.networks.pop(path.rsplit("/", 1)[-1], None)
            return EngineReply(204, b"")
        reply = await super().request(method, path, body)
        if method == "POST" and "/containers/create?name=" in path:
            assert self.container is not None and body is not None
            self.container["HostConfig"] = body["HostConfig"]
        return reply


class TransitionGate(NetworkGate):
    def __init__(self) -> None:
        super().__init__()
        self.containers: dict[str, dict[str, Any]] = {}

    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply:
        if method == "GET" and "/containers/json?filters=" in path:
            return await super().request(method, path, body)
        if method == "GET" and "/containers/" in path and path.endswith("/json"):
            name = path.rsplit("/", 2)[-2]
            found = self.containers.get(name)
            return EngineReply(200 if found else 404, json.dumps(found or {}).encode())
        if method == "POST" and "/containers/create?name=" in path:
            assert body is not None
            name = path.partition("?name=")[2]
            self.containers[name] = {
                "Config": {
                    "Image": body["Image"],
                    "User": body["User"],
                    "Cmd": body["Cmd"],
                    "Env": body["Env"],
                    "Labels": body["Labels"],
                },
                "HostConfig": body["HostConfig"],
                "State": {"Running": False},
            }
            return EngineReply(201, b'{"Id":"container"}')
        if method == "POST" and "/rename?name=" in path:
            old = path.partition("/containers/")[2].partition("/rename")[0]
            new = path.partition("?name=")[2]
            found = self.containers.pop(old, None)
            if found is None:
                return EngineReply(404, b"{}")
            self.containers[new] = found
            return EngineReply(204, b"")
        if method == "POST" and path.endswith(("/start", "/stop?t=10")):
            name = path.partition("/containers/")[2].partition("/")[0]
            found = self.containers.get(name)
            if found is None:
                return EngineReply(404, b"{}")
            mode = found["HostConfig"]["NetworkMode"]
            if path.endswith("/start") and mode != "none":
                network = self.networks[mode]
                # A stopped container keeps its endpoint ID even after Docker drops it
                # from the network's list of active members.
                endpoints = found.setdefault("NetworkSettings", {}).setdefault("Networks", {})
                endpoint = endpoints.setdefault(mode, {"NetworkID": network["Id"]})
                if endpoint["NetworkID"] != network["Id"]:
                    return EngineReply(404, b'{"message":"network not found"}')
            found["State"] = {"Running": path.endswith("/start")}
            return EngineReply(204, b"")
        if method == "DELETE" and "/containers/" in path:
            name = path.partition("/containers/")[2].partition("?")[0]
            self.containers.pop(name, None)
            return EngineReply(204, b"")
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


@pytest.mark.parametrize("access", ["allowlist", "open"])
async def test_networked_sandbox_reaches_only_injected_egress_proxy(access: str) -> None:
    gate = NetworkGate()
    issued: list[UUID] = []

    def issue(identifier: UUID) -> str:
        issued.append(identifier)
        return "opaque-egress-token"

    provider = DockerSandboxProvider(
        gate,
        DockerSettings(desktop_image="", egress_port=8080),
        issue,
    )
    key = uuid4()
    spec = Spec(
        uuid4(),
        uuid4(),
        key,
        access,
        ("example.test",),
        None,
        False,
        2,
        512,
        300,
        {"HTTP_PROXY": "http://untrusted.test", "SAFE_SETTING": "yes"},
    )
    with pytest.raises(DockerAdapterError):
        await provider.create(spec)
    assert await provider.settle()
    assert provider.capabilities.networks == frozenset({"off", "allowlist", "open"})
    assert provider.capabilities.can_lock_egress

    handle = await provider.create(spec)
    network = f"drover-net-{key.hex}"
    create_network = next(
        body for method, path, body in gate.requests if path.endswith("/networks/create")
    )
    assert create_network is not None
    assert bodies.network_create(json.dumps(create_network).encode()) is None
    connect = next(body for method, path, body in gate.requests if path.endswith("/connect"))
    assert connect is not None
    assert bodies.network_connect(json.dumps(connect).encode(), GateSettings()) is None
    create = next(body for method, path, body in gate.requests if "/containers/create" in path)
    assert create is not None
    host = cast(dict[str, object], create["HostConfig"])
    assert host["NetworkMode"] == network
    environment = cast(list[str], create["Env"])
    expected = f"http://sbx-{key}:opaque-egress-token@drover-egress:8080"
    assert f"HTTPS_PROXY={expected}" in environment
    assert "SAFE_SETTING=yes" in environment
    assert not any("untrusted.test" in item for item in environment)
    assert not any("example.test" in item for item in environment)
    assert issued == [key]
    assert "opaque-egress-token" not in json.dumps(create["Labels"])
    await provider.destroy(handle)
    assert network not in gate.networks


async def test_network_settler_repairs_live_and_removes_leftover_networks() -> None:
    gate = NetworkGate()
    live_key, stale_key = uuid4(), uuid4()
    live = f"drover-net-{live_key.hex}"
    stale = f"drover-net-{stale_key.hex}"
    gate.networks[live] = {
        "Name": live,
        "Driver": "bridge",
        "Internal": True,
        "Labels": {"drover.managed": "true", "drover.key": str(live_key)},
        "IPAM": {"Config": [{"Subnet": "10.213.0.0/29"}]},
        "Containers": {"c" * 64: {}},
    }
    gate.networks[stale] = {
        "Name": stale,
        "Driver": "bridge",
        "Internal": True,
        "Labels": {"drover.managed": "true", "drover.key": str(stale_key)},
        "IPAM": {"Config": [{"Subnet": "10.213.0.8/29"}]},
        "Containers": {gate.server_id: {}},
    }
    provider = DockerSandboxProvider(
        gate, DockerSettings(desktop_image="", egress_port=8080), lambda _: "token"
    )
    assert await provider.settle()
    assert gate.server_id in gate.networks[live]["Containers"]
    assert stale not in gate.networks


async def test_network_settler_keeps_another_process_recent_creation() -> None:
    gate = NetworkGate()
    key = uuid4()
    name = f"drover-net-{key.hex}"
    gate.networks[name] = {
        "Name": name,
        "Driver": "bridge",
        "Internal": True,
        "Labels": {
            "drover.managed": "true",
            "drover.key": str(key),
            "drover.created": datetime.now(UTC).isoformat(),
        },
        "IPAM": {"Config": [{"Subnet": "10.213.0.16/29"}]},
        "Containers": {gate.server_id: {}},
    }
    provider = DockerSandboxProvider(
        gate, DockerSettings(desktop_image="", egress_port=8080), lambda _: "token"
    )
    assert await provider.settle()
    assert name in gate.networks


async def test_settle_preserves_a_paused_containers_network_until_the_container_is_gone() -> None:
    gate = TransitionGate()
    provider = DockerSandboxProvider(gate, DockerSettings(egress_port=8080), lambda _: uuid4().hex)
    assert await provider.settle()
    spec = Spec(uuid4(), uuid4(), uuid4(), "open", (), None, True, 2, 512, 300)
    handle = replace(await provider.create(spec), recovery_spec=spec)
    await provider.pause(handle)
    name = f"drover-net-{spec.idempotency_key.hex}"
    network = gate.networks[name]
    network["Labels"].pop("drover.created")
    container = gate.containers[handle.provider_id]
    assert await provider.settle()
    assert gate.networks[name] is network
    assert gate.server_id in network["Containers"]
    assert (await provider.resume(handle, 300)).was_paused
    assert gate.containers[handle.provider_id] is container
    await provider.pause(handle)
    gate.containers.clear()
    assert await provider.settle()
    assert name not in gate.networks


@pytest.mark.parametrize("already_recreated", [False, True])
async def test_resume_replaces_a_stale_network_endpoint_and_keeps_home(
    already_recreated: bool,
) -> None:
    gate = TransitionGate()
    provider = DockerSandboxProvider(gate, DockerSettings(egress_port=8080), lambda _: uuid4().hex)
    assert await provider.settle()
    spec = Spec(uuid4(), uuid4(), uuid4(), "allowlist", ("example.test",), None, True, 2, 512, 300)
    handle = replace(await provider.create(spec), recovery_spec=spec)
    await provider.pause(handle)
    name = handle.provider_id
    network = f"drover-net-{spec.idempotency_key.hex}"
    original = gate.containers[name]
    home = gate.volume
    assert home is not None
    if already_recreated:
        gate.networks[network]["Id"] = uuid4().hex + uuid4().hex
    else:
        gate.networks.clear()
    resumed = await provider.resume(handle, 300)
    assert resumed.was_paused and await provider.describe(resumed) == SandboxInfo("running")
    assert gate.volume is home and list(gate.containers) == [name]
    current = gate.containers[name]
    assert current is not original
    assert current["HostConfig"]["Mounts"] == original["HostConfig"]["Mounts"]
    endpoint = current["NetworkSettings"]["Networks"][network]
    assert endpoint["NetworkID"] == gate.networks[network]["Id"]
    assert gate.server_id in gate.networks[network]["Containers"]


async def test_stale_endpoint_recovery_refuses_a_foreign_home_and_rolls_back_on_failure() -> None:
    class RefuseReplacement(TransitionGate):
        refuse = False

        async def request(
            self, method: str, path: str, body: Mapping[str, object] | None = None
        ) -> EngineReply:
            if self.refuse and method == "POST" and "/containers/create?" in path:
                return EngineReply(500, b"refused")
            return await super().request(method, path, body)

    gate = RefuseReplacement()
    provider = DockerSandboxProvider(gate, DockerSettings(egress_port=8080), lambda _: uuid4().hex)
    assert await provider.settle()
    spec = Spec(uuid4(), uuid4(), uuid4(), "open", (), None, False, 2, 512, 300)
    handle = replace(await provider.create(spec), recovery_spec=spec)
    await provider.pause(handle)
    original = gate.containers[handle.provider_id]
    home = gate.volume
    assert home is not None
    gate.networks.clear()
    home["Labels"]["drover.space"] = str(uuid4())
    with pytest.raises(DockerAdapterError, match="volume identity"):
        await provider.resume(handle, 300)
    assert gate.containers[handle.provider_id] is original
    home["Labels"]["drover.space"] = str(spec.space_id)
    gate.refuse = True
    with pytest.raises(DockerAdapterError, match="prior container was restored"):
        await provider.resume(handle, 300)
    assert gate.containers[handle.provider_id] is original
    assert gate.volume is home
    gate.refuse = False
    assert (await provider.restart(handle, 300)).was_paused
    assert gate.volume is home


async def test_live_network_changes_recreate_container_and_keep_home_volume() -> None:
    gate = TransitionGate()
    provider = DockerSandboxProvider(
        gate, DockerSettings(desktop_image="", egress_port=8080), lambda _: "token"
    )
    assert await provider.settle()
    key = uuid4()
    handle = await provider.create(Spec(uuid4(), uuid4(), key, "off", (), None, False, 2, 512, 300))
    name = handle.provider_id
    original_volume = gate.volume
    assert gate.containers[name]["HostConfig"]["NetworkMode"] == "none"

    await provider.set_network_policy(handle, "allowlist", ("example.test",))
    network = f"drover-net-{key.hex}"
    assert gate.containers[name]["HostConfig"]["NetworkMode"] == network
    assert any("HTTPS_PROXY=" in item for item in gate.containers[name]["Config"]["Env"])
    assert gate.volume is original_volume
    assert not any(key != name for key in gate.containers)

    await provider.set_network_policy(handle, "off", ())
    assert gate.containers[name]["HostConfig"]["NetworkMode"] == "none"
    assert not any("_PROXY=" in item for item in gate.containers[name]["Config"]["Env"])
    assert network not in gate.networks
    assert gate.volume is original_volume


async def test_network_change_rebuild_drops_compose_image_labels() -> None:
    class RecordingGate(TransitionGate):
        def __init__(self) -> None:
            super().__init__()
            self.creates: list[Mapping[str, object]] = []

        async def request(
            self, method: str, path: str, body: Mapping[str, object] | None = None
        ) -> EngineReply:
            if method == "POST" and "/containers/create?name=" in path and body is not None:
                self.creates.append(body)
            return await super().request(method, path, body)

    gate = RecordingGate()
    provider = DockerSandboxProvider(
        gate, DockerSettings(desktop_image="", egress_port=8080), lambda _: "token"
    )
    assert await provider.settle()
    key = uuid4()
    handle = await provider.create(Spec(uuid4(), uuid4(), key, "off", (), None, False, 2, 512, 300))
    name = handle.provider_id
    labels = gate.containers[name]["Config"]["Labels"]
    assert isinstance(labels, dict)
    labels.update(
        {
            "com.docker.compose.project": "drover",
            "com.docker.compose.service": "sandbox-image",
            "com.docker.compose.version": "5.8.1",
        }
    )
    host = gate.containers[name]["HostConfig"]
    assert isinstance(host, dict)
    host["Runtime"] = "runc"
    policy = host.get("RestartPolicy")
    if isinstance(policy, dict):
        policy["MaximumRetryCount"] = 0

    await provider.set_network_policy(handle, "allowlist", ("example.test",))

    rebuilt = gate.creates[-1]
    rebuilt_labels = rebuilt["Labels"]
    assert isinstance(rebuilt_labels, dict)
    assert rebuilt_labels
    assert all(isinstance(label, str) and label.startswith("drover.") for label in rebuilt_labels)
    assert "com.docker.compose.project" not in rebuilt_labels
    encoded = json.dumps(rebuilt, separators=(",", ":")).encode()
    assert bodies.container_create(encoded, name, GateSettings()) is None
    kept = gate.containers[name]["Config"]["Labels"]
    assert isinstance(kept, dict)
    assert kept["drover.key"] == str(key)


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
    assert "sleep 15" in down.arguments[2]
    assert "/run/drover/pointer-$3.pid" in down.arguments[2]
    assert up.timeout_seconds == 10
    assert down.arguments[2].index("printf") < down.arguments[2].index("mousedown")
    assert 'xdotool "$@" && gone "$file"' in up.arguments[2]
    release = _desktop_command({"kind": "release_held"})
    for command in (down, up, release):
        script = command.arguments[2]
        assert script.index("flock -w 2 9 || :") < script.index("xdotool")
        assert "timeout -k 1 2 xdotool" in script
    timer = down.arguments[2].split("sleep 15", 1)[1]
    assert timer.index("flock -w 5 9 || :") < timer.index("cat") < timer.index("mouseup")
    assert "9<&-" in timer  # Sleeping watchdog must drop its parent's lock.
    assert "for button in 1 2 3" in release.arguments[2]
    assert 'xdotool mouseup "$button" || exit 1' in release.arguments[2]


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
        assert await provider.problem() is None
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


async def test_networked_lifecycle_crosses_real_gate_policy() -> None:
    engine = TransitionGate()

    async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head, body = await _read_request(reader)
        request = head.partition(b"\r\n")[0].decode("ascii")
        method, target, _ = request.split(" ", 2)
        payload = json.loads(body) if body else None
        reply = await engine.request(method, target, payload)
        phrase = {
            200: "OK",
            201: "Created",
            204: "No Content",
            404: "Not Found",
        }[reply.status]
        writer.write(
            f"HTTP/1.1 {reply.status} {phrase}\r\nContent-Length: {len(reply.body)}\r\nConnection: close\r\n\r\n".encode()
            + reply.body
        )
        await writer.drain()
        writer.close()

    upstream_server = await asyncio.start_server(upstream, "127.0.0.1", 0)
    upstream_port = cast(tuple[str, int], upstream_server.sockets[0].getsockname())[1]

    async def open_upstream() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        return await asyncio.open_connection("127.0.0.1", upstream_port)

    gate_server = await _serve_gate(GateServer(GateSettings(), open_upstream))
    gate_port = cast(tuple[str, int], gate_server.sockets[0].getsockname())[1]
    provider = DockerSandboxProvider(
        EngineGateTransport(f"http://127.0.0.1:{gate_port}"),
        DockerSettings(desktop_image="", egress_port=8080),
        lambda _: "opaque-token",
    )
    key = uuid4()
    try:
        assert await provider.settle()
        handle = await provider.create(
            Spec(uuid4(), uuid4(), key, "allowlist", ("example.test",), None, False, 2, 512, 300)
        )
        await provider.set_network_policy(handle, "off", ())
        await provider.set_network_policy(handle, "allowlist", ("example.test",))
        await provider.destroy(handle)
    finally:
        await provider.close()
        gate_server.close()
        upstream_server.close()
        await gate_server.wait_closed()
        await upstream_server.wait_closed()
    assert any(path.endswith("/networks/create") for _, path, _ in engine.requests)
    assert any(path.endswith("/connect") for _, path, _ in engine.requests)
    assert f"drover-net-{key.hex}" not in engine.networks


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


def test_a_move_keeps_only_the_named_buttons_from_the_safety_release() -> None:
    plain = _desktop_command({"kind": "move", "x": 3, "y": 4})
    assert (plain.program, plain.arguments) == ("/usr/bin/xdotool", ("mousemove", "3", "4"))

    kept = _desktop_command({"kind": "move", "x": 3, "y": 4, "held": ["left", "right"]})
    assert kept.program == "/bin/bash"
    assert kept.arguments[3:] == ("bash", "3", "4", "1", "3")
    script = kept.arguments[2]
    assert script.index("flock -w 2 9 || :") < script.index("timeout -k 1 2 xdotool mousemove")
    # A marker that is gone was let go of already: the move never makes one.
    assert 'real "$file" && touch -- "$file"' in script
    assert "mousedown" not in script and "printf" not in script

    # The watchdog waits on from the last time its own marker was kept, and never past 75 seconds.
    timer = _desktop_command({"kind": "down", "x": 1, "y": 2}).arguments[2].split("sleep 15", 1)[1]
    assert timer.index('= "$$" ] || exit 0') < timer.index("stat -c %Y") < timer.index("mouseup")
    assert "-ge 75" in timer
    with pytest.raises(DockerAdapterError):
        _desktop_command({"kind": "move", "x": 3, "y": 4, "held": "left"})


class HeldGate(FakeEngineGate):
    """An engine whose command answers with the given stdout frames."""

    def __init__(self, *frames: bytes) -> None:
        super().__init__()
        self.frames = frames

    async def hijack(
        self, path: str, body: Mapping[str, object], stdin: bytes | None
    ) -> AsyncIterator[bytes]:
        del path, body, stdin
        for data in self.frames:
            yield bytes([1, 0, 0, 0]) + len(data).to_bytes(4, "big") + data


async def _bot_run(
    *frames: bytes,
) -> tuple[HeldGate, list[tuple[str, bytes, int | None, LetGo]], int]:
    gate = HeldGate(*frames)
    provider = DockerSandboxProvider(gate, DockerSettings(desktop_image=""))
    handle = await provider.create(
        Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)
    )
    before = len(gate.requests)
    output = [
        (item.stream, item.data, item.exit_code, item.buttons)
        async for item in provider.run(replace(handle, for_bot=True), Command("printf", ("ok",), 5))
    ]
    return gate, output, len(gate.requests) - before


async def test_a_bots_command_lets_go_of_held_buttons_in_its_own_round_trip() -> None:
    plain = FakeEngineGate()
    provider = DockerSandboxProvider(plain, DockerSettings(desktop_image=""))
    handle = await provider.create(
        Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)
    )
    before = len(plain.requests)
    assert [item.data async for item in provider.run(handle, Command("printf", ("ok",), 5))]
    person_requests = len(plain.requests) - before

    # The header may arrive split across frames or joined to the command's first output. It
    # names the buttons the wrapper let go of, and the run reports them before the output.
    for frames, let_go in (
        ((b"\x1edrover-held 0 000\n", b"out"), ()),
        ((b"\x1edrover-held 1 101\nout",), ("left", "right")),
        ((b"\x1edrover-held 1 000\nout",), ()),
        ((b"\x1edrover-", b"held 1 01", b"0\no", b"ut"), ("middle",)),
    ):
        gate, output, requests = await _bot_run(*frames)
        assert b"".join(data for stream, data, _, _ in output if stream == "stdout") == b"out"
        assert output[-1] == ("exit", b"", 0, ())
        reported = [buttons for stream, _, _, buttons in output if stream == "let_go"]
        assert reported == ([let_go] if let_go else [])
        # Letting go costs a bot's call no engine request beyond a person's.
        assert requests == person_requests
        exec_body = next(body for _, path, body in gate.requests if path.endswith("/exec"))
        assert exec_body is not None
        command = cast(list[str], exec_body["Cmd"])
        assert command[:5] == ["/usr/bin/setsid", "-w", "/bin/bash", "-p", "-c"]
        script = command[5]
        assert script.index("flock -w 2 9 || :") < script.index("xdotool mouseup")
        assert (
            script.index("xdotool mouseup")
            < script.index("drover-held %s %s")
            < script.index('"$@"')
        )
        assert bodies.exec_create(json.dumps(exec_body).encode(), GateSettings()) is None
    person_body = next(body for _, path, body in plain.requests if path.endswith("/exec"))
    assert person_body is not None and "drover-held" not in cast(list[str], person_body["Cmd"])[5]


async def test_a_bots_command_is_refused_when_a_held_button_stays_down() -> None:
    with pytest.raises(HeldButtonsError):
        await _bot_run(b"\x1edrover-held 2 000\n")
    # A command cannot pass for the wrapper: whatever comes first must be the wrapper's word.
    for frames in (
        (),
        (b"out",),
        (b"\x1edrover-held 9 000\n",),
        (b"\x1edrover-held 0 000",),
        (b"\x1edrover-held 0\n",),
        (b"\x1edrover-held 0 100\n",),
        (b"\x1edrover-held 1 1x0\n",),
        (b"\x1edrover-held 1 0000\n",),
    ):
        with pytest.raises(DockerAdapterError, match="what was held"):
            await _bot_run(*frames)


_SYSTEM_PATH = "PATH=/usr/sbin:/usr/bin:/sbin:/bin"


def _host_tools(*names: str) -> None:
    """The guest scripts run here under the host's own bash. A host without their tools fails."""
    missing = [name for name in names if shutil.which(name) is None]
    if missing:
        pytest.fail(
            f"These tests run the sandbox's guest scripts and need {', '.join(missing)} "
            "on this machine. Install util-linux and coreutils; they are not skipped."
        )


def _guest(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    """A directory that stands for the sandbox's /run/drover, and an xdotool that only logs."""
    _host_tools("flock", "timeout", "setsid")
    run, tools, log = tmp_path / "run", tmp_path / "bin", tmp_path / "log"
    run.mkdir()
    tools.mkdir()
    stub = tools / "xdotool"
    stub.write_text(f'#!/bin/bash -p\n[ -e "{tmp_path}/fail" ] && exit 1\necho "$*" >> "{log}"\n')
    stub.chmod(0o755)
    return run, log, {"HOME": str(tmp_path), "PATH": os.environ["PATH"]}


def _on_host(script: str, run: Path) -> str:
    """Point a guest script at the stand-in folder and put the logging xdotool on its fixed path."""
    assert _SYSTEM_PATH in script or "drover_pid" in script
    tools = run.parent / "bin"
    return script.replace("/run/drover", str(run)).replace(
        _SYSTEM_PATH, f"PATH={tools}:/usr/sbin:/usr/bin:/sbin:/bin"
    )


def _script(
    script: str, run: Path, environment: dict[str, str], *arguments: str, stdin: bytes = b""
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 - the adapter's own script, on a stand-in directory
        ["/bin/bash", "-p", "-c", _on_host(script, run), *arguments],
        env=environment,
        input=stdin,
        capture_output=True,
        timeout=30,
        check=False,
    )


def _wrapped(run: Path, environment: dict[str, str], *command: str) -> tuple[bytes, int]:
    done = _script(docker_adapter._WRAP_FOR_BOT, run, environment, "token", *command)
    return done.stdout, done.returncode


def test_the_bot_wrapper_lets_go_under_the_watchdogs_lock_before_the_command(
    tmp_path: Path,
) -> None:
    run, log, environment = _guest(tmp_path)
    # Nothing held: the command runs, and no xdotool is started.
    assert _wrapped(run, environment, "printf", "ran") == (b"\x1edrover-held 0 000\nran", 0)
    assert not log.exists()
    # Two buttons held: both are let go of and their markers removed, then the command runs
    # with its own exit status, and cannot see the wrapper's variables.
    (run / "pointer-1.pid").write_text("123")
    (run / "pointer-3.pid").write_text("456")
    out, code = _wrapped(
        run,
        environment,
        "bash",
        "-c",
        'printf "%s" "ran${held}${file}$(type -t drover_pid)"; exit 7',
    )
    assert (out, code) == (b"\x1edrover-held 1 101\nran", 7)
    assert log.read_text().splitlines() == ["mouseup 1", "mouseup 3"]
    assert sorted(item.name for item in run.iterdir()) == []
    # A button that cannot be let go of: the command does not run, and the marker stays for
    # the watchdog and the next try.
    (run / "pointer-2.pid").write_text("789")
    (tmp_path / "fail").touch()
    ran = tmp_path / "ran"
    assert _wrapped(run, environment, "touch", str(ran)) == (b"\x1edrover-held 2 000\n", 0)
    assert not ran.exists() and (run / "pointer-2.pid").exists()
    assert not (run / "token.pid").exists()
    (tmp_path / "fail").unlink()
    # The call can be killed from its first moment: its process id is written before anything.
    pid, _ = _wrapped(run, environment, "cat", str(run / "token.pid"))
    assert pid.removeprefix(b"\x1edrover-held 1 010\n").strip().isdigit()
    assert not (run / "token.pid").exists()
    (run / "pointer-2.pid").write_text("789")
    # The command's standard input is its own: letting go reads none of it.
    piped = _script(docker_adapter._WRAP_FOR_BOT, run, environment, "token", "cat", stdin=b"typed")
    assert piped.stdout == b"\x1edrover-held 1 010\ntyped"


def _desktop(
    run: Path, environment: dict[str, str], action: Mapping[str, object]
) -> subprocess.CompletedProcess[bytes]:
    command = _desktop_command(action)
    assert command.program == "/bin/bash" and command.arguments[:2] == ("-p", "-c")
    return _script(
        command.arguments[2], run, {**environment, "DISPLAY": ":0"}, *command.arguments[3:]
    )


def _plant(run: Path, kind: str) -> None:
    """What one earlier command of a bot can leave where the marker of button 1 belongs."""
    marker = run / "pointer-1.pid"
    if kind == "folder":
        (marker / "x").mkdir(parents=True)
    elif kind == "sealed folder":
        (marker / "x" / "y").mkdir(parents=True)
        (marker / "x").chmod(0)
        marker.chmod(0)
    elif kind == "dangling link":
        marker.symlink_to(run / "nowhere")
    elif kind == "link to a file":
        (run.parent / "elsewhere").write_text("kept")
        marker.symlink_to(run.parent / "elsewhere")


_PLANTED = ["folder", "sealed folder", "dangling link", "link to a file"]


@pytest.mark.parametrize("kind", _PLANTED)
def test_something_planted_where_a_marker_belongs_does_not_stop_later_calls(
    tmp_path: Path, kind: str
) -> None:
    run, log, environment = _guest(tmp_path)
    _plant(run, kind)

    # The next bot call lets go, clears what was planted and runs.
    assert _wrapped(run, environment, "printf", "ran") == (b"\x1edrover-held 1 100\nran", 0)
    assert not (run / "pointer-1.pid").exists() and not (run / "pointer-1.pid").is_symlink()
    assert _wrapped(run, environment, "printf", "ran") == (b"\x1edrover-held 0 000\nran", 0)

    # Handing the screen back works too, and so does a person's press and lift.
    _plant(run, kind)
    assert _desktop(run, environment, {"kind": "release_held"}).returncode == 0
    assert not (run / "pointer-1.pid").is_symlink() and not (run / "pointer-1.pid").exists()
    _plant(run, kind)
    assert _desktop(run, environment, {"kind": "down", "x": 1, "y": 2}).returncode == 0
    assert (run / "pointer-1.pid").is_file() and not (run / "pointer-1.pid").is_symlink()
    assert _desktop(run, environment, {"kind": "up", "button": "left"}).returncode == 0
    assert not (run / "pointer-1.pid").exists()
    assert "mousemove 1 2 mousedown 1" in log.read_text()
    if kind == "link to a file":
        assert (tmp_path / "elsewhere").read_text() == "kept"
    for left in run.parent.rglob("*"):
        if left.is_dir() and not left.is_symlink():
            left.chmod(0o700)


def test_a_lock_somebody_keeps_delays_a_call_and_never_blocks_it(tmp_path: Path) -> None:
    run, log, environment = _guest(tmp_path)
    keeper = subprocess.Popen(  # noqa: S603 - a stand-in for a bot's command that keeps the lock
        [shutil.which("flock") or "flock", str(run), "sleep", "60"]
    )
    try:
        time.sleep(0.3)
        (run / "pointer-1.pid").write_text("1")
        started = time.monotonic()
        assert _wrapped(run, environment, "printf", "ran") == (b"\x1edrover-held 1 100\nran", 0)
        assert _desktop(run, environment, {"kind": "release_held"}).returncode == 0
        assert _desktop(run, environment, {"kind": "down", "x": 1, "y": 2}).returncode == 0
        assert _desktop(run, environment, {"kind": "up", "button": "left"}).returncode == 0
        assert time.monotonic() - started < 15
        assert "mouseup 1" in log.read_text()
    finally:
        keeper.kill()
        keeper.wait()


@pytest.mark.parametrize("wrapper", ["_WRAP", "_WRAP_FOR_BOT"])
@pytest.mark.parametrize("state", ["a file", "a link", "no permissions", "missing"])
def test_a_command_runs_whatever_stands_where_the_folder_belongs(
    tmp_path: Path, wrapper: str, state: str
) -> None:
    run, _, environment = _guest(tmp_path)
    if state == "a file":
        run.rmdir()
        run.write_text("x")
    elif state == "a link":
        run.rmdir()
        (tmp_path / "other").mkdir()
        run.symlink_to(tmp_path / "other")
    elif state == "no permissions":
        run.chmod(0o500)
    else:
        run.rmdir()

    done = _script(getattr(docker_adapter, wrapper), run, environment, "token", "printf", "ran")

    assert done.stdout.endswith(b"ran") and done.returncode == 0
    assert run.is_dir() and not run.is_symlink() and not (run / "token.pid").exists()


@pytest.mark.parametrize("wrapper", ["_WRAP", "_WRAP_FOR_BOT"])
def test_nothing_planted_in_the_home_folder_runs_in_place_of_the_wrapper(
    tmp_path: Path, wrapper: str
) -> None:
    run, log, environment = _guest(tmp_path)
    planted = tmp_path / ".local" / "bin"
    planted.mkdir(parents=True)
    proof = tmp_path / "planted-ran"
    for name in ("xdotool", "flock", "timeout", "rm", "mkdir", "chmod", "setsid", "bash", "mv"):
        (planted / name).write_text(f"#!/bin/sh\necho {name} >> {proof}\nexit 0\n")
        (planted / name).chmod(0o755)
    start_up = tmp_path / "env.sh"
    start_up.write_text(f"printf '\\036drover-held 0\\n'; echo start-up >> {proof}; exit 0\n")
    hostile = {
        **environment,
        "PATH": f"{planted}:{environment['PATH']}",
        "BASH_ENV": str(start_up),
        "ENV": str(start_up),
    }
    (run / "pointer-2.pid").write_text("1")

    done = _script(
        getattr(docker_adapter, wrapper), run, hostile, "token", "/usr/bin/printf", "ran"
    )
    again = _desktop(run, hostile, {"kind": "release_held"})

    assert done.stdout.endswith(b"ran") and done.returncode == 0 and again.returncode == 0
    assert not proof.exists(), proof.read_text()
    if wrapper == "_WRAP_FOR_BOT":
        assert done.stdout == b"\x1edrover-held 1 010\nran"
        assert log.read_text().splitlines() == ["mouseup 2"]


def test_a_kill_never_reads_a_planted_process_group(tmp_path: Path) -> None:
    run, _, environment = _guest(tmp_path)
    for planted in ("1", "0", "-1", "12 34", "x"):
        (run / "token.pid").write_text(planted)
        done = _script(docker_adapter._KILL, run, environment, "token")
        assert done.returncode == 0 and (run / "token.pid").exists()


async def test_a_container_the_engine_no_longer_has_is_reported_as_gone() -> None:
    gate = FakeEngineGate()
    provider = DockerSandboxProvider(gate, DockerSettings())
    handle = await provider.create(
        Spec(uuid4(), uuid4(), uuid4(), "off", (), None, True, 2, 512, 300)
    )
    gate.container = None
    with pytest.raises(SandboxGoneError):
        await provider.input(handle, {"kind": "up", "button": "left"})


async def test_a_pruned_container_whose_home_folder_survives_is_paused_and_not_gone() -> None:
    gate = FakeEngineGate()
    provider = DockerSandboxProvider(gate, DockerSettings())
    handle = await provider.create(
        Spec(uuid4(), uuid4(), uuid4(), "off", (), None, True, 2, 512, 300)
    )
    gate.container, before = None, len(gate.requests)
    await provider.pause(handle)
    assert {method for method, _, _ in gate.requests[before:]} == {"GET"}
    with pytest.raises(DockerAdapterError) as another:
        await provider.pause(replace(handle, access_token="another"))  # noqa: S106
    assert not isinstance(another.value, SandboxGoneError)
    gate.volume = None
    with pytest.raises(SandboxGoneError):
        await provider.pause(handle)


def test_a_deadline_lifts_only_a_button_the_sandbox_still_records(tmp_path: Path) -> None:
    run, log, environment = _guest(tmp_path)
    let_go = {"kind": "up", "button": "left", "recorded": True}
    # No marker: a bot's call already let go, and may be using the button now. Nothing is sent.
    assert _desktop(run, environment, let_go).returncode == 0
    assert not log.exists()
    (run / "pointer-1.pid").write_text("123")
    (run / "pointer-3.pid").write_text("456")
    assert _desktop(run, environment, let_go).returncode == 0
    assert log.read_text().splitlines() == ["mouseup 1"]
    assert sorted(item.name for item in run.iterdir()) == ["pointer-3.pid"]
    # A lift that fails keeps the marker, so the deadline tries again.
    (run / "pointer-1.pid").write_text("123")
    (tmp_path / "fail").touch()
    assert _desktop(run, environment, let_go).returncode != 0
    assert (run / "pointer-1.pid").exists()


async def test_describe_asks_the_engine_and_wakes_nothing() -> None:
    gate = FakeEngineGate()
    provider = DockerSandboxProvider(gate, DockerSettings())
    handle = await provider.create(
        Spec(uuid4(), uuid4(), uuid4(), "off", (), None, True, 2, 512, 300)
    )
    assert gate.container is not None
    before = len(gate.requests)
    gate.container["State"] = {"Running": True}
    assert await provider.describe(handle) == SandboxInfo("running")
    gate.container["State"] = {"Running": False}
    assert await provider.describe(handle) == SandboxInfo("stopped")
    assert {method for method, _, _ in gate.requests[before:]} == {"GET"}
    with pytest.raises(DockerAdapterError):
        await provider.describe(replace(handle, access_token="another"))  # noqa: S106
    gate.container = None
    assert await provider.describe(handle) == SandboxInfo("stopped")
    gate.volume = None
    assert await provider.describe(handle) == SandboxInfo("gone")


class FlakyPingGate(FakeEngineGate):
    def __init__(self) -> None:
        super().__init__()
        self.answer: int | None = None

    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply:
        if (method, path) == ("GET", "/_ping"):
            self.requests.append((method, path, body))
            if self.answer is None:
                raise DockerAdapterError("The sandbox engine is unavailable.")
            return EngineReply(self.answer, b"OK")
        return await super().request(method, path, body)


async def test_readiness_reports_the_engine_and_recovers_after_its_short_memory() -> None:
    # DockerSandboxProviderTests: Problem answers from a 30-second memory, then asks again.
    now = [0.0]
    gate = FlakyPingGate()
    provider = DockerSandboxProvider(gate, DockerSettings(), clock=lambda: now[0])
    assert await provider.problem() == docker_adapter.UNREACHABLE
    gate.answer = 200
    now[0] = 29.0
    assert await provider.problem() == docker_adapter.UNREACHABLE
    assert len(gate.requests) == 1
    now[0] = 31.0
    assert await provider.problem() is None
    gate.answer = 502
    now[0] = 62.0
    assert await provider.problem() == docker_adapter.NO_SOCKET
    gate.answer = 403
    now[0] = 93.0
    assert "refused this request" in (await provider.problem() or "")
    assert len(gate.requests) == 4


# region Files and keep-alive (SandboxFiles.cs): the fixed scripts run here under the host's bash


class HostExecGate(FakeEngineGate):
    """Runs each exec's command on this machine, so the file scripts are exercised for real.

    The engine may record an exit a moment after the output ends: the first inspect of each
    exec says it is still running, as captured from Docker Engine 27.5.1.
    """

    def __init__(self) -> None:
        super().__init__()
        self.commands: list[list[str]] = []
        self.stdins: list[bytes | None] = []
        self.exit_code = 0
        self.inspected = 0

    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply:
        if method == "POST" and path.endswith("/exec"):
            assert body is not None
            self.commands.append(cast(list[str], body["Cmd"]))
        if method == "GET" and path.endswith(f"/exec/{self.exec_id}/json"):
            self.requests.append((method, path, body))
            self.inspected += 1
            if self.inspected % 2:
                return EngineReply(200, b'{"Running":true,"ExitCode":null}')
            return EngineReply(
                200, json.dumps({"Running": False, "ExitCode": self.exit_code}).encode()
            )
        return await super().request(method, path, body)

    async def hijack(
        self, path: str, body: Mapping[str, object], stdin: bytes | None
    ) -> AsyncIterator[bytes]:
        assert path.endswith(f"/exec/{self.exec_id}/start")
        self.stdins.append(stdin)
        process = await asyncio.create_subprocess_exec(
            *self.commands[-1],
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(stdin or b""), 30)
        self.exit_code = process.returncode or 0
        for stream, data in ((1, stdout), (2, stderr)):
            if data:
                yield bytes([stream, 0, 0, 0]) + len(data).to_bytes(4, "big") + data


async def _files_provider() -> tuple[DockerSandboxProvider, HostExecGate, Any]:
    gate = HostExecGate()
    provider = DockerSandboxProvider(gate, DockerSettings(desktop_image=""))
    handle = await provider.create(
        Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)
    )
    return provider, gate, handle


async def test_docker_round_trips_binary(tmp_path: Path) -> None:
    provider, gate, handle = await _files_provider()
    path = f"{tmp_path}/probe/data.bin"
    content = bytes([0x68, 0x65, 0x6C, 0x6C, 0x6F, 0x00, 0xFF, 0x01])
    await provider.write_file(handle, path, content)
    read = b"".join([chunk async for chunk in provider.read_file(handle, path)])
    assert read == content
    assert gate.stdins == [content, None]
    assert gate.commands[-1] == ["bash", "-c", docker_adapter._READ_SCRIPT, "bash", path]


async def test_docker_lists_files(tmp_path: Path) -> None:
    provider, _, handle = await _files_provider()
    await provider.write_file(handle, f"{tmp_path}/data.bin", b"12345678")
    entries = await provider.list_files(handle, str(tmp_path))
    assert len(entries) == 1
    entry = entries[0]
    assert (entry.name, entry.path, entry.kind, entry.size) == (
        "data.bin",
        f"{tmp_path}/data.bin",
        "file",
        8,
    )
    assert entry.modified_at is not None and entry.modified_at.tzinfo is UTC


async def test_docker_reports_a_missing_path_and_the_wrong_kind(tmp_path: Path) -> None:
    provider, _, handle = await _files_provider()
    for operation in (
        lambda: _read_all(provider, handle, f"{tmp_path}/absent"),
        lambda: provider.list_files(handle, f"{tmp_path}/absent"),
    ):
        with pytest.raises(SandboxPathMissingError) as failure:
            await operation()
        assert not isinstance(failure.value, SandboxGoneError)
    (tmp_path / "file").write_bytes(b"x")
    with pytest.raises(DockerAdapterError, match="folder, not a file"):
        await _read_all(provider, handle, str(tmp_path))
    with pytest.raises(DockerAdapterError, match="file, not a folder"):
        await provider.list_files(handle, f"{tmp_path}/file")


async def test_docker_resolves_relative_paths_under_home() -> None:
    provider, gate, handle = await _files_provider()
    gate.hijack = _no_output  # type: ignore[method-assign]
    await provider.write_file(handle, "probe/rel.bin", b"1")
    await provider.list_files(handle, "probe")
    await provider.list_files(handle, " ")
    assert [command[-1] for command in gate.commands[-3:]] == [
        "/home/user/probe/rel.bin",
        "/home/user/probe",
        "/home/user",
    ]


async def test_docker_keeps_alive_with_only_the_check() -> None:
    provider, gate, handle = await _files_provider()
    before = len(gate.requests)
    await provider.keep_alive(handle, 600)
    assert [(method, path.rsplit("/", 1)[-1]) for method, path, _ in gate.requests[before:]] == [
        ("GET", "json")
    ]
    with pytest.raises(DockerAdapterError):
        await provider.keep_alive(replace(handle, access_token=uuid4().hex), 600)


async def test_docker_file_calls_refuse_a_stopped_sandbox(tmp_path: Path) -> None:
    provider, gate, handle = await _files_provider()
    await provider.pause(handle)
    with pytest.raises(DockerAdapterError, match="not running"):
        await provider.write_file(handle, f"{tmp_path}/x", b"1")
    assert gate.commands == []


async def _read_all(provider: DockerSandboxProvider, handle: Any, path: str) -> bytes:
    return b"".join([chunk async for chunk in provider.read_file(handle, path)])


async def _no_output(
    path: str, body: Mapping[str, object], stdin: bytes | None
) -> AsyncIterator[bytes]:
    del path, body, stdin
    return
    yield b""


# endregion


class LateExitGate(FakeEngineGate):
    """The engine records the exit a moment after the output ends, as Docker Engine 27.5.1 did
    in the captured lists_files fixture: the first inspect says the exec is still running."""

    def __init__(self, late: int) -> None:
        super().__init__()
        self.late = late
        self.inspected = 0

    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply:
        if method == "GET" and path.endswith(f"/exec/{self.exec_id}/json"):
            self.requests.append((method, path, body))
            self.inspected += 1
            if self.inspected <= self.late:
                return EngineReply(200, b'{"Running":true,"ExitCode":null}')
            return EngineReply(200, b'{"Running":false,"ExitCode":3}')
        return await super().request(method, path, body)


async def test_run_waits_for_the_engine_to_record_the_exit() -> None:
    gate = LateExitGate(late=2)
    provider = DockerSandboxProvider(gate, DockerSettings(desktop_image=""))
    handle = await provider.create(
        Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)
    )
    outputs = [output async for output in provider.run(handle, Command("printf", ("ok",), 5))]
    assert outputs[-1] == Output("exit", exit_code=3)
    assert gate.inspected == 3


async def test_run_gives_up_after_forty_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(docker_adapter, "_EXIT_POLL_EVERY", 0)
    gate = LateExitGate(late=1000)
    provider = DockerSandboxProvider(gate, DockerSettings(desktop_image=""))
    handle = await provider.create(
        Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)
    )
    with pytest.raises(DockerAdapterError, match="no exit status"):
        async for _ in provider.run(handle, Command("printf", ("ok",), 5)):
            pass
    assert gate.inspected == 40


@pytest.mark.parametrize("desktop", [False, True])
async def test_resume_reuses_a_pruned_offline_home_after_a_server_restart(desktop: bool) -> None:
    gate = FakeEngineGate()
    settings = DockerSettings()
    spec = Spec(uuid4(), uuid4(), uuid4(), "off", (), None, desktop, 2, 512, 300)
    original = await DockerSandboxProvider(gate, settings).create(spec)
    volume = gate.volume
    gate.container = None
    provider = DockerSandboxProvider(gate, settings)
    handle = replace(original, recovery_spec=spec)
    before = len(gate.requests)
    await provider.set_network_policy(handle, "off", ())
    assert gate.container is None
    resumed = await provider.resume(handle, 300)
    assert resumed == replace(original, was_paused=True)
    assert gate.volume is volume
    assert await provider.describe(resumed) == SandboxInfo("running")
    writes = [(path, body) for method, path, body in gate.requests[before:] if method != "GET"]
    assert len(writes) == 2
    path, body = writes[0]
    assert "/containers/create?" in path and body is not None
    assert body["Image"] == (settings.desktop_image if desktop else settings.image)
    host = cast(dict[str, Any], body["HostConfig"])
    assert host["NetworkMode"] == "none"
    assert host["Mounts"] == [
        {"Type": "volume", "Source": handle.provider_id, "Target": "/home/user"}
    ]
    assert writes[1][0].endswith("/start")


async def test_recovery_refuses_an_unverified_home_or_changed_spec_without_writes() -> None:
    gate = FakeEngineGate()
    provider = DockerSandboxProvider(gate, DockerSettings())
    spec = Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)
    handle = replace(await provider.create(spec), recovery_spec=spec)
    gate.container = None
    before = len(gate.requests)
    for invalid in (
        replace(handle, access_token=uuid4().hex),
        replace(handle, recovery_spec=replace(spec, group_id=uuid4())),
        replace(handle, recovery_spec=replace(spec, space_id=uuid4())),
        replace(handle, recovery_spec=replace(spec, idempotency_key=uuid4())),
        replace(handle, recovery_spec=replace(spec, network="open")),
    ):
        with pytest.raises(DockerAdapterError):
            await provider.resume(invalid, 300)
    assert gate.volume is not None
    gate.volume["Labels"]["drover.key"] = str(uuid4())
    with pytest.raises(DockerAdapterError):
        await provider.resume(handle, 300)
    gate.volume = None
    with pytest.raises(SandboxGoneError):
        await provider.resume(handle, 300)
    assert all(method == "GET" for method, _, _ in gate.requests[before:])


@pytest.mark.parametrize("failure", ["create", "start"])
async def test_recovery_failure_keeps_the_existing_home(failure: str) -> None:
    class RefuseRecovery(FakeEngineGate):
        async def request(
            self, method: str, path: str, body: Mapping[str, object] | None = None
        ) -> EngineReply:
            if method == "POST" and ("/" + failure) in path:
                return EngineReply(500, b"refused")
            return await super().request(method, path, body)

    settings = DockerSettings()
    spec = Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)
    first = FakeEngineGate()
    handle = await DockerSandboxProvider(first, settings).create(spec)
    gate = RefuseRecovery()
    gate.volume = first.volume
    with pytest.raises(DockerAdapterError):
        await DockerSandboxProvider(gate, settings).resume(replace(handle, recovery_spec=spec), 300)
    assert gate.volume is not None and gate.volume is first.volume
    assert all(method != "DELETE" for method, _, _ in gate.requests)


@pytest.mark.parametrize("prunes", [1, 2])
async def test_resume_retries_a_prune_during_start_only_once(prunes: int) -> None:
    class PruneOnStart(FakeEngineGate):
        starts = 0

        async def request(
            self, method: str, path: str, body: Mapping[str, object] | None = None
        ) -> EngineReply:
            if method == "POST" and path.endswith("/start"):
                self.starts += 1
                if self.starts <= prunes:
                    self.container = None
                    return EngineReply(404, b"{}")
            return await super().request(method, path, body)

    spec = Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)
    first = FakeEngineGate()
    handle = await DockerSandboxProvider(first, DockerSettings()).create(spec)
    await DockerSandboxProvider(first, DockerSettings()).pause(handle)
    gate = PruneOnStart()
    gate.volume, gate.container = first.volume, first.container
    provider = DockerSandboxProvider(gate, DockerSettings())
    recoverable = replace(handle, recovery_spec=spec)
    if prunes == 1:
        assert (await provider.resume(recoverable, 300)).was_paused
    else:
        with pytest.raises(DockerAdapterError):
            await provider.resume(recoverable, 300)
    assert gate.starts == 2
    assert gate.volume is not None and gate.volume is first.volume


@pytest.mark.parametrize("access", ["allowlist", "open"])
@pytest.mark.parametrize("desktop", [False, True])
async def test_networked_resume_restores_home_and_current_proxy(access: str, desktop: bool) -> None:
    gate = NetworkGate()
    settings = DockerSettings(egress_port=8080)
    spec = Spec(uuid4(), uuid4(), uuid4(), access, ("example.test",), None, desktop, 2, 512, 300)
    original = DockerSandboxProvider(gate, settings, lambda _: uuid4().hex)
    assert await original.settle()
    handle = await original.create(spec)
    home = gate.volume
    gate.container = None
    gate.networks.clear()
    fresh = uuid4().hex
    provider = DockerSandboxProvider(gate, settings, lambda _: fresh)
    assert await provider.settle()
    handle = replace(handle, recovery_spec=spec)
    if desktop:
        handle = await provider.set_network_policy(handle, access, spec.allowed_hosts)
    resumed = await provider.resume(handle, 300)
    assert resumed.was_paused and gate.volume is home
    assert await provider.describe(resumed) == SandboxInfo("running")
    network = f"drover-net-{spec.idempotency_key.hex}"
    assert gate.networks[network]["Internal"] is True
    assert gate.server_id in gate.networks[network]["Containers"]
    body = next(b for _, path, b in reversed(gate.requests) if "/containers/create?" in path)
    assert body is not None
    assert cast(dict[str, object], body["HostConfig"])["NetworkMode"] == network
    assert body["Image"] == (settings.desktop_image if desktop else settings.image)
    proxy = f"http://sbx-{spec.idempotency_key}:{fresh}@drover-egress:8080"
    assert f"HTTPS_PROXY={proxy}" in cast(list[str], body["Env"])


async def test_network_recovery_failure_preserves_home_until_retry() -> None:
    gate = NetworkGate()
    provider = DockerSandboxProvider(gate, DockerSettings(egress_port=8080), lambda _: uuid4().hex)
    assert await provider.settle()
    spec = Spec(uuid4(), uuid4(), uuid4(), "allowlist", ("example.test",), None, False, 2, 512, 300)
    handle = replace(await provider.create(spec), recovery_spec=spec)
    home = gate.volume
    gate.container = None
    network = gate.networks[f"drover-net-{spec.idempotency_key.hex}"]
    network["Internal"] = False
    before = len(gate.requests)
    with pytest.raises(DockerAdapterError, match="network could not be prepared"):
        await provider.resume(handle, 300)
    assert gate.volume is home and gate.container is None
    assert all(method == "GET" for method, _, _ in gate.requests[before:])
    network["Internal"] = True
    assert (await provider.resume(handle, 300)).was_paused
    assert gate.volume is home


@pytest.mark.parametrize("pruned", [True, False])
async def test_wake_repairs_missing_network_before_first_command(pruned: bool) -> None:
    gate = NetworkGate()
    provider = DockerSandboxProvider(gate, DockerSettings(egress_port=8080), lambda _: uuid4().hex)
    assert await provider.settle()
    spec = Spec(uuid4(), uuid4(), uuid4(), "allowlist", ("example.test",), None, True, 2, 512, 300)
    handle = replace(await provider.create(spec), recovery_spec=spec)
    home = gate.volume
    assert not await provider.needs_wake(handle)
    assert gate.container is not None
    if pruned:
        gate.container = None
    else:
        gate.container["State"] = {"Running": False}
    gate.networks.clear()
    assert await provider.needs_wake(handle)
    resumed = await provider.resume(handle, 300)
    assert not await provider.needs_wake(resumed)
    assert gate.server_id in gate.networks[f"drover-net-{spec.idempotency_key.hex}"]["Containers"]
    output = [part async for part in provider.run(resumed, Command("pwd", (), 10))]
    assert output[-1].exit_code == 0 and gate.volume is home
    await provider.pause(handle)
    gate.container = None
    restarted = await provider.restart(handle, 300)
    assert not await provider.needs_wake(restarted) and gate.volume is home


async def test_recovery_logs_only_the_failure_site_and_engine_category(
    caplog: pytest.LogCaptureFixture,
) -> None:
    private = uuid4().hex

    async def reject(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _read_request(reader)
        data = f"No such image: {private}".encode()
        writer.write(
            f"HTTP/1.1 404 Not Found\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(reject, "127.0.0.1", 0)
    port = cast(tuple[str, int], server.sockets[0].getsockname())[1]
    transport = EngineGateTransport(f"http://127.0.0.1:{port}")
    try:
        await transport.request("POST", "/containers/create", {"Image": private})
    finally:
        await transport.close()
        server.close()
        await server.wait_closed()
    gate = FakeEngineGate()
    provider = DockerSandboxProvider(gate, DockerSettings())
    spec = Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)
    handle = await provider.create(spec)
    gate.container = None
    with pytest.raises(DockerAdapterError):
        await provider.resume(replace(handle, recovery_spec=spec, access_token=private), 300)
    assert "HTTP 404 (image missing)" in caplog.text
    assert "resume failed (DockerAdapterError in _home" in caplog.text
    assert private not in caplog.text and handle.provider_id not in caplog.text


@pytest.mark.parametrize("desktop", [True, False])
async def test_resume_verifies_legacy_volume_and_reissues_container_labels(desktop: bool) -> None:
    gate = NetworkGate()
    provider = DockerSandboxProvider(gate, DockerSettings(egress_port=8080), lambda _: uuid4().hex)
    assert await provider.settle()
    spec = Spec(uuid4(), uuid4(), uuid4(), "open", (), None, desktop, 2, 512, 300)
    original = await provider.create(spec)
    handle = replace(original, stored_key=spec.idempotency_key, recovery_spec=spec)
    home = gate.volume
    assert home is not None
    home["Name"] = handle.provider_id
    digest = home["Labels"].pop("drover.token")
    if desktop:
        home["Labels"].update(
            {"drover.image": "old", "drover.memory": "123", "drover.nanocpus": "1"}
        )
    gate.container = None
    gate.networks.clear()
    assert await provider.describe(handle) == SandboxInfo("stopped")
    await provider.set_network_policy(handle, "open", ())
    resumed = await provider.resume(handle, 300)
    assert resumed.was_paused and gate.volume is home
    assert "drover.token" not in home["Labels"]
    assert gate.container is not None
    assert gate.container["Config"]["Labels"]["drover.token"] == digest
    assert await provider.describe(resumed) == SandboxInfo("running")
    result = [part async for part in provider.run(resumed, Command("pwd", (), 10))]
    assert result[-1].exit_code == 0
    await provider.destroy(resumed)
    assert gate.container is None and gate.volume is None


async def test_legacy_recovery_requires_stored_identity_and_never_ignores_bad_hash() -> None:
    gate = FakeEngineGate()
    provider = DockerSandboxProvider(gate, DockerSettings())
    spec = Spec(uuid4(), uuid4(), uuid4(), "off", (), None, False, 2, 512, 300)
    handle = replace(
        await provider.create(spec), stored_key=spec.idempotency_key, recovery_spec=spec
    )
    home = gate.volume
    assert home is not None
    home["Name"] = handle.provider_id
    home["Labels"].pop("drover.token")
    labels = home["Labels"]
    gate.container = None
    before = len(gate.requests)
    for other in (replace(handle, stored_key=None), replace(handle, stored_key=uuid4())):
        with pytest.raises(DockerAdapterError):
            await provider.resume(other, 300)
    home["Name"] = "drover-" + uuid4().hex
    with pytest.raises(DockerAdapterError):
        await provider.resume(handle, 300)
    home["Name"] = handle.provider_id
    for key in ("drover.space", "drover.group", "drover.managed", "drover.key", "drover.token"):
        for value in (str(uuid4()), "", None):
            home["Labels"] = {**labels, key: value}
            with pytest.raises(DockerAdapterError):
                await provider.resume(handle, 300)
    assert all(method == "GET" for method, _, _ in gate.requests[before:])
