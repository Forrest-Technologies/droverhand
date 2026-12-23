"""Shares this computer with DroverHand while the Windows app is open.

The app starts this program and talks to it over standard input and output, one JSON object on
each line. There is no network port. The pairing credential stays in this process. When the
app closes its end, for any reason, sharing stops and the program ends.
"""

import asyncio
import ctypes
import json
import os
import socket
import sys
import threading
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import BinaryIO

from drover.connector_cli.api import ConnectorApi
from drover.connector_cli.desktop import ConnectorLoopRunner
from drover.connector_cli.errors import ConnectorRefusedError, ConnectorRemovedError
from drover.connector_cli.folder_guard import FolderGuard
from drover.connector_cli.http import check_origin
from drover.connector_cli.local_process import platform_name
from drover.connector_cli.loop import ConnectorLoop
from drover.connector_cli.models import (
    ConnectorCredential,
    ConnectorFolder,
    ConnectorSettings,
)
from drover.connector_cli.store import FileTokenStore
from drover.desktop_screen.connector import DesktopConnector
from drover.desktop_screen.host import DesktopScreenHost
from drover.desktop_screen.models import ScreenAppAnswer
from drover.desktop_screen.platform_host import create_host

MAX_LINE = 64 * 1024
MAX_FOLDERS = 16
MAX_NAME = 64
FAILED = "Could not connect. Check your server and Windows permissions, then try again."
STOPPED = "Stopped. No access is active."
ANSWERS = {
    "deny": ScreenAppAnswer.DONT_ALLOW,
    "once": ScreenAppAnswer.ALLOW_ONCE,
    "session": ScreenAppAnswer.ALWAYS_ALLOW,
}


class Commands:
    """The commands of a session and everything they start, so that Stop can end them together.

    Windows only. Apps that a bot opens on the screen are not in this group: a person may be
    working in them.
    """

    def __init__(self) -> None:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle, number = ctypes.c_void_p, ctypes.c_uint32
        for name, result, arguments in (
            ("CreateJobObjectW", handle, (handle, ctypes.c_wchar_p)),
            ("OpenProcess", handle, (number, ctypes.c_int, number)),
            ("AssignProcessToJobObject", ctypes.c_int, (handle, handle)),
            ("TerminateJobObject", ctypes.c_int, (handle, number)),
            ("CloseHandle", ctypes.c_int, (handle,)),
        ):
            function = getattr(kernel, name)
            function.restype = result
            function.argtypes = arguments
        self.kernel = kernel
        self.resume = ctypes.WinDLL("ntdll").NtResumeProcess
        self.resume.restype = ctypes.c_long
        self.resume.argtypes = (handle,)
        self.job = kernel.CreateJobObjectW(None, None)
        if not self.job:
            raise OSError("Windows could not prepare commands.")

    def add(self, process: int) -> None:
        """Groups a suspended command and lets it run, so what it starts joins the group too."""
        # PROCESS_SUSPEND_RESUME | PROCESS_SET_QUOTA | PROCESS_TERMINATE
        handle = self.kernel.OpenProcess(0x901, 0, process)
        if not handle:
            raise OSError("Windows could not group this command.")
        try:
            if not self.kernel.AssignProcessToJobObject(self.job, handle) or (
                self.resume(handle) < 0
            ):
                raise OSError("Windows could not group this command.")
        finally:
            self.kernel.CloseHandle(handle)

    def end(self) -> None:
        if not self.kernel.TerminateJobObject(self.job, 1):
            raise OSError("Windows could not end the commands.")


