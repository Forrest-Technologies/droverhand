"""The E2B adapter against the recorded answers in tests/Drover.Adapters.Tests/Fixtures/e2b.

Ports of E2BConformanceTests (the sandbox suite, SandboxProviderConformance.cs) for the scenarios
the Python provider protocol has, and of E2BWireTests. The fixtures are served offline by a local
server that answers each request with the first unused exchange whose method and path suffix
match, then repeats the last match, as RecordedHandler.cs does. Every request goes to that server.
"""

import asyncio
import base64
import json
import os
import struct
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from drover.egress.policy import TRUSTED_HOSTS
from drover.providers.transport import OutboundBlockedError
from drover.sandboxes import desktop, e2b_adapter
from drover.sandboxes.e2b_adapter import (
    ControlResilience,
    E2BError,
    E2BFailure,
    E2BSandboxGoneError,
    E2BSandboxProvider,
    E2BSettingError,
    E2BSettings,
    e2b_settings,
    frame,
    network_rules,
    process_event,
    read_frames,
)
from drover.sandboxes.protocol import (
    Command,
    Handle,
    HeldButtonsError,
    Output,
    SandboxGoneError,
    SandboxPathMissingError,
    Spec,
)

_FIXTURES = Path(__file__).resolve().parents[2] / "tests/Drover.Adapters.Tests/Fixtures/e2b"
SANDBOX = "fixturesandbox0000001"
SPACE = UUID("0193a8f0-0000-7000-8000-000000000001")
GROUP = UUID("0193a8f0-0000-7000-8000-000000000002")
KEY = UUID("0193a8f0-0000-7000-8000-000000000003")
DAEMON_ACCESS = "fixture-envd-token"
WORK = "/home/user/probe"
STREAMING = "for i in 1 2 3; do echo line$i; sleep 0.3; done; echo oops >&2; exit 3"
REACH_OUT = "curl -sS -m 5 -o /dev/null https://example.com"
INPUT = bytes([0x68, 0x69, 0x00, 0xFF])
PROBE = "drover-probe-7f3a"
LONG_SLEEP = Command("/bin/sleep", ("30",), 60)
NO_SLEEP_LEFT = "pgrep -x sleep"
DATA = f"{WORK}/data.bin"
FILE_CONTENT = base64.b64decode("aGVsbG8A/wE=")


def _spec(**changes: Any) -> Spec:
    spec = Spec(SPACE, GROUP, KEY, "open", (), None, False, None, None, 120)
    return replace(spec, **changes)


def _shell(script: str, timeout: int = 60) -> Command:
    return Command("/bin/bash", ("-l", "-c", script), timeout)


def _key() -> str:
    return "e2b_" + os.urandom(20).hex()


# region The recorded server


@dataclass
class Sent:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes

    @property
    def json(self) -> Any:
        return json.loads(self.body)

    @property
    def changes(self) -> bool:
        return self.method != "GET"


@dataclass
class Exchange:
    method: str
    path: str
    status: int
    headers: dict[str, str]
    content_type: str
    body: bytes
    hold: bool = False

    def matches(self, method: str, path: str) -> bool:
        return (self.method in ("*", method)) and (self.path == "*" or path.endswith(self.path))


def _connect(stream: dict[str, Any]) -> tuple[bytes, bool]:
    body = b"".join(frame(json.dumps(message).encode()) for message in stream.get("messages", []))
    end = stream.get("end")
    if end is None:
        return body, True
    encoded = json.dumps(end).encode()
    return body + struct.pack(">BI", 2, len(encoded)) + encoded, False


def _exchanges(raw: list[dict[str, Any]]) -> list[Exchange]:
    found = []
    for item in raw:
        hold = False
        if "connect" in item:
            content_type = "application/connect+json"
            body, hold = _connect(item["connect"])
        elif "bytes_base64" in item:
            content_type, body = "application/octet-stream", base64.b64decode(item["bytes_base64"])
        else:
            content_type = "application/json"
            body = json.dumps(item["body"]).encode() if "body" in item else b""
        found.append(
            Exchange(
                item.get("method", "*"),
                item["path"],
                item.get("status", 200),
                item.get("headers", {}),
                content_type,
                body,
                hold,
            )
        )
    return found


