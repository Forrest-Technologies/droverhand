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
import struct
import sys
import threading
import weakref
from collections.abc import Callable, Iterator, Mapping, Sequence
from io import FileIO
from typing import Any, Final

_FRAMEWORKS: Final = "/System/Library/Frameworks/{0}.framework/{0}"
_CODE_HASH = re.compile(r"[0-9a-f]{40}")
_UTF8: Final = 0x08000100

# <spawn.h>
_SET_SIGNAL_DEFAULTS: Final = 0x0004
_REPLACE_THIS_PROCESS: Final = 0x0040

# <Foundation/NSTask.h>
_ENDED_BY_SIGNAL: Final = 2

# <mach/task_info.h>
_AUDIT_TOKEN: Final = 15
_AuditToken = ctypes.c_uint32 * 8

# <sys/proc_info.h>, struct proc_bsdinfo
_PROCESS_INFO: Final = 3
_PROCESS_INFO_SIZE: Final = 136
_PARENT_AT: Final = 16
_START_AT: Final = 120

_NOT_STARTED: Final = 126
# How long a program that was ended can take before nobody waits for it any more.
_END_SECONDS: Final = 5


class NotPinnedError(Exception):
    """macOS did not start the pinned program, or did not say so. Whatever started was ended.

    With System Integrity Protection a program with another code hash never ran. See
    ``start_checked``.
    """


class TooOldError(Exception):
    """This macOS cannot hold a program to its code hash before the program runs."""


def separated_shell() -> tuple[str, ...]:
    """What runs a bot's command without the permissions that a person gave to this app."""
    return (sys.executable, "-I", "-S", "-B", __file__, "/bin/sh", "-c")


class CheckedProcess:
    """A started program, with the parts of an asyncio process that the driver's client uses."""

    def __init__(
        self, foundation: _Foundation, task: ctypes.c_void_p, ended: asyncio.Future[int]
    ) -> None:
        self._foundation = foundation
        self._task = task
        # The thread below holds this object, so the task outlives everything that asks about it.
        release: Any = weakref.finalize(self, foundation.send, task, "release", result=None)
        # At the exit of Python the thread can still be waiting for the task.
        release.atexit = False
        self.pid = int(foundation.send(task, "processIdentifier", result=ctypes.c_int))
        # Foundation can have collected a program that ended at once, and its id can then belong to
        # any other program. So only a child of this process counts.
        origin = _origin(self.pid)
        parent, started = origin or (0, None)
        self._started = started if parent == os.getpid() else None
        if origin is None and self._is_held():
            # Nothing would tell this program apart later, so it must not go on.
            self._send_kill()
        self.returncode: int | None = None
        self._ended = ended
        loop = ended.get_loop()

        def wait() -> None:
            with foundation.pool():
                foundation.send(task, "waitUntilExit", result=None)
                code = int(foundation.send(task, "terminationStatus", result=ctypes.c_int))
                reason = foundation.send(task, "terminationReason", result=ctypes.c_long)
            # Without a loop nobody waits any more.
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(self._end, -code if reason == _ENDED_BY_SIGNAL else code)

        try:
            threading.Thread(target=wait, name="screen-driver", daemon=True).start()
        except BaseException:
            self.kill()
            raise

    def kill(self) -> None:
        if self._runs():
            self._send_kill()

    def identity(self) -> Any | None:
        """What macOS calls this process with its current program.

        None if it ended, or if nothing showed at the start that this is the started program.
        """
        identity = _audit_token(self.pid)
        return identity if self._started and self._runs() else None

    def _send_kill(self) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.kill(self.pid, signal.SIGKILL)

    def _is_held(self) -> bool:
        """Whether Foundation has not collected the process yet, so nothing else has its id."""
        return bool(self._foundation.send(self._task, "isRunning", result=ctypes.c_bool))

    def _runs(self) -> bool:
        """Whether the process id still belongs to this process.

        Foundation collects an ended program on a thread of its own, so the id can belong to
        another program before this class hears of the end, or even before it first looked. So
        Foundation must still hold the process, and the time of the start must be the same. That
        time does not change when the process replaces its program.
        """
        if not self._is_held():
            return False
        now = _origin(self.pid)
        return now is None or now[1] == self._started

    async def wait(self) -> int:
        return await asyncio.shield(self._ended)

    def _end(self, code: int) -> None:
        self.returncode = code
        if not self._ended.done():
            self._ended.set_result(code)


