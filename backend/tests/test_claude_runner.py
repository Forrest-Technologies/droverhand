import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

import httpx
import pytest

from drover.claude_runner import RunnerOptions, create_app
from drover.claude_runner.process import (
    ClaudeCli,
    OutputTooLargeError,
    ProcessLauncher,
    RunningProcess,
    ToolNotStartedError,
    child_environment,
    next_line,
)
from drover.claude_runner.profiles import Profiles
from drover.claude_runner.signins import SignIns
from drover.claude_runner.stub import NOT_HERE, answer
from drover.claude_runner.turns import TurnRequest, Turns, keep, prepare


class _Input:
    def __init__(self) -> None:
        self.data = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        self.data.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class _Process:
    def __init__(
        self,
        output: bytes,
        exit_code: int = 0,
        *,
        finish_output: bool = True,
        finish_wait: bool = True,
    ) -> None:
        self.input = _Input()
        self.stdin: asyncio.StreamWriter | None = cast(asyncio.StreamWriter, self.input)
        reader = asyncio.StreamReader(limit=10 * 1024 * 1024)
        reader.feed_data(output)
        if finish_output:
            reader.feed_eof()
        self.stdout: asyncio.StreamReader | None = reader
        self.exit_code = exit_code
        self.killed = False
        self._wait_ready = asyncio.Event()
        if finish_wait:
            self._wait_ready.set()

    async def wait(self) -> int:
        await self._wait_ready.wait()
        return self.exit_code

    def terminate_tree(self) -> None:
        self.killed = True
        self._wait_ready.set()
        if self.stdout is not None:
            self.stdout.feed_eof()


class _Launcher:
    def __init__(self, *processes: _Process) -> None:
        self.processes = list(processes)
        self.calls: list[tuple[Path, tuple[str, ...], Path, dict[str, str]]] = []

    async def start(
        self,
        program: Path,
        arguments: Sequence[str],
        cwd: Path,
        environment: Mapping[str, str],
    ) -> RunningProcess:
        self.calls.append((program, tuple(arguments), cwd, dict(environment)))
        if not self.processes:
            raise AssertionError("No simulated process was queued")
        return self.processes.pop(0)


def options(tmp_path: Path, *, secret: str = "s" * 32) -> RunnerOptions:
    cli = tmp_path / "claude"
    cli.write_text("simulated", encoding="utf-8")
    return RunnerOptions(
        cli_path=cli,
        installer_path=tmp_path / "install",
        install_home=tmp_path / "home",
        profiles_path=tmp_path / "profiles",
        work_path=tmp_path / "work",
        secret=secret,
        command_timeout=1.0,
        turn_timeout=1.0,
        sign_in_timeout=1.0,
    )


def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {'s' * 32}"}


async def client_for(settings: RunnerOptions, launcher: ProcessLauncher) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(settings, launcher)),
        base_url="http://runner",
    )


async def test_health_is_anonymous_and_every_other_route_uses_constant_secret(
    tmp_path: Path,
) -> None:
    async with await client_for(options(tmp_path), _Launcher()) as client:
        assert (await client.get("/health")).status_code == 200
        assert (await client.post("/v1/sign-ins")).status_code == 401
        assert (
            await client.post("/v1/sign-ins", headers={"Authorization": "Bearer wrong"})
        ).status_code == 401


