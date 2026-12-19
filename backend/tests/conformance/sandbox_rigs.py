"""Each Python sandbox adapter wired for the sandbox suite, offline.

E2B is served the recorded answers the .NET suite replays (tests/Drover.Adapters.Tests/Fixtures/e2b),
as E2BRig.cs serves them. The Python Docker adapter does not speak the .NET adapter's wire (it goes
through the engine gate, with its own labels and scripts), so the .NET Docker captures cannot be
replayed to it. It is served instead by ``NamespaceEngine``: a Docker engine stand-in, the stateful
FakeEngineGate of tests/test_sandboxes_docker.py grown into one whose containers are Linux
namespaces on this machine, so every command the adapter sends really runs.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import shutil
import signal
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import UUID

from conformance_http import RecordedServer, load
from sandbox_suite import REFUSES_WHAT_IT_DOES_NOT_CLAIM, SandboxCall, SandboxUnderTest

from drover.sandboxes.docker_adapter import DockerSandboxProvider, DockerSettings, EngineReply
from drover.sandboxes.e2b_adapter import ControlResilience, E2BSandboxProvider, E2BSettings
from drover.sandboxes.protocol import Spec

# The fixtures' metadata carries these, so the metadata check passes for the rig's spec (E2BRig.cs).
SPACE = UUID("0193a8f0-0000-7000-8000-000000000001")
GROUP = UUID("0193a8f0-0000-7000-8000-000000000002")
KEY = UUID("0193a8f0-0000-7000-8000-000000000003")
WORK_FOLDER = "/home/user/probe"


async def no_wait(seconds: float) -> None:
    """Offline, a wait passes no time: the fixture already holds what the service said after."""
    del seconds


def desktop_spec(spec: Spec, desktop: bool) -> Spec | None:
    """A spec with a screen, set up the way the engine asks for one (the display in the
    environment), or None when the provider claims no desktop."""
    return replace(spec, desktop=True, environment={"DISPLAY": ":0"}) if desktop else None


# region E2B (E2BRig.cs, E2BConformanceTests.cs)

E2B_AWAITING_CAPTURE = frozenset(
    {
        "pauses_at_the_idle_time",
        "allows_only_listed_hosts",
        "open_denies_private_ranges",
        "creates_with_the_asked_cpu",
        "closes_ipv6_with_ipv4",
    }
)
"""Scenarios that exist to prove real behavior, so their fixtures may only be captured from the
live service, never written by hand. E2BConformanceTests.cs leaves the same five out offline until a
live run has captured them; remove a name in the change that adds its captured fixture."""


def e2b_settings(scenario: str) -> E2BSettings:
    """E2B claims every network setting, so the refusal scenario runs without a desktop template to
    have something it does not claim (E2BRig.ForScenario)."""
    key = "e2b_" + os.urandom(20).hex()
    if scenario == REFUSES_WHAT_IT_DOES_NOT_CLAIM:
        return E2BSettings(key, "e2b.dev", desktop_template="")
    return E2BSettings(key, "e2b.dev")


def e2b_spec() -> Spec:
    return Spec(SPACE, GROUP, KEY, "open", (), None, False, None, None, 120)


@dataclass
class E2BRigs:
    """Starts E2B providers against recorded servers and closes them all afterwards."""

    servers: list[RecordedServer] = field(default_factory=list)
    providers: list[E2BSandboxProvider] = field(default_factory=list)

    async def start(self, scenario: str) -> SandboxUnderTest:
        exchanges = load("e2b", scenario) if scenario != "reports_what_it_can_do" else []
        # A command's stream recorded without its end stays open, as a running command's does.
        server = RecordedServer(exchanges, hold_open=scenario == "kills_on_cancel")
        self.servers.append(server)
        root = await server.start()

        async def wait(seconds: float) -> None:
            del seconds

        provider = E2BSandboxProvider(
            e2b_settings(scenario),
            api_address=root,
            daemon_address=root,
            allow_private_network=True,
            resilience=ControlResilience(sleep=wait, jitter=lambda: 0.5),
        )
        self.providers.append(provider)

        async def started() -> None:
            await server.holding.wait()
            # The daemon sent the start frame; let the adapter read it.
            await asyncio.sleep(0.05)

        spec = e2b_spec()
        return SandboxUnderTest(
            provider,
            spec,
            desktop_spec(spec, provider.capabilities.desktop),
            WORK_FOLDER,
            lambda: [
                SandboxCall(f"{sent.method} {sent.path}", sent.changes) for sent in server.sent
            ],
            no_wait,
            started,
        )

    async def close(self) -> None:
        for provider in self.providers:
            await provider.close()
        for server in self.servers:
            await server.close()


# endregion
# region Docker


def docker_spec() -> Spec:
    """DockerRig.Spec: a sandbox with no network, as a server without its egress proxy makes."""
    return Spec(SPACE, GROUP, KEY, "off", (), None, False, None, None, 120)


def docker_settings() -> DockerSettings:
    """No desktop image: a screen is an image's programs, which this machine does not have, so the
    rig claims none and the suite checks that one is refused."""
    return DockerSettings(desktop_image="")


_PATH = "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
# The container's own mounts, made inside its private mount namespace so nothing reaches this
# machine: the home volume, the profile's tmpfs folders, and the cgroup files Docker shows a
# container on cgroup v2, written from the limits the adapter asked for. The limits are shown, not
# enforced: the suite checks what the adapter asks the engine for.
# /home is a fresh tmpfs first, so the home volume needs no /home/user on this machine.
_INIT = """set -e
mount -t tmpfs -o mode=755 tmpfs /home
mkdir /home/user
mount --bind "$1" /home/user
mount -t tmpfs -o size=16m,mode=1777 tmpfs /run
mount -t tmpfs tmpfs /sys/fs/cgroup
printf '%s\\n' "$2" > /sys/fs/cgroup/cpu.max
printf '%s\\n' "$3" > /sys/fs/cgroup/memory.max
mount -t tmpfs -o mode=1777 tmpfs /tmp
echo ready
exec /usr/bin/python3 -I -c "$4"
"""
# HostConfig.Init: the container's first process reaps every process left to it, as docker-init
# does, so a killed command is gone and not left behind as a zombie.
_REAPER = """import os, signal
signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGCHLD})
while True:
    try:
        while os.waitpid(-1, os.WNOHANG)[0]:
            pass
    except ChildProcessError:
        pass
    signal.sigwaitinfo({signal.SIGCHLD})
