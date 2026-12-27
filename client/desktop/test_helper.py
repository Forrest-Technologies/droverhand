"""Tests the desktop helper. No person's profile, server or input is used.

python test_helper.py [--program PATH] [--driver]

--program runs the packaged program instead of the source file. --driver also offers the real
screen of the signed-in session through the pinned driver.
"""

import argparse
import asyncio
import base64
import contextlib
import ctypes
import io
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, patch

import helper
from aiohttp import web
from PIL import Image, ImageGrab

from drover.connector_cli.api import ConnectorCredential
from drover.desktop_screen.checks import (
    ScreenAppRequest,
    ScreenCheck,
    ScreenCheckKind,
    ScreenFinding,
    ScreenFix,
    ScreenReadiness,
    ScreenReport,
    ScreenState,
)
from drover.desktop_screen.models import ScreenAppAnswer
from drover.desktop_screen.sentences import ACCESSIBILITY_OFF_SENTENCE
from drover.desktop_overlay.painting import BLUE


# A command that starts a program and does not wait for it.
WINDOWS = sys.platform == "win32"
LEFT_RUNNING = (
    "(Start-Process ping -ArgumentList '-n','600','127.0.0.1' -WindowStyle Hidden -PassThru).Id"
    " | Set-Content -Encoding ascii left.txt"
    if WINDOWS
    else "sleep 600 >/dev/null 2>&1 & echo $! > left.txt"
)
# A command that still runs when the person stops. Only its process id is needed from it.
STILL_RUNNING = (
    "Set-Content -Encoding ascii still.txt $PID; Start-Sleep 600"
    if WINDOWS
    else "echo $$ > still.txt; sleep 600"
)


def is_running(process: int) -> bool:
    if not WINDOWS:
        try:
            os.kill(process, 0)
        except ProcessLookupError:
            return False
        return True
    listed = subprocess.run(
        ["tasklist", "/FI", f"PID eq {process}", "/NH"], capture_output=True, text=True, check=True
    )
    return f" {process} " in listed.stdout


def responsible(process: int) -> int:
    """The process that macOS asks for permission when this one uses the screen or a private folder."""
    library = ctypes.CDLL("/usr/lib/libSystem.dylib")
    return int(library.responsibility_get_pid_responsible_for_pid(process))


async def number(path: Path) -> int:
    """The process id that a command wrote."""
    async with asyncio.timeout(20):
        while True:
            try:
                text = path.read_text().strip() if path.exists() else ""
            except PermissionError:
                # Windows can refuse a read while the command still holds the file.
                text = ""
            if text:
                return int(text)
            await asyncio.sleep(0.02)


