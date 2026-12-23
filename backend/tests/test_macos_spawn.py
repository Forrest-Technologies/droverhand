"""How macOS starts the screen driver and the commands of a computer that shares its screen.

Only programs of macOS run here. No screen, keyboard or permission is used.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from drover.connector_cli.local_process import POSIX_SHELL, run_command, screen_shell
from drover.desktop_screen import macos_spawn
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.driver_store import DriverStore
from drover.desktop_screen.errors import ScreenStartError
from drover.desktop_screen.macos_spawn import NotPinnedError, launch_requirement, start_checked
from drover.desktop_screen.sentences import DRIVER_WRONG_FILE_SENTENCE, MACOS_TOO_OLD_SENTENCE

only_macos = pytest.mark.skipif(sys.platform != "darwin", reason="macOS starts these programs")
OTHER = "0" * 40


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
            "/bin/sh",
            # The last command keeps it there for the look at its running code.
            ["-c", f"echo $ONLY $HOME; test -e /dev/fd/{left} || echo closed; read line"],
            {"ONLY": "this"},
            _code_hashes("/bin/sh"),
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

    assert not mark.exists()


@only_macos
@pytest.mark.parametrize("known", [True, False])
async def test_macos_itself_ends_another_program_before_its_first_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, known: bool
) -> None:
    """Without the later look at the running code, which another program could come before."""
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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from drover.desktop_screen import platform_host

    pin = DriverPin.read()
    source = platform_host._source("macos", pin, DriverStore(pin, "macos", tmp_path))
    send = macos_spawn._Foundation.send

    def old(self: Any, target: Any, message: str, *arguments: Any, result: Any = None) -> Any:
        assert message != "launchAndReturnError:"
        if message == "respondsToSelector:":
            return False
        kind = {} if message in ("init", "alloc") else {"result": result}
        return send(self, target, message, *arguments, **kind)

    async def ready(_store: DriverStore) -> str:
        return "/bin/cat"

    monkeypatch.setattr(DriverStore, "ready", ready)
    monkeypatch.setattr(macos_spawn._Foundation, "send", old)

    with pytest.raises(ScreenStartError, match=re.escape(MACOS_TOO_OLD_SENTENCE)):
        await source.start(lambda: None)


@only_macos
async def test_a_checked_program_can_be_ended() -> None:
    process, _, writer = await start_checked("/bin/sleep", ["600"], {}, _code_hashes("/bin/sleep"))

    process.kill()

    assert await asyncio.wait_for(process.wait(), 5) == -9
    writer.close()


@only_macos
async def test_a_driver_that_was_replaced_after_its_check_is_not_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from drover.desktop_screen import platform_host

    pin = DriverPin.read()
    source = platform_host._source("macos", pin, DriverStore(pin, "macos", tmp_path))

    async def checked(_store: DriverStore) -> str:
        # Stands for a file that another program put there after the store looked at it.
        return "/bin/cat"

    monkeypatch.setattr(DriverStore, "ready", checked)

    with pytest.raises(ScreenStartError, match=re.escape(DRIVER_WRONG_FILE_SENTENCE)):
        await source.start(lambda: None)


@only_macos
async def test_a_command_beside_a_shared_screen_answers_for_itself(tmp_path: Path) -> None:
    said: list[str] = []

    async def output(_name: str, text: str) -> None:
        said.append(text)

    responsible = ctypes.CDLL(None).responsibility_get_pid_responsible_for_pid
    mark = tmp_path / "pid"
    command = f"echo $$ > {mark}; echo said; read line < {tmp_path / 'wait'}; exit 7"
    os.mkfifo(tmp_path / "wait")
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
        await asyncio.to_thread((tmp_path / "wait").write_text, "go\n")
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