async def start_checked(
    program: str,
    arguments: Sequence[str],
    environment: Mapping[str, str],
    code_hashes: Sequence[str],
) -> tuple[CheckedProcess, asyncio.StreamReader, asyncio.StreamWriter]:
    """Starts a program that must have one of these code hashes.

    A look at the file is not enough, because another program can replace it before macOS loads
    it. So macOS gets the hashes together with the start, and ends any other program before its
    first instruction. From there macOS checks each page of the program against the same hash.
    Afterwards the running code is read once more, so a mistake in the hand-over is not missed.

    macOS can skip the first check when a person has turned System Integrity Protection off. Then
    only the second one ends another program, which can have run for a moment.
    """
    if not code_hashes or not all(_CODE_HASH.fullmatch(item) for item in code_hashes):
        raise NotPinnedError
    foundation = _Foundation()
    if not foundation.holds_programs():
        raise TooOldError
    loop = asyncio.get_running_loop()
    # Made first, because nothing may fail between the start and the object that can end it.
    ended: asyncio.Future[int] = loop.create_future()
    with contextlib.ExitStack() as held:
        commands, commanding = _pipe(held)
        answering, answers = _pipe(held)
        with commands, answers:
            files = commands.fileno(), answers.fileno()
            task = foundation.start(program, arguments, environment, code_hashes, files)
        process = CheckedProcess(foundation, task, ended)
        held.callback(process.kill)
        if not await asyncio.to_thread(_has_code_hash, process.identity(), code_hashes):
            process.kill()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(process.wait(), _END_SECONDS)
            raise NotPinnedError
        reader = asyncio.StreamReader()
        reading, _ = await loop.connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(reader), answering
        )
        # Closing the file alone would leave its number with the loop, and the next driver, which
        # can get the same number, would never be heard.
        held.callback(reading.close)
        transport, protocol = await loop.connect_write_pipe(
            lambda: asyncio.StreamReaderProtocol(asyncio.StreamReader()), commanding
        )
        held.callback(transport.abort)
        writer = asyncio.StreamWriter(transport, protocol, None, loop)
        # From here on the caller holds the driver.
        held.pop_all()
    return process, reader, writer


def _pipe(held: contextlib.ExitStack[bool | None]) -> tuple[FileIO, FileIO]:
    """The reading and the writing end of a new pipe, which ``held`` closes."""
    reading, writing = os.pipe()
    return held.enter_context(FileIO(reading, "r")), held.enter_context(FileIO(writing, "w"))


def can_start_checked() -> bool:
    """Whether this macOS is new enough for ``start_checked``."""
    return _Foundation().holds_programs()