class Server:
    """A local stand-in for the connector routes of a DroverHand server."""

    def __init__(self) -> None:
        self.code = "ABCD-EFGH-JKLM"
        # Each pairing and each refresh gives two new tokens. The refresh token before stays valid
        # until the new access token is used, for an answer that never arrived.
        self.token = ""
        self.refresh = ""
        self.issued: list[str] = []
        self.valid: set[str] = set()
        # What a bot asks for: a file, a command or the kind and the request of a job.
        self.jobs: dict[str, str | tuple[str, dict]] = {
            "shared": "sample.txt",
            "outside": "../outside.txt",
            "left": LEFT_RUNNING,
            "still": STILL_RUNNING,
        }
        self.states: list[dict] = []
        self.results: dict[str, dict] = {}
        # The pictures of steps for the person's conversation.
        self.frames: list[bytes] = []
        self.pictures: list[bytes] = []
        self.removed = asyncio.Event()
        self.revoked = False
        self.away = False
        self.origin = ""

    async def __aenter__(self) -> "Server":
        app = web.Application()
        app.router.add_route("*", "/api/connector{rest:.*}", self.respond)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", 0).start()
        self.origin = f"http://127.0.0.1:{self.runner.addresses[0][1]}"
        return self

    async def __aexit__(self, *_error: object) -> None:
        await self.runner.cleanup()

    async def respond(self, request: web.Request) -> web.Response:
        if request.path.endswith("/pair"):
            if (await request.json())["code"] != self.code:
                return web.Response(status=401)
            names = {"connectorName": "Test", "accountName": "Tester", "spaceName": "Local space"}
            return web.json_response({**self.renew(), **names, "connectorId": "1"})
        if self.away:
            return web.Response(status=503)
        if self.revoked:
            return web.Response(status=401)
        if request.path.endswith("/refresh"):
            used = (await request.json())["refreshToken"]
            if used not in self.valid:
                return web.Response(status=401)
            return web.json_response(self.renew(used))
        if request.headers.get("Authorization") != "Bearer " + self.token:
            return web.Response(status=401)
        self.valid = {self.refresh}
        if request.path.endswith("/state"):
            self.states.append(await request.json())
        elif request.path.endswith("/claim") and self.jobs:
            key = next(iter(self.jobs))
            job = self.jobs.pop(key)
            if key in ("left", "still"):
                job = "run", {"command": job, "timeoutSeconds": 0}
            elif isinstance(job, str):
                job = "read_file", {"path": job}
            kind, wanted = job
            return web.json_response(
                {
                    "id": key,
                    "claimId": secrets.token_hex(8),
                    "kind": kind,
                    "request": wanted,
                    "unattended": False,
                    "shared": False,
                }
            )
        elif request.path.endswith("/result"):
            # Jobs run at the same time, so results can arrive in any order.
            answer = await request.json()
            if answer.get("picture"):
                self.pictures.append(base64.b64decode(answer["picture"]))
            self.results[request.path.split("/")[-2]] = answer
        elif request.path.endswith("/frame"):
            self.frames.append(base64.b64decode((await request.json())["picture"]))
        elif request.method == "DELETE":
            self.removed.set()
        else:
            await asyncio.sleep(0.05)
        return web.Response(status=204)

    async def ask(self, kind: str, **request: object) -> dict:
        """Does one job on the screen for a bot."""
        key = secrets.token_hex(4)
        self.jobs[key] = kind, {
            "run": "1" * 32,
            "conversation": "2" * 32,
            "bot": "Sample bot",
            **request,
        }
        async with asyncio.timeout(60):
            while key not in self.results:
                await asyncio.sleep(0.02)
        answer = self.results.pop(key)
        assert not answer["isError"], (kind, answer["result"])
        return answer["result"]

    def renew(self, *used: str) -> dict:
        self.token, self.refresh = secrets.token_urlsafe(), secrets.token_urlsafe()
        self.issued += (self.token, self.refresh)
        self.valid = {self.refresh, *used}
        return {"accessToken": self.token, "refreshToken": self.refresh, "expiresIn": 1200}


class Program:
    """The helper as the app sees it: a process with two pipes."""

    def __init__(self, command: list[str], home: Path) -> None:
        self.command = command
        self.home = home
        self.packaged = command[0] != sys.executable
        self.state: dict = {}
        self.states: asyncio.Queue[dict] = asyncio.Queue()
        self.text = ""

    async def __aenter__(self) -> "Program":
        self.process = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env={
                **os.environ,
                "LOCALAPPDATA": str(self.home),
                "HOME": str(self.home),
                "XDG_CONFIG_HOME": str(self.home / ".config"),
            },
            # The app starts it in this way, and ends the whole group of a helper that hangs.
            **({} if WINDOWS else {"process_group": 0}),
        )
        self.reader = asyncio.create_task(self._read())
        return self

    async def __aexit__(self, *_error: object) -> None:
        if self.process.returncode is None:
            self.process.kill()
            await self.process.wait()
        self.reader.cancel()

    def send(self, do: str, **values: object) -> None:
        self.process.stdin.write(json.dumps({"do": do, **values}).encode() + b"\n")

    async def until(self, ready: Callable[[dict], bool], seconds: float = 15) -> dict:
        async with asyncio.timeout(seconds):
            while not self.state or not ready(self.state):
                state = await self.states.get()
                assert state, f"The helper ended in {self.state}"
                self.state = state
        return self.state

    async def _read(self) -> None:
        """Reads all the time, because the helper can ask for its pairing at any moment."""
        while line := await self.process.stdout.readline():
            value = json.loads(line)
            if request := value.get("pairing"):
                self._keep(request)
            else:
                self.text += line.decode()
                self.states.put_nowait(value)
        self.states.put_nowait({})

    def _keep(self, request: dict) -> None:
        """Keeps the pairing the way the Mac app does, with a file in place of its Keychain."""
        assert helper.APP_PAIRING in self.command
        kept = self.home / "keychain"
        if request["do"] == "save":
            kept.write_text(request["value"], encoding="utf8")
        elif request["do"] == "delete":
            kept.unlink(missing_ok=True)
        value = kept.read_text(encoding="utf8") if kept.exists() else None
        self.send("pairing", id=request["id"], ok=True, value=value)

    async def phase(self, name: str, seconds: float = 15) -> dict:
        return await self.until(lambda state: state["phase"] == name, seconds)

    async def end(self) -> None:
        self.process.stdin.close()
        assert await asyncio.wait_for(self.process.wait(), 15) == 0
        await self.reader