def load(name: str) -> list[dict[str, Any]]:
    loaded = json.loads((_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    assert loaded["provenance"] in ("captured", "hand-written")
    return list(loaded["exchanges"])


@dataclass
class Rig:
    provider: E2BSandboxProvider
    sent: list[Sent]
    release: asyncio.Event = field(default_factory=asyncio.Event)
    holding: asyncio.Event = field(default_factory=asyncio.Event)
    waits: list[float] = field(default_factory=list)

    def calls(self) -> list[str]:
        return [f"{request.method} {request.path}" for request in self.sent]

    def handle(self, **changes: Any) -> Handle:
        return replace(Handle(SANDBOX, SPACE, GROUP, DAEMON_ACCESS), **changes)


def _recorded(waits: list[float], **changes: Any) -> ControlResilience:
    """Resilience that records its waits instead of sleeping, with the middle of the jitter."""

    async def wait(seconds: float) -> None:
        waits.append(seconds)

    return ControlResilience(**{"sleep": wait, "jitter": lambda: 0.5, **changes})


@pytest.fixture
async def rig() -> AsyncIterator[Callable[..., Any]]:
    servers: list[TestServer] = []
    providers: list[E2BSandboxProvider] = []

    async def start(
        scenario: str | list[dict[str, Any]],
        *,
        settings: E2BSettings | None = None,
        hold_open: bool = False,
    ) -> Rig:
        raw = load(scenario) if isinstance(scenario, str) else scenario
        exchanges = _exchanges(raw)
        unused = list(exchanges)
        sent: list[Sent] = []
        release = asyncio.Event()
        holding = asyncio.Event()

        async def answer(request: web.Request) -> web.StreamResponse:
            body = await request.read()
            sent.append(Sent(request.method, request.path, dict(request.headers), body))
            chosen = next((e for e in unused if e.matches(request.method, request.path)), None)
            if chosen is not None:
                unused.remove(chosen)
            else:
                chosen = next(
                    e for e in reversed(exchanges) if e.matches(request.method, request.path)
                )
            if chosen.status == 204:
                return web.Response(status=204, headers=chosen.headers)
            if not (chosen.hold and hold_open):
                return web.Response(
                    status=chosen.status,
                    body=chosen.body,
                    headers={**chosen.headers, "Content-Type": chosen.content_type},
                )
            # A stream without its end frame stays open, as a running command's does.
            response = web.StreamResponse(status=chosen.status)
            response.content_type = chosen.content_type
            await response.prepare(request)
            await response.write(chosen.body)
            holding.set()
            await release.wait()
            return response

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", answer)
        server = TestServer(app)
        await server.start_server()
        servers.append(server)
        root = str(server.make_url("/"))
        waits: list[float] = []
        provider = E2BSandboxProvider(
            settings or E2BSettings(_key(), "e2b.dev"),
            api_address=root,
            daemon_address=root,
            allow_private_network=True,
            resilience=_recorded(waits),
        )
        providers.append(provider)
        return Rig(provider, sent, release, holding, waits)

    yield start
    for provider in providers:
        await provider.close()
    for server in servers:
        await server.close()


async def run_to_end(
    provider: E2BSandboxProvider, handle: Handle, command: Command
) -> list[Output]:
    return [output async for output in provider.run(handle, command)]


async def read_all(provider: E2BSandboxProvider, handle: Handle, path: str) -> bytes:
    return b"".join([chunk async for chunk in provider.read_file(handle, path)])


def _stdout(outputs: list[Output]) -> bytes:
    return b"".join(output.data for output in outputs if output.stream == "stdout")


def _stderr(outputs: list[Output]) -> bytes:
    return b"".join(output.data for output in outputs if output.stream == "stderr")


# endregion
# region The sandbox suite (SandboxProviderConformance.cs)


async def test_creates_with_metadata(rig: Callable[..., Any]) -> None:
    subject = await rig("creates_with_metadata")
    handle = await subject.provider.create(_spec())
    assert handle.provider_id == SANDBOX
    assert handle.access_token
    assert (handle.space_id, handle.group_id) == (SPACE, GROUP)
    assert handle.access_token not in repr(handle)
    assert (await subject.provider.describe(handle)).state == "running"


async def test_runs_a_command(rig: Callable[..., Any]) -> None:
    subject = await rig("runs_a_command")
    handle = await subject.provider.create(_spec())
    outputs = await run_to_end(subject.provider, handle, _shell(STREAMING))
    assert len([output for output in outputs if output.stream == "stdout"]) > 1
    assert _stdout(outputs) == b"line1\nline2\nline3\n"
    assert _stderr(outputs) == b"oops\n"
    assert outputs[-1] == Output("exit", exit_code=3)
    assert all(output.stream != "exit" for output in outputs[:-1])


async def test_exits_zero(rig: Callable[..., Any]) -> None:
    subject = await rig("exits_zero")
    handle = await subject.provider.create(_spec())
    outputs = await run_to_end(subject.provider, handle, _shell("true"))
    assert outputs[-1] == Output("exit", exit_code=0)


async def test_passes_stdin_environment_and_folder(rig: Callable[..., Any]) -> None:
    subject = await rig("passes_stdin_environment_and_folder")
    handle = await subject.provider.create(_spec())
    echoed = await run_to_end(subject.provider, handle, Command("/bin/cat", (), 60, stdin=INPUT))
    printed = await run_to_end(
        subject.provider,
        handle,
        Command("/usr/bin/printenv", ("DROVER_PROBE",), 60, environment={"DROVER_PROBE": PROBE}),
    )
    folder = await run_to_end(
        subject.provider, handle, Command("/bin/pwd", (), 60, working_directory=WORK)
    )
    assert _stdout(echoed) == INPUT
    assert _stdout(printed) == f"{PROBE}\n".encode()
    assert _stdout(folder) == f"{WORK}\n".encode()
    for outputs in (echoed, printed, folder):
        assert outputs[-1] == Output("exit", exit_code=0)
    starts = [request.body[5:] for request in subject.sent if request.path.endswith("/Start")]
    assert json.loads(starts[1])["process"]["envs"] == {"DROVER_PROBE": PROBE}
    assert json.loads(starts[2])["process"]["cwd"] == WORK


async def test_kills_on_cancel(rig: Callable[..., Any]) -> None:
    subject = await rig("kills_on_cancel", hold_open=True)
    handle = await subject.provider.create(_spec())

    async def running() -> None:
        async for _ in subject.provider.run(handle, LONG_SLEEP):
            pass

    task = asyncio.create_task(running())
    await subject.holding.wait()
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    subject.release.set()
    signal = next(request for request in subject.sent if request.path.endswith("/SendSignal"))
    assert signal.json == {"process": {"pid": 1543}, "signal": "SIGNAL_SIGKILL"}
    assert signal.headers["X-Access-Token"] == DAEMON_ACCESS
    left = await run_to_end(subject.provider, handle, _shell(NO_SLEEP_LEFT))
    assert left[-1].exit_code not in (0, None)


async def test_stops_at_the_time_limit(rig: Callable[..., Any]) -> None:
    subject = await rig("stops_at_the_time_limit")
    handle = await subject.provider.create(_spec())
    outputs = await run_to_end(subject.provider, handle, replace(LONG_SLEEP, timeout_seconds=2))
    assert outputs[-1] == Output("exit", timed_out=True)
    signal = next(request for request in subject.sent if request.path.endswith("/SendSignal"))
    assert signal.json["process"]["pid"] == 1541
    left = await run_to_end(subject.provider, handle, _shell(NO_SLEEP_LEFT))
    assert left[-1].exit_code not in (0, None)


async def test_denies_network(rig: Callable[..., Any]) -> None:
    subject = await rig("denies_network")
    handle = await subject.provider.create(_spec())
    opened = await run_to_end(subject.provider, handle, _shell(REACH_OUT, 30))
    changed = await subject.provider.set_network_policy(handle, "off", ())
    closed = await run_to_end(subject.provider, handle, _shell(REACH_OUT, 30))
    assert changed == handle
    assert opened[-1].exit_code == 0
    assert closed[-1].exit_code not in (0, 127, None)
    update = next(request for request in subject.sent if request.method == "PUT")
    assert update.path == f"/sandboxes/{SANDBOX}/network"
    assert update.json == {"denyOut": ["0.0.0.0/0"]}


async def test_pauses_and_resumes(rig: Callable[..., Any]) -> None:
    subject = await rig("pauses_and_resumes")
    handle = await subject.provider.create(_spec())
    await subject.provider.write_file(handle, DATA, FILE_CONTENT)
    await subject.provider.pause(handle)
    paused = (await subject.provider.describe(handle)).state
    resumed = await subject.provider.resume(handle, 120)
    assert paused == "stopped"
    assert resumed.provider_id == handle.provider_id
    assert resumed.was_paused
    assert await read_all(subject.provider, resumed, DATA) == FILE_CONTENT
    connect = next(request for request in subject.sent if request.path.endswith("/connect"))
    assert connect.path == f"/v2/sandboxes/{SANDBOX}/connect"
    assert connect.json == {"timeout": 120}


async def test_refuses_a_paused_sandbox(rig: Callable[..., Any]) -> None:
    subject = await rig("refuses_a_paused_sandbox")
    handle = await subject.provider.create(_spec())
    await subject.provider.write_file(handle, DATA, FILE_CONTENT)
    await subject.provider.pause(handle)
    operations: list[Callable[[], Awaitable[Any]]] = [
        lambda: run_to_end(subject.provider, handle, _shell("true")),
        lambda: read_all(subject.provider, handle, DATA),
        lambda: subject.provider.write_file(handle, DATA, FILE_CONTENT),
        lambda: subject.provider.list_files(handle, WORK),
    ]
    for operation in operations:
        with pytest.raises(E2BError) as failure:
            await operation()
        assert failure.value.failure is E2BFailure.NOT_RUNNING
        assert failure.value.not_started
    assert not any(request.path.endswith("/Start") for request in subject.sent)
    assert sum(request.path == "/files" for request in subject.sent) == 1
    assert (await subject.provider.describe(handle)).state == "stopped"
    resumed = await subject.provider.resume(handle, 120)
    assert resumed.was_paused
    assert await read_all(subject.provider, resumed, DATA) == FILE_CONTENT


async def test_pauses_a_paused_sandbox(rig: Callable[..., Any]) -> None:
    subject = await rig("pauses_a_paused_sandbox")
    handle = await subject.provider.create(_spec())
    await subject.provider.pause(handle)
    await subject.provider.pause(handle)
    assert (await subject.provider.describe(handle)).state == "stopped"


async def test_destroys(rig: Callable[..., Any]) -> None:
    subject = await rig("destroys")
    handle = await subject.provider.create(_spec())
    await subject.provider.destroy(handle)
    state = (await subject.provider.describe(handle)).state
    await subject.provider.destroy(handle)
    assert state == "gone"
    assert subject.calls().count(f"DELETE /sandboxes/{SANDBOX}") == 1


async def test_creates_once_per_key(rig: Callable[..., Any]) -> None:
    subject = await rig("creates_once_per_key")
    first = await subject.provider.create(_spec())
    second = await subject.provider.create(_spec())
    assert second.provider_id == first.provider_id
    keys = {r.headers["Idempotency-Key"] for r in subject.sent if r.path == "/v2/sandboxes"}
    assert keys == {str(KEY)}
    assert (await subject.provider.describe(first)).state == "running"
    await subject.provider.destroy(first)
    assert (await subject.provider.describe(second)).state == "gone"


async def test_resume_keeps_a_running_sandbox(rig: Callable[..., Any]) -> None:
    subject = await rig("resume_keeps_a_running_sandbox")
    handle = await subject.provider.create(_spec())
    await subject.provider.write_file(handle, DATA, FILE_CONTENT)
    assert (await subject.provider.describe(handle)).state == "running"
    resumed = await subject.provider.resume(handle, 180)
    assert resumed.provider_id == handle.provider_id
    assert not resumed.was_paused
    assert (await subject.provider.describe(resumed)).state == "running"
    assert await read_all(subject.provider, resumed, DATA) == FILE_CONTENT


async def test_reports_a_gone_sandbox(rig: Callable[..., Any]) -> None:
    subject = await rig("reports_a_gone_sandbox")
    handle = await subject.provider.create(_spec())
    await subject.provider.destroy(handle)
    for operation in (
        lambda: subject.provider.pause(handle),
        lambda: subject.provider.resume(handle, 120),
        lambda: run_to_end(subject.provider, handle, _shell("true")),
        lambda: subject.provider.set_network_policy(handle, "off", ()),
    ):
        with pytest.raises(E2BSandboxGoneError) as failure:
            await operation()
        assert failure.value.failure is E2BFailure.NOT_FOUND
        assert isinstance(failure.value, SandboxGoneError)
        assert handle.access_token not in str(failure.value)
    assert (await subject.provider.describe(handle)).state == "gone"


async def test_refuses_another_groups_handle(rig: Callable[..., Any]) -> None:
    subject = await rig("refuses_another_groups_handle")
    handle = await subject.provider.create(_spec())
    for foreign in (replace(handle, group_id=uuid4()), replace(handle, space_id=uuid4())):
        before = len(subject.sent)
        for operation in (
            lambda h=foreign: subject.provider.describe(h),
            lambda h=foreign: subject.provider.pause(h),
            lambda h=foreign: subject.provider.resume(h, 120),
            lambda h=foreign: run_to_end(subject.provider, h, _shell("true")),
            lambda h=foreign: subject.provider.set_network_policy(h, "off", ()),
            lambda h=foreign: subject.provider.destroy(h),
        ):
            with pytest.raises(E2BError) as failure:
                await operation()
            assert failure.value.failure is E2BFailure.HANDLE_MISMATCH
            assert handle.access_token not in str(failure.value)
        assert all(not request.changes for request in subject.sent[before:])
    assert (await subject.provider.describe(handle)).state == "running"


async def test_refuses_a_wrong_token(rig: Callable[..., Any]) -> None:
    # The captured fixture refuses the daemon's file calls. The same refusal on the command call
    # is checked too, from the captured answer's shape.
    exchanges = load("refuses_a_wrong_token")
    refusal = next(item for item in exchanges if item.get("status") == 401)
    exchanges.append({**refusal, "path": "/process.Process/Start"})
    subject = await rig(exchanges)
    handle = await subject.provider.create(_spec())
    wrong = replace(handle, access_token=f"wrong-{uuid4().hex}")
    operations: list[Callable[[], Awaitable[Any]]] = [
        lambda: subject.provider.list_files(wrong, WORK),
        lambda: read_all(subject.provider, wrong, DATA),
        lambda: run_to_end(subject.provider, wrong, _shell("true")),
    ]
    for operation in operations:
        with pytest.raises(E2BError) as failure:
            await operation()
        assert failure.value.failure is E2BFailure.UNAUTHORIZED
        for text in (str(failure.value), repr(failure.value)):
            assert wrong.access_token not in text
            assert handle.access_token not in text


async def test_reports_what_it_can_do(rig: Callable[..., Any]) -> None:
    subject = await rig([])
    another = await rig([])
    first = subject.provider.capabilities
    assert subject.provider.capabilities == first
    assert another.provider.capabilities == first
    assert "off" in first.networks
    assert first.networks <= {"off", "allowlist", "open"}
    assert first.hard_boundary
    assert first.cpu_at_create
    assert not first.memory_at_create
    assert first.pauses_on_own
    assert first.can_lock_egress
    # A desktop template is set by default, so a desktop is claimed.
    assert first.desktop


async def test_refuses_what_it_does_not_claim(rig: Callable[..., Any]) -> None:
    # E2BWireTests.A_desktop_is_refused_when_no_desktop_template_is_set
    subject = await rig([], settings=E2BSettings(_key(), "e2b.dev", desktop_template=""))
    claimed = subject.provider.capabilities
    assert not claimed.desktop
    for spec in (_spec(desktop=True), _spec(memory_mb=1024)):
        with pytest.raises(E2BError) as failure:
            await subject.provider.create(spec)
        assert failure.value.failure is E2BFailure.NOT_SUPPORTED
    assert subject.sent == []
    assert claimed.networks == {"off", "allowlist", "open"}


async def test_a_malformed_key_is_an_invalid_key_without_echoing_it(
    rig: Callable[..., Any],
) -> None:
    key = _key()
    subject = await rig("malformed_key", settings=E2BSettings(key, "e2b.dev"))
    with pytest.raises(E2BError) as failure:
        await subject.provider.create(_spec())
    assert failure.value.failure is E2BFailure.INVALID_KEY
    assert key not in str(failure.value)
    assert key[:8] not in str(failure.value)
    assert subject.sent[0].headers["X-API-Key"] == key


# endregion
# region What is sent (E2BWireTests.cs)


def test_the_daemon_is_reached_on_the_direct_host_for_the_sandbox() -> None:
    provider = E2BSandboxProvider(E2BSettings(_key(), "e2b.dev"))
    url = provider._daemon_url(
        Handle("abc123", SPACE, GROUP, DAEMON_ACCESS), "process.Process/Start"
    )
    assert str(url) == "https://49983-abc123.e2b.dev/process.Process/Start"


async def test_create_sends_the_template_ttl_auto_pause_metadata_network_and_idempotency_key(
    rig: Callable[..., Any],
) -> None:
    subject = await rig("creates_with_metadata")
    await subject.provider.create(_spec())
    create = subject.sent[0]
    assert (create.method, create.path) == ("POST", "/v2/sandboxes")
    assert create.headers["Idempotency-Key"] == str(KEY)
    assert create.headers["X-API-Key"].startswith("e2b_")
    body = create.json
    assert body["templateID"] == "base"
    assert body["timeout"] == 120
    assert body["autoPause"] is True
    assert body["autoPauseMemory"] is True
    assert body["metadata"] == {"drover.space": str(SPACE), "drover.group": str(GROUP)}
    assert body["network"]["allowPublicTraffic"] is False
    assert len(body["network"]["denyOut"]) == 10
    assert "envVars" not in body
    assert "cpuCount" not in body


async def test_a_size_sends_its_core_count_and_an_image_its_template(
    rig: Callable[..., Any],
) -> None:
    subject = await rig("creates_with_metadata")
    await subject.provider.create(_spec(cpu=2, image="custom", environment={"A": "b"}))
    body = subject.sent[0].json
    assert body["cpuCount"] == 2
    assert body["templateID"] == "custom"
    assert body["envVars"] == {"A": "b"}


async def test_a_missing_named_template_points_at_the_settings(rig: Callable[..., Any]) -> None:
    subject = await rig([{"method": "POST", "path": "/v2/sandboxes", "status": 404, "body": {}}])
    with pytest.raises(E2BError) as failure:
        await subject.provider.create(_spec())
    assert failure.value.failure is E2BFailure.NOT_SUPPORTED
    assert not isinstance(failure.value, SandboxGoneError)
    assert "Check the template names" in str(failure.value)


@pytest.mark.parametrize("sandbox_id", ["UPPER", "evil/x", "a" * 60])
async def test_a_creation_answered_with_an_unreadable_id_is_refused(
    rig: Callable[..., Any], sandbox_id: str
) -> None:
    created = {"sandboxID": sandbox_id, "envdAccessToken": DAEMON_ACCESS}
    subject = await rig([{"method": "POST", "path": "/v2/sandboxes", "body": created}])
    with pytest.raises(E2BError) as failure:
        await subject.provider.create(_spec())
    assert failure.value.failure is E2BFailure.UNAVAILABLE
    assert len(subject.sent) == 1


async def test_a_creation_without_a_token_is_killed(rig: Callable[..., Any]) -> None:
    subject = await rig(
        [
            {"method": "POST", "path": "/v2/sandboxes", "body": {"sandboxID": SANDBOX}},
            {"method": "DELETE", "path": f"/sandboxes/{SANDBOX}", "status": 204},
        ]
    )
    with pytest.raises(E2BError):
        await subject.provider.create(_spec())
    assert subject.calls()[-1] == f"DELETE /sandboxes/{SANDBOX}"


async def test_a_command_is_one_connect_frame_with_the_token_the_user_and_the_deadline(
    rig: Callable[..., Any],
) -> None:
    subject = await rig("exits_zero")
    handle = await subject.provider.create(_spec())
    await run_to_end(subject.provider, handle, Command("/bin/ls", ("-la", "; rm -rf /"), 9))
    start = next(request for request in subject.sent if request.path == "/process.Process/Start")
    assert start.headers["X-Access-Token"] == DAEMON_ACCESS
    assert start.headers["Authorization"] == "Basic " + base64.b64encode(b"user:").decode()
    assert start.headers["Connect-Timeout-Ms"] == "9000"
    assert start.headers["Connect-Protocol-Version"] == "1"
    assert start.headers["Content-Type"] == "application/connect+json"
    assert start.body[0] == 0
    assert struct.unpack(">I", start.body[1:5])[0] == len(start.body) - 5
    body = json.loads(start.body[5:])
    assert body["process"]["cmd"] == "/bin/ls"
    assert body["process"]["args"] == ["-la", "; rm -rf /"]
    assert body["stdin"] is False
    assert "cwd" not in body["process"]


async def test_stdin_goes_to_the_started_process_and_is_closed_before_waiting_for_exit(
    rig: Callable[..., Any],
) -> None:
    replies = [
        {"method": "POST", "path": "/process.Process/SendInput", "body": {}},
        {"method": "POST", "path": "/process.Process/CloseStdin", "body": {}},
    ]
    subject = await rig([*load("exits_zero"), *replies])
    handle = await subject.provider.create(_spec())
    password = uuid4().hex
    await run_to_end(
        subject.provider,
        handle,
        Command("xdotool", ("type", "--file", "-"), 60, stdin=password.encode()),
    )
    last = subject.sent[-3:]
    assert [request.path for request in last] == [
        "/process.Process/Start",
        "/process.Process/SendInput",
        "/process.Process/CloseStdin",
    ]
    start = json.loads(last[0].body[5:])
    assert start["stdin"] is True
    assert password not in last[0].body.decode()
    assert last[1].json == {
        "process": {"pid": 1541},
        "input": {"stdin": base64.b64encode(password.encode()).decode()},
    }
    assert last[2].json == {"process": {"pid": 1541}}


@pytest.mark.parametrize("sandbox_id", ["evil.example.com/x", "UPPER", ""])
async def test_a_handle_whose_id_is_not_an_e2b_id_is_refused_before_any_request(
    rig: Callable[..., Any], sandbox_id: str
) -> None:
    subject = await rig("creates_with_metadata")
    with pytest.raises(E2BError) as failure:
        await run_to_end(subject.provider, subject.handle(provider_id=sandbox_id), _shell("true"))
    assert failure.value.failure is E2BFailure.HANDLE_MISMATCH
    assert subject.sent == []


async def test_no_key_means_no_request(rig: Callable[..., Any]) -> None:
    subject = await rig("creates_with_metadata", settings=E2BSettings("", "e2b.dev"))
    with pytest.raises(E2BError) as failure:
        await subject.provider.create(_spec())
    assert failure.value.failure is E2BFailure.INVALID_KEY
    assert subject.sent == []


# endregion
# region Checked records


async def test_the_first_operation_reads_the_record_and_the_next_within_the_fresh_time_does_not(
    rig: Callable[..., Any],
) -> None:
    subject = await rig("exits_zero")
    handle = subject.handle()
    await run_to_end(subject.provider, handle, _shell("true"))
    await run_to_end(subject.provider, handle, _shell("true"))
    assert subject.calls().count(f"GET /sandboxes/{SANDBOX}") == 1


async def test_a_handle_for_another_group_is_checked_even_when_the_sandbox_is_cached(
    rig: Callable[..., Any],
) -> None:
    subject = await rig("exits_zero")
    await run_to_end(subject.provider, subject.handle(), _shell("true"))
    with pytest.raises(E2BError) as failure:
        await run_to_end(subject.provider, subject.handle(group_id=uuid4()), _shell("true"))
    assert failure.value.failure is E2BFailure.HANDLE_MISMATCH
    assert subject.calls().count(f"GET /sandboxes/{SANDBOX}") == 2


async def test_describe_always_asks_the_provider(rig: Callable[..., Any]) -> None:
    subject = await rig("creates_with_metadata")
    handle = subject.handle()
    for _ in range(3):
        assert (await subject.provider.describe(handle)).state == "running"
    assert subject.calls().count(f"GET /sandboxes/{SANDBOX}") == 3


async def test_pause_and_destroy_forget_the_checked_record(rig: Callable[..., Any]) -> None:
    exchanges = [*load("exits_zero"), *load("destroys")[2:]]
    subject = await rig(exchanges)
    handle = subject.handle()
    await run_to_end(subject.provider, handle, _shell("true"))
    await subject.provider.destroy(handle)
    with pytest.raises(E2BSandboxGoneError):
        await run_to_end(subject.provider, handle, _shell("true"))


async def test_a_pause_that_meets_a_conflict_fails_when_the_sandbox_is_not_paused(
    rig: Callable[..., Any],
) -> None:
    running = load("creates_with_metadata")[1]
    subject = await rig(
        [
            running,
            {"method": "POST", "path": f"/sandboxes/{SANDBOX}/pause", "status": 409, "body": {}},
        ]
    )
    with pytest.raises(E2BError) as failure:
        await subject.provider.pause(subject.handle())
    assert failure.value.failure is E2BFailure.CONFLICT


async def test_an_unresponsive_guest_resumes_from_disk(rig: Callable[..., Any]) -> None:
    connected = load("pauses_and_resumes")[6]
    paused = load("pauses_and_resumes")[4]
    unresponsive = {
        "method": "POST",
        "path": f"/sandboxes/{SANDBOX}/connect",
        "status": 500,
        "body": {"code": 500, "error_code": "sandbox_snapshot_guest_agent_unresponsive"},
    }
    # A 500 is transient, so the control plane's retries send it four times before the answer is read.
    subject = await rig([paused, *[unresponsive] * 4, {**connected, "status": 200}])
    resumed = await subject.provider.resume(subject.handle(), 60)
    connects = [request.json for request in subject.sent if request.path.endswith("/connect")]
    assert connects == [{"timeout": 60}] * 4 + [{"timeout": 60, "memory": False}]
    assert len(subject.waits) == 3
    assert resumed.was_paused


async def test_an_older_daemon_is_logged_once(
    rig: Callable[..., Any], caplog: pytest.LogCaptureFixture
) -> None:
    created = {"sandboxID": SANDBOX, "envdAccessToken": DAEMON_ACCESS, "envdVersion": "0.9.1"}
    subject = await rig([{"method": "POST", "path": "/v2/sandboxes", "body": created}])
    await subject.provider.create(_spec())
    await subject.provider.create(_spec())
    older = [record for record in caplog.records if "older than verified" in record.getMessage()]
    assert len(older) == 1


# endregion
# region Connect frames and process events


class _Protocol:
    def pause_reading(self, **_: object) -> None:
        pass

    def resume_reading(self, **_: object) -> None:
        pass


def _reader(*chunks: bytes) -> aiohttp.StreamReader:
    reader = aiohttp.StreamReader(_Protocol(), 2**16, loop=asyncio.get_running_loop())  # type: ignore[arg-type]
    for chunk in chunks:
        reader.feed_data(chunk)
    reader.feed_eof()
    return reader


def _end(body: dict[str, Any]) -> bytes:
    encoded = json.dumps(body).encode()
    return struct.pack(">BI", 2, len(encoded)) + encoded


async def _read(reader: aiohttp.StreamReader) -> list[Any]:
    return [message async for message in read_frames(reader)]


def test_a_frame_is_a_flag_byte_a_big_endian_length_and_the_message() -> None:
    assert frame(b'{"a":1}') == b"\x00\x00\x00\x00\x07" + b'{"a":1}'


async def test_frames_are_read_whole_when_they_arrive_one_byte_at_a_time() -> None:
    stream = frame(b'{"a":1}') + frame(b'{"b":2}') + _end({})
    assert await _read(_reader(*(bytes([byte]) for byte in stream))) == [{"a": 1}, {"b": 2}]


async def test_an_error_at_the_end_of_the_stream_becomes_its_failure() -> None:
    for code, failure in (
        ("deadline_exceeded", E2BFailure.TIMED_OUT),
        ("not_found", E2BFailure.NOT_FOUND),
        ("unauthenticated", E2BFailure.UNAUTHORIZED),
        ("resource_exhausted", E2BFailure.RATE_LIMITED),
        ("internal", E2BFailure.UNAVAILABLE),
    ):
        with pytest.raises(E2BError) as raised:
            await _read(_reader(_end({"error": {"code": code}})))
        assert raised.value.failure is failure


async def test_a_compressed_or_oversized_frame_is_refused() -> None:
    for header in (struct.pack(">BI", 1, 2) + b"{}", struct.pack(">BI", 0, 16 * 1024 * 1024 + 1)):
        with pytest.raises(E2BError) as raised:
            await _read(_reader(header))
        assert raised.value.failure is E2BFailure.UNAVAILABLE


async def test_a_stream_that_stops_without_its_end_frame_or_mid_frame_is_incomplete() -> None:
    for stream in (frame(b"{}"), frame(b'{"a":1}')[:-2]):
        with pytest.raises(E2BError, match="ended before it was complete"):
            await _read(_reader(stream))


def test_process_events() -> None:
    assert process_event({"event": {"end": {"exited": True}}}) == Output("exit", exit_code=0)
    encoded = base64.b64encode(b"\x00\xff").decode()
    assert process_event({"event": {"data": {"pty": encoded}}}) == Output("stdout", b"\x00\xff")
    assert process_event({"event": {"data": {"stderr": encoded}}}) == Output("stderr", b"\x00\xff")
    assert process_event({"event": {"keepalive": {}}}) is None
    for bad in ({}, {"event": {"data": {"stdout": "!!"}}}, {"event": {"end": {"exitCode": "1"}}}):
        with pytest.raises(E2BError):
            process_event(bad)


# endregion
# region Failures and network rules


@pytest.mark.parametrize(
    ("status", "sandbox_plane", "failure"),
    [
        (401, False, E2BFailure.INVALID_KEY),
        (403, False, E2BFailure.FORBIDDEN),
        (401, True, E2BFailure.UNAUTHORIZED),
        (403, True, E2BFailure.UNAUTHORIZED),
        (402, False, E2BFailure.QUOTA_EXCEEDED),
        (404, False, E2BFailure.NOT_FOUND),
        (408, False, E2BFailure.RETRY_LATER),
        (409, False, E2BFailure.CONFLICT),
        (413, True, E2BFailure.TOO_LARGE),
        (429, False, E2BFailure.RATE_LIMITED),
        (500, False, E2BFailure.UNAVAILABLE),
        (503, False, E2BFailure.RETRY_LATER),
        (418, False, E2BFailure.REJECTED),
    ],
)
async def test_statuses_map_to_failures(
    rig: Callable[..., Any], status: int, sandbox_plane: bool, failure: E2BFailure
) -> None:
    path = "/process.Process/Start" if sandbox_plane else f"/sandboxes/{SANDBOX}/connect"
    answer = {"method": "*", "path": path, "status": status, "body": {"message": "no"}}
    subject = await rig([load("creates_with_metadata")[1], answer])
    with pytest.raises(E2BError) as raised:
        if sandbox_plane:
            await run_to_end(subject.provider, subject.handle(), _shell("true"))
        else:
            await subject.provider.resume(subject.handle(), 60)
    assert raised.value.failure is failure
    assert isinstance(raised.value, SandboxGoneError) == (failure is E2BFailure.NOT_FOUND)


async def test_should_retry_and_an_idempotent_creation_in_progress_mean_retry_later(
    rig: Callable[..., Any],
) -> None:
    for answer in (
        {"status": 409, "body": {"code": "idempotency_in_progress"}},
        {"status": 400, "body": {}, "headers": {"Should-Retry": "true"}},
    ):
        subject = await rig([{"method": "POST", "path": "/v2/sandboxes", **answer}])
        with pytest.raises(E2BError) as raised:
            await subject.provider.create(_spec())
        assert raised.value.failure is E2BFailure.RETRY_LATER


async def test_a_rate_limit_keeps_the_wait_the_provider_asked_for(rig: Callable[..., Any]) -> None:
    answer = {"status": 429, "body": {}, "headers": {"Retry-After": "7"}}
    subject = await rig([{"method": "POST", "path": "/v2/sandboxes", **answer}])
    with pytest.raises(E2BError) as raised:
        await subject.provider.create(_spec())
    assert raised.value.failure is E2BFailure.RATE_LIMITED
    assert raised.value.retry_after == 7


async def test_an_unreachable_provider_is_unavailable_and_a_blocked_one_rejected() -> None:
    waits: list[float] = []
    unreachable = E2BSandboxProvider(
        E2BSettings(_key(), "e2b.dev"),
        api_address="http://127.0.0.1:1/",
        allow_private_network=True,
        resilience=_recorded(waits),
    )
    blocked = E2BSandboxProvider(
        E2BSettings(_key(), "e2b.dev"),
        api_address="http://127.0.0.1:1/",
        resilience=_recorded(waits),
    )
    try:
        for provider, failure in (
            (unreachable, E2BFailure.UNAVAILABLE),
            (blocked, E2BFailure.REJECTED),
        ):
            with pytest.raises(E2BError) as raised:
                await provider.create(_spec())
            assert raised.value.failure is failure
    finally:
        await unreachable.close()
        await blocked.close()
    # A refused connection is tried four times; a policy refusal once.
    assert len(waits) == 3


def test_off_denies_all_traffic_and_create_turns_off_public_inbound_traffic() -> None:
    created = network_rules("off", ("example.com",), create=True)
    updated = network_rules("off", (), create=False)
    assert created == {"denyOut": ["0.0.0.0/0"], "allowPublicTraffic": False}
    assert updated == {"denyOut": ["0.0.0.0/0"]}


def test_an_allowlist_allows_its_domains_and_denies_everything_else() -> None:
    rules = network_rules("allowlist", ("Example.com ", "*.pypi.org"), create=False)
    assert rules["allowOut"] == list(dict.fromkeys(["example.com", "*.pypi.org", *TRUSTED_HOSTS]))
    assert rules["denyOut"] == ["0.0.0.0/0"]


@pytest.mark.parametrize(
    "host", ["10.0.0.0/8", "0.0.0.0/0", "169.254.169.254", "https://example.com", "*", ""]
)
def test_an_allowlist_entry_that_is_not_a_domain_name_is_refused(host: str) -> None:
    with pytest.raises(E2BError) as raised:
        network_rules("allowlist", (host,), create=False)
    assert raised.value.failure is E2BFailure.REJECTED


def test_open_still_denies_private_and_metadata_ranges() -> None:
    rules = network_rules("open", (), create=False)
    assert "allowOut" not in rules
    for block in ("0.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "192.0.0.0/24", "224.0.0.0/3"):
        assert block in rules["denyOut"]


async def test_an_unknown_network_is_refused_before_anything_changes(
    rig: Callable[..., Any],
) -> None:
    subject = await rig("creates_with_metadata")
    with pytest.raises(E2BError) as raised:
        await subject.provider.set_network_policy(subject.handle(), "everywhere", ())
    assert raised.value.failure is E2BFailure.REJECTED
    assert subject.sent == []


# endregion
# region Settings (SandboxKeySettingTests)


def test_a_key_in_the_setting_is_read_with_the_optional_names() -> None:
    key = _key()
    settings = e2b_settings(
        {
            "Drover__Sandbox__E2B__ApiKey": f" {key} ",
            "Drover__Sandbox__E2B__Domain": "e2b.example.test",
            "Drover__Sandbox__E2B__DesktopTemplate": "my-desktop",
        }
    )
    assert settings == E2BSettings(key, "e2b.example.test", "base", "my-desktop")
    assert key not in repr(settings)


def test_a_key_in_a_file_is_read_from_the_file(tmp_path: Path) -> None:
    key = _key()
    path = tmp_path / "key"
    path.write_text(f"{key}\n", encoding="utf-8")
    assert e2b_settings({"DROVER__SANDBOX__E2B__APIKEYFILE": str(path)}).api_key == key


@pytest.mark.parametrize(
    "setting", ["Drover__Sandbox__E2B__ApiKey", "Drover__Sandbox__E2B__ApiKeyFile"]
)
def test_a_key_that_is_not_an_e2b_key_stops_the_server_naming_the_setting_and_never_the_value(
    setting: str, tmp_path: Path
) -> None:
    wrong = "sk-" + os.urandom(20).hex()
    value = wrong
    if setting.endswith("File"):
        path = tmp_path / "key"
        path.write_text(wrong, encoding="utf-8")
        value = str(path)
    with pytest.raises(E2BSettingError) as failure:
        e2b_settings({setting: value})
    message = str(failure.value)
    assert setting in message
    assert "e2b_" in message
    assert wrong not in message


def test_a_key_given_both_ways_or_a_missing_file_stops_the_server(tmp_path: Path) -> None:
    with pytest.raises(E2BSettingError, match="one way only"):
        e2b_settings(
            {"Drover__Sandbox__E2B__ApiKey": _key(), "Drover__Sandbox__E2B__ApiKeyFile": "x"}
        )
    with pytest.raises(E2BSettingError, match="Drover__Sandbox__E2B__ApiKeyFile"):
        e2b_settings({"Drover__Sandbox__E2B__ApiKeyFile": str(tmp_path / "absent")})


def test_a_domain_that_is_not_a_host_name_stops_the_server() -> None:
    with pytest.raises(E2BSettingError, match="Drover__Sandbox__E2B__Domain"):
        e2b_settings(
            {"Drover__Sandbox__E2B__ApiKey": _key(), "Drover__Sandbox__E2B__Domain": "x/@evil"}
        )


# endregion


# region Control-plane resilience (the standard resilience handler of the other server)


class _Answer:
    """Just enough of a response for the retry loop."""

    def __init__(self, status: int, **headers: str) -> None:
        self.status = status
        self.headers = headers
        self.released = False

    def release(self) -> None:
        self.released = True


def _answers(*steps: _Answer | BaseException) -> tuple[Callable[[], Any], list[int]]:
    tried: list[int] = []

    async def attempt() -> Any:
        tried.append(len(tried))
        step = steps[min(len(tried) - 1, len(steps) - 1)]
        if isinstance(step, BaseException):
            raise step
        return step

    return attempt, tried


async def test_backoff_is_polly_decorrelated_jitter_from_two_seconds() -> None:
    waits: list[float] = []
    resilience = _recorded(waits)
    attempt, tried = _answers(_Answer(503))
    answer = await resilience.send(attempt)
    assert answer.status == 503
    assert len(tried) == 4
    assert waits == pytest.approx([1.7948098711584, 2.186007094763358, 4.0714959252432665])


async def test_a_transient_answer_is_retried_until_one_succeeds() -> None:
    waits: list[float] = []
    first, second, done = _Answer(500), _Answer(408), _Answer(200)
    attempt, tried = _answers(first, second, done)
    answer = await _recorded(waits).send(attempt)
    assert answer.status == 200
    assert len(tried) == 3
    assert first.released and second.released


async def test_retry_after_is_honored_as_seconds_and_as_a_date() -> None:
    waits: list[float] = []
    resilience = _recorded(waits, wall=lambda: 1_700_000_000.0)
    attempt, _ = _answers(
        _Answer(429, **{"Retry-After": "7"}),
        _Answer(503, **{"Retry-After": "Tue, 14 Nov 2023 22:13:30 GMT"}),
        _Answer(200),
    )
    await resilience.send(attempt)
    assert waits == [7.0, 10.0]


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 413])
async def test_a_refusal_is_never_retried(status: int) -> None:
    waits: list[float] = []
    attempt, tried = _answers(_Answer(status))
    assert (await _recorded(waits).send(attempt)).status == status
    assert tried == [0]
    assert waits == []


async def test_should_retry_false_is_honored() -> None:
    waits: list[float] = []
    attempt, tried = _answers(_Answer(503, **{"Should-Retry": "False"}))
    assert (await _recorded(waits).send(attempt)).status == 503
    assert tried == [0]


async def test_a_transport_failure_is_retried_and_a_policy_refusal_is_not() -> None:
    waits: list[float] = []
    attempt, tried = _answers(aiohttp.ClientConnectionError("reset"), _Answer(200))
    assert (await _recorded(waits).send(attempt)).status == 200
    assert len(tried) == 2
    blocked, refused = _answers(OutboundBlockedError("private address"))
    with pytest.raises(OutboundBlockedError):
        await _recorded(waits).send(blocked)
    assert refused == [0]


async def test_a_slow_attempt_times_out_and_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(e2b_adapter, "_ATTEMPT_SECONDS", 0.01)
    tried: list[int] = []

    async def attempt() -> Any:
        tried.append(0)
        if len(tried) == 1:
            await asyncio.sleep(1)
        return _Answer(200)

    waits: list[float] = []
    assert (await _recorded(waits).send(attempt)).status == 200
    assert len(tried) == 2 and len(waits) == 1


async def test_the_total_timeout_stops_the_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(e2b_adapter, "_TOTAL_SECONDS", 0.05)
    attempt, tried = _answers(_Answer(503))
    with pytest.raises(TimeoutError):
        await ControlResilience(sleep=asyncio.sleep, jitter=lambda: 0.5).send(attempt)
    assert tried == [0]


async def test_the_breaker_opens_at_a_tenth_failing_of_a_hundred_and_tries_once_after_five_seconds() -> (
    None
):
    now = [0.0]
    resilience = _recorded([], clock=lambda: now[0])
    breaker = resilience.breaker
    for _ in range(90):
        breaker.record(False)
    for _ in range(9):
        breaker.record(True)
    breaker.enter()  # 99 outcomes: below the minimum throughput
    breaker.record(True)  # 100 outcomes, 10 failed
    with pytest.raises(E2BError) as paused:
        breaker.enter()
    assert paused.value.failure is E2BFailure.RETRY_LATER
    now[0] = 5.0
    breaker.enter()  # the one trial
    with pytest.raises(E2BError):
        breaker.enter()  # a second caller while the trial runs
    breaker.record(True)  # the trial fails: open again
    with pytest.raises(E2BError):
        breaker.enter()
    now[0] = 10.0
    breaker.enter()
    breaker.record(False)  # the trial succeeds: closed
    breaker.enter()
    breaker.enter()


async def test_a_cancelled_trial_call_counts_as_a_success_and_closes_the_breaker() -> None:
    # Polly's circuit breaker does not handle a cancelled call, so it records an unhandled
    # outcome: a success, which closes a half-open circuit (CircuitBreakerResilienceStrategy.cs:37-47).
    now = [0.0]
    resilience = _recorded([], clock=lambda: now[0])
    for _ in range(100):
        resilience.breaker.record(True)
    with pytest.raises(E2BError):
        resilience.breaker.enter()
    now[0] = 5.0

    async def cancelled() -> Any:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await resilience.send(cancelled)
    assert resilience.breaker.state == "closed"
    attempt, tried = _answers(_Answer(200))
    assert (await resilience.send(attempt)).status == 200
    assert tried == [0]


async def test_rate_limits_and_old_failures_do_not_open_the_breaker() -> None:
    now = [0.0]
    waits: list[float] = []
    resilience = _recorded(waits, clock=lambda: now[0])
    for _ in range(30):
        attempt, _ = _answers(_Answer(429, **{"Should-Retry": "false"}))
        await resilience.send(attempt)
    resilience.breaker.enter()
    for _ in range(100):
        resilience.breaker.record(True)
    now[0] = 305.0  # past the five-minute window: those failures no longer count
    for _ in range(100):
        resilience.breaker.record(False)
    resilience.breaker.enter()


async def test_an_open_breaker_refuses_without_sending(rig: Callable[..., Any]) -> None:
    subject = await rig([{"method": "GET", "path": f"/sandboxes/{SANDBOX}", "status": 503}])
    for _ in range(25):
        with pytest.raises(E2BError):
            await subject.provider.destroy(subject.handle())
    sent = len(subject.sent)
    assert sent == 100
    with pytest.raises(E2BError) as paused:
        await subject.provider.destroy(subject.handle())
    assert paused.value.failure is E2BFailure.RETRY_LATER
    assert "paused for a moment" in str(paused.value)
    assert len(subject.sent) == sent


# endregion


# region Files and keep-alive (the conformance scenarios with files)


async def test_round_trips_binary(rig: Callable[..., Any]) -> None:
    subject = await rig("round_trips_binary")
    handle = await subject.provider.create(_spec())
    await subject.provider.write_file(handle, DATA, FILE_CONTENT)
    assert await read_all(subject.provider, handle, DATA) == FILE_CONTENT
    assert subject.calls() == [
        "POST /v2/sandboxes",
        f"GET /sandboxes/{SANDBOX}",
        "POST /files",
        "GET /files",
    ]
    upload = subject.sent[2]
    assert upload.body == FILE_CONTENT
    assert upload.headers["Content-Type"] == "application/octet-stream"
    assert upload.headers["X-Access-Token"] == DAEMON_ACCESS


async def test_file_calls_name_the_path_and_the_sandbox_user(rig: Callable[..., Any]) -> None:
    subject = await rig("round_trips_binary")
    seen: list[str] = []
    original = subject.provider._send

    async def spy(method: str, url: Any, **kwargs: Any) -> Any:
        seen.append(str(url))
        return await original(method, url, **kwargs)

    subject.provider._send = spy
    await subject.provider.write_file(subject.handle(), "a b/ü&x.bin", b"1")
    assert seen[-1].endswith("/files?path=a%20b%2F%C3%BC%26x.bin&username=user")


async def test_lists_files(rig: Callable[..., Any]) -> None:
    subject = await rig("lists_files")
    handle = await subject.provider.create(_spec())
    await subject.provider.write_file(handle, DATA, FILE_CONTENT)
    entries = await subject.provider.list_files(handle, WORK)
    assert len(entries) == 1
    entry = entries[0]
    assert (entry.name, entry.kind, entry.size) == ("data.bin", "file", len(FILE_CONTENT))
    assert entry.path.endswith("/data.bin")
    assert entry.modified_at == datetime(2026, 11, 14, 15, 43, 18, 198870, tzinfo=UTC)
    listing = subject.sent[-1]
    assert listing.json == {"path": WORK, "depth": 1}
    assert listing.headers["Authorization"].startswith("Basic ")


async def test_reports_a_missing_path(rig: Callable[..., Any]) -> None:
    subject = await rig("reports_a_missing_path")
    handle = await subject.provider.create(_spec())
    operations: list[Callable[[], Awaitable[Any]]] = [
        lambda: read_all(subject.provider, handle, f"{WORK}/absent"),
        lambda: subject.provider.list_files(handle, f"{WORK}/absent"),
    ]
    for operation in operations:
        with pytest.raises(SandboxPathMissingError) as failure:
            await operation()
        assert isinstance(failure.value, E2BError)
        assert failure.value.failure is E2BFailure.NOT_FOUND
        # The sandbox is still there: a missing file must not read as a missing sandbox.
        assert not isinstance(failure.value, SandboxGoneError)


async def test_resolves_relative_paths_under_home(rig: Callable[..., Any]) -> None:
    subject = await rig("resolves_relative_paths_under_home")
    handle = await subject.provider.create(_spec())
    await subject.provider.write_file(handle, "probe/rel.bin", FILE_CONTENT)
    read = await run_to_end(subject.provider, handle, _shell('cat "$HOME/probe/rel.bin"'))
    entries = await subject.provider.list_files(handle, "probe")
    assert _stdout(read) == FILE_CONTENT
    assert read[-1].exit_code == 0
    assert [entry.name for entry in entries] == ["rel.bin"]
    assert subject.sent[-1].json == {"path": "probe", "depth": 1}


async def test_keeps_alive(rig: Callable[..., Any]) -> None:
    subject = await rig("keeps_alive")
    handle = await subject.provider.create(_spec())
    assert (await subject.provider.describe(handle)).state == "running"
    await subject.provider.keep_alive(handle, 360)
    assert (await subject.provider.describe(handle)).state == "running"
    assert subject.calls() == [
        "POST /v2/sandboxes",
        f"GET /sandboxes/{SANDBOX}",
        f"GET /sandboxes/{SANDBOX}",
        f"POST /sandboxes/{SANDBOX}/timeout",
        f"GET /sandboxes/{SANDBOX}",
    ]
    assert subject.sent[3].json == {"timeout": 360}


@pytest.mark.parametrize("status", [404, 500])
async def test_a_daemon_failure_forgets_the_checked_record_and_did_start(
    rig: Callable[..., Any], status: int
) -> None:
    subject = await rig(
        [
            load("round_trips_binary")[1],
            {"method": "POST", "path": "/files", "status": status, "body": {"code": "internal"}},
        ]
    )
    for _ in range(2):
        with pytest.raises(E2BError) as failure:
            await subject.provider.write_file(subject.handle(), DATA, b"1")
        assert not failure.value.not_started
    assert sum(request.method == "GET" for request in subject.sent) == 2


async def test_an_upload_keeps_its_idle_and_answer_limits_under_the_ceiling() -> None:
    loop = asyncio.get_running_loop()
    content = bytes(200_000)
    async with asyncio.timeout(1000) as limit:
        ceiling = limit.when()
        assert ceiling is not None
        chunks = e2b_adapter._idle_timed(content, limit)
        sent = [await anext(chunks)]
        idle = limit.when()
        assert idle is not None
        assert idle - loop.time() == pytest.approx(e2b_adapter._UPLOAD_IDLE, abs=1)
        sent.extend([chunk async for chunk in chunks])
        answer = limit.when()
        assert answer is not None
        assert answer - loop.time() == pytest.approx(e2b_adapter._ANSWER_SECONDS, abs=1)
        assert b"".join(sent) == content
        assert [len(chunk) for chunk in sent] == [81_920, 81_920, 36_160]
    async with asyncio.timeout(5) as short:
        chunks = e2b_adapter._idle_timed(content, short)
        await anext(chunks)
        assert (short.when() or 0) <= loop.time() + 5
        await chunks.aclose()


# endregion


# region The desktop (DesktopCommands.cs through the adapter's own command call)

_TOOLS = (
    "/usr/bin/Xvfb\n/usr/bin/startxfce4\n/usr/bin/xdotool\n/usr/bin/scrot\n"
    "/usr/bin/xdpyinfo\n/usr/bin/setsid\n/usr/bin/pgrep\n"
)
_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
    + struct.pack(">II", desktop.SCREEN_WIDTH, desktop.SCREEN_HEIGHT)
    + b"rest"
)


