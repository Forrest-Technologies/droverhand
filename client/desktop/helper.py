"""Shares this computer with DroverHand while its desktop app is open.

The app starts this program and talks to it over standard input and output, one JSON object on
each line. There is no network port. The pairing credential stays out of what the app shows. When
the app closes its end, for any reason, sharing stops and the program ends.
"""

import asyncio
import ctypes
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import IO, BinaryIO

OVERLAY = "--overlay"
# Makes the program answer one question and end: may it record the screen?
RECORDING = "--screen-recording"
if __name__ == "__main__" and sys.argv[1:] == [OVERLAY]:
    # This program draws a bot's pointer and marks for the one that uses the screen. A person waits
    # for it to appear, so it starts before everything else is imported.
    from drover.desktop_overlay.window import main as draw

    draw()
    sys.exit()
if __name__ == "__main__" and sys.platform == "darwin" and sys.argv[1:] == [RECORDING]:
    # The open setup asks this each second, so it also starts before everything else is imported.
    graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    graphics.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
    sys.exit(0 if graphics.CGPreflightScreenCaptureAccess() else 1)

from drover.connector_cli.api import ConnectorApi
from drover.connector_cli.desktop import ConnectorLoopRunner
from drover.connector_cli.errors import ConnectorRefusedError, ConnectorRemovedError
from drover.connector_cli.folder_guard import FolderGuard
from drover.connector_cli.http import check_origin
from drover.connector_cli.local_process import POSIX_SHELL, platform_name, screen_shell
from drover.connector_cli.loop import ConnectorLoop
from drover.connector_cli.models import (
    ConnectorCredential,
    ConnectorFolder,
    ConnectorSettings,
)
from drover.connector_cli.store import (
    FileTokenStore,
    TokenStore,
    credential_text,
    default_config_folder,
    read_credential,
)
from drover.desktop_screen.checks import (
    ScreenFinding,
    ScreenFix,
    ScreenReadiness,
    ScreenReport,
    screen_obstacle,
)
from drover.desktop_screen.connector import DesktopConnector
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.driver_store import DriverStore
from drover.desktop_screen.host import DesktopScreenHost
from drover.desktop_screen.models import ScreenAppAnswer
from drover.desktop_screen.platform_host import ask_mac_permission, create_host, mac_report
from drover.desktop_screen.sentences import (
    ACCESSIBILITY_OFF_SENTENCE,
    DRIVER_START_FAILED_SENTENCE,
)

MAX_LINE = 64 * 1024
MAX_FOLDERS = 16
MAX_NAME = 64
SYSTEM = {"win32": "Windows", "darwin": "macOS"}.get(sys.platform, "Linux")
FAILED = f"Could not connect. Check your server and {SYSTEM} permissions, then try again."
STOPPED = "Stopped. No access is active."
# The app shows that another program already controls this computer. main.c on Windows returns it too.
BUSY = 3
LOCK_SECONDS = 5
CLOSE_SECONDS = 15
PAIRING_SECONDS = 10
PROGRAM = "DroverHandDesktop"
# The Mac app keeps the pairing, and not a file.
APP_PAIRING = "--app-pairing"
# What macOS calls each permission, and the page of System Settings that holds it.
PERMISSIONS = {
    ScreenFinding.ACCESSIBILITY_MISSING: ("Accessibility", ScreenFix.ACCESSIBILITY_SETTINGS),
    ScreenFinding.SCREEN_RECORDING_MISSING: (
        "Screen Recording",
        ScreenFix.SCREEN_RECORDING_SETTINGS,
    ),
}
PERMISSION_FIRST = "macOS needs your permission first."
# Why this Mac cannot offer its screen, whatever the person allows.
MAC_BLOCKS = {
    ScreenFinding.SYSTEM_TOO_OLD: "tooOld",
    ScreenFinding.UNSIGNED_BUILD: "unsigned",
    ScreenFinding.NO_DESKTOP_SESSION: "noSession",
}
# The permissions as the app names them.
PAGES = {
    "accessibility": ScreenFix.ACCESSIBILITY_SETTINGS,
    "recording": ScreenFix.SCREEN_RECORDING_SETTINGS,
}
ACCESSIBILITY_STAYS_OFF = (
    "Your desktop's accessibility service could not be turned on. "
    "Sign out of your desktop and in again, then start sharing."
)
ANSWERS = {
    "deny": ScreenAppAnswer.DONT_ALLOW,
    "once": ScreenAppAnswer.ALLOW_ONCE,
    "session": ScreenAppAnswer.ALWAYS_ALLOW,
}


