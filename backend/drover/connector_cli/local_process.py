"""Run a bounded command on the person's computer and stop its whole process tree."""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import os
import re
import signal
import subprocess
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Final

OutputCallback = Callable[[str, str], Awaitable[None]]
# Receives the process id of a command before it runs. On Windows the process is suspended, and
# the callback lets it run. Elsewhere _HELD waits until the callback is done. An OSError stops
# the command.
StartedCallback = Callable[[int], None]

# What runs a command outside Windows. The command is the last argument.
POSIX_SHELL: Final = ("/bin/sh", "-c")
# Becomes the program in its arguments after a line on its input. Without that line it ends, so a
# command never runs when this program ends before it knows the command.
_HELD: Final = ("/bin/sh", "-c", 'read -r go && exec "$0" "$@" </dev/null')

_SECRET_NAME_PARTS: Final = (
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "APIKEY",
)
_CHUNK_BYTES = 4096
_WINDOWS_CREATION_FLAGS = (
    getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if sys.platform == "win32"
    else 0
)
_WINDOWS_SUSPENDED = 0x4
_TASKKILL_SECONDS = 10
# Windows PowerShell writes in the code page of an old console, and other languages come out as "?".
# Its own error is hidden, because a computer with a strict policy does not let a script set this.
_WINDOWS_UTF8: Final = (
    "try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false } catch { }\n"
)
# These words must come first in a script.
_FIRST_WORDS: Final = re.compile(r"\s*(using|param|\[CmdletBinding)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ProcessResult:
    exit_code: int | None
    timed_out: bool


def screen_shell() -> tuple[str, ...]:
    """What runs a command while this program may use the person's screen and keyboard."""
    if sys.platform != "darwin":
        return POSIX_SHELL
    from drover.desktop_screen.macos_spawn import separated_shell

    return separated_shell()


def platform_name() -> str:
    """The platform word a state and a run result report."""
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def is_secret_name(name: str) -> bool:
    """Whether a command a bot runs must not see this environment variable."""
    upper = name.upper()
    return (
        any(part in upper for part in _SECRET_NAME_PARTS)
        or upper.endswith("_KEY")
        or upper.startswith("DROVER_")
    )


def _command_environment() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if not is_secret_name(name)}


async def run_command(
    command: str,
    folder: str,
    timeout_seconds: float | None,
    output: OutputCallback,
    started: StartedCallback | None = None,
    shell: Sequence[str] = POSIX_SHELL,
) -> ProcessResult:
    if sys.platform == "win32":
        return await _run(
            # The full path, so a program of that name elsewhere is never run instead.
            os.path.join(
                os.environ.get("SystemRoot", r"C:\Windows"),
                r"System32\WindowsPowerShell\v1.0\powershell.exe",
            ),
            [
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                command if _FIRST_WORDS.match(command) else _WINDOWS_UTF8 + command,
            ],
            folder,
            timeout_seconds,
            output,
            started,
        )
    program, *arguments = shell
    return await _run(program, [*arguments, command], folder, timeout_seconds, output, started)


async def run(
    program: str,
    arguments: list[str],
    folder: str,
    timeout_seconds: float | None,
    output: OutputCallback,
) -> ProcessResult:
    """Run a program with its arguments, without a shell."""
    return await _run(program, arguments, folder, timeout_seconds, output)


async def _run(
    program: str,
    arguments: list[str],
    folder: str,
    timeout_seconds: float | None,
    output: OutputCallback,
    started: StartedCallback | None = None,
) -> ProcessResult:
    windows = sys.platform == "win32"
    # Held until the callback has grouped it, so nothing it starts can be missed.
    held = started is not None
    wait = _HELD if held and not windows else ()
    try:
        process = await asyncio.create_subprocess_exec(
            *wait,
            program,
            *arguments,
            cwd=folder,
            stdin=asyncio.subprocess.PIPE if wait else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_command_environment(),
            start_new_session=not windows,
            creationflags=_WINDOWS_CREATION_FLAGS | (_WINDOWS_SUSPENDED if windows and held else 0),
        )
    except OSError as error:
        raise OSError(f"{program} could not be started on this computer: {error}") from error

    if started is not None:
        try:
            started(process.pid)
        except OSError:
            await _kill_tree(process)
            # It never ran, so nothing else holds its pipes and they close with it.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(process.communicate(), timeout=5)
            raise
    if process.stdin is not None:
        process.stdin.write(b"go\n")
        process.stdin.close()

    gate = asyncio.Lock()

    async def pump(stream: asyncio.StreamReader, name: str) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while True:
            chunk = await stream.read(_CHUNK_BYTES)
            if not chunk:
                break
            text = decoder.decode(chunk)
            if text:
                async with gate:
                    await output(name, text)
        tail = decoder.decode(b"", final=True)
        if tail:
            async with gate:
                await output(name, tail)

    if process.stdout is None or process.stderr is None:
        await _kill_tree(process)
        raise OSError(f"{program} could not be started on this computer.")
    pumps = [
        asyncio.create_task(pump(process.stdout, "stdout")),
        asyncio.create_task(pump(process.stderr, "stderr")),
    ]

    async def finish() -> None:
        await process.wait()
        await asyncio.gather(*pumps)

    timed_out = False
    try:
        if timeout_seconds is None:
            await finish()
        else:
            async with asyncio.timeout(timeout_seconds):
                await finish()
    except TimeoutError:
        timed_out = True
        await _kill_tree(process)
        await _settle(process, pumps)
        return ProcessResult(exit_code=None, timed_out=True)
    except asyncio.CancelledError:
        await _kill_tree(process)
        await _settle(process, pumps)
        raise
    except BaseException:
        await _kill_tree(process)
        await _settle(process, pumps)
        raise
    finally:
        if not timed_out:
            for task in pumps:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)

    return ProcessResult(exit_code=process.returncode, timed_out=False)


async def _settle(process: asyncio.subprocess.Process, pumps: list[asyncio.Task[None]]) -> None:
    for task in pumps:
        if not task.done():
            task.cancel()
    with contextlib.suppress(TimeoutError, ProcessLookupError):
        await asyncio.wait_for(process.wait(), timeout=5)
    await asyncio.gather(*pumps, return_exceptions=True)


async def _kill_tree(process: asyncio.subprocess.Process) -> None:
    if sys.platform == "win32":
        taskkill = os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe"
        )
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            await asyncio.to_thread(
                subprocess.run,
                [taskkill, "/F", "/T", "/PID", str(process.pid)],
                check=False,
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=_TASKKILL_SECONDS,
            )
        with contextlib.suppress(ProcessLookupError, OSError):
            if process.returncode is None:
                process.kill()
        return
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        # start_new_session makes the child the group leader. Its descendants can
        # still own the pipes after that leader has exited and getpgid would fail.
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError, OSError):
        if process.returncode is None:
            process.kill()