def _started(*stdout: bytes, code: int = 0, pid: int = 1900) -> dict[str, Any]:
    """One recorded command: its start, its output in the frames given, and its exit."""
    data = [{"event": {"data": {"stdout": base64.b64encode(part).decode()}}} for part in stdout]
    end = {"exited": True, "status": f"exit status {code}", "exitCode": code}
    return {
        "method": "POST",
        "path": "/process.Process/Start",
        "connect": {
            "messages": [{"event": {"start": {"pid": pid}}}, *data, {"event": {"end": end}}],
            "end": {},
        },
    }


def _started_args(request: Sent) -> list[str]:
    return list(json.loads(request.body[5:])["process"]["args"])


def _starts(subject: Rig) -> list[Sent]:
    return [request for request in subject.sent if request.path == "/process.Process/Start"]


async def test_has_the_desktop_tools(rig: Callable[..., Any]) -> None:
    # SandboxProviderConformance.Has_the_desktop_tools: a desktop starts from the small desktop
    # template with its display in the environment, and has every program the screen needs.
    subject = await rig("has_the_desktop_tools")
    spec = _spec(desktop=True, environment=dict(desktop.DISPLAY))
    handle = await subject.provider.create(spec)
    created = subject.sent[0].json
    assert created["templateID"] == e2b_adapter.SMALL_DESKTOP_TEMPLATE
    assert created["envVars"] == {"DISPLAY": ":0"}
    tools = await run_to_end(subject.provider, handle, _shell(desktop.TOOLS_COMMAND))
    assert _stdout(tools).decode() == _TOOLS
    assert tools[-1] == Output("exit", exit_code=0)
    display = await run_to_end(subject.provider, handle, Command("printenv", ("DISPLAY",), 10))
    assert _stdout(display) == b":0\n"