class _Foundation:
    """The few calls of Foundation that start a program."""

    def __init__(self) -> None:
        ctypes.CDLL(_FRAMEWORKS.format("Foundation"))
        self._runtime: Any = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        for name in ("objc_getClass", "sel_registerName", "objc_autoreleasePoolPush"):
            getattr(self._runtime, name).restype = ctypes.c_void_p
        self._runtime.objc_autoreleasePoolPop.argtypes = [ctypes.c_void_p]

    @contextlib.contextmanager
    def pool(self) -> Iterator[None]:
        """Frees what Foundation makes in between."""
        pool = self._runtime.objc_autoreleasePoolPush()
        try:
            yield
        finally:
            self._runtime.objc_autoreleasePoolPop(pool)

    def send(
        self, target: Any, message: str, *arguments: Any, result: Any = ctypes.c_void_p
    ) -> Any:
        """Sends one message. Each argument is a ctypes value, which gives the call its types."""
        types = [type(argument) for argument in arguments]
        call = ctypes.CFUNCTYPE(result, ctypes.c_void_p, ctypes.c_void_p, *types)(
            ("objc_msgSend", self._runtime)
        )
        answer = call(target, self._runtime.sel_registerName(message.encode()), *arguments)
        return ctypes.c_void_p(answer) if result is ctypes.c_void_p else answer

    def make(self, kind: str, message: str, *arguments: Any) -> ctypes.c_void_p:
        made: ctypes.c_void_p = self.send(
            self._runtime.objc_getClass(kind.encode()), message, *arguments
        )
        if not made:
            raise OSError("macOS could not prepare the screen driver.")
        return made

    def text(self, value: str) -> ctypes.c_void_p:
        return self.make("NSString", "stringWithUTF8String:", ctypes.c_char_p(os.fsencode(value)))

    def texts(self, values: Sequence[str]) -> Any:
        return (ctypes.c_void_p * len(values))(*(self.text(value).value for value in values))

    def holds_programs(self) -> bool:
        """Whether NSTask takes a requirement for the program, which it does since macOS 14.4."""
        return bool(
            self.send(
                self._runtime.objc_getClass(b"NSTask"),
                "instancesRespondToSelector:",
                ctypes.c_void_p(self._runtime.sel_registerName(b"setLaunchRequirementData:")),
                result=ctypes.c_bool,
            )
        )

    def start(
        self,
        program: str,
        arguments: Sequence[str],
        environment: Mapping[str, str],
        code_hashes: Sequence[str],
        files: tuple[int, int],
    ) -> ctypes.c_void_p:
        """The started NSTask, which the caller releases. ``files`` are its input and output."""
        with self.pool():
            task = self.send(self.make("NSTask", "alloc"), "init")
            try:
                rule = launch_requirement(code_hashes)
                count = ctypes.c_size_t
                url = self.make("NSURL", "fileURLWithPath:", self.text(program))
                for name, value in (
                    ("setExecutableURL:", url),
                    (
                        "setArguments:",
                        self.make(
                            "NSArray",
                            "arrayWithObjects:count:",
                            self.texts(arguments),
                            count(len(arguments)),
                        ),
                    ),
                    (
                        "setEnvironment:",
                        self.make(
                            "NSDictionary",
                            "dictionaryWithObjects:forKeys:count:",
                            self.texts(list(environment.values())),
                            self.texts(list(environment)),
                            count(len(environment)),
                        ),
                    ),
                    (
                        "setLaunchRequirementData:",
                        self.make(
                            "NSData",
                            "dataWithBytes:length:",
                            ctypes.c_char_p(rule),
                            count(len(rule)),
                        ),
                    ),
                    ("setStandardInput:", self._file(files[0])),
                    ("setStandardOutput:", self._file(files[1])),
                    ("setStandardError:", self.make("NSFileHandle", "fileHandleWithNullDevice")),
                ):
                    self.send(task, name, value, result=None)
                if not self.send(
                    task, "launchAndReturnError:", ctypes.c_void_p(), result=ctypes.c_bool
                ):
                    raise OSError("macOS could not start the screen driver.")
            except BaseException:
                self.send(task, "release", result=None)
                raise
            return ctypes.c_void_p(task.value)

    def _file(self, number: int) -> ctypes.c_void_p:
        """A file of this process that Foundation passes on and does not close."""
        handle = self.send(
            self.make("NSFileHandle", "alloc"), "initWithFileDescriptor:", ctypes.c_int(number)
        )
        return ctypes.c_void_p(self.send(handle, "autorelease").value)


def launch_requirement(code_hashes: Sequence[str]) -> bytes:
    """What macOS demands of the program, as LightweightCodeRequirements writes it.

    Only Swift can call that framework. This is its ``CodeDirectoryHash.in([...])``.
    """

    def item(tag: int, content: bytes) -> bytes:
        size = len(content)
        # The second form ends at 255, which is enough for eight hashes. bytes() refuses more.
        length = bytes([size]) if size < 0x80 else bytes([0x81, size])
        return bytes([tag]) + length + content

    def number(value: int) -> bytes:
        return item(0x02, bytes([value]))

    def entry(name: str, value: bytes) -> bytes:
        return item(0x30, item(0x0C, name.encode("ascii")) + value)

    def entries(*content: bytes) -> bytes:
        return item(0xB0, b"".join(content))

    hashes = item(0x30, b"".join(item(0x04, bytes.fromhex(text)) for text in code_hashes))
    return item(
        0x70,
        number(1)
        + entries(
            entry("ccat", number(0)),
            entry("comp", number(1)),
            entry("reqs", entries(entry("cdhash", entries(entry("$in", hashes))))),
            entry("vers", number(1)),
        ),
    )