def test_short_secret_stops_startup(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least 32"):
        create_app(
            options(tmp_path, secret="short"),  # noqa: S106 - synthetic length fixture.
            _Launcher(),
        )


def test_profile_ids_never_become_paths_and_folders_are_private(tmp_path: Path) -> None:
    profiles = Profiles(tmp_path / "profiles")
    identifiers = {Profiles.new_id() for _ in range(50)}

    assert len(identifiers) == 50
    assert all(Profiles.is_valid_id(value) for value in identifiers)
    assert not Profiles.is_valid_id("../profile")
    with pytest.raises(ValueError):
        profiles.path_of("../profile")
    profile = next(iter(identifiers))
    path = profiles.create(profile)
    assert path.stat().st_mode & 0o777 == 0o700
    assert profiles.delete(profile)


def test_child_environment_is_allowlisted_and_excludes_runner_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_RUNNER_SECRET", "never-forward")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy")
    monkeypatch.setenv("UNRELATED", "private")

    environment = child_environment(tmp_path / "profile", tmp_path / "work")

    assert environment["HTTPS_PROXY"] == "http://proxy"
    assert "CLAUDE_RUNNER_SECRET" not in environment
    assert "UNRELATED" not in environment
    assert environment["BROWSER"] == "/usr/bin/false"


@pytest.mark.parametrize(
    ("code", "valid"),
    [
        ("first#second", True),
        ("first", False),
        ("#second", False),
        ("a#b#c", False),
        ("a b#c", False),
    ],
)
def test_only_whole_codes_are_accepted(code: str, valid: bool) -> None:
    assert SignIns.looks_whole(code) is valid


def test_turn_request_validation_and_forward_filter() -> None:
    request, problem = TurnRequest.read(
        {
            "model": "claude-test[1m]",
            "system": "Be concise",
            "tools": [{"name": "lookup", "description": "Find", "inputSchema": {}}],
            "content": [{"type": "text", "text": "Hello"}],
        }
    )
    assert request is not None and problem is None
    assert TurnRequest.read({"model": "../bad", "content": []})[0] is None
    assert keep(b'{"type":"stream_event","event":{}}')
    assert keep(b'{"type":"assistant","error":"failed"}')
    assert not keep(b'{"type":"system","secret":"x"}')
    assert not keep(b"not json")


async def test_prepare_disables_builtin_tools_and_uses_nonexecuting_stub(
    tmp_path: Path,
) -> None:
    request, _ = TurnRequest.read(
        {
            "model": "model",
            "tools": [{"name": "lookup", "inputSchema": {}}],
            "content": [{"type": "text", "text": "Hi"}],
        }
    )
    assert request is not None
    arguments = await prepare(request, tmp_path)
    servers = json.loads((tmp_path / "servers.json").read_text(encoding="utf-8"))

    assert arguments[arguments.index("--tools") + 1] == ""
    assert "--no-session-persistence" in arguments
    assert servers["mcpServers"]["drover"]["args"][1:3] == [
        "drover.claude_runner.stub",
        str(tmp_path / "tools.json"),
    ]
    response = answer(
        [{"name": "lookup"}],
        '{"jsonrpc":"2.0","id":1,"method":"tools/call"}',
    )
    assert response is not None
    assert response["result"]["isError"] is True
    assert response["result"]["content"][0]["text"] == NOT_HERE


async def test_bounded_lines_refuse_large_output() -> None:
    reader = asyncio.StreamReader(limit=100)
    reader.feed_data(b"x" * 20 + b"\n")
    reader.feed_eof()
    with pytest.raises(OutputTooLargeError):
        await next_line(reader, most_line_bytes=10, most_bytes=100, consumed=[0])


@pytest.mark.parametrize("operation", ["run", "version", "install"])
async def test_command_deadline_includes_exit_and_reaps_hung_process(
    tmp_path: Path, operation: str
) -> None:
    settings = replace(
        options(tmp_path), command_timeout=0.01, version_timeout=0.01, install_timeout=0.01
    )
    profiles = Profiles(settings.profiles_path)
    profile = Profiles.new_id()
    profiles.create(profile)
    process = _Process(b"complete\n", finish_wait=False)
    cli = ClaudeCli(settings, profiles, _Launcher(process))

    if operation == "version":
        assert await cli.version() is None
    else:
        with pytest.raises(TimeoutError):
            if operation == "run":
                await cli.run(profile, ("auth", "status"))
            else:
                await cli.install()

    assert process.killed
    assert process._wait_ready.is_set()