async def test_the_large_desktop_template_is_used_when_the_operator_names_it(
    rig: Callable[..., Any],
) -> None:
    settings = E2BSettings(_key(), "e2b.dev", desktop_template=e2b_adapter.LARGE_DESKTOP_TEMPLATE)
    subject = await rig("creates_with_metadata", settings=settings)
    await subject.provider.create(_spec(desktop=True))
    assert subject.sent[0].json["templateID"] == "desktop"


async def test_a_bots_command_lets_go_of_held_buttons_in_its_own_round_trip(
    rig: Callable[..., Any],
) -> None:
    person = await rig([*load("creates_with_metadata"), _started(b"out")])
    handle = await person.provider.create(_spec())
    before = len(person.sent)
    assert _stdout(await run_to_end(person.provider, handle, Command("printf", ("ok",), 5)))
    person_requests = len(person.sent) - before
    assert "drover-held" not in json.dumps(_started_args(_starts(person)[-1]))
    # The head may arrive split across frames or joined to the command's first output. It
    # names the buttons the wrapper let go of, and the run reports them before the output.
    for frames, let_go in (
        ((b"\x1edrover-held 0 000\n", b"out"), ()),
        ((b"\x1edrover-held 1 101\nout",), ("left", "right")),
        ((b"\x1edrover-held 1 000\nout",), ()),
        ((b"\x1edrover-", b"held 1 01", b"0\no", b"ut"), ("middle",)),
    ):
        subject = await rig([*load("creates_with_metadata"), _started(*frames)])
        bot = replace(await subject.provider.create(_spec()), for_bot=True)
        before = len(subject.sent)
        outputs = await run_to_end(subject.provider, bot, Command("printf", ("ok",), 5))
        assert _stdout(outputs) == b"out"
        assert outputs[-1] == Output("exit", exit_code=0)
        assert [output.buttons for output in outputs if output.stream == "let_go"] == (
            [let_go] if let_go else []
        )
        # Letting go costs a bot's call no request beyond a person's.
        assert len(subject.sent) - before == person_requests
        start = json.loads(_starts(subject)[-1].body[5:])["process"]
        assert start["cmd"] == "/bin/bash"
        assert start["args"][:2] == ["-p", "-c"]
        assert start["args"][3:] == ["drover", "printf", "ok"]
        script = start["args"][2]
        assert script.index("flock -w 2 9 || :") < script.index("xdotool mouseup")
        assert script.index("drover-held %s %s") < script.index('exec "$@"')


