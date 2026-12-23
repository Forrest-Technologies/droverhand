"""Starts programs on macOS in the two ways that asyncio cannot.

macOS charges a program's use of the screen and the keyboard to the app that started it. So the
screen driver, which uses both as DroverHand, may only be the pinned program, and a command that a
bot runs must not count as DroverHand at all.

This file is also a program, see ``separated_shell``. It then runs without the rest of Drover, so
it imports only the standard library.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import os
import re
import signal
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

_FRAMEWORKS: Final = "/System/Library/Frameworks/{0}.framework/{0}"
_CODE_HASH = re.compile(r"[0-9a-f]{40}")
_UTF8: Final = 0x08000100
_SINT32: Final = 3

# <spawn.h>
_SET_SIGNAL_DEFAULTS: Final = 0x0004
_REPLACE_THIS_PROCESS: Final = 0x0040
_START_SUSPENDED: Final = 0x0080
_CLOSE_OTHER_FILES: Final = 0x4000

_NOT_STARTED: Final = 126


class NotPinnedError(Exception):
    """The program that macOS loaded is not the pinned one. It never ran."""


def separated_shell() -> tuple[str, ...]:
    """What runs a bot's command without the permissions that a person gave to this app."""
    return (sys.executable, "-I", "-S", "-B", __file__, "/bin/sh", "-c")


