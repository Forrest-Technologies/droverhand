"""Pairing, rotating refresh, polling, jobs, CLI switches, and disconnect against a local fake server."""

from __future__ import annotations

import asyncio
import io
import ipaddress
import json
import os
import socket
import stat
import subprocess
import sys
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Self, cast
from uuid import uuid4

import pytest
from aiohttp import web

from drover.connector_cli.api import FORGOTTEN_SENTENCE, ConnectorApi
from drover.connector_cli.cli import parse_arguments, run_async
from drover.connector_cli.errors import (
    CliUsageError,
    ConnectorRefusedError,
    ConnectorRemovedError,
)
from drover.connector_cli.folder_guard import FolderGuard
from drover.connector_cli.http import NOT_SECURE_SENTENCE, check_origin
from drover.connector_cli.local_process import platform_name
from drover.connector_cli.logger import NullLogger
from drover.connector_cli.loop import (
    ROUTINES_OFF_SENTENCE,
    SHARED_OFF_SENTENCE,
    ConnectorLoop,
    _Output,
    _pause,
)
from drover.connector_cli.models import (
    CliSettings,
    ConnectorCredential,
    ConnectorFolder,
    ConnectorSettings,
    JobAssignment,
    JobOutcome,
)
from drover.connector_cli.screens import (
    NO_SCREEN_SENTENCE,
    ROUTINE_SCREEN_SENTENCE,
    ScreenCaller,
)
from drover.connector_cli.store import FileTokenStore, save_cli_settings
from drover.connectors.contracts import (
    ConnectorJobAssignment,
    ConnectorJobFrameRequest,
    ConnectorJobHeartbeatRequest,
    ConnectorJobHeartbeatResponse,
    ConnectorJobOutputRequest,
    ConnectorJobResultRequest,
    ConnectorRefreshRequest,
    ConnectorStateRequest,
    PairConnectorRequest,
)
from drover.providers import transport


@dataclass
class FakeConnectorServer:
    """The /api/connector/* routes over loopback HTTP, validating the server's own wire models."""

    expires_in: int = 600
    removed: bool = False
    output_gone: bool = False
    heartbeat_cancel: bool = False
    claims_to_drop: int = 0
    removed_self: bool = False
    refreshes: int = 0
    claimed: int = 0
    busy: int = 0
    most_busy: int = 0
    refresh_seen: list[str] = field(default_factory=list)
    issued_refresh: list[str] = field(default_factory=list)
    states: list[dict[str, object]] = field(default_factory=list)
    outputs: list[dict[str, object]] = field(default_factory=list)
    results: dict[str, dict[str, object]] = field(default_factory=dict)
    frames: list[tuple[bool, ConnectorJobFrameRequest]] = field(default_factory=list)
    frame_status: int = 204
    pair_requests: list[dict[str, object]] = field(default_factory=list)
    claim_times: list[float] = field(default_factory=list)
    # Statuses to answer first, by the last part of the path. 0 drops the connection, -1 is silence.
    answers: dict[str, deque[int]] = field(default_factory=dict)
    redirect: str = ""
    origin: str = ""
    _queued: deque[dict[str, object]] = field(default_factory=deque)
    _futures: dict[str, asyncio.Future[dict[str, object]]] = field(default_factory=dict)
    _runner: web.AppRunner | None = None
    _socket: socket.socket | None = None
    _refresh_counter: int = 0

    async def __aenter__(self) -> Self:
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self._handle)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        port = int(sock.getsockname()[1])
        site = web.SockSite(self._runner, sock)
        await site.start()
        self._socket = sock
        self.origin = f"http://127.0.0.1:{port}"
        return self

    async def __aexit__(self, *_error: object) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
        if self._socket is not None:
            with suppress(OSError):
                self._socket.close()
        for future in self._futures.values():
            if not future.done():
                future.cancel()
        self._futures.clear()

    def queue(
        self,
        kind: str,
        request: object,
        *,
        unattended: bool = False,
        shared: bool = False,
    ) -> asyncio.Future[dict[str, object]]:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, object]] = loop.create_future()
        job_id = str(uuid4())
        self._futures[job_id] = future
        self._queued.append(
            {
                "id": job_id,
                "claimId": str(uuid4()),
                "kind": kind,
                "request": request,
                "unattended": unattended,
                "shared": shared,
                "leaseExpiresAt": (datetime.now(UTC) + timedelta(seconds=45)).isoformat(),
            }
        )
        return future

    async def _body(self, request: web.Request) -> object:
        raw = await request.read()
        if not raw:
            return None
        return json.loads(raw.decode("utf-8"))

    def _tokens(self, *, paired: bool) -> dict[str, object]:
        index = self._refresh_counter
        self._refresh_counter += 1
        refresh = f"refresh-{index}-{uuid4().hex}"
        self.issued_refresh.append(refresh)
        result: dict[str, object] = {
            "tokenType": "Bearer",
            "accessToken": f"access-{uuid4().hex}",
            "expiresIn": self.expires_in,
            "refreshToken": refresh,
        }
        if paired:
            result.update(
                {
                    "connectorId": str(uuid4()),
                    "connectorName": "Test laptop",
                    "accountName": "Sample person",
                    "spaceName": "Sample space",
                }
            )
        return result

    def _json(self, value: object, status: int = 200) -> web.Response:
        return web.json_response(value, status=status)

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        path = request.path
        method = request.method
        if self.redirect:
            return web.Response(status=307, headers={"Location": self.redirect})
        if answers := self.answers.get(path.rpartition("/")[2]):
            status = answers.popleft()
            if status > 0:
                await request.read()
                return self._json({}, status)
            if status < 0:
                await asyncio.sleep(3)
            if request.transport is not None:
                request.transport.close()
            return web.Response(status=500)
        if method == "POST" and path == "/api/connector/pair":
            body = await self._body(request)
            pair_request = PairConnectorRequest.model_validate(body)
            self.pair_requests.append(pair_request.model_dump(mode="json"))
            return self._json(self._tokens(paired=True))
        if method == "POST" and path == "/api/connector/refresh":
            body = await self._body(request)
            refresh_request = ConnectorRefreshRequest.model_validate(body)
            self.refreshes += 1
            self.refresh_seen.append(refresh_request.refreshToken)
            if self.removed:
                return self._json({"title": "Unauthorized"}, 401)
            return self._json(self._tokens(paired=False))
        authorization = request.headers.get("Authorization", "")
        if self.removed or not authorization.startswith("Bearer "):
            return self._json({"title": "Unauthorized"}, 401)
        if method == "PUT" and path == "/api/connector/state":
            body = await self._body(request)
            parsed_state = ConnectorStateRequest.model_validate(body)
            self.states.append(parsed_state.model_dump(mode="json"))
            return web.Response(status=204)
        if method == "DELETE" and path == "/api/connector":
            self.removed_self = True
            return web.Response(status=204)
        if method == "POST" and path == "/api/connector/jobs/claim":
            self.claim_times.append(time.monotonic())
            if self.claims_to_drop > 0:
                self.claims_to_drop -= 1
                if request.transport is not None:
                    request.transport.close()
                return web.Response(status=500)
            job: dict[str, object] | None = None
            for _ in range(20):
                if request.transport is None or request.transport.is_closing():
                    return web.Response(status=204)
                if self._queued:
                    job = self._queued.popleft()
                    break
                await asyncio.sleep(0.01)
            if job is None:
                return web.Response(status=204)
            self.claimed += 1
            self.busy += 1
            self.most_busy = max(self.most_busy, self.busy)
            assignment = ConnectorJobAssignment.model_validate_json(json.dumps(job))
            return self._json(assignment.model_dump(mode="json"))
        if method == "POST" and path.startswith("/api/connector/jobs/"):
            parts = path.strip("/").split("/")
            job_id = parts[3]
            if path.endswith("/heartbeat"):
                body = await self._body(request)
                ConnectorJobHeartbeatRequest.model_validate(body)
                return self._json(
                    ConnectorJobHeartbeatResponse(cancel=self.heartbeat_cancel).model_dump(
                        mode="json"
                    )
                )
            if path.endswith("/output"):
                body = await self._body(request)
                parsed_output = ConnectorJobOutputRequest.model_validate(body)
                if self.output_gone:
                    return self._json({"title": "Gone"}, 410)
                self.outputs.append(parsed_output.model_dump(mode="json"))
                return web.Response(status=204)
            if path.endswith("/frame"):
                frame = ConnectorJobFrameRequest.model_validate(await self._body(request))
                self.frames.append((job_id in self.results, frame))
                return web.Response(status=self.frame_status)
            if path.endswith("/result"):
                body = await self._body(request)
                parsed_result = ConnectorJobResultRequest.model_validate(body)
                raw = cast("dict[str, object]", body)
                self.results[job_id] = raw
                self.busy = max(0, self.busy - 1)
                future = self._futures.pop(job_id, None)
                if future is not None and not future.done():
                    future.set_result(
                        {
                            "claimId": raw["claimId"],
                            "result": raw["result"],
                            "isError": raw.get("isError", parsed_result.isError),
                        }
                    )
                return web.Response(status=204)
        return self._json({"title": "Not Found"}, 404)