async def test_a_bots_command_is_refused_when_a_held_button_stays_down(
    rig: Callable[..., Any],
) -> None:
    subject = await rig([*load("creates_with_metadata"), _started(b"\x1edrover-held 2 000\n")])
    bot = replace(await subject.provider.create(_spec()), for_bot=True)
    with pytest.raises(HeldButtonsError):
        await run_to_end(subject.provider, bot, Command("printf", ("ok",), 5))
    # A command cannot pass for the wrapper: whatever comes first must be the wrapper's word.
    for frames in (
        (),
        (b"out",),
        (b"\x1edrover-held 9 000\n",),
        (b"\x1edrover-held 0 100\n",),
        (b"\x1edrover-held 1 1x0\n",),
    ):
        subject = await rig([*load("creates_with_metadata"), _started(*frames)])
        bot = replace(await subject.provider.create(_spec()), for_bot=True)
        with pytest.raises(E2BError, match="what was held"):
            await run_to_end(subject.provider, bot, Command("printf", ("ok",), 5))


async def test_without_a_desktop_template_a_bots_command_runs_unwrapped(
    rig: Callable[..., Any],
) -> None:
    settings = E2BSettings(_key(), "e2b.dev", desktop_template="")
    subject = await rig([*load("creates_with_metadata"), _started(b"out")], settings=settings)
    bot = replace(await subject.provider.create(_spec()), for_bot=True)
    assert _stdout(await run_to_end(subject.provider, bot, Command("printf", ("ok",), 5))) == b"out"
    assert _started_args(_starts(subject)[-1]) == ["ok"]