async def check_program(command: list[str], home: Path, driver: bool) -> None:
    folder = home / "My folder"
    folder.mkdir()
    (folder / "sample.txt").write_text("shared", encoding="utf8")
    (home / "outside.txt").write_text("private", encoding="utf8")
    async with Server() as server:
        async with Program(command, home) as app:
            assert (await app.phase("unpaired"))["person"] is None
            app.process.stdin.write(b"not json\n[]\n")
            app.send("start", folders=[str(folder)])
            app.send("pair", origin=server.origin, code="WRON-GWRO-NGWR")
            await app.phase("pairing")
            assert "wrong" in (await app.phase("unpaired"))["notice"]
            app.send("pair", origin=server.origin, code=server.code)
            state = await app.until(lambda state: bool(state["person"]))
            assert state["person"] == {
                "computer": "1",
                "name": "Test",
                "account": "Tester",
                "space": "Local space",
                "origin": server.origin,
            }
            assert not server.states and state["screen"] is None and not state["folders"]

            app.send("start", folders=[], screen=False)
            assert "Choose" in (await app.until(lambda state: bool(state["notice"])))["notice"]
            app.send("start", folders=[str(folder)], screen=False, control=True)
            state = await app.phase("sharing")
            assert state["screen"] is None and [Path(path).name for path in state["folders"]] == [
                "My folder"
            ]
            async with asyncio.timeout(45):
                while len(server.results) < 3:
                    await asyncio.sleep(0.02)
            shared, outside = server.results["shared"], server.results["outside"]
            assert shared["result"].get("content") == "shared", shared
            assert outside["isError"] and "content" not in outside["result"]
            assert server.states[0]["version"] == "1.2.3"
            assert server.states[0]["screen"] is None and not server.states[0]["allowRoutines"]
            assert not server.results["left"]["isError"], server.results["left"]
            commands = [await number(folder / "left.txt"), await number(folder / "still.txt")]
            assert all(map(is_running, commands)), "A command is not running"
            if sys.platform == "darwin" and app.packaged:
                # The packaged program shares the permissions of the app that started it, and a
                # command must not.
                assert responsible(app.process.pid) == responsible(os.getpid())
                assert responsible(commands[1]) not in (app.process.pid, responsible(os.getpid()))
            app.send("stop")
            state = await app.phase("ready")
            # A killed process keeps its number until the system collects it, a moment later.
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(5):
                    while any(map(is_running, commands)):
                        await asyncio.sleep(0.05)
            assert not any(map(is_running, commands)), "A command outlived the session"
            assert not state["folders"] and state["person"]
            if driver:
                await check_screen(app, server)
                if sys.platform == "linux" and helper.APP_PAIRING not in command:
                    await check_control(app, server)
            await app.end()
            for secret in (*server.issued, server.code):
                assert secret not in app.text

        files = [path for path in home.rglob("*") if path.is_file() and path.name != "keychain"]
        written = any(server.refresh.encode() in path.read_bytes() for path in files)
        assert written == (helper.APP_PAIRING not in command), "The pairing is in the wrong place"

        # The pairing is kept, and closing the pipe while sharing ends the program.
        async with Program(command, home) as app:
            await app.phase("ready")
            async with Program(command, home) as second:
                assert await asyncio.wait_for(second.process.wait(), 20) == helper.BUSY
            renewed = len(server.issued)
            app.send("start", folders=[str(folder)])
            await app.phase("sharing")
            # Only the newest kept token gets an answer here.
            async with asyncio.timeout(15):
                while len(server.issued) == renewed or len(server.valid) > 1:
                    await asyncio.sleep(0.02)
            await app.end()

        if WINDOWS or app.packaged:
            await check_crash(command, home, folder, server)

        async with Program(command, home) as app:
            await app.phase("ready")
            app.send("unpair")
            await app.phase("unpaired")
            assert server.removed.is_set()
            app.send("pair", origin=server.origin, code=server.code)
            await app.until(lambda state: bool(state["person"]))
            server.revoked = True
            app.send("start", folders=[str(folder)])
            await app.phase("starting")
            assert "removed" in (await app.phase("unpaired"))["notice"]
            await app.end()