def _guard(tmp_path: Path) -> FolderGuard:
    site = tmp_path / "site"
    site.mkdir(exist_ok=True)
    return FolderGuard([ConnectorFolder("site", str(site))], str(tmp_path / "config"))


def _store(tmp_path: Path, name: str = "credential") -> FileTokenStore:
    return FileTokenStore(tmp_path / "config" / f"{name}.json")


async def _until(condition: Callable[[], bool], limit_seconds: float, step: float = 0.05) -> None:
    rounds = max(1, int(limit_seconds / step))
    for _ in range(rounds):
        if condition():
            return
        await asyncio.sleep(step)


def _credential(origin: str) -> ConnectorCredential:
    return ConnectorCredential(
        origin=origin,
        refresh_token=f"r-{uuid4().hex}",
        connector_id=str(uuid4()),
        connector_name="Test laptop",
        account_name="Sample person",
        space_name="Sample space",
    )


async def _pair(server: FakeConnectorServer, tokens: FileTokenStore) -> ConnectorCredential:
    async with ConnectorApi(server.origin, tokens) as api:
        return await api.pair("abcd-efgh-jklm", "Test laptop", platform_name(), "1.0.0")


async def _with_loop(
    server: FakeConnectorServer,
    tokens: FileTokenStore,
    guard: FolderGuard,
    settings: ConnectorSettings,
    kind: str,
    request: object,
    *,
    unattended: bool = False,
    shared: bool = False,
) -> dict[str, object]:
    async with ConnectorApi(server.origin, tokens) as api:
        loop = ConnectorLoop(
            api,
            settings,
            guard,
            tokens,
            NullLogger(),
        )
        stop = asyncio.Event()
        running = asyncio.create_task(loop.run(stop))
        try:
            future = server.queue(kind, request, unattended=unattended, shared=shared)
            result = await asyncio.wait_for(future, timeout=15)
        finally:
            stop.set()
            await asyncio.wait_for(running, timeout=15)
        return result