def _replace_this_process(command: Sequence[str]) -> int:
    """posix_spawn that becomes the command, which then answers to macOS for itself."""
    library: Any = ctypes.CDLL(None, use_errno=True)
    attributes = ctypes.c_void_p()

    def check(error: int) -> None:
        if error:
            raise OSError(error, os.strerror(error))

    check(library.posix_spawnattr_init(ctypes.byref(attributes)))
    flags = ctypes.c_short(_REPLACE_THIS_PROCESS | _SET_SIGNAL_DEFAULTS)
    check(library.posix_spawnattr_setflags(ctypes.byref(attributes), flags))
    # Python ignores these two, and a new program would inherit that.
    defaults = ctypes.c_uint32(sum(1 << (item - 1) for item in (signal.SIGPIPE, signal.SIGXFSZ)))
    check(library.posix_spawnattr_setsigdefault(ctypes.byref(attributes), ctypes.byref(defaults)))
    # Apple does not document it. Chromium, Firefox and LLDB use it in the same way.
    check(library.responsibility_spawnattrs_setdisclaim(ctypes.byref(attributes), 1))
    return int(
        library.posix_spawn(
            None,
            os.fsencode(command[0]),
            None,
            ctypes.byref(attributes),
            _strings(command),
            _strings([f"{name}={value}" for name, value in os.environ.items()]),
        )
    )


def _strings(values: Sequence[str]) -> Any:
    return (ctypes.c_char_p * (len(values) + 1))(*map(os.fsencode, values), None)


def _origin(pid: int) -> tuple[int, tuple[int, int]] | None:
    """The parent of a running process and the time of its start, in seconds and microseconds."""
    library: Any = ctypes.CDLL(None)
    found = ctypes.create_string_buffer(_PROCESS_INFO_SIZE)
    size = library.proc_pidinfo(pid, _PROCESS_INFO, ctypes.c_uint64(0), found, len(found))
    if size != len(found):
        return None
    seconds, microseconds = struct.unpack_from("=QQ", found, _START_AT)
    return struct.unpack_from("=I", found, _PARENT_AT)[0], (seconds, microseconds)


def _audit_token(pid: int) -> Any | None:
    """What macOS calls this process and its current program, and no later one with the same id."""
    library: Any = ctypes.CDLL(None)
    own = ctypes.c_uint32.in_dll(library, "mach_task_self_")
    task = ctypes.c_uint32()
    if library.task_name_for_pid(own, pid, ctypes.byref(task)):
        return None
    identity = _AuditToken()
    size = ctypes.c_uint32(len(identity))
    error = library.task_info(task, _AUDIT_TOKEN, identity, ctypes.byref(size))
    library.mach_port_deallocate(own, task)
    return None if error else identity


def _has_code_hash(identity: Any | None, code_hashes: Sequence[str]) -> bool:
    """Whether macOS runs this process from intact code with one of these hashes."""
    if identity is None:
        return False
    core: Any = ctypes.CDLL(_FRAMEWORKS.format("CoreFoundation"))
    security: Any = ctypes.CDLL(_FRAMEWORKS.format("Security"))
    pointer = ctypes.c_void_p
    for function, result, arguments in (
        (core.CFStringCreateWithCString, pointer, [pointer, ctypes.c_char_p, ctypes.c_uint32]),
        (core.CFDataCreate, pointer, [pointer, ctypes.c_char_p, ctypes.c_long]),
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
        token = made(core.CFDataCreate(None, bytes(identity), ctypes.sizeof(identity)))
        asked = made(
            core.CFDictionaryCreate(
                None,
                ctypes.byref(ctypes.c_void_p.in_dll(security, "kSecGuestAttributeAudit")),
                ctypes.byref(token),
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
        reason: object = os.strerror(_replace_this_process(command))
    except (OSError, AttributeError) as error:
        reason = error
    # Without the separation the command does not run.
    print(f"DroverHand could not start this command: {reason}", file=sys.stderr)
    return _NOT_STARTED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