class CheckedProcess:
    """A started program, with the parts of an asyncio process that the driver's client uses."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.returncode: int | None = None
        loop = asyncio.get_running_loop()
        self._ended: asyncio.Future[int] = loop.create_future()

        def wait() -> None:
            # Leaves the process id taken, so kill never reaches a stranger that got it next.
            with contextlib.suppress(ChildProcessError):
                os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)
            try:
                loop.call_soon_threadsafe(self._reap)
            except RuntimeError:
                self._collect()

        threading.Thread(target=wait, name="screen-driver", daemon=True).start()

    def kill(self) -> None:
        if self.returncode is None:
            os.kill(self.pid, signal.SIGKILL)

    async def wait(self) -> int:
        return await asyncio.shield(self._ended)

    def _collect(self) -> int:
        try:
            _, status = os.waitpid(self.pid, 0)
        except ChildProcessError:
            return _NOT_STARTED
        return os.waitstatus_to_exitcode(status)

    def _reap(self) -> None:
        self.returncode = self._collect()
        if not self._ended.done():
            self._ended.set_result(self.returncode)


async def start_checked(
    program: str,
    arguments: Sequence[str],
    environment: Mapping[str, str],
    code_hashes: Sequence[str],
) -> tuple[CheckedProcess, asyncio.StreamReader, asyncio.StreamWriter]:
    """Starts a program that must have one of these code hashes.

    A look at the file is not enough, because another program can replace it before macOS loads
    it. So macOS loads it first and holds it. Then macOS itself says what it holds, and only the
    pinned program goes on. From there macOS checks each page of it against the same hash.
    """
    commands, to_driver = os.pipe()
    from_driver, answers = os.pipe()
    try:
        pid = _spawn(
            [program, *arguments],
            environment,
            flags=_START_SUSPENDED | _CLOSE_OTHER_FILES | _SET_SIGNAL_DEFAULTS,
            files=(commands, answers),
        )
    except BaseException:
        os.close(to_driver)
        os.close(from_driver)
        raise
    finally:
        os.close(commands)
        os.close(answers)
    try:
        pinned = await asyncio.to_thread(_has_code_hash, pid, code_hashes)
    except BaseException:
        pinned = False
        raise
    finally:
        os.kill(pid, signal.SIGCONT if pinned else signal.SIGKILL)
        process = CheckedProcess(pid)
        if not pinned:
            os.close(to_driver)
            os.close(from_driver)
    if not pinned:
        await process.wait()
        raise NotPinnedError
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    answering = os.fdopen(from_driver, "rb", 0)
    commanding = os.fdopen(to_driver, "wb", 0)
    try:
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), answering)
        transport, protocol = await loop.connect_write_pipe(
            lambda: asyncio.StreamReaderProtocol(asyncio.StreamReader()), commanding
        )
    except BaseException:
        # Nobody would hold the driver then.
        process.kill()
        answering.close()
        commanding.close()
        raise
    return process, reader, asyncio.StreamWriter(transport, protocol, None, loop)


def _spawn(
    command: Sequence[str],
    environment: Mapping[str, str],
    *,
    flags: int,
    files: tuple[int, int] | None = None,
    disclaim: bool = False,
) -> int:
    """posix_spawn with the options that Python does not pass on. ``files`` are its pipes."""
    library: Any = ctypes.CDLL(None, use_errno=True)
    attributes, actions, pid = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_int()

    def check(error: int) -> None:
        if error:
            raise OSError(error, os.strerror(error))

    check(library.posix_spawnattr_init(ctypes.byref(attributes)))
    check(library.posix_spawn_file_actions_init(ctypes.byref(actions)))
    try:
        check(library.posix_spawnattr_setflags(ctypes.byref(attributes), ctypes.c_short(flags)))
        # Python ignores these two, and a new program would inherit that.
        defaults = ctypes.c_uint32(
            sum(1 << (item - 1) for item in (signal.SIGPIPE, signal.SIGXFSZ))
        )
        check(
            library.posix_spawnattr_setsigdefault(ctypes.byref(attributes), ctypes.byref(defaults))
        )
        if disclaim:
            # Apple does not document it. Chromium, Firefox and LLDB use it in the same way.
            separate = library.responsibility_spawnattrs_setdisclaim
            check(separate(ctypes.byref(attributes), 1))
        if files is not None:
            for source, target in zip(files, (0, 1), strict=True):
                check(
                    library.posix_spawn_file_actions_adddup2(ctypes.byref(actions), source, target)
                )
            check(
                library.posix_spawn_file_actions_addopen(
                    ctypes.byref(actions), 2, os.fsencode(os.devnull), os.O_WRONLY, 0
                )
            )
        values = [f"{name}={value}" for name, value in environment.items()]
        check(
            library.posix_spawn(
                ctypes.byref(pid),
                os.fsencode(command[0]),
                ctypes.byref(actions) if files is not None else None,
                ctypes.byref(attributes),
                _strings(command),
                _strings(values),
            )
        )
    finally:
        library.posix_spawn_file_actions_destroy(ctypes.byref(actions))
        library.posix_spawnattr_destroy(ctypes.byref(attributes))
    return pid.value


def _strings(values: Sequence[str]) -> Any:
    return (ctypes.c_char_p * (len(values) + 1))(*map(os.fsencode, values), None)


def _has_code_hash(pid: int, code_hashes: Sequence[str]) -> bool:
    """Whether macOS runs this process from intact code with one of these hashes."""
    if not code_hashes or not all(_CODE_HASH.fullmatch(item) for item in code_hashes):
        return False
    core: Any = ctypes.CDLL(_FRAMEWORKS.format("CoreFoundation"))
    security: Any = ctypes.CDLL(_FRAMEWORKS.format("Security"))
    pointer = ctypes.c_void_p
    for function, result, arguments in (
        (core.CFStringCreateWithCString, pointer, [pointer, ctypes.c_char_p, ctypes.c_uint32]),
        (core.CFNumberCreate, pointer, [pointer, ctypes.c_long, pointer]),
        (
            core.CFDictionaryCreate,
            pointer,
            [pointer, pointer, pointer, ctypes.c_long, pointer, pointer],
        ),
        (core.CFRelease, None, [pointer]),
        (
            security.SecCodeCopyGuestWithAttributes,
            ctypes.c_int32,
            [pointer, pointer, ctypes.c_uint32, pointer],
        ),
        (
            security.SecRequirementCreateWithString,
            ctypes.c_int32,
            [pointer, ctypes.c_uint32, pointer],
        ),
        (security.SecCodeCheckValidity, ctypes.c_int32, [pointer, ctypes.c_uint32, pointer]),
    ):
        function.restype, function.argtypes = result, arguments
    held: list[ctypes.c_void_p] = []

    def made(value: int | None) -> ctypes.c_void_p:
        if not value:
            raise OSError("macOS could not check the screen driver.")
        held.append(ctypes.c_void_p(value))
        return held[-1]

    def copied(call: Callable[[Any], int]) -> ctypes.c_void_p | None:
        found = ctypes.c_void_p()
        return None if call(ctypes.byref(found)) or not found.value else made(found.value)

    try:
        number = made(core.CFNumberCreate(None, _SINT32, ctypes.byref(ctypes.c_int32(pid))))
        asked = made(
            core.CFDictionaryCreate(
                None,
                ctypes.byref(ctypes.c_void_p.in_dll(security, "kSecGuestAttributePid")),
                ctypes.byref(number),
                1,
                ctypes.addressof(ctypes.c_byte.in_dll(core, "kCFTypeDictionaryKeyCallBacks")),
                ctypes.addressof(ctypes.c_byte.in_dll(core, "kCFTypeDictionaryValueCallBacks")),
            )
        )
        code = copied(lambda out: int(security.SecCodeCopyGuestWithAttributes(None, asked, 0, out)))
        text = " or ".join(f'cdhash H"{item}"' for item in code_hashes)
        rule = made(core.CFStringCreateWithCString(None, text.encode("ascii"), _UTF8))
        pinned = copied(lambda out: int(security.SecRequirementCreateWithString(rule, 0, out)))
        return (
            code is not None
            and pinned is not None
            and security.SecCodeCheckValidity(code, 0, pinned) == 0
        )
    finally:
        for item in reversed(held):
            core.CFRelease(item)


def main(command: Sequence[str]) -> int:
    """Becomes the command, which then answers for itself. The process id stays the same."""
    try:
        _spawn(
            command,
            os.environ,
            flags=_REPLACE_THIS_PROCESS | _SET_SIGNAL_DEFAULTS,
            disclaim=True,
        )
    except (OSError, AttributeError) as error:
        # Without the separation the command does not run.
        print(f"DroverHand could not start this command: {error}", file=sys.stderr)
    return _NOT_STARTED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