class Desktop:
    """One paired account and at most one sharing session."""

    def __init__(
        self,
        home: Path,
        send: Callable[[str], None],
        version: str,
        commands: Commands | None = None,
    ) -> None:
        self.commands = commands
        self.home = home
        self.version = version
        self.tokens = FileTokenStore(home / "pairing.json")
        self.person: ConnectorCredential | None = None
        self.host: DesktopScreenHost | None = None
        self.task: asyncio.Task[None] | None = None
        self.phase = "loading"
        self.notice = ""
        self.folders: tuple[ConnectorFolder, ...] = ()
        self._send = send
        self._sent = ""

    async def load(self, notice: str = "") -> None:
        self.folders = ()
        self.notice = notice
        try:
            self.person = await self.tokens.load()
            self.phase = "ready" if self.person else "unpaired"
        except (OSError, ConnectorRefusedError):
            self.person = None
            self.phase = "unavailable"
            self.notice = (
                "Windows could not read this account’s pairing. Check your file permissions."
            )
        self.show()

    def show(self) -> None:
        """Sends the whole state when it changed."""
        text = json.dumps(self.snapshot(), ensure_ascii=True, separators=(",", ":"))
        if text != self._sent:
            self._sent = text
            self._send(text)

    def snapshot(self) -> dict[str, object]:
        person = self.person
        return {
            "phase": self.phase,
            "notice": self.notice,
            "person": person
            and {
                "computer": person.connector_id,
                "name": person.connector_name,
                "account": person.account_name,
                "space": person.space_name,
                "origin": person.origin,
            },
            "folders": [folder.path for folder in self.folders],
            "screen": self._screen(),
        }

    def _screen(self) -> dict[str, object] | None:
        if self.host is None:
            return None
        state = self.host.state
        request = state.asking[0] if state.asking and not state.paused else None
        return {
            "control": state.take_over,
            "paused": state.paused,
            "inUse": state.in_use,
            "bot": state.bot,
            "app": state.app,
            "escStops": state.esc_stops,
            "problem": state.problem,
            "asking": request
            and {
                "id": request.id,
                "bot": request.bot,
                "app": request.app,
                "canRemember": request.can_remember,
            },
        }

    def do(self, command: Mapping[str, object]) -> None:
        """Applies one command from the app. A command that does not fit the current state is ignored."""
        match command.get("do"):
            case "load" if self.phase == "unavailable":
                self._launch("loading", self._nothing)
            case "pair" if self.phase == "unpaired":
                self._pair(command)
            case "unpair" if self.phase == "ready":
                self._launch("removing", self._remove)
            case "start" if self.phase == "ready":
                self._start(command)
            case "stop":
                self.stop()
            case "pause" if self.host:
                self.host.pause()
            case "resume" if self.host:
                self.host.resume()
            case "answer" if self.host and not self.host.state.paused:
                choice = ANSWERS.get(str(command.get("choice")))
                if choice is not None:
                    self.host.answer(str(command.get("id")), choice)
        self.show()

    def stop(self) -> None:
        if self.host:
            self.host.pause()
        if self.task and not self.task.cancelling():
            self.phase = "stopping"
            self.task.cancel()

    async def close(self) -> None:
        self.stop()
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)

    def _pair(self, command: Mapping[str, object]) -> None:
        origin, refusal = check_origin(str(command.get("origin") or ""))
        code = str(command.get("code") or "").strip()
        if not origin or not code:
            self.notice = refusal or "The pairing code is missing. Try again."
            return
        self._launch("pairing", lambda: self._register(origin, code))

    async def _nothing(self) -> None:
        """Every action ends by reading the pairing again, which is all a retry needs."""

    async def _register(self, origin: str, code: str) -> None:
        async with ConnectorApi(origin, self.tokens) as api:
            await api.pair(code, socket.gethostname(), platform_name(), self.version)

    async def _remove(self) -> None:
        assert self.person
        async with ConnectorApi(self.person.origin, self.tokens) as api:
            await api.remove_self()

    def _start(self, command: Mapping[str, object]) -> None:
        paths = command.get("folders")
        chosen = (
            [path for path in paths if isinstance(path, str)] if isinstance(paths, list) else []
        )
        screen = command.get("screen") is True
        if not screen and not chosen:
            self.notice = "Choose screen access or a folder first."
            return
        if len(chosen) > MAX_FOLDERS:
            self.notice = f"Share at most {MAX_FOLDERS} folders."
            return
        control = screen and command.get("control") is True
        self._launch("starting", lambda: self._share(chosen, screen, control))

    def _launch(self, phase: str, action: Callable[[], Awaitable[None]]) -> None:
        self.phase = phase
        self.notice = ""
        self.task = asyncio.create_task(self._perform(action))
        self.task.add_done_callback(self._ended)

    def _ended(self, task: asyncio.Task[None]) -> None:
        # A task that is stopped before its first step never reaches _perform.
        if self.task is task:
            self.task = None
            self.phase = "ready" if self.person else "unpaired"
            self.notice = STOPPED
            self.show()

    async def _perform(self, action: Callable[[], Awaitable[None]]) -> None:
        notice = ""
        try:
            await action()
        except ConnectorRemovedError:
            notice = "The pairing was removed. Pair this computer again to share it."
        except ConnectorRefusedError as error:
            notice = str(error)[:240]
        except asyncio.CancelledError:
            notice = STOPPED
        except Exception:  # noqa: BLE001 - transport and driver details stay out of the app
            notice = FAILED
        self.task = None
        await self.load(notice)

    async def _share(self, paths: list[str], screen: bool, control: bool) -> None:
        assert self.person
        person = self.person
        guard = FolderGuard(named(paths), str(self.home))
        settings = ConnectorSettings(guard.folders, version=self.version)
        bridge = None
        try:
            if screen:
                self.host = create_host()
                loop = asyncio.get_running_loop()
                # The screen host also reports from the driver's own threads.
                self.host.add_changed(lambda: loop.call_soon_threadsafe(self.show))
                await self.host.open(person.connector_id)
                await self.host.set_allowed(True)
                if self.host.jobs is None:
                    state = self.host.state
                    reason = state.readiness.value.replace("_", " ")
                    raise ConnectorRefusedError(state.problem or f"Screen unavailable: {reason}.")
                await self.host.set_take_over(control)
                bridge = DesktopConnector(self.host, person.connector_id)
            async with ConnectorApi(person.origin, self.tokens) as api:
                runner = ConnectorLoopRunner(
                    lambda: ConnectorLoop(
                        api,
                        settings,
                        guard,
                        self.tokens,
                        screen=bridge,
                        started=self.commands.add if self.commands else None,
                    ),
                    asyncio.Event(),
                )
                try:
                    if self.host:
                        self.host.reconnect = runner.reconnect
                    await runner.start()
                    self.folders = guard.folders
                    self.phase = "sharing"
                    self.show()
                    await runner.failed.wait()
                    if runner.failure:
                        raise runner.failure
                finally:
                    if self.host:
                        self.host.reconnect = None
                    try:
                        # Now, and again below for a command that starts while the runner stops.
                        if self.commands:
                            self.commands.end()
                    finally:
                        await runner.stop()
        finally:
            try:
                if self.commands:
                    self.commands.end()
            finally:
                await self._close_screen()

    async def _close_screen(self) -> None:
        if self.host:
            host, self.host = self.host, None
            try:
                await host.close()
            finally:
                host.dispose()