async def test_the_screen_starts_the_display_once_and_reads_the_picture(
    rig: Callable[..., Any],
) -> None:
    subject = await rig(
        [
            *load("creates_with_metadata"),
            _started(pid=1),
            _started(_PNG),
            _started(_PNG),
            {"method": "POST", "path": "/pause", "status": 204},
        ]
    )
    handle = await subject.provider.create(_spec(desktop=True))
    picture = await subject.provider.screen(handle)
    assert (picture.width, picture.height, picture.let_go) == (1024, 768, ())
    assert picture.png == _PNG
    again = await subject.provider.screen(handle)
    assert again.png == _PNG
    starts = _starts(subject)
    # The display is started once, then the screen is read twice.
    assert len(starts) == 3
    assert json.loads(starts[0].body[5:])["process"]["envs"] == {"DISPLAY": ":0"}
    assert desktop.START_DISPLAY_SCRIPT in _started_args(starts[0])
    # A pause forgets the display: the next screen starts it again.
    assert subject.provider._displays.fresh(handle.provider_id)
    await subject.provider.pause(handle)
    assert not subject.provider._displays.fresh(handle.provider_id)


async def test_a_display_without_its_software_says_so(rig: Callable[..., Any]) -> None:
    missing = desktop.MISSING_DESKTOP_SOFTWARE
    subject = await rig([*load("creates_with_metadata"), _started(code=missing)])
    handle = await subject.provider.create(_spec(desktop=True))
    with pytest.raises(E2BError) as failure:
        await subject.provider.screen(handle)
    assert str(failure.value) == desktop.NO_SCREEN_SOFTWARE