class Groups:
    """What the commands of a session left running, so that Stop can end it. Not for Windows.

    Apps that a bot opens on the screen are not in here: a person may be working in them.
    """

    def __init__(self, watch: IO[bytes] | None = None) -> None:
        self.groups: set[int] = set()
        self.watch = watch

    def add(self, process: int) -> None:
        """Every command starts as the leader of its own process group."""
        if self.watch:
            try:
                self.watch.write(b"%d\n" % process)
            except OSError as error:
                # An error here stops the command, because nothing would end it after a crash.
                raise OSError("DroverHand could not keep watch over this command.") from error
        for group in list(self.groups):
            try:
                os.killpg(group, 0)
            except ProcessLookupError:
                # Nothing is left of it, so its number can go to another program.
                self.groups.discard(group)
            except PermissionError:
                pass
        self.groups.add(process)

    def end(self) -> None:
        for group in list(self.groups):
            try:
                os.kill(group, 0)
            except ProcessLookupError:
                pass
            except PermissionError:
                continue
            else:
                # Its leader is there, so it is a command that the connector itself ends, or a
                # later program that got the same number. Neither may be ended here.
                continue
            self.groups.discard(group)
            try:
                os.killpg(group, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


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
            ("SetInformationJobObject", ctypes.c_int, (handle, ctypes.c_int, handle, number)),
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
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE. Windows ends
        # the commands when this program ends in any way.
        limits = (number * 36)()
        limits[4] = 0x2000
        if not self.job or not kernel.SetInformationJobObject(
            self.job, 9, limits, ctypes.sizeof(limits)
        ):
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


class AppTokenStore:
    """Leaves the pairing to the Mac app, which keeps it in its Keychain.

    A command that a bot runs can read each file of the person, and it can start this program too.
    Only the signed app can read that Keychain item.
    """

    def __init__(self, send: Callable[[str], None]) -> None:
        self._send = send
        self._waiting: dict[str, asyncio.Future[str | None]] = {}
        self._closed = False

    async def load(self) -> ConnectorCredential | None:
        text = await self._ask("load")
        return read_credential(text) if text else None

    async def save(self, credential: ConnectorCredential) -> None:
        await self._ask("save", credential_text(credential))

    async def delete(self) -> None:
        await self._ask("delete")

    async def _ask(self, action: str, value: str | None = None) -> str | None:
        if self._closed:
            raise OSError("DroverHand is closed.")
        # The app's JavaScript sends its commands over the same pipe. It does not see these lines, so
        # it cannot give an answer in place of the app's native code.
        request = secrets.token_hex(16)
        answer = self._waiting[request] = asyncio.get_running_loop().create_future()
        self._send(json.dumps({"pairing": {"id": request, "do": action, "value": value}}))
        try:
            return await asyncio.wait_for(answer, PAIRING_SECONDS)
        finally:
            del self._waiting[request]

    def answer(self, reply: Mapping[str, object]) -> None:
        waiting = self._waiting.get(str(reply.get("id")))
        if waiting is None or waiting.done():
            return
        value = reply.get("value")
        if reply.get("ok") is True:
            waiting.set_result(value if isinstance(value, str) else None)
        else:
            waiting.set_exception(OSError("macOS could not reach the pairing."))

    def close(self) -> None:
        self._closed = True
        for request in list(self._waiting):
            self.answer({"id": request})


class Desktop:
    """One paired account and at most one sharing session."""

    def __init__(
        self,
        home: Path,
        send: Callable[[str], None],
        version: str,
        commands: Commands | Groups | None = None,
        shell: Sequence[str] = POSIX_SHELL,
        tokens: TokenStore | None = None,
    ) -> None:
        self.commands = commands
        self.shell = shell
        self.asked: set[ScreenFix] = set()
        self.home = home
        self.version = version
        self.tokens: TokenStore = tokens or FileTokenStore(home / "pairing.json")
        self.person: ConnectorCredential | None = None
        self.host: DesktopScreenHost | None = None
        self.task: asyncio.Task[None] | None = None
        self.phase = "loading"
        self.notice = ""
        self.folders: tuple[ConnectorFolder, ...] = ()
        # What a Mac still needs before it can offer its screen. Other systems have no such setup.
        self.setup: dict[str, object] | None = (
            {"state": "checking", "accessibility": False, "recording": False}
            if sys.platform == "darwin"
            else None
        )
        # What stands in the way of the screen on Windows and Linux, and whether the app can offer to
        # put it right: {"reason": sentence, "fix": "accessibility" or None}.
        self.block: dict[str, object] | None = None
        self.tried_accessibility = False
        # The server cannot be reached while this computer is shared, and the connector tries again.
        self.offline = False
        self.checks: set[asyncio.Task[None]] = set()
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
            fix = (
                "Check your file permissions."
                if isinstance(self.tokens, FileTokenStore)
                else "Unlock this Mac and try again."
            )
            self.notice = f"{SYSTEM} could not read this account’s pairing. {fix}"
        self.show()
        if self.setup is None and not self.checks:
            self._check()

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
            "setup": self.setup,
            "block": self.block,
            "offline": self.offline,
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
            # The app sends this each second while something is missing, so one check at a time.
            case "check" if not self.checks:
                self._check()
            case "allow" if page := PAGES.get(str(command.get("permission"))):
                self._check(page)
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

    def _check(self, page: ScreenFix | None = None) -> None:
        read = self._read_setup if self.setup else self._read_block
        task = asyncio.create_task(read(page))
        self.checks.add(task)
        task.add_done_callback(self.checks.discard)

    async def _read_setup(self, page: ScreenFix | None) -> None:
        """Reads what the screen still needs, after it asked macOS for one permission."""
        try:
            if page:
                await ask_mac_permission(page)
            self.setup = setup_state(await mac_report(screen_recording))
            if self.setup["accessibility"] and self.setup["recording"]:
                # That notice asked for what the person has now given.
                self.notice = "" if self.notice.startswith(PERMISSION_FIRST) else self.notice
        except OSError:
            # The app asks again while its setup is open.
            return
        self.show()

    async def _read_block(self, page: ScreenFix | None) -> None:
        """Reads what stands in the way of the screen, after it turned on the service for windows."""
        try:
            if page is ScreenFix.ACCESSIBILITY_SETTINGS and self.block and self.block["fix"]:
                self.tried_accessibility = True
                await turn_on_accessibility()
            reason = screen_obstacle(await screen_report())
        except OSError:
            return
        is_off = reason == ACCESSIBILITY_OFF_SENTENCE
        self.tried_accessibility = self.tried_accessibility and is_off
        if self.tried_accessibility:
            reason = ACCESSIBILITY_STAYS_OFF
        can_fix = is_off and not self.tried_accessibility
        self.block = (
            {"reason": reason, "fix": "accessibility" if can_fix else None} if reason else None
        )
        if self.notice == reason:
            # A start that failed for this reason says it too.
            self.notice = ""
        self.show()

    def _reached(self, reached: bool) -> None:
        self.offline = not reached
        self.show()

    async def close(self) -> None:
        self.stop()
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
        for check in list(self.checks):
            check.cancel()
        await asyncio.gather(*self.checks, return_exceptions=True)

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
        commands = self.commands or Groups()
        bridge = None
        try:
            if screen:
                self.host = create_host(
                    screen_recording if sys.platform == "darwin" else None,
                    [*program(), OVERLAY],
                )
                loop = asyncio.get_running_loop()
                # The screen host also reports from the driver's own threads.
                self.host.add_changed(lambda: loop.call_soon_threadsafe(self.show))
                await self.host.open(person.connector_id)
                await self.host.set_allowed(True)
                if self.host.jobs is None:
                    raise ConnectorRefusedError(await self._unavailable(self.host))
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
                        started=commands.add,
                        shell=self.shell,
                        reached=self._reached,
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
                        commands.end()
                    finally:
                        await runner.stop()
        finally:
            self.offline = False
            try:
                commands.end()
            finally:
                await self._close_screen()

    async def _unavailable(self, host: DesktopScreenHost) -> str:
        """Says why the screen cannot be shared, and opens the settings page of a permission."""
        state = host.state
        offered = state.readiness is not ScreenReadiness.NOT_IN_THIS_BUILD
        if reason := screen_obstacle(ScreenReport(state.checks, offered)):
            return reason
        missing = [
            PERMISSIONS[check.finding] for check in state.checks if check.finding in PERMISSIONS
        ]
        if state.problem or not missing:
            return state.problem or DRIVER_START_FAILED_SENTENCE
        # The first time, macOS shows a prompt that leads there. It shows that prompt only once.
        page = missing[0][1]
        if page in self.asked:
            await host.fix(page)
        self.asked.update(fix for _name, fix in missing)
        names = " and ".join(name for name, _fix in missing)
        return (
            f"{PERMISSION_FIRST} In System Settings, open Privacy & Security and "
            f"turn on DroverHand under {names}. Then start sharing again."
        )

    async def _close_screen(self) -> None:
        if self.host:
            host, self.host = self.host, None
            try:
                await host.close()
            finally:
                host.dispose()


async def screen_report() -> ScreenReport:
    """What the screen of this computer needs. It asks the person nothing and downloads nothing."""
    store = DriverStore(
        DriverPin.read(), DriverPin.this_system(), default_config_folder() / "screen-driver"
    )
    driver = str(store.version_folder), store.artifact is not None
    if sys.platform == "win32":
        from drover.desktop_screen.windows_host import screen_setup

        return screen_setup(*driver)
    from drover.desktop_screen.posix_host import linux_screen_setup

    return await linux_screen_setup(*driver)


async def turn_on_accessibility() -> None:
    from drover.desktop_screen.posix_host import linux_turn_on_accessibility

    await linux_turn_on_accessibility()


def setup_state(report: ScreenReport) -> dict[str, object]:
    found = {check.finding for check in report.checks}
    blocks = [name for finding, name in MAC_BLOCKS.items() if finding in found]
    return {
        "state": blocks[0] if blocks else "open",
        "accessibility": not blocks and ScreenFinding.ACCESSIBILITY_MISSING not in found,
        "recording": not blocks and ScreenFinding.SCREEN_RECORDING_MISSING not in found,
    }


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
    commands: asyncio.Queue[dict[str, object] | None] = asyncio.Queue()

    def receive(line: bytes) -> None:
        try:
            command = json.loads(line)
        except ValueError:
            return
        if not isinstance(command, dict):
            return
        if command.get("do") != "pairing":
            commands.put_nowait(command)
        elif isinstance(desktop.tokens, AppTokenStore):
            # At once, because the command before it can be waiting for this answer.
            desktop.tokens.answer(command)

    def finish() -> None:
        if isinstance(desktop.tokens, AppTokenStore):
            desktop.tokens.close()
        commands.put_nowait(None)

    def read() -> None:
        try:
            while line := source.readline(MAX_LINE):
                loop.call_soon_threadsafe(receive, line)
        except (OSError, ValueError):
            pass
        finally:
            loop.call_soon_threadsafe(finish)

    # A daemon thread cannot hold the program open on a read that never returns.
    threading.Thread(target=read, daemon=True).start()
    try:
        await desktop.load()
        while (command := await commands.get()) is not None:
            desktop.do(command)
    finally:
        if sys.platform != "win32":
            # The app may be gone, so nothing else would end a program that hangs here.
            signal.alarm(CLOSE_SECONDS)
        await desktop.close()


async def screen_recording() -> bool:
    """Asks macOS from a new process, because it keeps the first answer that it gave this one."""
    process = await asyncio.create_subprocess_exec(
        *program(),
        RECORDING,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        return await asyncio.wait_for(process.wait(), 10) == 0
    except TimeoutError:
        process.kill()
        await process.wait()
        return False


def program() -> list[str]:
    """What starts this helper again. A packaged helper is a program of its own."""
    packaged = Path(sys.executable).name.removesuffix(".exe") == PROGRAM
    return [sys.executable] if packaged else [sys.executable, "-B", str(Path(__file__).resolve())]


def home_folder() -> Path:
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "DroverHand" / "Companion"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/DroverHand/Desktop"
    chosen = os.environ.get("XDG_CONFIG_HOME", "")
    # The standard for this folder ignores a path that is not absolute.
    config = Path(chosen) if os.path.isabs(chosen) else Path.home() / ".config"
    return config / "droverhand" / "desktop"


def watcher() -> IO[bytes] | None:
    """Starts the program that ends the commands of this one if it crashes or is ended, see main.c."""
    return subprocess.Popen(
        [sys.executable, "--watch"],
        bufsize=0,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        # The app ends a helper that hangs together with its process group.
        start_new_session=True,
    ).stdin


def lock(home: Path) -> BinaryIO | None:
    """Holds the one place for a helper of this person. main.c does this on Windows."""
    if sys.platform == "win32":
        return None
    import fcntl

    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    held = (home / "helper.lock").open("wb")
    # An earlier helper can need a moment to let go of the screen.
    deadline = time.monotonic() + LOCK_SECONDS
    while True:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return held
        except BlockingIOError:
            if time.monotonic() > deadline:
                sys.exit(BUSY)
            time.sleep(0.1)


def main() -> None:
    home = home_folder()
    os.environ["DROVER_CONNECTOR_HOME"] = str(home)
    for stream in (sys.stdin, sys.stdout):
        # A command that a bot runs must not reach the app's pipes.
        os.set_inheritable(stream.fileno(), False)
    held = lock(home)
    output = sys.stdout.buffer

    def send(text: str) -> None:
        try:
            output.write(text.encode("ascii") + b"\n")
            output.flush()
        except OSError:
            # The app is gone. The input pipe ends the program.
            pass

    version = sys.argv[1] if len(sys.argv) > 1 else "0.0.0"
    tokens = AppTokenStore(send) if APP_PAIRING in sys.argv[2:] else None
    # The packaged program also watches the commands, see main.c. On a Mac it runs them too, because a
    # command must not have the app's screen and keyboard permissions.
    packaged = program() == [sys.executable]
    separated = packaged and sys.platform == "darwin"
    shell = (sys.executable, "--command", *POSIX_SHELL) if separated else screen_shell()
    commands = Commands() if sys.platform == "win32" else Groups(watcher() if packaged else None)
    try:
        desktop = Desktop(home, send, version, commands, shell, tokens)
        asyncio.run(serve(desktop, sys.stdin.buffer))
    finally:
        if held:
            held.close()


if __name__ == "__main__":
    main()