def named(paths: list[str]) -> list[ConnectorFolder]:
    """Names each folder once, because a bot opens a folder by its name."""
    used: set[str] = set()
    folders: list[ConnectorFolder] = []
    for path in dict.fromkeys(paths):
        base = Path(path).name[:MAX_NAME] or "Folder"
        name = base
        number = 2
        while name.casefold() in used:
            suffix = f" {number}"
            name = base[: MAX_NAME - len(suffix)] + suffix
            number += 1
        used.add(name.casefold())
        folders.append(ConnectorFolder(name, path))
    return folders


async def serve(desktop: Desktop, source: BinaryIO) -> None:
    """Applies commands in order until the app closes the pipe."""
    loop = asyncio.get_running_loop()
    lines: asyncio.Queue[bytes] = asyncio.Queue()

    def read() -> None:
        try:
            while line := source.readline(MAX_LINE):
                loop.call_soon_threadsafe(lines.put_nowait, line)
        except (OSError, ValueError):
            pass
        finally:
            loop.call_soon_threadsafe(lines.put_nowait, b"")

    await desktop.load()
    # A daemon thread cannot hold the program open on a read that never returns.
    threading.Thread(target=read, daemon=True).start()
    try:
        while line := await lines.get():
            try:
                command = json.loads(line)
            except ValueError:
                continue
            if isinstance(command, dict):
                desktop.do(command)
    finally:
        await desktop.close()


def main() -> None:
    home = Path(os.environ["LOCALAPPDATA"]) / "DroverHand" / "Companion"
    os.environ["DROVER_CONNECTOR_HOME"] = str(home)
    for stream in (sys.stdin, sys.stdout):
        # A command that a bot runs must not reach the app's pipes.
        os.set_inheritable(stream.fileno(), False)
    output = sys.stdout.buffer

    def send(text: str) -> None:
        try:
            output.write(text.encode("ascii") + b"\n")
            output.flush()
        except OSError:
            # The app is gone. The input pipe ends the program.
            pass

    version = sys.argv[1] if len(sys.argv) > 1 else "0.0.0"
    asyncio.run(
        serve(
            Desktop(home, send, version, Commands() if sys.platform == "win32" else None),
            sys.stdin.buffer,
        )
    )


if __name__ == "__main__":
    main()