async def test_cancelling_a_stream_kills_process_and_releases_turn(tmp_path: Path) -> None:
    settings = options(tmp_path)
    profiles = Profiles(settings.profiles_path)
    profile = Profiles.new_id()
    profiles.create(profile)
    process = _Process(b"", finish_output=False)
    turns = Turns(settings, ClaudeCli(settings, profiles, _Launcher(process)))
    request, _ = TurnRequest.read({"model": "model", "content": [{"type": "text", "text": "Hi"}]})
    assert request is not None
    lease, _ = await turns.enter(profile)
    assert lease is not None
    stream = await turns.stream(lease, request)
    reading: asyncio.Future[bytes] = asyncio.ensure_future(anext(stream))
    await asyncio.sleep(0)
    reading.cancel()

    with pytest.raises(asyncio.CancelledError):
        await reading
    await stream.aclose()

    assert process.killed
    assert turns._active == 0


async def test_tool_start_failure_is_reported_before_stream_headers(tmp_path: Path) -> None:
    class FailingLauncher:
        async def start(
            self,
            program: Path,
            arguments: Sequence[str],
            cwd: Path,
            environment: Mapping[str, str],
        ) -> RunningProcess:
            raise ToolNotStartedError

    settings = options(tmp_path)
    profiles = Profiles(settings.profiles_path)
    profile = Profiles.new_id()
    profiles.create(profile)
    async with await client_for(settings, FailingLauncher()) as client:
        response = await client.post(
            f"/v1/profiles/{profile}/turns",
            headers=auth(),
            json={"model": "model", "content": [{"type": "text", "text": "Hi"}]},
        )

    assert response.status_code == 502
    assert response.json() == {"error": "The command line tool could not be started."}


async def test_closing_profile_waits_for_acquired_turn_to_leave(tmp_path: Path) -> None:
    settings = options(tmp_path)
    profiles = Profiles(settings.profiles_path)
    turns = Turns(settings, ClaudeCli(settings, profiles, _Launcher()))
    profile = Profiles.new_id()
    lease, _ = await turns.enter(profile)
    assert lease is not None
    closing = asyncio.create_task(turns.close(profile))
    await asyncio.sleep(0)

    assert lease.stopped
    assert not closing.done()
    await lease.leave()
    await closing
    refused, closed = await turns.enter(profile)
    assert refused is None and closed


async def test_sign_in_status_models_turn_and_delete_use_simulated_processes(
    tmp_path: Path,
) -> None:
    launcher = _Launcher(
        _Process(b"1.0\n"),
        _Process(b"banner\nhttps://example.test/sign-in\n"),
        _Process(b'{"loggedIn":true}\n'),
        _Process(
            b'{"type":"control_response","response":{"request_id":"drover-models",'
            b'"subtype":"success","response":{"models":[{"value":"default"},'
            b'{"value":"model-a","displayName":"Model A","resolvedModel":"model-full"}]}}}\n'
        ),
        _Process(
            b'{"type":"system","secret":"hidden"}\n'
            b'{"type":"stream_event","event":{"text":"hi"}}\n'
            b'{"type":"result","result":"ok"}\n'
        ),
        _Process(b"signed out\n"),
    )
    async with await client_for(options(tmp_path), launcher) as client:
        begun = await client.post("/v1/sign-ins", headers=auth())
        assert begun.status_code == 200
        profile = begun.json()["profile"]
        assert begun.json()["address"] == "https://example.test/sign-in"
        assert (
            await client.post(
                f"/v1/sign-ins/{profile}/code",
                headers=auth(),
                json={"code": "first#second"},
            )
        ).json() == {"signedIn": True}
        assert (await client.get(f"/v1/profiles/{profile}", headers=auth())).json() == {
            "signedIn": True
        }
        models = await client.get(f"/v1/profiles/{profile}/models", headers=auth())
        assert models.json() == {
            "models": [{"id": "model-a", "name": "Model A", "resolved": "model-full"}]
        }
        turn = await client.post(
            f"/v1/profiles/{profile}/turns",
            headers=auth(),
            json={"model": "model-a", "content": [{"type": "text", "text": "Hi"}]},
        )
        assert turn.status_code == 200
        assert b'"type":"system"' not in turn.content
        assert b'"type":"stream_event"' in turn.content
        assert b'"type":"result"' in turn.content
        assert (await client.delete(f"/v1/profiles/{profile}", headers=auth())).status_code == 204
        assert not (tmp_path / "profiles" / profile).exists()

    assert all("CLAUDE_RUNNER_SECRET" not in environment for *_, environment in launcher.calls)
    assert launcher.calls[1][1] == ("auth", "login", "--claudeai")