"""


@dataclass
class _Container:
    labels: dict[str, str]
    environment: list[str]
    host: dict[str, Any]
    volume: str
    init: asyncio.subprocess.Process | None = None
    pid: int | None = None

    @property
    def running(self) -> bool:
        return self.init is not None and self.init.returncode is None

    def record(self) -> dict[str, Any]:
        return {
            "Config": {"Labels": self.labels, "Env": self.environment},
            "State": {"Running": self.running},
            "HostConfig": self.host,
        }


@dataclass
class _Exec:
    container: str
    command: list[str]
    environment: list[str]
    folder: str
    running: bool = False
    exit_code: int | None = None


class NamespaceEngine:
    """The engine calls the Docker adapter makes, answered as Docker Engine answers them.

    A container is a process in new PID, mount and network namespaces whose home folder is a
    volume folder under ``root``; an exec is ``nsenter`` into those namespaces. Its network has
    only an unconfigured loopback, which is a network that is off. Stopping a container ends its
    PID namespace, so every process in it ends, as with ``docker stop``; closing an exec's stream
    leaves its process running, as Docker does.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.containers: dict[str, _Container] = {}
        self.volumes: dict[str, dict[str, str]] = {}
        self.execs: dict[str, _Exec] = {}
        self.calls: list[SandboxCall] = []
        self.spawned = asyncio.Event()
        self._pumps: set[asyncio.Task[None]] = set()

    # region Requests

    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply:
        self.calls.append(SandboxCall(f"{method} {urlsplit(path).path}", method != "GET"))
        parts = urlsplit(path)
        segments = [unquote(part) for part in parts.path.split("/") if part][1:]
        query = parse_qs(parts.query)
        match method, segments:
            case "GET", ["containers", name, "json"]:
                found = self.containers.get(name)
                return _reply(404, {}) if found is None else _reply(200, found.record())
            case "POST", ["containers", "create"]:
                return self._create(query["name"][0], body or {})
            case "POST", ["containers", name, "start"]:
                return await self._start(name)
            case "POST", ["containers", name, "stop"]:
                return await self._stop(name)
            case "DELETE", ["containers", name]:
                if name not in self.containers:
                    return _reply(404, {})
                await self._stop(name)
                del self.containers[name]
                return _reply(204, None)
            case "GET", ["volumes", name]:
                labels = self.volumes.get(name)
                return _reply(404, {}) if labels is None else _reply(200, {"Labels": labels})
            case "POST", ["volumes", "create"]:
                assert body is not None
                name = cast(str, body["Name"])
                if name not in self.volumes:
                    self.volumes[name] = dict(cast(Mapping[str, str], body["Labels"]))
                    (self.root / name).mkdir(mode=0o755)
                return _reply(201, {"Name": name})
            case "DELETE", ["volumes", name]:
                if self.volumes.pop(name, None) is None:
                    return _reply(404, {})
                shutil.rmtree(self.root / name)
                return _reply(204, None)
            case "POST", ["containers", name, "exec"]:
                return self._exec(name, body or {})
            case "GET", ["exec", identifier, "json"]:
                found_exec = self.execs.get(identifier)
                if found_exec is None:
                    return _reply(404, {})
                return _reply(
                    200, {"Running": found_exec.running, "ExitCode": found_exec.exit_code}
                )
        raise AssertionError(
            f"The Docker adapter made a call the engine stand-in lacks: {method} {path}"
        )

    def _create(self, name: str, body: Mapping[str, object]) -> EngineReply:
        if name in self.containers:
            return _reply(409, {"message": "Conflict. The container name is already in use."})
        host = dict(cast(Mapping[str, Any], body["HostConfig"]))
        mounts = cast(list[Mapping[str, str]], host["Mounts"])
        volume = next(mount["Source"] for mount in mounts if mount["Target"] == "/home/user")
        self.containers[name] = _Container(
            dict(cast(Mapping[str, str], body["Labels"])),
            list(cast(list[str], body["Env"])),
            host,
            volume,
        )
        return _reply(201, {"Id": secrets.token_hex(32)})

    async def _start(self, name: str) -> EngineReply:
        container = self.containers.get(name)
        if container is None:
            return _reply(404, {})
        if container.running:
            return _reply(304, None)
        nano = int(container.host.get("NanoCpus") or 0)
        memory = int(container.host.get("Memory") or 0)
        init = await asyncio.create_subprocess_exec(
            "unshare",
            "--pid",
            "--fork",
            "--kill-child",
            "--mount",
            "--mount-proc",
            "--net",
            "--",
            "/bin/sh",
            "-c",
            _INIT,
            "init",
            str(self.root / container.volume),
            f"{nano // 10_000} 100000" if nano else "max 100000",
            str(memory) if memory else "max",
            _REAPER,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            env={"PATH": _PATH.partition("=")[2]},
        )
        assert init.stdout is not None
        ready = await asyncio.wait_for(init.stdout.readline(), 10)
        if ready != b"ready\n":
            raise AssertionError("The container stand-in could not start.")
        children_file = Path(f"/proc/{init.pid}/task/{init.pid}/children")
        children = (await asyncio.to_thread(children_file.read_text)).split()
        container.init, container.pid = init, int(children[0])
        return _reply(204, None)

    async def _stop(self, name: str) -> EngineReply:
        container = self.containers.get(name)
        if container is None:
            return _reply(404, {})
        if not container.running or container.init is None:
            return _reply(304, None)
        # The namespace's first process ends, and the kernel ends every other one in it.
        with contextlib.suppress(ProcessLookupError):
            os.kill(cast(int, container.pid), signal.SIGKILL)
        await container.init.wait()
        container.pid = None
        return _reply(204, None)

    def _exec(self, name: str, body: Mapping[str, object]) -> EngineReply:
        container = self.containers.get(name)
        if container is None:
            return _reply(404, {})
        if not container.running:
            return _reply(409, {"message": f"Container {name} is not running"})
        identifier = secrets.token_hex(32)
        self.execs[identifier] = _Exec(
            name,
            list(cast(list[str], body["Cmd"])),
            [*container.environment, *cast(list[str], body.get("Env") or [])],
            cast(str, body.get("WorkingDir") or "/home/user"),
        )
        return _reply(201, {"Id": identifier})

    # endregion
    # region Streams

    async def hijack(
        self, path: str, body: Mapping[str, object], stdin: bytes | None
    ) -> AsyncIterator[bytes]:
        self.calls.append(SandboxCall(f"POST {path}", True))
        assert body == {"Detach": False, "Tty": False}
        segments = [part for part in path.split("/") if part]
        run = self.execs[segments[-2]]
        container = self.containers[run.container]
        if not container.running:
            raise AssertionError("An exec started in a stopped container.")
        process = await asyncio.create_subprocess_exec(
            "nsenter",
            f"--target={container.pid}",
            "--pid",
            "--mount",
            "--net",
            "--",
            "/usr/bin/env",
            "-i",
            f"--chdir={run.folder}",
            _PATH,
            *run.environment,
            *run.command,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        run.running = True
        self.spawned.set()
        frames: asyncio.Queue[bytes | None] = asyncio.Queue()
        pump = asyncio.create_task(self._pump(process, run, stdin, frames))
        self._pumps.add(pump)
        pump.add_done_callback(self._pumps.discard)
        while (piece := await frames.get()) is not None:
            yield piece

    @staticmethod
    async def _pump(
        process: asyncio.subprocess.Process,
        run: _Exec,
        stdin: bytes | None,
        frames: asyncio.Queue[bytes | None],
    ) -> None:
        """Sends each piece of output as the program writes it, in Docker's multiplexed framing,
        and records the exit. It goes on when nobody reads, as an exec goes on in Docker."""

        async def read(stream: asyncio.StreamReader | None, kind: int) -> None:
            assert stream is not None
            while piece := await stream.read(65536):
                await frames.put(bytes([kind, 0, 0, 0]) + len(piece).to_bytes(4, "big") + piece)

        if stdin is not None and process.stdin is not None:
            process.stdin.write(stdin)
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                await process.stdin.drain()
            process.stdin.close()
        await asyncio.gather(read(process.stdout, 1), read(process.stderr, 2))
        code = await process.wait()
        run.exit_code = 128 - code if code < 0 else code
        run.running = False
        await frames.put(None)

    # endregion

    async def close(self) -> None:
        for name in list(self.containers):
            await self._stop(name)
        for pump in list(self._pumps):
            pump.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pump


def _reply(status: int, body: object) -> EngineReply:
    return EngineReply(status, b"" if body is None else json.dumps(body).encode())


@dataclass
class DockerRigs:
    root: Path
    engines: list[NamespaceEngine] = field(default_factory=list)

    async def start(self, scenario: str) -> SandboxUnderTest:
        del scenario
        folder = self.root / f"engine-{len(self.engines)}"
        folder.mkdir()
        engine = NamespaceEngine(folder)
        self.engines.append(engine)
        provider = DockerSandboxProvider(engine, docker_settings())

        async def started() -> None:
            await engine.spawned.wait()
            engine.spawned.clear()

        spec = docker_spec()
        return SandboxUnderTest(
            provider,
            spec,
            desktop_spec(spec, provider.capabilities.desktop),
            WORK_FOLDER,
            lambda: list(engine.calls),
            no_wait,
            started,
        )

    async def close(self) -> None:
        for engine in self.engines:
            await engine.close()


def namespaces_available() -> str | None:
    """Why this machine cannot run the Docker stand-in, or None. It needs root (or the rights to
    make namespaces and mounts), unshare and nsenter."""
    if os.geteuid() != 0:
        return "The Docker engine stand-in makes namespaces and mounts, which needs root."
    for program in ("unshare", "nsenter", "setsid", "curl", "pgrep", "find"):
        if shutil.which(program) is None:
            return f"The Docker engine stand-in needs {program}."
    return None


# endregion
