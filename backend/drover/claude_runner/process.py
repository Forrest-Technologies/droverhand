"""Bounded subprocess execution with a deliberately empty child environment."""

import asyncio
import contextlib
import os
import signal
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol

from drover.claude_runner.options import FORWARDED_VARIABLES, RunnerOptions
from drover.claude_runner.profiles import Profiles, WorkFolder


class OutputTooLargeError(Exception):
    pass


class ToolNotStartedError(Exception):
    pass


class RunningProcess(Protocol):
    stdin: asyncio.StreamWriter | None
    stdout: asyncio.StreamReader | None

    async def wait(self) -> int: ...

    def terminate_tree(self) -> None: ...


class ProcessLauncher(Protocol):
    async def start(
        self,
        program: Path,
        arguments: Sequence[str],
        cwd: Path,
        environment: Mapping[str, str],
    ) -> RunningProcess: ...


class Subprocess:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._process = process
        self.stdin = process.stdin
        self.stdout = process.stdout
        self._errors = asyncio.create_task(self._drain_errors())

    async def _drain_errors(self) -> int:
        if self._process.stderr is None:
            return 0
        total = 0
        while chunk := await self._process.stderr.read(4096):
            total += len(chunk)
        return total

    async def wait(self) -> int:
        return await self._process.wait()

    def terminate_tree(self) -> None:
        if self._process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self._process.pid, signal.SIGKILL)

    async def close(self) -> None:
        self.terminate_tree()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.wait(), timeout=10)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._errors, timeout=5)


class SubprocessLauncher:
    async def start(
        self,
        program: Path,
        arguments: Sequence[str],
        cwd: Path,
        environment: Mapping[str, str],
    ) -> RunningProcess:
        try:
            process = await asyncio.create_subprocess_exec(
                str(program),
                *arguments,
                cwd=cwd,
                env=dict(environment),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as failure:
            raise ToolNotStartedError from failure
        return Subprocess(process)


def child_environment(profile: Path, work: Path) -> dict[str, str]:
    environment = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(profile),
        "CLAUDE_CONFIG_DIR": str(profile),
        "TMPDIR": str(work),
        "XDG_CACHE_HOME": str(work),
        "XDG_STATE_HOME": str(work),
        "LANG": "C.UTF-8",
        "TERM": "dumb",
        "BROWSER": "/usr/bin/false",
        "DISABLE_AUTOUPDATER": "1",
    }
    for name in FORWARDED_VARIABLES:
        if value := os.environ.get(name):
            environment[name] = value
    return environment


async def next_line(
    reader: asyncio.StreamReader,
    *,
    most_line_bytes: int,
    most_bytes: int,
    consumed: list[int],
) -> bytes | None:
    try:
        line = await reader.readuntil(b"\n")
    except asyncio.IncompleteReadError as failure:
        line = failure.partial
        if not line:
            return None
    except asyncio.LimitOverrunError as failure:
        raise OutputTooLargeError from failure
    consumed[0] += len(line)
    if consumed[0] > most_bytes or len(line) > most_line_bytes + 1:
        raise OutputTooLargeError
    return line.rstrip(b"\r\n")


class ClaudeCli:
    def __init__(
        self,
        options: RunnerOptions,
        profiles: Profiles,
        launcher: ProcessLauncher,
    ) -> None:
        self.options = options
        self.profiles = profiles
        self.launcher = launcher

    async def start(self, profile: str, arguments: Sequence[str], work: Path) -> RunningProcess:
        return await self.launcher.start(
            self.options.cli_path,
            arguments,
            work,
            child_environment(self.profiles.path_of(profile), work),
        )

    async def run(self, profile: str, arguments: Sequence[str]) -> tuple[int, bytes]:
        with WorkFolder(self.options.work_path) as work:
            process = await self.start(profile, arguments, work.path)
            if process.stdin is not None:
                process.stdin.close()
            try:
                async with asyncio.timeout(self.options.command_timeout):
                    output = await _read_all(process, 64 * 1024, 256 * 1024)
                    return await process.wait(), output
            except BaseException:
                await stop_process(process)
                raise

    async def version(self) -> str | None:
        if not self.options.cli_path.is_file():
            return None
        with WorkFolder(self.options.work_path) as work:
            process = await self.launcher.start(
                self.options.cli_path,
                ("--version",),
                work.path,
                child_environment(work.path, work.path),
            )
            if process.stdin is not None:
                process.stdin.close()
            try:
                async with asyncio.timeout(self.options.version_timeout):
                    output = await _read_all(process, 4 * 1024, 16 * 1024)
                    first = output.decode("utf-8", "strict").splitlines()[0].strip()
                    return first if await process.wait() == 0 and first else None
            except (TimeoutError, UnicodeDecodeError, IndexError):
                await stop_process(process)
                return None
            except BaseException:
                await stop_process(process)
                raise

    async def install(self) -> tuple[int, str]:
        self.options.install_home.mkdir(mode=0o700, parents=True, exist_ok=True)
        environment = child_environment(self.options.install_home, self.options.install_home)
        environment.pop("CLAUDE_CONFIG_DIR", None)
        if version := os.environ.get("CLAUDE_CODE_VERSION"):
            environment["CLAUDE_CODE_VERSION"] = version
        process = await self.launcher.start(
            self.options.installer_path,
            (),
            self.options.install_home,
            environment,
        )
        if process.stdin is not None:
            process.stdin.close()
        try:
            async with asyncio.timeout(self.options.install_timeout):
                output = await _read_all(process, 64 * 1024, 4 * 1024 * 1024)
                exit_code = await process.wait()
                return exit_code, output[-512:].decode("utf-8", "replace")
        except BaseException:
            await stop_process(process)
            raise


async def _read_all(process: RunningProcess, line_limit: int, total_limit: int) -> bytes:
    if process.stdout is None:
        return b""
    parts: list[bytes] = []
    consumed = [0]
    while (
        line := await next_line(
            process.stdout,
            most_line_bytes=line_limit,
            most_bytes=total_limit,
            consumed=consumed,
        )
    ) is not None:
        parts.append(line + b"\n")
    return b"".join(parts)


async def stop_process(process: RunningProcess) -> None:
    process.terminate_tree()
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), timeout=10)