async def test_a_recorded_lift_reports_the_button_the_sandbox_still_held(
    rig: Callable[..., Any],
) -> None:
    subject = await rig([*load("creates_with_metadata"), _started(b"3"), _started()])
    handle = await subject.provider.create(_spec(desktop=True))
    lifted = await subject.provider.input(
        handle, {"kind": "up", "button": "right", "recorded": True}
    )
    assert lifted == ("right",)
    # Letting go never starts the display.
    assert len(_starts(subject)) == 1
    with pytest.raises(E2BError) as failure:
        await subject.provider.input(handle, {"kind": "move", "x": 1, "y": 1, "held": "left"})
    assert failure.value.failure is E2BFailure.NOT_SUPPORTED


def test_the_bot_wrapper_runs_the_command_and_refuses_when_a_button_stays_down(
    tmp_path: Path,
) -> None:
    folder, tools = tmp_path / "drover", tmp_path / "bin"
    folder.mkdir()
    tools.mkdir()
    stub = tools / "xdotool"
    stub.write_text(f'#!/bin/bash -p\n[ -e "{tmp_path}/fail" ] && exit 1\nexit 0\n')
    stub.chmod(0o755)
    script = e2b_adapter._WRAP_FOR_BOT.replace("/tmp/drover", str(folder)).replace(  # noqa: S108
        "PATH=/usr/sbin:", f"PATH={tools}:/usr/sbin:"
    )

    def wrapped(*command: str) -> tuple[bytes, int]:
        done = subprocess.run(  # noqa: S603 - the adapter's own script, on a stand-in folder
            ["/bin/bash", "-p", "-c", script, "drover", *command],
            env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
            capture_output=True,
            timeout=30,
            check=False,
        )
        return done.stdout, done.returncode

    assert wrapped("printf", "ran") == (b"\x1edrover-held 0 000\nran", 0)
    (folder / "pointer-1.pid").write_text("1")
    assert wrapped("bash", "-c", 'printf "ran$held"; exit 7') == (
        b"\x1edrover-held 1 100\nran",
        7,
    )
    assert not (folder / "pointer-1.pid").exists()
    (folder / "pointer-2.pid").write_text("2")
    (tmp_path / "fail").touch()
    ran = tmp_path / "ran"
    assert wrapped("touch", str(ran)) == (b"\x1edrover-held 2 000\n", 0)
    assert not ran.exists() and (folder / "pointer-2.pid").exists()


# endregion
