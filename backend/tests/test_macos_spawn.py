"""How macOS starts the screen driver and the commands of a computer that shares its screen.

Only programs of macOS run here. No screen, keyboard or permission is used.
"""

from __future__ import annotations

import asyncio
import ctypes
import errno
import itertools
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from drover.connector_cli.local_process import POSIX_SHELL, run_command, screen_shell
from drover.desktop_screen import macos_spawn, platform_host, posix_host
from drover.desktop_screen.checks import ScreenCheck, ScreenCheckKind, ScreenFinding
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.driver_source import DriverScreenSource, NoStopKey
from drover.desktop_screen.driver_store import DriverStore
from drover.desktop_screen.errors import ScreenStartError
from drover.desktop_screen.macos_spawn import (
    CheckedProcess,
    NotPinnedError,
    launch_requirement,
    start_checked,
)
from drover.desktop_screen.sentences import DRIVER_NOT_CONFIRMED_SENTENCE, MACOS_TOO_OLD_SENTENCE

only_macos = pytest.mark.skipif(sys.platform != "darwin", reason="macOS starts these programs")
OTHER = "0" * 40


@pytest.fixture
def mac_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[DriverScreenSource]:
    """The screen of a Mac, which listens to no key of the computer that runs the tests."""
    monkeypatch.setattr(posix_host, "stop_key", lambda **_arguments: NoStopKey())
    pin = DriverPin.read()
    source = platform_host._source("macos", pin, DriverStore(pin, "macos", tmp_path))
    yield source
    source.dispose()


def _macos_can_skip_the_first_check() -> bool:
    """GitHub's hosted Macs have System Integrity Protection off, and macOS ignores the requirement
    of a start there. Every other answer, also an unknown one, must show the full protection.
    """
    shown = subprocess.run(
        ["/usr/bin/csrutil", "status"], capture_output=True, text=True, check=False
    ).stdout
    return shown.splitlines()[:1] == ["System Integrity Protection status: disabled."]


def _code_hashes(program: str) -> list[str]:
    shown = [
        subprocess.run(  # noqa: S603 - fixed system tool and a fixed system program
            ["/usr/bin/codesign", "-dvvv", "--arch", arch, program],
            capture_output=True,
            text=True,
            check=False,
        ).stderr
        for arch in ("arm64e", "arm64", "x86_64")
    ]
    found = [line[7:] for text in shown for line in text.splitlines() if line[:7] == "CDHash="]
    assert found
    return found


@only_macos
async def test_the_pinned_program_runs_with_its_pipes_and_nothing_else() -> None:
    process, reader, writer = await start_checked(
        "/bin/cat", ["-u"], {"ONLY": "this"}, [OTHER, *_code_hashes("/bin/cat")]
    )
    writer.write(b"hello\n")
    await writer.drain()
    assert await asyncio.wait_for(reader.readline(), 5) == b"hello\n"
    writer.close()
    await asyncio.wait_for(writer.wait_closed(), 5)
    assert await asyncio.wait_for(reader.read(), 5) == b""
    assert await asyncio.wait_for(process.wait(), 5) == 0
    process.kill()

    left = os.open("/dev/null", os.O_RDONLY)
    os.set_inheritable(left, True)
    try:
        listed, reader, writer = await start_checked(
            # Not sh, which macOS replaces with bash after the start.
            "/bin/bash",
            # The last command keeps it there for the look at its running code.
            ["-c", f"echo $ONLY $HOME; test -e /dev/fd/{left} || echo closed; read line"],
            {"ONLY": "this"},
            _code_hashes("/bin/bash"),
        )
        writer.close()
        words = (await asyncio.wait_for(reader.read(), 5)).split()
        await listed.wait()
    finally:
        os.close(left)
    assert words == [b"this", b"closed"]


