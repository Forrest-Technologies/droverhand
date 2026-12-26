"""LocalJobs on real temporary folders and processes."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from drover.connector_cli import local_process
from drover.connector_cli.folder_guard import OUTSIDE_SENTENCE, FolderGuard
from drover.connector_cli.local_jobs import (
    NO_AGENT_SENTENCE,
    TOO_LARGE_SENTENCE,
    LocalJobs,
)
from drover.connector_cli.local_process import is_secret_name, platform_name, run
from drover.connector_cli.models import MAX_FILE_BYTES, MAX_LIST_ENTRIES, ConnectorFolder
from drover.connector_cli.screens import NO_SCREEN_SENTENCE


class Collector:
    def __init__(self) -> None:
        self.chunks: list[tuple[str, str]] = []
        self._gate = asyncio.Lock()

    async def __call__(self, stream: str, text: str) -> None:
        async with self._gate:
            self.chunks.append((stream, text))

    def text(self, stream: str | None = None) -> str:
        return "".join(text for name, text in self.chunks if stream is None or name == stream)


def _jobs(tmp_path: Path) -> LocalJobs:
    site = tmp_path / "site"
    site.mkdir(exist_ok=True)
    guard = FolderGuard([ConnectorFolder("site", str(site))], str(tmp_path / "config"))
    return LocalJobs(guard)


@pytest.mark.asyncio
async def test_a_started_command_is_reported_and_a_refusal_stops_it(tmp_path: Path) -> None:
    seen: list[int] = []
    site = _site(tmp_path)
    guard = FolderGuard([ConnectorFolder("site", str(site))], str(tmp_path / "config"))
    request = {"command": "echo hello", "timeoutSeconds": 30}
    done = await LocalJobs(guard, started=seen.append).do("run", request, Collector())
    assert not done.is_error and len(seen) == 1

    def refuse(_process: int) -> None:
        raise OSError("no group")

    request = {"command": "sleep 30", "timeoutSeconds": 60}
    begun = time.monotonic()
    stopped = await LocalJobs(guard, started=refuse).do("run", request, Collector())
    assert stopped.is_error and time.monotonic() - begun < 20


@pytest.mark.skipif(sys.platform == "win32", reason="Windows starts a command suspended")
async def test_a_command_waits_until_it_is_known(tmp_path: Path) -> None:
    site = _site(tmp_path)
    mark = site / "ran"
    guard = FolderGuard([ConnectorFolder("site", str(site))], str(tmp_path / "config"))
    seen: list[bool] = []

    def started(_process: int) -> None:
        time.sleep(0.2)
        seen.append(mark.exists())

    request = {"command": f"touch '{mark}'; read line || echo empty", "timeoutSeconds": 30}
    output = Collector()
    done = await LocalJobs(guard, started=started).do("run", request, output)

    assert seen == [False] and mark.exists()
    assert not done.is_error and output.text() == "empty\n"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows starts a command suspended")
def test_a_command_that_nobody_knows_never_runs(tmp_path: Path) -> None:
    mark = tmp_path / "ran"
    command = [*local_process._HELD, "/usr/bin/touch", str(mark)]

    # The connector ended before it could say that the command may run.
    subprocess.run(command, input=b"", check=False)  # noqa: S603 - fixed system program
    assert not mark.exists()
    subprocess.run(command, input=b"go\n", check=True)  # noqa: S603 - fixed system program
    assert mark.exists()


def _site(tmp_path: Path) -> Path:
    site = tmp_path / "site"
    site.mkdir(exist_ok=True)
    return site.resolve()


def test_is_secret_name_is_known_by_its_shape() -> None:
    secret = [
        "GITHUB_TOKEN",
        "aws_secret_access_key",
        "OPENAI_API_KEY",
        "PGPASSWORD",
        "DB_PASSWD",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "STRIPE_APIKEY",
        "DROVER_CONNECTOR_HOME",
    ]
    plain = ["PATH", "HOME", "KEYBOARD_LAYOUT"]
    assert all(is_secret_name(name) for name in secret)
    assert not any(is_secret_name(name) for name in plain)


async def test_run_streams_output_and_returns_the_exit_code(tmp_path: Path) -> None:
    collector = Collector()
    command = (
        "Write-Output hi; [Console]::Error.WriteLine('oops'); exit 3"
        if os.name == "nt"
        else "echo hi; echo oops >&2; exit 3"
    )

    outcome = await _jobs(tmp_path).do(
        "run",
        {"command": command, "folder": None, "timeoutSeconds": 30},
        collector,
    )

    assert not outcome.is_error
    result = cast("dict[str, object]", outcome.result)
    assert result["exitCode"] == 3
    assert result["timedOut"] is False
    assert result["platform"] == platform_name()
    assert collector.text("stdout").replace("\r\n", "\n") == "hi\n"
    assert collector.text("stderr").replace("\r\n", "\n") == "oops\n"


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell only")
@pytest.mark.parametrize(
    "command",
    ["Write-Output 'café Ω 日本'", "using namespace System\nWrite-Output 'cafe'", "exit 0"],
)
async def test_windows_output_keeps_every_language(tmp_path: Path, command: str) -> None:
    collector = Collector()
    outcome = await _jobs(tmp_path).do(
        "run", {"command": command, "folder": None, "timeoutSeconds": 30}, collector
    )
    assert cast("dict[str, object]", outcome.result)["exitCode"] == 0
    assert not collector.text("stderr")
    said = command.partition("'")[2].removesuffix("'")
    assert collector.text("stdout").strip() == said


async def test_run_never_hands_the_command_a_secret_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    suffix = str(time.time_ns())
    secret = f"CHECK_{suffix}_API_KEY"
    plain = f"CHECK_{suffix}_PLAIN"
    monkeypatch.setenv(secret, "kept-here")
    monkeypatch.setenv(plain, "seen")
    collector = Collector()
    command = (
        'Get-ChildItem Env: | ForEach-Object { "$($_.Name)=$($_.Value)" }'
        if os.name == "nt"
        else "env"
    )

    outcome = await _jobs(tmp_path).do(
        "run",
        {"command": command, "folder": None, "timeoutSeconds": 30},
        collector,
    )

    assert not outcome.is_error
    seen = collector.text()
    assert secret not in seen
    assert "kept-here" not in seen
    assert f"{plain}=seen" in seen


async def test_run_runs_in_the_offered_folder(tmp_path: Path) -> None:
    collector = Collector()
    command = "(Get-Location).Path" if os.name == "nt" else "pwd"

    outcome = await _jobs(tmp_path).do(
        "run",
        {"command": command, "folder": None, "timeoutSeconds": 30},
        collector,
    )

    assert not outcome.is_error
    shown = collector.text().strip().replace("\r\n", "\n")
    assert _same_path(shown, str(_site(tmp_path)))


def _same_path(left: str, right: str) -> bool:
    return os.path.normcase(os.path.realpath(left)) == os.path.normcase(os.path.realpath(right))


async def test_run_outside_an_offered_folder_is_refused(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    collector = Collector()

    outcome = await _jobs(tmp_path).do(
        "run",
        {"command": "echo hi", "folder": str(outside), "timeoutSeconds": 30},
        collector,
    )

    assert outcome.is_error
    assert cast("dict[str, object]", outcome.result)["error"] == OUTSIDE_SENTENCE


async def test_run_without_a_command_is_refused(tmp_path: Path) -> None:
    outcome = await _jobs(tmp_path).do(
        "run",
        {"command": "   ", "folder": None, "timeoutSeconds": 30},
        Collector(),
    )

    assert outcome.is_error
    assert "A command is needed" in str(cast("dict[str, object]", outcome.result)["error"])


def _spawn_script(tmp_path: Path, marker: Path) -> str:
    script = tmp_path / "spawn.py"
    script.write_text(
        "import pathlib, subprocess, sys, time\n"
        "marker = pathlib.Path(sys.argv[1])\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "marker.write_text(str(child.pid), encoding='ascii')\n"
        "print('out', flush=True)\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    if os.name == "nt":
        return f'& "{sys.executable}" "{script}" "{marker}"'
    return f'"{sys.executable}" "{script}" "{marker}"'


async def _until(condition: Callable[[], bool], limit_seconds: float, step: float = 0.05) -> None:
    rounds = max(1, int(limit_seconds / step))
    for _ in range(rounds):
        if condition():
            return
        await asyncio.sleep(step)


def _child_alive(pid: int) -> bool:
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
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    state = subprocess.run(  # noqa: S603 - fixed system tool and an integer pid
        ["ps", "-o", "stat=", "-p", str(pid)],  # noqa: S607 - ps is on PATH
        check=False,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return bool(state) and not state.startswith("Z")


async def _expect_gone(pid: int) -> None:
    await _until(lambda: not _child_alive(pid), 8)
    assert not _child_alive(pid)


async def test_a_timeout_kills_the_whole_process_tree(tmp_path: Path) -> None:
    marker = tmp_path / "grandchild.pid"
    command = _spawn_script(tmp_path, marker)
    collector = Collector()

    outcome = await _jobs(tmp_path).do(
        "run",
        {"command": command, "folder": None, "timeoutSeconds": 2},
        collector,
    )

    assert not outcome.is_error, (outcome, collector.text())
    result = cast("dict[str, object]", outcome.result)
    assert result["timedOut"] is True, (outcome, collector.text())
    assert result["exitCode"] is None
    assert marker.exists()
    pid = int(marker.read_text(encoding="ascii").strip())
    await _expect_gone(pid)


async def test_cancel_kills_the_whole_process_tree(tmp_path: Path) -> None:
    marker = tmp_path / "grandchild.pid"
    command = _spawn_script(tmp_path, marker)
    task = asyncio.create_task(
        _jobs(tmp_path).do(
            "run",
            {"command": command, "folder": None, "timeoutSeconds": 60},
            Collector(),
        )
    )
    # The file is there a moment before its text.
    await _until(lambda: marker.exists() and bool(marker.read_text(encoding="ascii").strip()), 8)
    pid = int(marker.read_text(encoding="ascii").strip())

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    await _expect_gone(pid)


async def test_stdin_is_closed(tmp_path: Path) -> None:
    collector = Collector()
    command = (
        "[Console]::In.ReadToEnd() | Out-Null; Write-Output done"
        if os.name == "nt"
        else "cat; echo done"
    )

    outcome = await _jobs(tmp_path).do(
        "run",
        {"command": command, "folder": None, "timeoutSeconds": 10},
        collector,
    )

    assert not outcome.is_error
    assert cast("dict[str, object]", outcome.result)["timedOut"] is False
    assert collector.text("stdout").replace("\r\n", "\n") == "done\n"


async def test_read_write_and_list_work_inside_the_folder(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path)

    written = await jobs.do("write_file", {"path": "notes/a.txt", "content": "hello"}, Collector())
    read = await jobs.do("read_file", {"path": "notes/a.txt"}, Collector())
    listed = await jobs.do("list_files", {"path": "notes"}, Collector())

    assert not written.is_error
    assert not read.is_error
    assert not listed.is_error
    assert cast("dict[str, object]", read.result)["content"] == "hello"
    entries = cast("dict[str, object]", listed.result)["entries"]
    assert isinstance(entries, list)
    assert entries == [{"name": "a.txt", "kind": "file", "size": 5}]


def _make_sparse(path: Path, size: int) -> None:
    with open(path, "wb") as handle:
        handle.truncate(size)


async def test_a_file_over_the_cap_is_refused_before_it_is_read(tmp_path: Path) -> None:
    big = _site(tmp_path) / "big.bin"
    await asyncio.to_thread(_make_sparse, big, MAX_FILE_BYTES + 1)

    outcome = await _jobs(tmp_path).do("read_file", {"path": "big.bin"}, Collector())

    assert outcome.is_error
    assert cast("dict[str, object]", outcome.result)["error"] == TOO_LARGE_SENTENCE


async def test_a_binary_file_reports_binary(tmp_path: Path) -> None:
    (_site(tmp_path) / "image.png").write_bytes(b"\x89PNG\x00\xff")

    outcome = await _jobs(tmp_path).do("read_file", {"path": "image.png"}, Collector())

    assert not outcome.is_error
    result = cast("dict[str, object]", outcome.result)
    assert result["binary"] is True
    assert result["content"] is None
    assert result["size"] == 6


async def test_list_is_capped_at_1000(tmp_path: Path) -> None:
    many = _site(tmp_path) / "many"
    many.mkdir()
    for index in range(MAX_LIST_ENTRIES + 5):
        (many / f"f{index:04d}").write_text("", encoding="utf-8")

    outcome = await _jobs(tmp_path).do("list_files", {"path": "many"}, Collector())

    assert not outcome.is_error
    result = cast("dict[str, object]", outcome.result)
    entries = cast("list[object]", result["entries"])
    assert len(entries) == MAX_LIST_ENTRIES
    assert result["truncated"] is True


async def test_listing_with_no_path_lists_the_offered_folders(tmp_path: Path) -> None:
    outcome = await _jobs(tmp_path).do("list_files", {"path": None}, Collector())

    assert not outcome.is_error
    result = cast("dict[str, object]", outcome.result)
    assert result["entries"] == [{"name": str(_site(tmp_path)), "kind": "folder", "size": None}]
    assert result["truncated"] is False


async def test_an_unknown_kind_gets_an_error_result(tmp_path: Path) -> None:
    outcome = await _jobs(tmp_path).do("screenshot", {}, Collector())

    assert outcome.is_error
    assert "screenshot" in str(cast("dict[str, object]", outcome.result)["error"])


async def test_agent_and_screen_jobs_without_a_host_get_their_sentences(
    tmp_path: Path,
) -> None:
    jobs = _jobs(tmp_path)

    agent = await jobs.do("agent", {"prompt": "hi"}, Collector())
    screen = await jobs.do("screen_look", {}, Collector())

    assert agent.is_error
    assert cast("dict[str, object]", agent.result)["error"] == NO_AGENT_SENTENCE
    assert screen.is_error
    assert cast("dict[str, object]", screen.result)["error"] == NO_SCREEN_SENTENCE


async def test_a_missing_program_is_an_error(tmp_path: Path) -> None:
    site = _site(tmp_path)
    with pytest.raises(OSError) as error:
        await run(
            "definitely-not-a-real-program-xyz",
            [],
            str(site),
            5,
            Collector(),
        )
    assert "could not be started" in str(error.value)