async def check_crash(command: list[str], home: Path, folder: Path, server: Server) -> None:
    """A helper that ends without its own cleaning up leaves no command behind."""
    for file in ("left.txt", "still.txt"):
        (folder / file).unlink()
    server.results.clear()
    server.jobs.update(left=LEFT_RUNNING, still=STILL_RUNNING)
    async with Program(command, home) as app:
        await app.phase("ready")
        app.send("start", folders=[str(folder)])
        await app.phase("sharing")
        commands = [await number(folder / "left.txt"), await number(folder / "still.txt")]
        async with asyncio.timeout(20):
            while "left" not in server.results:
                await asyncio.sleep(0.02)
        assert all(map(is_running, commands)), "A command is not running"
        if WINDOWS:
            app.process.kill()
        else:
            os.killpg(app.process.pid, signal.SIGKILL)
        await app.process.wait()
        async with asyncio.timeout(10):
            while any(map(is_running, commands)):
                await asyncio.sleep(0.05)


async def check_screen(app: Program, server: Server) -> None:
    before = len(server.states)
    app.send("check")
    await asyncio.sleep(1)
    while not app.states.empty():
        app.state = app.states.get_nowait()
    if (app.state["block"] or {}).get("fix") == "accessibility":
        # Many Linux desktops start with it off.
        app.send("allow", permission="accessibility")
        await app.until(lambda state: state["block"] is None)
    assert app.state["block"] is None, app.state["block"]
    app.send("start", folders=[], screen=True, control=False)
    state = await app.phase("starting")
    # The first use downloads the pinned driver.
    state = await app.until(lambda state: state["phase"] in ("sharing", "ready"), 120)
    assert state["phase"] == "sharing", state["notice"]
    assert not state["screen"]["control"]
    async with asyncio.timeout(10):
        while len(server.states) == before:
            await asyncio.sleep(0.05)
    assert server.states[-1]["screen"]["width"] > 0 and not server.states[-1]["folders"]
    app.send("pause")
    await app.until(lambda state: bool(state["screen"] and state["screen"]["paused"]))
    app.send("resume")
    await app.until(lambda state: bool(state["screen"] and not state["screen"]["paused"]))
    app.send("stop")
    assert (await app.phase("ready", 30))["screen"] is None
    print("screen offer, pause, resume and stop passed")


async def dialog(kind: str, title: str, *more: str) -> asyncio.subprocess.Process:
    """A window of another program. It prints what its field holds when someone presses OK."""
    return await asyncio.create_subprocess_exec(
        "zenity", f"--{kind}", f"--title={title}", *more, stdout=asyncio.subprocess.PIPE
    )


async def end_all(*programs: asyncio.subprocess.Process) -> None:
    for program in programs:
        if program.returncode is None:
            program.kill()
        await program.wait()


async def find_field(server: Server, title: str) -> tuple[str, str]:
    """The window with this title and the number of its field, once a bot can see both."""
    window = tree = None
    try:
        async with asyncio.timeout(30):
            while window is None:
                listed = (await server.ask("screen_windows"))["windows"]
                window = next((item["id"] for item in listed if item["title"] == title), None)
            while True:
                # A window that has just opened can have no tree yet.
                with contextlib.suppress(AssertionError):
                    tree = (await server.ask("screen_tree", window=window, treeOnly=True))["tree"]
                field = re.search(r"\[(\d+)\] (?:text|entry)\b", tree or "", re.I)
                if field is not None:
                    return window, field[1]
    except TimeoutError:
        print(f"The window {title!r}:", tree)
        raise


def go_to(title: str) -> None:
    words = ["search", "--sync", "--name", f"^{title}$", "windowactivate", "--sync"]
    subprocess.run(["xdotool", *words], check=True, timeout=20)


def has_pointer(picture: Image.Image) -> bool:
    """Whether the color of a bot's pointer and marks is in this picture."""
    colors = picture.convert("RGB").getcolors(picture.width * picture.height) or []
    return any(all(abs(a - b) < 12 for a, b in zip(color, BLUE)) for _, color in colors)