@only_macos
@pytest.mark.parametrize("hashes", [[], [OTHER], ['0" or anchor apple or cdhash H"0']])
async def test_a_program_with_another_code_hash_never_runs(
    tmp_path: Path, hashes: list[str]
) -> None:
    mark = tmp_path / "ran"

    with pytest.raises(NotPinnedError):
        await start_checked("/usr/bin/touch", [str(mark)], {}, hashes)

    # Without the protection of macOS, the second look can come after the first steps.
    assert not mark.exists() or (hashes == [OTHER] and _macos_can_skip_the_first_check())


@only_macos
@pytest.mark.parametrize("known", [True, False])
async def test_macos_itself_ends_another_program_before_its_first_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, known: bool
) -> None:
    """Without the later look at the running code, which another program could come before."""
    if not known and _macos_can_skip_the_first_check():
        pytest.skip("System Integrity Protection is off, so macOS may not check the start")
    monkeypatch.setattr(macos_spawn, "_has_code_hash", lambda *_arguments: True)
    mark = tmp_path / "ran"
    hashes = [OTHER, *(_code_hashes("/usr/bin/touch") if known else [])]

    process, _, writer = await start_checked("/usr/bin/touch", [str(mark)], {}, hashes)

    assert await asyncio.wait_for(process.wait(), 5) == (0 if known else -9)
    assert mark.exists() == known
    writer.close()


def test_the_launch_requirement_is_what_apples_framework_writes() -> None:
    """Swift: ``LaunchCodeRequirement.allOf { CodeDirectoryHash.in([first, second]) }``."""
    first, second = bytes(range(20)), b"\xbb" * 20

    assert launch_requirement([first.hex(), second.hex()]) == bytes.fromhex(
        "7071020101b06c30090c046363617402010030090c04636f6d7002010130490c0472657173b041303f0c0663"
        "6468617368b03530330c0324696e302c0414000102030405060708090a0b0c0d0e0f101112130414bbbbbbbb"
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb30090c0476657273020101"
    )