def test_a_runner_app_configured_for_the_dotnet_runner_keeps_its_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("CLAUDE_RUNNER_SECRET", "CLAUDE_RUNNER_SECRET_FILE", "CLAUDE_RUNNER_MOST_TURNS"):
        monkeypatch.delenv(name, raising=False)
    shared = "s" * 40
    monkeypatch.setenv("ClaudeRunner__Secret", shared)
    monkeypatch.setenv("claudeRunner__mostTurns", "3")
    monkeypatch.setenv("ClaudeRunner__ProfilesPath", str(tmp_path))
    options = RunnerOptions.from_environment()
    assert (options.secret, options.most_turns, options.profiles_path) == (shared, 3, tmp_path)
    secret_file = tmp_path / "secret"
    secret_file.write_text("f" * 40 + "\n", encoding="utf-8")
    monkeypatch.delenv("ClaudeRunner__Secret")
    monkeypatch.setenv("ClaudeRunner__SecretFile", str(secret_file))
    assert RunnerOptions.from_environment().secret == "f" * 40
    # This runner's own name wins.
    monkeypatch.setenv("CLAUDE_RUNNER_SECRET", "o" * 40)
    assert RunnerOptions.from_environment().secret == "o" * 40


def test_a_runner_without_its_secret_names_the_settings() -> None:
    with pytest.raises(ValueError, match="CLAUDE_RUNNER_SECRET.*ClaudeRunner__Secret"):
        create_app(RunnerOptions(secret=None))


async def test_usage_control_reads_only_plan_windows_without_a_prompt(tmp_path: Path) -> None:
    settings = options(tmp_path)
    profile = Profiles.new_id()
    Profiles(settings.profiles_path).create(profile)
    process = _Process(
        b'{"type":"control_response","response":{"request_id":"drover-models",'
        b'"subtype":"success","response":{}}}\n'
        b'{"type":"control_response","response":{"request_id":"drover-usage",'
        b'"subtype":"success","response":{"rate_limits_available":true,"behaviors":["hidden"],'
        b'"rate_limits":{"five_hour":{"utilization":45,"resets_at":"2030-01-01T00:00:00Z"},'
        b'"seven_day":{"utilization":101},"other":{"utilization":20}}}}}\n'
    )
    async with await client_for(settings, _Launcher(process)) as client:
        path = f"/v1/profiles/{profile}/usage"
        assert (await client.get(path)).status_code == 401
        assert (
            await client.get(f"/v1/profiles/{Profiles.new_id()}/usage", headers=auth())
        ).status_code == 404
        response = await client.get(path, headers=auth())
        assert response.json() == {
            "five_hour": {"usedPercent": 45, "resetsAt": "2030-01-01T00:00:00Z"}
        }
        messages = [json.loads(line) for line in process.input.data.splitlines()]
        assert all(event["type"] == "control_request" for event in messages)
        assert [event["request"] for event in messages] == [
            {"subtype": "initialize"},
            {"subtype": "get_usage", "skip_behaviors": True},
        ]