async def check_marks(server: Server) -> None:
    """The person sees what the bot does: on the screen, and in the conversation."""
    sample = await dialog("question", "Marks", "--text=A sample question")
    try:
        async with asyncio.timeout(30):
            window = None
            while window is None:
                listed = (await server.ask("screen_windows"))["windows"]
                window = next((item["id"] for item in listed if item["title"] == "Marks"), None)
        picture = await server.ask("screen_look", window=window)
        middle = {"x": picture["width"] // 2, "y": picture["height"] // 2}
        mark = {"shape": "circle", **middle, "text": "Here"}
        server.frames.clear()
        shown = await server.ask("screen_show", window=window, marks=[mark], seconds=30, frame=True)
        assert shown["done"], shown
        async with asyncio.timeout(15):
            while not server.frames:
                await asyncio.sleep(0.05)
        with Image.open(io.BytesIO(server.frames[0])) as frame:
            assert has_pointer(frame)
        assert has_pointer(ImageGrab.grab())
        # The bot's own picture is of its window, without what is drawn over it.
        await server.ask("screen_look", window=window)
        with Image.open(io.BytesIO(server.pictures[-1])) as seen:
            assert not has_pointer(seen)
        await server.ask("screen_show", window=window, marks=[])
        async with asyncio.timeout(10):
            while has_pointer(ImageGrab.grab()):
                await asyncio.sleep(0.2)
        assert sample.returncode is None
    finally:
        await end_all(sample)
    print("marks and the pointer on the screen and in the conversation passed")


async def check_control(app: Program, server: Server) -> None:
    """A bot uses another program: one action at a time, and with several in a row (the fast lane)."""
    app.send("start", folders=[], screen=True, control=True)
    state = await app.phase("sharing", 60)
    assert state["screen"]["control"] and state["screen"]["escStops"]
    sample = await dialog("entry", "Sample", "--text=Name")
    # The person works in this one. A bot stops when they go to the window that it uses.
    person = await dialog("info", "Person")
    try:
        window, field = await find_field(server, "Sample")
        go_to("Person")
        picture = await server.ask("screen_look", window=window)
        assert picture["width"] > 0 and picture["height"] > 0

        # The person allows the program once, when the bot first acts in it. A number like this can
        # be the dots of a password, so typing on after it proves that the field shows its text.
        typed = asyncio.create_task(
            server.ask("screen_type", window=window, element=field, text="1000")
        )
        state = await app.until(lambda state: bool(state["screen"]["asking"]), 30)
        assert not typed.done() and "zenity" in state["screen"]["asking"]["app"].lower(), state
        app.send("answer", id=state["screen"]["asking"]["id"], choice="session")
        assert (await typed)["done"], await typed

        # The first Esc pauses the bot, and does not reach the program.
        await app.until(lambda state: state["screen"]["inUse"])
        subprocess.run(["xdotool", "key", "Escape"], check=True)
        await app.until(lambda state: state["screen"]["paused"])
        assert sample.returncode is None and person.returncode is None
        go_to("Person")
        app.send("resume")
        await app.until(lambda state: not state["screen"]["paused"])

        # A stop ends the bot's turn, so it has to look for its window again.
        window, field = await find_field(server, "Sample")
        go_to("Person")
        steps = [
            # Longer than what is typed at once. GTK 4 leaves the caret in front of typed text.
            {"do": "type", "element": field, "text": " words about Ada Lovelace and the first program"},
            {"do": "type", "text": ", for a machine that was never built"},
            {"do": "click", "on": "OK", "see": "OK", "waitMs": 2000},
        ]
        queued = await server.ask("screen_queue", window=window, steps=steps)
        assert queued["ran"] == 3 and queued["stop"] == "done", queued
        printed = await asyncio.wait_for(sample.stdout.read(), 10)
        assert printed.decode().strip() == "1000" + steps[0]["text"] + steps[1]["text"], printed
        await check_password_field(server)
        await check_marks(server)
    finally:
        await end_all(sample, person)
    app.send("stop")
    await app.phase("ready", 30)
    print("looking, typing, clicking, several actions in a row and Esc passed")


async def check_password_field(server: Server) -> None:
    """A bot neither reads nor fills a field that shows dots. Only the person does."""
    held = "typed-by-the-person"
    locked = await dialog("password", "Locked")

    async def refused(window: str, field: str) -> None:
        go_to("Person")
        answer = await server.ask("screen_type", window=window, element=field, text="by a bot")
        assert not answer["done"] and "password field" in answer["note"], answer

    try:
        window, field = await find_field(server, "Locked")
        await refused(window, field)
        go_to("Locked")
        subprocess.run(["xdotool", "type", held], check=True)
        go_to("Person")
        tree = (await server.ask("screen_tree", window=window, treeOnly=True))["tree"]
        assert held not in tree and "(left out: " in tree, tree
        await refused(window, field)
        go_to("Locked")
        subprocess.run(["xdotool", "key", "Return"], check=True)
        printed = await asyncio.wait_for(locked.stdout.read(), 10)
        assert printed.decode().strip() == held, printed
    finally:
        await end_all(locked)
    print("a password field stays the person's")


class FakeHost:
    """Holds one approval the way DesktopScreenHost reports it."""

    def __init__(self) -> None:
        self.paused = False
        self.answers: list[tuple[str, ScreenAppAnswer]] = []
        self.asking = (ScreenAppRequest("q1", "Bot", "Editor", True),)
        self.checks: tuple[ScreenCheck, ...] = ()

    @property
    def state(self) -> ScreenState:
        return ScreenState(
            ScreenReadiness.READY,
            True,
            True,
            (),
            paused=self.paused,
            asking=self.asking,
            checks=self.checks,
        )

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def answer(self, key: str, choice: ScreenAppAnswer) -> None:
        self.answers.append((key, choice))
        self.asking = ()


async def check_answers(home: Path) -> None:
    sent: list[dict] = []
    desktop = helper.Desktop(home, lambda text: sent.append(json.loads(text)), "1.0.0")
    await desktop.load()
    host = desktop.host = FakeHost()  # type: ignore[assignment]
    desktop.show()
    assert sent[-1]["screen"]["asking"] == {
        "id": "q1",
        "bot": "Bot",
        "app": "Editor",
        "canRemember": True,
    }
    count = len(sent)
    desktop.show()
    assert len(sent) == count
    desktop.do({"do": "answer", "id": "q1", "choice": "always"})
    assert not host.answers
    desktop.do({"do": "pause"})
    assert sent[-1]["screen"]["paused"] and sent[-1]["screen"]["asking"] is None
    desktop.do({"do": "answer", "id": "q1", "choice": "once"})
    assert not host.answers
    desktop.do({"do": "resume"})
    desktop.do({"do": "answer", "id": "q1", "choice": "session"})
    assert host.answers == [("q1", ScreenAppAnswer.ALWAYS_ALLOW)]


async def check_stop_before_start(home: Path) -> None:
    desktop = helper.Desktop(home, lambda _text: None, "1.0.0")
    await desktop.load()
    with patch.object(desktop, "_register") as register:
        desktop.do({"do": "pair", "origin": "http://127.0.0.1:1", "code": "A"})
        desktop.do({"do": "stop"})
        await asyncio.sleep(0.01)
    assert desktop.phase == "unpaired" and desktop.task is None and not register.called


async def check_retry(home: Path) -> None:
    desktop = helper.Desktop(home, lambda _text: None, "1.0.0")
    with patch.object(desktop.tokens, "load", side_effect=OSError):
        await desktop.load()
    assert desktop.phase == "unavailable" and desktop.notice
    desktop.do({"do": "load"})
    await desktop.task
    assert desktop.phase == "unpaired" and not desktop.notice


async def check_app_pairing(home: Path) -> None:
    """The app keeps the pairing. It can refuse, stay silent or end."""
    sent: list[dict] = []
    tokens = helper.AppTokenStore(lambda text: sent.append(json.loads(text)["pairing"]))
    desktop = helper.Desktop(home, lambda _text: None, "1.0.0", tokens=tokens)
    credential = ConnectorCredential("http://127.0.0.1:1", "secret", "1", "Bür\u2028ō", "A", "S")

    async def answered(action: Awaitable[object], **reply: object) -> object:
        task = asyncio.ensure_future(action)
        await asyncio.sleep(0)
        # The app's JavaScript can write to the same pipe, but it cannot know the id.
        for guess in (*range(20), None, "1"):
            tokens.answer({"id": guess, "ok": True, "value": "another"})
        await asyncio.sleep(0)
        assert not task.done() and len({item["id"] for item in sent}) == len(sent)
        tokens.answer({"id": sent[-1]["id"], **reply})
        return await task

    assert await answered(tokens.load(), ok=True, value=None) is None
    assert await answered(tokens.save(credential), ok=True, value=None) is None
    assert sent[-1]["do"] == "save"
    assert await answered(tokens.load(), ok=True, value=sent[-1]["value"]) == credential
    for reply in ({"ok": False}, {"ok": True, "value": "{}"}):
        await answered(desktop.load(), **reply)
        assert desktop.phase == "unavailable" and "Unlock" in desktop.notice
    with patch.object(helper, "PAIRING_SECONDS", 0.01):
        await desktop.load()
    assert desktop.phase == "unavailable"
    waiting = asyncio.ensure_future(tokens.save(credential))
    await asyncio.sleep(0)
    tokens.close()
    for action in (waiting, tokens.save(credential)):
        try:
            await action
        except OSError:
            continue
        raise AssertionError("A save without an answer passed")
    assert not list(home.rglob("*"))


async def check_old_system(home: Path) -> None:
    """The app says what the Mac needs, and not only that there is no screen."""
    host = FakeHost()
    host.checks = (ScreenCheck(ScreenCheckKind.MAC_BUILD, ScreenFinding.SYSTEM_TOO_OLD),)
    desktop = helper.Desktop(home, lambda _text: None, "1.0.0")
    assert "macOS 14.4" in await desktop._unavailable(host)  # type: ignore[arg-type]


async def check_block(home: Path) -> None:
    """The app says what stands in the way of the screen before anyone starts, and it clears."""
    found: list[ScreenCheck] = []
    offered = True

    async def report() -> ScreenReport:
        return ScreenReport(tuple(found), offered)

    def finds(kind: ScreenCheckKind, finding: ScreenFinding) -> None:
        found[:] = [ScreenCheck(kind, finding)]

    turned_on = AsyncMock()
    sent: list[dict] = []
    with (
        patch.object(helper.sys, "platform", "linux"),
        patch.object(helper, "screen_report", report),
        patch.object(helper, "turn_on_accessibility", turned_on),
    ):
        desktop = helper.Desktop(home, lambda text: sent.append(json.loads(text)), "1.0.0")

        async def block(**command: object) -> dict | None:
            desktop.do(command or {"do": "check"})
            await asyncio.gather(*desktop.checks)
            return sent[-1]["block"]

        finds(ScreenCheckKind.LINUX_SESSION, ScreenFinding.DESKTOP_NOT_SUPPORTED)
        await desktop.load()
        await asyncio.gather(*desktop.checks)
        # Nobody asked for it, and nobody has paired yet.
        assert sent[-1]["phase"] == "unpaired"
        assert "Wayland" in sent[-1]["block"]["reason"] and sent[-1]["block"]["fix"] is None
        count = len(sent)
        await block()
        assert len(sent) == count
        await block(do="allow", permission="accessibility")
        assert not turned_on.called

        finds(ScreenCheckKind.LINUX_ACCESSIBILITY, ScreenFinding.ACCESSIBILITY_NOT_RUNNING)
        off = {"reason": ACCESSIBILITY_OFF_SENTENCE, "fix": "accessibility"}
        assert await block() == off and not turned_on.called
        await block(do="allow", permission="recording")
        assert not turned_on.called
        stays_off = {"reason": helper.ACCESSIBILITY_STAYS_OFF, "fix": None}
        assert await block(do="allow", permission="accessibility") == stays_off
        assert turned_on.call_count == 1 and await block() == stays_off
        # A start that failed for this reason said so too.
        desktop.notice = helper.ACCESSIBILITY_STAYS_OFF
        await block()
        assert not desktop.notice
        found.clear()
        assert await block() is None
        finds(ScreenCheckKind.LINUX_ACCESSIBILITY, ScreenFinding.ACCESSIBILITY_NOT_RUNNING)
        assert await block() == off
        offered = False
        assert "this kind of computer" in (await block())["reason"]


async def check_reasons(home: Path) -> None:
    """A start that fails gives a reason in words."""
    desktop = helper.Desktop(home, lambda _text: None, "1.0.0")
    host = FakeHost()
    for finding in ScreenFinding:
        host.checks = (ScreenCheck(ScreenCheckKind.SCREEN_LOCK, finding, "libX11.so.6"),)
        host.fix = AsyncMock()
        reason = await desktop._unavailable(host)  # type: ignore[arg-type]
        assert reason.endswith(".") and "_" not in reason and len(reason) <= 240, reason


async def check_offline(home: Path) -> None:
    """The app hears when the server is away, and when it is back."""
    sent: list[dict] = []
    desktop = helper.Desktop(home / "kept", lambda text: sent.append(json.loads(text)), "1.0.0")
    folder = home / "Folder"
    folder.mkdir()
    async with Server() as server:
        server.jobs.clear()
        await desktop.load()
        desktop.do({"do": "pair", "origin": server.origin, "code": server.code})
        await desktop.task
        with patch.object(helper, "ConnectorLoop", partial(helper.ConnectorLoop, retry_after=0.05)):
            desktop.do({"do": "start", "folders": [str(folder)]})
            async with asyncio.timeout(10):
                while desktop.phase != "sharing" or desktop.offline:
                    await asyncio.sleep(0.01)
                server.away = True
                while not sent[-1]["offline"]:
                    await asyncio.sleep(0.01)
                assert sent[-1]["phase"] == "sharing"
                server.away = False
                while sent[-1]["offline"]:
                    await asyncio.sleep(0.01)
                assert sent[-1]["phase"] == "sharing"
                server.away = True
                while not sent[-1]["offline"]:
                    await asyncio.sleep(0.01)
            desktop.do({"do": "stop"})
            async with asyncio.timeout(5):
                while desktop.phase != "ready":
                    await asyncio.sleep(0.01)
            assert not sent[-1]["offline"]
    await desktop.close()


def check_recording() -> None:
    """The setup of a Mac asks this each second, so nothing else is imported for it."""
    source = Path(helper.__file__).read_text(encoding="utf8")
    assert source.index("CGPreflightScreenCaptureAccess()") < source.index("\nfrom drover")


async def check_setup(home: Path) -> None:
    """The setup of a Mac follows each permission without a start of the screen."""
    found = [ScreenFinding.ACCESSIBILITY_MISSING, ScreenFinding.SCREEN_RECORDING_MISSING]

    async def report(_recording: object) -> ScreenReport:
        return ScreenReport(tuple(ScreenCheck(ScreenCheckKind.MAC_BUILD, item) for item in found))

    asked: list[ScreenFix] = []
    ask = AsyncMock(side_effect=asked.append)
    sent: list[dict] = []
    with (
        patch.object(helper.sys, "platform", "linux"),
        patch.object(helper, "mac_report", AsyncMock()) as unused,
        patch.object(helper, "screen_report", AsyncMock(return_value=ScreenReport(()))),
    ):
        other = helper.Desktop(home, lambda _text: None, "1.0.0")
        other.do({"do": "check"})
        other.do({"do": "allow", "permission": "recording"})
        await asyncio.gather(*other.checks)
        assert other.snapshot()["setup"] is None and not unused.called
    with patch.object(helper.sys, "platform", "darwin"):
        desktop = helper.Desktop(home, lambda text: sent.append(json.loads(text)), "1.0.0")
    await desktop.load()
    assert sent[-1]["setup"]["state"] == "checking"

    async def settled(**command: object) -> dict:
        desktop.do(command)
        await asyncio.gather(*desktop.checks)
        return sent[-1]["setup"]

    with (
        patch.object(helper, "mac_report", report),
        patch.object(helper, "ask_mac_permission", ask),
    ):
        nothing = {"state": "open", "accessibility": False, "recording": False}
        assert await settled(do="check") == nothing
        count = len(sent)
        desktop.do({"do": "check"})
        desktop.do({"do": "check"})
        assert len(desktop.checks) == 1
        await asyncio.gather(*desktop.checks)
        assert len(sent) == count
        await settled(do="allow", permission="everything")
        assert not asked
        found.remove(ScreenFinding.ACCESSIBILITY_MISSING)
        assert await settled(do="allow", permission="accessibility") == {
            **nothing,
            "accessibility": True,
        }
        found.clear()
        desktop.notice = helper.PERMISSION_FIRST + " Then start sharing again."
        assert (await settled(do="allow", permission="recording"))["recording"]
        assert not desktop.notice
        assert asked == [ScreenFix.ACCESSIBILITY_SETTINGS, ScreenFix.SCREEN_RECORDING_SETTINGS]
        found.append(ScreenFinding.UNSIGNED_BUILD)
        assert await settled(do="check") == {**nothing, "state": "unsigned"}
        desktop.do({"do": "check"})
        await desktop.close()
        assert not desktop.checks


def check_names() -> None:
    folders = helper.named(["/a/Work", "/b/work", "/a/Work", "/c/" + "n" * 80])
    assert [folder.name for folder in folders] == ["Work", "work 2", "n" * 64]
    # The packaged program starts itself again, and Python starts this file.
    for name, packaged in (("DroverHandDesktop", True), ("DroverHandDesktop.exe", True), ("python3", False)):
        with patch.object(sys, "executable", f"/sample/{name}"):
            assert (helper.program() == [sys.executable]) is packaged, name


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--program", type=Path)
    parser.add_argument("--driver", action="store_true")
    options = parser.parse_args()
    source = Path(__file__).with_name("helper.py")
    command = [str(options.program)] if options.program else [sys.executable, "-B", str(source)]
    command.append("1.2.3")
    check_names()
    check_recording()
    for check in (
        check_answers,
        check_stop_before_start,
        check_retry,
        check_app_pairing,
        check_old_system,
        check_block,
        check_reasons,
        check_offline,
        check_setup,
    ):
        with tempfile.TemporaryDirectory() as home:
            await check(Path(home))
    # The driver can hold its program file for a moment after it ends.
    ways = [command] if WINDOWS else [command, [*command, helper.APP_PAIRING]]
    for way in ways:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
            await check_program(way, Path(home).resolve(), options.driver)
    print("pairing, folders, approvals, stop and removal passed")


if __name__ == "__main__":
    asyncio.run(main())