@only_macos
async def test_an_old_macos_is_named_and_starts_nothing(
    mac_source: DriverScreenSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    send = macos_spawn._Foundation.send

    def old(self: Any, target: Any, message: str, *arguments: Any, result: Any = None) -> Any:
        assert message != "launchAndReturnError:"
        if message == "instancesRespondToSelector:":
            return False
        return send(self, target, message, *arguments, result=result)

    async def ready(_store: DriverStore) -> str:
        return "/bin/cat"

    monkeypatch.setattr(DriverStore, "ready", ready)
    monkeypatch.setattr(macos_spawn._Foundation, "send", old)

    assert (await mac_source.check()).checks == (
        ScreenCheck(ScreenCheckKind.MAC_BUILD, ScreenFinding.SYSTEM_TOO_OLD),
    )
    with pytest.raises(ScreenStartError, match=re.escape(MACOS_TOO_OLD_SENTENCE)):
        await mac_source.start(lambda: None)


@only_macos
async def test_a_checked_program_can_be_ended() -> None:
    process, _, writer = await start_checked("/bin/sleep", ["600"], {}, _code_hashes("/bin/sleep"))

    process.kill()

    assert await asyncio.wait_for(process.wait(), 5) == -9
    writer.close()


@only_macos
async def test_a_program_that_replaced_itself_can_be_ended() -> None:
    process, _, writer = await start_checked(
        "/bin/bash", ["-c", "read line; exec /bin/sleep 600"], {}, _code_hashes("/bin/bash")
    )
    first = bytes(process.identity() or b"")
    writer.write(b"go\n")
    async with asyncio.timeout(5):
        while bytes(process.identity() or b"") == first:  # noqa: ASYNC110 - another process
            await asyncio.sleep(0.01)

    process.kill()

    assert await asyncio.wait_for(process.wait(), 5) == -9
    writer.close()


@only_macos
@pytest.mark.parametrize("broken", ["_audit_token", "pipe", "Thread", "StreamWriter"])
async def test_a_start_that_fails_leaves_no_program_and_no_open_file(
    monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    hashes = _code_hashes("/bin/sleep")
    started: list[int] = []
    origin = macos_spawn._origin
    pipe = os.pipe
    pipes = iter([pipe])

    def noted(pid: int) -> Any:
        started.append(pid)
        return origin(pid)

    def fail(*_arguments: object, **_named: object) -> Any:
        raise OSError(errno.EMFILE, "Too many open files")

    monkeypatch.setattr(macos_spawn, "_origin", noted)
    await asyncio.to_thread(int)
    before = _open_files()
    with monkeypatch.context() as patched:
        match broken:
            case "_audit_token":
                patched.setattr(macos_spawn, broken, lambda _pid: None)
            case "pipe":
                patched.setattr(os, broken, lambda: next(pipes, fail)())
            case "Thread":
                patched.setattr(threading, broken, fail)
            case _:
                patched.setattr(asyncio, broken, fail)
        # It does not end by itself when its input closes.
        with pytest.raises(NotPinnedError if broken == "_audit_token" else OSError):
            await asyncio.wait_for(start_checked("/bin/sleep", ["600"], {}, hashes), 5)

    def left() -> bool:
        return any(map(_is_known, started)) or _open_files() != before

    assert bool(started) == (broken != "pipe")
    async with asyncio.timeout(5):
        while left():  # noqa: ASYNC110 - another process
            await asyncio.sleep(0.01)


def _open_files() -> set[str]:
    # The look itself opens the folder.
    return {name for name in os.listdir("/dev/fd") if os.path.exists(f"/dev/fd/{name}")}


@only_macos
@pytest.mark.parametrize("silent", [range(1), range(1, 9), range(9)])
async def test_a_program_that_macos_says_nothing_about_is_ended(
    monkeypatch: pytest.MonkeyPatch, silent: range
) -> None:
    """The first look, every later one, or none of them gets an answer."""
    origin = macos_spawn._origin
    looks = itertools.count()
    started: list[int] = []

    def noted(pid: int) -> Any:
        started.append(pid)
        return None if next(looks) in silent else origin(pid)

    monkeypatch.setattr(macos_spawn, "_origin", noted)
    monkeypatch.setattr(macos_spawn, "_has_code_hash", lambda *_arguments: False)

    with pytest.raises(NotPinnedError):
        await asyncio.wait_for(
            start_checked("/bin/sleep", ["600"], {}, _code_hashes("/bin/sleep")), 5
        )

    async with asyncio.timeout(5):
        while _is_known(started[0]):  # noqa: ASYNC110 - another process
            await asyncio.sleep(0.01)


@only_macos
@pytest.mark.parametrize("related", [False, True])
async def test_a_program_that_got_the_process_id_before_the_first_look_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, related: bool
) -> None:
    """The checked program ended at once. The next one can be another child of this process."""
    send = macos_spawn._Foundation.send
    other = await asyncio.create_subprocess_exec("/bin/sleep", "600")

    def reused(self: Any, target: Any, message: str, *arguments: Any, **named: Any) -> Any:
        if message != "processIdentifier":
            return send(self, target, message, *arguments, **named)
        # Only then its id is free.
        send(self, target, "waitUntilExit", result=None)
        return other.pid if related else os.getppid()

    ended: list[tuple[int, int]] = []
    try:
        with monkeypatch.context() as patched:
            patched.setattr(macos_spawn._Foundation, "send", reused)
            patched.setattr(os, "kill", lambda *arguments: ended.append(arguments))
            with pytest.raises(NotPinnedError):
                await start_checked("/usr/bin/true", [], {}, _code_hashes("/usr/bin/true"))
    finally:
        other.kill()
        await other.wait()

    assert not ended


@only_macos
async def test_a_late_end_does_not_reach_a_program_that_got_the_same_process_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process, _, writer = await start_checked("/bin/cat", [], {}, _code_hashes("/bin/cat"))
    other = await asyncio.create_subprocess_exec("/bin/sleep", "600")
    try:
        os.kill(process.pid, signal.SIGKILL)
        until = time.monotonic() + 5
        while _is_known(process.pid) and time.monotonic() < until:
            time.sleep(0.01)  # noqa: ASYNC251 - the loop must not hear of the end yet
        assert not _is_known(process.pid) and process.returncode is None

        # Foundation can collect the process a moment before it says so.
        monkeypatch.setattr(process, "_is_held", lambda: True)
        process.pid = other.pid
        process.kill()

        with pytest.raises(TimeoutError):
            await asyncio.wait_for(other.wait(), 0.3)
        assert await asyncio.wait_for(process.wait(), 5) == -9
    finally:
        other.kill()
        await other.wait()
        writer.close()


def _is_known(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@only_macos
@pytest.mark.parametrize("failing", ["connect_read_pipe", "connect_write_pipe"])
async def test_a_start_that_is_canceled_ends_its_program_and_leaves_the_next_one_alone(
    monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    loop = asyncio.get_running_loop()
    reached = asyncio.Event()
    started: list[CheckedProcess] = []
    begin = CheckedProcess.__init__

    def noted(self: CheckedProcess, *arguments: Any) -> None:
        begin(self, *arguments)
        started.append(self)

    async def hang(*_arguments: object) -> None:
        reached.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(CheckedProcess, "__init__", noted)
    hashes = _code_hashes("/bin/cat")
    with monkeypatch.context() as patched:
        patched.setattr(loop, failing, hang)
        first = asyncio.create_task(start_checked("/bin/cat", ["-u"], {}, hashes))
        await asyncio.wait_for(reached.wait(), 5)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
    assert await asyncio.wait_for(started[0].wait(), 5) == -9

    # It gets the same file numbers.
    process, reader, writer = await start_checked("/bin/cat", ["-u"], {}, hashes)
    writer.write(b"heard\n")
    assert await asyncio.wait_for(reader.readline(), 5) == b"heard\n"
    writer.close()
    assert await asyncio.wait_for(process.wait(), 5) == 0


@only_macos
async def test_a_driver_that_was_replaced_after_its_check_is_not_used(
    mac_source: DriverScreenSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def checked(_store: DriverStore) -> str:
        # Stands for a file that another program put there after the store looked at it.
        return "/bin/cat"

    monkeypatch.setattr(DriverStore, "ready", checked)

    with pytest.raises(ScreenStartError, match=re.escape(DRIVER_NOT_CONFIRMED_SENTENCE)):
        await mac_source.start(lambda: None)


@only_macos
async def test_a_command_beside_a_shared_screen_answers_for_itself(tmp_path: Path) -> None:
    said: list[str] = []

    async def output(_name: str, text: str) -> None:
        said.append(text)

    responsible = ctypes.CDLL(None).responsibility_get_pid_responsible_for_pid
    mark, go = tmp_path / "pid", tmp_path / "go"
    command = f"echo $$ > {mark}; echo said; until test -e {go}; do sleep 0.05; done; exit 7"
    running = asyncio.create_task(
        run_command(command, str(tmp_path), 20, output, shell=screen_shell())
    )
    async with asyncio.timeout(10):
        while not mark.exists() or not mark.read_text().strip():  # noqa: ASYNC110 - another process
            await asyncio.sleep(0.02)
    pid = int(mark.read_text())
    try:
        assert responsible(pid) == pid
        assert responsible(os.getpid()) != pid
    finally:
        go.touch()
    result = await asyncio.wait_for(running, 10)
    assert (result.exit_code, "".join(said)) == (7, "said\n")


def test_only_a_mac_needs_another_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert screen_shell() == POSIX_SHELL
    monkeypatch.setattr(sys, "platform", "darwin")
    assert screen_shell()[0] == sys.executable and screen_shell()[-2:] == POSIX_SHELL


def test_the_mac_pin_names_the_code_of_the_driver() -> None:
    artifacts = DriverPin.read().artifacts
    assert len(artifacts["macos"].code_hashes) == 2
    assert not any(item.code_hashes for name, item in artifacts.items() if name != "macos")