async def test_pairs_and_stores_the_token(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        paired = await _pair(server, tokens)
        stored = await tokens.load()

    assert paired.connector_name == "Test laptop"
    assert paired.space_name == "Sample space"
    assert stored is not None
    assert stored.refresh_token == paired.refresh_token == server.issued_refresh[0]
    assert server.pair_requests[0]["code"] == "ABCD-EFGH-JKLM"
    assert server.pair_requests[0]["name"] == "Test laptop"


async def test_refreshes_before_the_token_ends_and_rotates_the_saved_token(
    tmp_path: Path,
) -> None:
    clock = [datetime(2026, 12, 20, 12, 0, tzinfo=UTC)]

    def now() -> datetime:
        return clock[0]

    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        async with ConnectorApi(server.origin, tokens, clock=now) as api:
            await api.send_state(
                {
                    "folders": [],
                    "agents": [],
                    "version": None,
                    "allowRoutines": False,
                    "allowShared": False,
                    "screen": None,
                }
            )
            assert server.refreshes == 1
            clock[0] += timedelta(minutes=7)
            await api.send_state(
                {
                    "folders": [],
                    "agents": [],
                    "version": None,
                    "allowRoutines": False,
                    "allowShared": False,
                    "screen": None,
                }
            )
            assert server.refreshes == 1
            clock[0] += timedelta(minutes=1, seconds=30)
            await api.send_state(
                {
                    "folders": [],
                    "agents": [],
                    "version": None,
                    "allowRoutines": False,
                    "allowShared": False,
                    "screen": None,
                }
            )
            assert server.refreshes == 2
            stored = await tokens.load()

    assert server.refresh_seen == server.issued_refresh[:2]
    assert stored is not None and stored.refresh_token == server.issued_refresh[2]


async def test_a_401_exits_with_the_removed_sentence(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        server.removed = True
        async with ConnectorApi(server.origin, tokens) as api:
            loop = ConnectorLoop(
                api, ConnectorSettings(folders=()), _guard(tmp_path), tokens, NullLogger()
            )
            with pytest.raises(ConnectorRemovedError) as error:
                await loop.run(asyncio.Event())
        assert str(error.value) == ConnectorRemovedError.SENTENCE
        assert not tokens.path.exists()


async def test_full_state_is_sent_on_every_start(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        guard = _guard(tmp_path)
        settings = ConnectorSettings(
            folders=guard.folders,
            agents=("claude",),
            version="1.2.3",
            allow_routines=True,
            allow_shared=False,
        )
        for start in range(2):
            async with ConnectorApi(server.origin, tokens) as api:
                loop = ConnectorLoop(api, settings, guard, tokens, NullLogger())
                stop = asyncio.Event()
                running = asyncio.create_task(loop.run(stop))
                try:
                    target = start + 1

                    def reached(target: int = target) -> bool:
                        return len(server.states) >= target

                    await _until(reached, 10, 0.01)
                    assert len(server.states) == target
                finally:
                    stop.set()
                    await asyncio.wait_for(running, timeout=10)
    assert len(server.states) == 2
    for state in server.states:
        assert state["folders"] == [{"name": "site", "path": str((tmp_path / "site").resolve())}]
        assert state["agents"] == ["claude"]
        assert state["version"] == "1.2.3"
        assert state["allowRoutines"] is True
        assert state["allowShared"] is False


async def test_a_job_runs_and_output_reaches_the_server(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        guard = _guard(tmp_path)
        command = "Write-Output hi" if os.name == "nt" else "echo hi"
        async with ConnectorApi(server.origin, tokens) as api:
            loop = ConnectorLoop(api, ConnectorSettings(guard.folders), guard, tokens, NullLogger())
            stop = asyncio.Event()
            running = asyncio.create_task(loop.run(stop))
            try:
                future = server.queue(
                    "run",
                    {"command": command, "folder": None, "timeoutSeconds": 30},
                )
                answer = await asyncio.wait_for(future, timeout=15)
            finally:
                stop.set()
                await asyncio.wait_for(running, timeout=15)

    assert answer["isError"] is False
    result = cast("dict[str, object]", answer["result"])
    assert result["exitCode"] == 0
    assert server.outputs
    assert server.outputs[0]["stream"] == "stdout"
    assert str(server.outputs[0]["text"]).strip() == "hi"


async def test_a_reading_job_reaches_the_server(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        guard = _guard(tmp_path)
        (Path(guard.folders[0].path) / "a.txt").write_text("hello", encoding="utf-8")

        answer = await _with_loop(
            server,
            tokens,
            guard,
            ConnectorSettings(guard.folders),
            "read_file",
            {"path": "a.txt"},
        )

    assert answer["isError"] is False
    assert cast("dict[str, object]", answer["result"])["content"] == "hello"


async def _dropped_claim_run(
    tmp_path: Path, drops: int, name: str
) -> tuple[dict[str, object], list[float]]:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path, name)
        await _pair(server, tokens)
        guard = _guard(tmp_path)
        server.claims_to_drop = drops
        future = server.queue("list_files", {"path": None})
        async with ConnectorApi(server.origin, tokens) as api:
            loop = ConnectorLoop(
                api,
                ConnectorSettings(guard.folders),
                guard,
                tokens,
                NullLogger(),
                retry_after=0.5,
            )
            stop = asyncio.Event()
            running = asyncio.create_task(loop.run(stop))
            try:
                answer = await asyncio.wait_for(future, timeout=10)
                times = list(server.claim_times)
            finally:
                stop.set()
                await asyncio.wait_for(running, timeout=10)
    return answer, times


async def test_a_dropped_claim_is_asked_again_at_once_and_only_a_second_waits(
    tmp_path: Path,
) -> None:
    once, once_times = await _dropped_claim_run(tmp_path, 1, "once")
    twice, twice_times = await _dropped_claim_run(tmp_path, 2, "twice")

    assert once["isError"] is False
    assert len(once_times) >= 2
    assert once_times[1] - once_times[0] < 0.35
    assert twice["isError"] is False
    assert len(twice_times) >= 3
    assert twice_times[1] - twice_times[0] < 0.35
    assert twice_times[2] - twice_times[1] >= 0.4


async def test_unattended_and_shared_jobs_are_refused_when_the_setting_is_off_here(
    tmp_path: Path,
) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        guard = _guard(tmp_path)

        unattended = await _with_loop(
            server,
            tokens,
            guard,
            ConnectorSettings(guard.folders, allow_routines=False, allow_shared=True),
            "list_files",
            {"path": None},
            unattended=True,
        )
        shared = await _with_loop(
            server,
            tokens,
            guard,
            ConnectorSettings(guard.folders, allow_routines=True, allow_shared=False),
            "list_files",
            {"path": None},
            shared=True,
        )

    assert unattended["isError"] is True
    assert cast("dict[str, object]", unattended["result"])["error"] == ROUTINES_OFF_SENTENCE
    assert shared["isError"] is True
    assert cast("dict[str, object]", shared["result"])["error"] == SHARED_OFF_SENTENCE


async def test_a_410_on_output_kills_the_job_without_a_result(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        guard = _guard(tmp_path)
        marker = tmp_path / "started"
        script = (
            "import pathlib, sys, time; "
            "pathlib.Path(sys.argv[1]).write_text('x'); "
            "print('out', flush=True); time.sleep(30)"
        )
        prefix = "& " if os.name == "nt" else ""
        command = f'{prefix}"{platform_python()}" -c "{script}" "{marker}"'
        server.output_gone = True
        async with ConnectorApi(server.origin, tokens) as api:
            loop = ConnectorLoop(api, ConnectorSettings(guard.folders), guard, tokens, NullLogger())
            stop = asyncio.Event()
            running = asyncio.create_task(loop.run(stop))
            try:
                future = server.queue(
                    "run", {"command": command, "folder": None, "timeoutSeconds": 60}
                )
                await _until(marker.exists, 10, 0.02)
                assert marker.exists()
                await asyncio.sleep(0.4)
                assert not future.done()
                assert not server.results
            finally:
                stop.set()
                await asyncio.wait_for(running, timeout=10)


def platform_python() -> str:
    import sys

    return sys.executable


async def test_heartbeat_cancel_kills_the_job_without_a_result(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        guard = _guard(tmp_path)
        server.heartbeat_cancel = True
        async with ConnectorApi(server.origin, tokens) as api:
            loop = ConnectorLoop(
                api,
                ConnectorSettings(guard.folders),
                guard,
                tokens,
                NullLogger(),
                heartbeat_every=0.1,
            )
            stop = asyncio.Event()
            running = asyncio.create_task(loop.run(stop))
            try:
                future = server.queue(
                    "run",
                    {"command": "sleep 30", "folder": None, "timeoutSeconds": 60},
                )
                await asyncio.sleep(0.6)
                assert not future.done()
                assert not server.results
            finally:
                stop.set()
                await asyncio.wait_for(running, timeout=10)


def _spawn_command(tmp_path: Path, marker: Path) -> str:
    script = tmp_path / "spawn_stop.py"
    script.write_text(
        "import pathlib, subprocess, sys, time\n"
        "marker = pathlib.Path(sys.argv[1])\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        # The test stops the process as soon as the marker exists. Publish only a complete PID.
        "pending = marker.with_suffix('.tmp')\n"
        "pending.write_text(str(child.pid), encoding='ascii')\n"
        "pending.replace(marker)\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    prefix = "& " if os.name == "nt" else ""
    return f'{prefix}"{sys.executable}" "{script}" "{marker}"'


async def test_stopping_the_loop_kills_running_jobs_without_results(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        guard = _guard(tmp_path)
        marker = tmp_path / "child.pid"
        command = _spawn_command(tmp_path, marker)
        async with ConnectorApi(server.origin, tokens) as api:
            loop = ConnectorLoop(api, ConnectorSettings(guard.folders), guard, tokens, NullLogger())
            stop = asyncio.Event()
            running = asyncio.create_task(loop.run(stop))
            try:
                future = server.queue(
                    "run", {"command": command, "folder": None, "timeoutSeconds": 60}
                )
                await _until(marker.exists, 10, 0.02)
                assert marker.exists()
                stop.set()
                await asyncio.wait_for(running, timeout=10)
                assert not future.done()
                assert not server.results
            finally:
                if not running.done():
                    stop.set()
                    await asyncio.wait_for(running, timeout=10)
        pid = int(marker.read_text(encoding="ascii").strip())
        await _expect_process_gone(pid)


async def _expect_process_gone(pid: int) -> None:
    def alive() -> bool:
        if os.name == "nt":
            import ctypes

            windll = getattr(ctypes, "windll", None)
            if windll is None:
                return False
            kernel32 = windll.kernel32
            process = kernel32.OpenProcess(0x1000, False, pid)
            if not process:
                return False
            code = ctypes.c_ulong()
            try:
                if not kernel32.GetExitCodeProcess(process, ctypes.byref(code)):
                    return False
                return int(code.value) == 259
            finally:
                kernel32.CloseHandle(process)
        state = subprocess.run(  # noqa: S603 - fixed system tool and an integer pid
            ["ps", "-o", "stat=", "-p", str(pid)],  # noqa: S607 - ps is on PATH
            check=False,
            capture_output=True,
            text=True,
        ).stdout.strip()
        return bool(state) and not state.startswith("Z")

    await _until(lambda: not alive(), 8)
    assert not alive()


async def test_runs_at_most_eight_jobs_at_once(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        guard = _guard(tmp_path)
        command = "Start-Sleep -Milliseconds 600" if os.name == "nt" else "sleep 0.6"
        async with ConnectorApi(server.origin, tokens) as api:
            loop = ConnectorLoop(api, ConnectorSettings(guard.folders), guard, tokens, NullLogger())
            stop = asyncio.Event()
            running = asyncio.create_task(loop.run(stop))
            try:
                jobs = [
                    server.queue("run", {"command": command, "folder": None, "timeoutSeconds": 30})
                    for _ in range(12)
                ]
                await asyncio.wait_for(asyncio.gather(*jobs), timeout=30)
            finally:
                stop.set()
                await asyncio.wait_for(running, timeout=10)

    assert 1 < server.most_busy <= 8


async def test_two_loops_in_one_process_share_nothing(tmp_path: Path) -> None:
    async with FakeConnectorServer() as first, FakeConnectorServer() as second:
        first_tokens = _store(tmp_path, "first")
        second_tokens = _store(tmp_path, "second")
        await _pair(first, first_tokens)
        await _pair(second, second_tokens)
        guard = _guard(tmp_path)
        stop = asyncio.Event()
        async with (
            ConnectorApi(first.origin, first_tokens) as first_api,
            ConnectorApi(second.origin, second_tokens) as second_api,
        ):
            first_loop = ConnectorLoop(
                first_api,
                ConnectorSettings(guard.folders, version="1"),
                guard,
                first_tokens,
                NullLogger(),
            )
            second_loop = ConnectorLoop(
                second_api,
                ConnectorSettings(guard.folders, version="2", allow_shared=True),
                guard,
                second_tokens,
                NullLogger(),
            )
            running = [
                asyncio.create_task(first_loop.run(stop)),
                asyncio.create_task(second_loop.run(stop)),
            ]
            try:
                on_first = await asyncio.wait_for(
                    first.queue("list_files", {"path": None}, shared=True), timeout=10
                )
                on_second = await asyncio.wait_for(
                    second.queue("list_files", {"path": None}, shared=True), timeout=10
                )
            finally:
                stop.set()
                await asyncio.wait_for(asyncio.gather(*running, return_exceptions=True), timeout=10)

    assert on_first["isError"] is True
    assert cast("dict[str, object]", on_first["result"])["error"] == SHARED_OFF_SENTENCE
    assert on_second["isError"] is False
    assert first.states[0]["version"] == "1"
    assert second.states[0]["version"] == "2"


class FakeScreenHost:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object, ScreenCaller]] = []

    async def offered(self) -> dict[str, object] | None:
        return {"width": 1280, "height": 720, "platform": "linux"}

    async def execute(self, kind: str, request: object, caller: ScreenCaller) -> JobOutcome:
        self.calls.append((kind, request, caller))
        return JobOutcome({"done": True}, False)


async def test_screen_host_seam_reports_state_and_answers_jobs(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        guard = _guard(tmp_path)
        host = FakeScreenHost()
        async with ConnectorApi(server.origin, tokens) as api:
            loop = ConnectorLoop(
                api,
                ConnectorSettings(guard.folders),
                guard,
                tokens,
                NullLogger(),
                screen=host,
            )
            stop = asyncio.Event()
            running = asyncio.create_task(loop.run(stop))
            try:
                answer = await asyncio.wait_for(
                    server.queue("screen_click", {"window": "w1", "element": "e1"}),
                    timeout=10,
                )
                refused = await asyncio.wait_for(
                    server.queue("screen_look", {"window": "w1"}, unattended=True),
                    timeout=10,
                )
            finally:
                stop.set()
                await asyncio.wait_for(running, timeout=10)

    assert answer["isError"] is False
    assert cast("dict[str, object]", answer["result"]) == {"done": True}
    assert host.calls[0][0] == "screen_click"
    assert host.calls[0][2].connector_name == "Test laptop"
    assert cast("dict[str, object]", refused["result"])["error"] == ROUTINE_SCREEN_SENTENCE
    assert server.states[0]["screen"] == {"width": 1280, "height": 720, "platform": "linux"}


async def test_screen_jobs_without_a_host_get_the_no_screen_sentence(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        guard = _guard(tmp_path)

        answer = await _with_loop(
            server,
            tokens,
            guard,
            ConnectorSettings(guard.folders),
            "screen_look",
            {"window": "w1"},
        )

    assert answer["isError"] is True
    assert cast("dict[str, object]", answer["result"])["error"] == NO_SCREEN_SENTENCE
    assert server.states[0]["screen"] is None


async def test_pairing_and_declining_removes_connector_and_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    site.mkdir()
    monkeypatch.chdir(site)
    config = tmp_path / "config"
    terminal = io.StringIO()
    errors = io.StringIO()
    async with FakeConnectorServer() as server:
        code = await run_async(
            [server.origin, "abcd-efgh-jklm", "--name", "Test laptop"],
            terminal=terminal,
            errors=errors,
            answers=io.StringIO("n\n"),
            stop=asyncio.Event(),
            config_folder=config,
        )
        assert code == 0
        assert server.removed_self is True
        assert not (config / "credential.json").exists()
        assert "Paired as" in terminal.getvalue()
        assert "Not started. This computer was removed from Drover again." in terminal.getvalue()
        assert errors.getvalue() == ""


async def test_cli_approves_pairing_starts_and_disconnects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    site.mkdir()
    monkeypatch.chdir(site)
    config = tmp_path / "config"
    async with FakeConnectorServer() as server:
        terminal = io.StringIO()
        errors = io.StringIO()
        stop = asyncio.Event()
        running = asyncio.create_task(
            run_async(
                [server.origin, "ABCD-EFGH-JKLM", "--allow-routines"],
                terminal=terminal,
                errors=errors,
                answers=io.StringIO("y\n"),
                stop=stop,
                config_folder=config,
            )
        )
        await _until(lambda: bool(server.states), 10, 0.01)
        assert len(server.states) == 1
        assert server.states[0]["allowRoutines"] is True
        assert server.states[0]["allowShared"] is False
        stop.set()
        assert await asyncio.wait_for(running, timeout=10) == 0
        assert "Connected to 127.0.0.1." in terminal.getvalue()
        assert (config / "credential.json").exists()
        assert (config / "connector.json").exists()

        disconnected = io.StringIO()
        code = await run_async(
            ["--disconnect"],
            terminal=disconnected,
            errors=errors,
            answers=io.StringIO(""),
            stop=asyncio.Event(),
            config_folder=config,
        )
        assert code == 0
        assert server.removed_self is True
        assert "Disconnected this computer from Drover." in disconnected.getvalue()
        assert not (config / "credential.json").exists()
        assert not (config / "connector.json").exists()
        assert errors.getvalue() == ""


def test_cli_arguments_and_usage() -> None:
    plain = parse_arguments([])
    both = parse_arguments(["--allow-routines", "--allow-shared"])
    pairing = parse_arguments(["https://drover.example", "ABCD-EFGH-JKLM", "--folder", "/srv/site"])
    assert plain.allow_routines is False
    assert plain.allow_shared is False
    assert both.allow_routines is True
    assert both.allow_shared is True
    assert pairing.code == "ABCD-EFGH-JKLM"
    assert pairing.folders == ("/srv/site",)
    assert pairing.allow_routines is False
    with pytest.raises(CliUsageError) as error:
        parse_arguments(["--skip-tls"])
    assert "--skip-tls" in str(error.value)
    with pytest.raises(CliUsageError):
        parse_arguments(["only-one"])
    with pytest.raises(CliUsageError):
        parse_arguments(["--folder"])


def test_plain_http_origin_that_is_not_loopback_is_refused() -> None:
    assert check_origin("http://drover.example") == (None, NOT_SECURE_SENTENCE)
    assert check_origin("http://127.0.0.1:8080")[0] == "http://127.0.0.1:8080"
    assert check_origin("http://localhost:8080")[0] == "http://localhost:8080"
    assert check_origin("http://[::1]:8080")[0] == "http://[::1]:8080"
    assert check_origin("https://drover.example/some/path")[0] == "https://drover.example"
    assert check_origin("ftp://drover.example")[0] is None
    assert check_origin("https://user:pass@drover.example")[0] is None
    assert check_origin("not a url")[0] is None


async def test_usage_and_removed_exit_codes(tmp_path: Path) -> None:
    terminal = io.StringIO()
    errors = io.StringIO()
    code = await run_async(
        ["--skip-tls"],
        terminal=terminal,
        errors=errors,
        answers=io.StringIO(""),
        stop=asyncio.Event(),
        config_folder=tmp_path,
    )
    assert code == 2
    assert "--skip-tls is not an option" in errors.getvalue()

    config = tmp_path / "config"
    site = tmp_path / "site"
    site.mkdir()
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        server.removed = True
        errors = io.StringIO()
        # The saved settings point at the fake server, so a start reaches the refresh route.
        await save_cli_settings(
            config / "connector.json",
            CliSettings(origin=server.origin, folders=(str(site),)),
        )
        code = await run_async(
            [],
            terminal=io.StringIO(),
            errors=errors,
            answers=io.StringIO(""),
            stop=asyncio.Event(),
            config_folder=config,
        )
    assert code == 3
    assert errors.getvalue() == f"{ConnectorRemovedError.SENTENCE}\n"


async def test_help_and_version_print_without_pairing(tmp_path: Path) -> None:
    for flag, expected in (("--help", "Pair this computer"), ("--version", "drover-connector ")):
        terminal = io.StringIO()
        errors = io.StringIO()
        code = await run_async(
            [flag],
            terminal=terminal,
            errors=errors,
            answers=io.StringIO(""),
            stop=asyncio.Event(),
            config_folder=tmp_path,
        )
        assert code == 0
        assert expected in terminal.getvalue()
        assert errors.getvalue() == ""


async def test_cli_refuses_plain_http_non_loopback(tmp_path: Path) -> None:
    errors = io.StringIO()
    code = await run_async(
        ["http://drover.example", "ABCD-EFGH-JKLM"],
        terminal=io.StringIO(),
        errors=errors,
        answers=io.StringIO(""),
        stop=asyncio.Event(),
        config_folder=tmp_path,
    )
    assert code == 1
    assert NOT_SECURE_SENTENCE in errors.getvalue()


async def test_token_store_round_trip_and_delete(tmp_path: Path) -> None:
    tokens = _store(tmp_path)
    credential = _credential("http://127.0.0.1:8080")
    await tokens.save(credential)
    loaded = await tokens.load()
    assert loaded == credential
    assert "refresh-sample" not in repr(credential)
    await tokens.delete()
    assert await tokens.load() is None


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes.")
async def test_the_token_file_is_created_0600(tmp_path: Path) -> None:
    tokens = _store(tmp_path)
    await tokens.save(_credential("http://127.0.0.1:8080"))
    assert stat.S_IMODE(tokens.path.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes.")
async def test_a_token_file_others_can_read_is_refused(tmp_path: Path) -> None:
    tokens = _store(tmp_path)
    await tokens.save(_credential("http://127.0.0.1:8080"))
    tokens.path.chmod(0o644)
    with pytest.raises(ConnectorRefusedError) as error:
        await tokens.load()
    assert "chmod 600" in str(error.value)


async def test_refresh_never_sends_a_token_to_a_different_server(tmp_path: Path) -> None:
    async with FakeConnectorServer() as first, FakeConnectorServer() as other:
        tokens = _store(tmp_path)
        original = await _pair(first, tokens)
        async with ConnectorApi(other.origin, tokens) as api:
            with pytest.raises(ConnectorRefusedError, match="another server"):
                await api.refresh()
        assert other.refreshes == 0
        assert await tokens.load() == original


async def test_repair_requires_disconnect_before_changing_servers(tmp_path: Path) -> None:
    async with FakeConnectorServer() as first, FakeConnectorServer() as other:
        tokens = _store(tmp_path)
        original = await _pair(first, tokens)
        config = tmp_path / "config"
        path = config / "connector.json"
        await save_cli_settings(path, CliSettings(origin=first.origin, folders=()))
        previous = path.read_bytes()
        errors = io.StringIO()
        code = await run_async(
            [other.origin, "ABCD-EFGH-JKLM"],
            terminal=io.StringIO(),
            errors=errors,
            answers=io.StringIO(""),
            stop=asyncio.Event(),
            config_folder=config,
        )
        assert code == 1
        assert "Disconnect" in errors.getvalue()
        assert path.read_bytes() == previous
        assert await tokens.load() == original


async def test_disconnect_recovers_a_pairing_without_settings(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        code = await run_async(
            ["--disconnect"],
            terminal=io.StringIO(),
            errors=io.StringIO(),
            answers=io.StringIO(""),
            stop=asyncio.Event(),
            config_folder=tmp_path / "config",
        )
        assert code == 0
        assert server.removed_self
        assert await tokens.load() is None


async def test_pairs_with_a_server_on_a_private_address_and_follows_no_redirect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def resolve(_host: str, port: int, _family: object) -> list[tuple[str, int, int]]:
        return [("127.0.0.1", port, socket.AF_INET)]

    monkeypatch.setattr(transport, "_resolve", resolve)
    async with FakeConnectorServer() as server, FakeConnectorServer() as other:
        origin = server.origin.replace("127.0.0.1", "home.test")
        async with ConnectorApi(origin, _store(tmp_path)) as api:
            # A public looking name of this computer itself stays refused.
            with pytest.raises(ConnectorRefusedError, match="could not be reached"):
                await api.pair("ABC123", "Test", "linux")
        # Loopback stands in for the private address, which a test machine may not have.
        monkeypatch.setattr(transport, "_OWN_SERVER", (ipaddress.IPv4Network("127.0.0.0/8"),))
        server.redirect = f"{other.origin}/api/connector/pair"
        async with ConnectorApi(origin, _store(tmp_path)) as api:
            with pytest.raises(ConnectorRefusedError, match="307"):
                await api.pair("ABC123", "Test", "linux")
            assert not server.pair_requests and not other.pair_requests
            server.redirect = ""
            assert (await api.pair("ABC123", "Test", "linux")).origin == origin
        assert len(server.pair_requests) == 1


@pytest.mark.parametrize(
    "address", ["169.254.169.254", "[fe80::1]", "[fd00:ec2::254]", "100.100.100.200", "[::]"]
)
async def test_never_pairs_with_an_address_that_no_server_has(tmp_path: Path, address: str) -> None:
    async with ConnectorApi(f"https://{address}", _store(tmp_path)) as api:
        with pytest.raises(ConnectorRefusedError, match="server address"):
            await api.pair("ABC123", "Test", "linux")


@asynccontextmanager
async def _shared(
    server: FakeConnectorServer, tmp_path: Path
) -> AsyncIterator[tuple[asyncio.Task[None], asyncio.Event, list[bool]]]:
    """A paired computer that shares and tries again quickly, and what it said about the server."""
    tokens, guard, reached = _store(tmp_path), _guard(tmp_path), list[bool]()
    if await tokens.load() is None:
        await _pair(server, tokens)
    async with ConnectorApi(server.origin, tokens) as api:
        loop = ConnectorLoop(
            api,
            ConnectorSettings(guard.folders),
            guard,
            tokens,
            NullLogger(),
            retry_after=0.05,
            reached=reached.append,
        )
        stop = asyncio.Event()
        running = asyncio.create_task(loop.run(stop))
        try:
            yield running, stop, reached
        finally:
            stop.set()
            await asyncio.wait_for(running, timeout=10)


@pytest.mark.parametrize("status", [0, 429, 500, 503])
async def test_only_a_401_on_refresh_ends_sharing(tmp_path: Path, status: int) -> None:
    async with FakeConnectorServer() as server:
        server.answers["refresh"] = deque([status] * 3)
        async with _shared(server, tmp_path) as (running, _, reached):
            await _until(lambda: reached == [False, True], 10)
            assert reached == [False, True]
            assert not running.done() and server.states
        assert await _store(tmp_path).load() is not None


async def test_a_busy_server_is_not_asked_in_a_hot_loop(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        server.answers["claim"] = deque([503] * 1000)
        async with _shared(server, tmp_path) as (_, _, reached):
            await asyncio.sleep(1)
            # It says so once more at most, although the server takes the state each time.
            assert reached in ([True, False], [True, False, True, False])
        assert 3 <= 1000 - len(server.answers["claim"]) <= 7


async def test_stop_does_not_wait_for_the_next_try(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        tokens, guard = _store(tmp_path), _guard(tmp_path)
        await _pair(server, tokens)
        server.answers["refresh"] = deque([503] * 1000)
        async with ConnectorApi(server.origin, tokens) as api:
            reached: list[bool] = []
            loop = ConnectorLoop(
                api,
                ConnectorSettings(guard.folders),
                guard,
                tokens,
                NullLogger(),
                retry_after=60,
                reached=reached.append,
            )
            stop = asyncio.Event()
            running = asyncio.create_task(loop.run(stop))
            await _until(lambda: reached == [False], 10)
            stop.set()
            await asyncio.wait_for(running, timeout=2)


async def test_a_claim_that_hangs_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A connection that died while the computer slept gives neither an answer nor an error."""
    monkeypatch.setattr("drover.connector_cli.api.ANSWER_SECONDS", 0.5)
    async with FakeConnectorServer() as server:
        server.answers["claim"] = deque([-1, -1])
        async with _shared(server, tmp_path) as (_, _, reached):
            # The stand-in hangs up by itself after 3 seconds, so waiting for that takes 6.
            await _until(lambda: reached == [True, False, True], 4)
            assert reached == [True, False, True]


def test_the_pause_grows_to_a_limit_and_differs() -> None:
    pauses = [_pause(failures, 5) for failures in range(1, 40)]
    assert 5 <= pauses[0] <= 7.5 and 10 <= pauses[1] <= 15
    assert all(20 <= pause <= 30 for pause in pauses[2:]) and len(set(pauses)) == len(pauses)


async def test_output_is_sent_in_few_parts_in_order_and_survives_a_busy_server(
    tmp_path: Path,
) -> None:
    script = "import sys\nfor i in range(3000):\n print(f'out {i:05} ' + 'x' * 40, flush=True)\n"
    script += " print(f'err {i:05}', file=sys.stderr, flush=True)\nprint('café end')\n"
    (tmp_path / "talk.py").write_text(script, encoding="utf-8")
    command = (
        f"{'& ' if os.name == 'nt' else ''}'{sys.executable}' -X utf8 '{tmp_path / 'talk.py'}'"
    )
    async with FakeConnectorServer() as server:
        server.answers["output"] = deque([429, 503])
        async with _shared(server, tmp_path):
            answer = await asyncio.wait_for(
                server.queue("run", {"command": command, "folder": None, "timeoutSeconds": 60}), 60
            )
    assert not answer["isError"], answer
    text = {"stdout": "", "stderr": ""}
    for part in server.outputs:
        text[str(part["stream"])] += str(part["text"])
    lines = text["stdout"].splitlines()
    assert lines == [f"out {i:05} " + "x" * 40 for i in range(3000)] + ["café end"]
    assert text["stderr"].splitlines() == [f"err {i:05}" for i in range(3000)]
    # 180 KB of 6001 lines. The server takes 120 parts a minute and 256 KiB in each.
    assert len(server.outputs) <= 6
    assert all(len(str(part["text"]).encode()) <= 256 * 1024 for part in server.outputs)


async def test_output_stops_after_what_the_server_keeps() -> None:
    sent: list[tuple[str, str]] = []

    async def send(stream: str, text: str) -> None:
        sent.append((stream, text))

    output = _Output(send)
    for _ in range(1000):
        await output.add("stdout", "ü" * 4096)
    await output.finish()
    size = sum(len(text.encode()) for _, text in sent)
    assert 1024 * 1024 < size <= 1024 * 1024 + 256 * 1024


async def test_a_result_is_sent_again_after_a_short_outage(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        server.answers["result"] = deque([503, 0, 429])
        async with _shared(server, tmp_path):
            answer = await asyncio.wait_for(server.queue("list_files", {}), 10)
    assert not answer["isError"]


@pytest.mark.parametrize("status", [0, 503])
async def test_removing_forgets_the_pairing_and_says_the_server_was_not_told(
    tmp_path: Path, status: int
) -> None:
    async with FakeConnectorServer() as server:
        tokens = _store(tmp_path)
        await _pair(server, tokens)
        server.answers["connector"] = deque([status] * 5)
        async with ConnectorApi(server.origin, tokens) as api:
            with pytest.raises(ConnectorRefusedError) as error:
                await api.remove_self()
        assert str(error.value) == FORGOTTEN_SENTENCE and "Computers" in FORGOTTEN_SENTENCE
        assert await tokens.load() is None and not server.removed_self


async def test_a_used_code_asks_for_a_new_one(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server:
        server.answers["pair"] = deque([401])
        async with ConnectorApi(server.origin, _store(tmp_path)) as api:
            with pytest.raises(ConnectorRefusedError, match="Pair this computer again"):
                await api.pair("ABC123", "Test", "linux")


class PicturingHost(FakeScreenHost):
    """Takes a picture for the conversation of each job but the keys."""

    def __init__(self) -> None:
        super().__init__()
        self.slow = False
        self.ended: list[str] = []

    async def execute(self, kind: str, request: object, caller: ScreenCaller) -> JobOutcome:
        outcome = await super().execute(kind, request, caller)
        slow = self.slow

        async def frame() -> bytes | None:
            try:
                if slow:
                    await asyncio.sleep(60)
                return None if kind == "screen_key" else b"\xff\xd8\xffsample"
            finally:
                self.ended.append(kind)

        return JobOutcome(outcome.result, outcome.is_error, None, frame)


@asynccontextmanager
async def _pictures(
    server: FakeConnectorServer, tmp_path: Path
) -> AsyncIterator[tuple[PicturingHost, FileTokenStore]]:
    tokens = _store(tmp_path)
    await _pair(server, tokens)
    guard, host = _guard(tmp_path), PicturingHost()
    async with ConnectorApi(server.origin, tokens) as api:
        loop = ConnectorLoop(
            api, ConnectorSettings(guard.folders), guard, tokens, NullLogger(), screen=host
        )
        stop = asyncio.Event()
        running = asyncio.create_task(loop.run(stop))
        try:
            yield host, tokens
        finally:
            stop.set()
            await asyncio.wait_for(running, timeout=10)


async def test_the_chat_picture_is_sent_after_the_answer(tmp_path: Path) -> None:
    async with FakeConnectorServer() as server, _pictures(server, tmp_path) as (host, _):

        async def step(kind: str, sent: int) -> None:
            await asyncio.wait_for(server.queue(kind, {"window": "w1"}), timeout=10)
            await _until(lambda: len(server.frames) == sent, 5)

        await step("screen_key", 0)
        await _until(lambda: host.ended == ["screen_key"], 5)
        await step("screen_click", 1)
        await step("screen_click", 2)
        assert [answered for answered, _ in server.frames] == [True, True]
        assert {frame.picture for _, frame in server.frames} == {b"\xff\xd8\xffsample"}
        assert host.ended == ["screen_key", "screen_click", "screen_click"]


async def test_only_the_newest_chat_picture_is_sent_and_none_holds_up_the_end(
    tmp_path: Path,
) -> None:
    async with FakeConnectorServer() as server:
        async with _pictures(server, tmp_path) as (host, _):
            host.slow = True
            # More than run at the same time, and none waits for a picture.
            for _count in range(9):
                await asyncio.wait_for(server.queue("screen_type", {"window": "w1"}), timeout=5)
            host.slow = False
            await asyncio.wait_for(server.queue("screen_click", {"window": "w1"}), timeout=5)
            await _until(lambda: len(server.frames) == 1, 5)
            host.slow = True
            await asyncio.wait_for(server.queue("screen_scroll", {"window": "w1"}), timeout=5)
        assert len(server.frames) == 1


async def test_a_late_answer_does_not_stop_the_picture_of_a_newer_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answered = asyncio.Event()
    send = ConnectorApi.result

    async def result(api: ConnectorApi, job: JobAssignment, outcome: JobOutcome) -> None:
        await send(api, job, outcome)
        if job.kind == "screen_type":
            await answered.wait()

    monkeypatch.setattr(ConnectorApi, "result", result)
    async with FakeConnectorServer() as server, _pictures(server, tmp_path) as (host, _):
        await asyncio.wait_for(server.queue("screen_type", {"window": "w1"}), timeout=5)
        host.slow = True
        await asyncio.wait_for(server.queue("screen_click", {"window": "w1"}), timeout=5)
        await asyncio.sleep(0.05)
        answered.set()
        await asyncio.sleep(0.05)
        # The picture of the newer step is still being taken, and the older one is not sent.
        assert host.ended == [] and server.frames == []


async def test_a_heartbeat_that_ends_late_does_not_stop_the_picture_of_a_newer_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ended = asyncio.Event()

    async def beat(
        loop: ConnectorLoop, job: JobAssignment, execution: object, stop: object
    ) -> None:
        del loop, execution, stop
        try:
            await asyncio.sleep(60)
        finally:
            if job.kind == "screen_type":
                await ended.wait()

    monkeypatch.setattr(ConnectorLoop, "_beat", beat)
    async with FakeConnectorServer() as server, _pictures(server, tmp_path) as (host, _):
        host.slow = True
        older = server.queue("screen_type", {"window": "w1"})
        await asyncio.sleep(0.1)
        await asyncio.wait_for(server.queue("screen_click", {"window": "w1"}), timeout=5)
        await asyncio.sleep(0.05)
        ended.set()
        await asyncio.wait_for(older, timeout=5)
        await asyncio.sleep(0.05)
        assert host.ended == []


@pytest.mark.parametrize("status", [401, 410])
async def test_a_refused_chat_picture_costs_the_computer_nothing(
    tmp_path: Path, status: int
) -> None:
    async with (
        FakeConnectorServer(frame_status=status) as server,
        _pictures(server, tmp_path) as (_, tokens),
    ):
        await asyncio.wait_for(server.queue("screen_key", {"window": "w1"}), timeout=10)
        refreshes = server.refreshes
        await asyncio.wait_for(server.queue("screen_click", {"window": "w1"}), timeout=10)
        await _until(lambda: len(server.frames) == 1, 5)
        await asyncio.wait_for(server.queue("screen_key", {"window": "w1"}), timeout=10)
        assert server.refreshes == refreshes and len(server.frames) == 1
        assert await tokens.load() is not None
