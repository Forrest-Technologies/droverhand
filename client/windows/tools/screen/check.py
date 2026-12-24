"""Uses a real window on this computer as a bot would, and reads in the window's own log what arrived.

check.ps1 builds the window and starts this. It needs an unlocked desktop session.
"""

from __future__ import annotations

import asyncio
import ctypes
import re
import subprocess
import sys
import time
from ctypes import wintypes
from dataclasses import replace
from pathlib import Path
from typing import Any

from drover.desktop_screen import sentences as msg
from drover.desktop_screen import windows_host
from drover.desktop_screen.allowed_apps import AllowedApps
from drover.desktop_screen.codec import as_jpeg, as_png
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.driver_process import DriverAnswer, DriverProcess
from drover.desktop_screen.driver_screen import CuaDriverScreen
from drover.desktop_screen.driver_store import DriverStore
from drover.desktop_screen.jobs import ScreenJobs
from drover.desktop_screen.limits import ScreenLimits
from drover.desktop_screen.models import ScreenCaller

CALLER = ScreenCaller("0" * 32, "This computer", "Someone")
ROOT = {"run": "a" * 32, "conversation": "b" * 32}
IN_BACKGROUND = "in the background"
# In a picture of the window, on row 3.
PLACE_IN_ROWS = (452, 196)


class Check:
    def __init__(self, jobs: ScreenJobs, app: Path, log: Path) -> None:
        self.jobs = jobs
        self.app = app
        self.log = log
        self.window = ""
        self.tree = ""
        self.failed = 0
        self.refusals: list[tuple[str, ...]] = []
        self.other: subprocess.Popen[bytes] | None = None

    async def find(self) -> None:
        for _ in range(20):
            listed = (await self.jobs.do("screen_windows", ROOT, CALLER)).result["windows"]
            ours = [item["id"] for item in listed if item["title"] == "Screen fixture"]
            if ours:
                self.window = ours[0]
                return
            await asyncio.sleep(0.5)
        raise LookupError(f"The window is not among {listed}")

    async def look(self, *, picture: bool = False) -> None:
        request = {**ROOT, "window": self.window, "treeOnly": not picture}
        answer = await self.jobs.do("screen_look" if picture else "screen_tree", request, CALLER)
        self.tree = str(answer.result.get("tree"))

    async def use_another_app(self) -> None:
        """A bot never acts in the window that the person is in, so the person is somewhere else."""
        self.end_other()
        self.other = subprocess.Popen([self.app, "other"])
        await asyncio.sleep(1.5)

    def end_other(self) -> None:
        if self.other is not None:
            self.other.kill()
            self.other.wait()

    async def step(self, name: str, wanted: str, **step: object) -> None:
        """Does one step. Wanted is what the window logs last, or words that refuse the step.

        A value that starts with # stands for the number of the one line of the tree with it.
        """
        for key, value in step.items():
            if isinstance(value, str) and value.startswith("#"):
                step[key] = self.named(value[1:])
        if step.get("strokes"):
            step["strokes"] = [{"points": [*map(self.place, step["strokes"])], "ms": 500}]
        self.log.write_text("")
        self.refusals.clear()
        began = time.monotonic()
        request = {**ROOT, "window": self.window, "steps": [step], "settleMs": 250}
        answer = await self.jobs.do("screen_queue", request, CALLER)
        took = time.monotonic() - began
        # A step that needs the person comes back without the window.
        self.tree = str(answer.result.get("tree") or self.tree)
        logged = self.log.read_text(encoding="utf8").splitlines()
        names = answer.result.get("names") or []
        note = " ".join([str(answer.result.get("note") or ""), *map(str, names)]).strip()
        # The last thing the window noticed is what was asked for, or nothing reached it at all.
        passed = wanted in note and not logged if note else logged[-1:] == [wanted]
        self.failed += not passed
        print(f"{'ok' if passed else 'FAILED':6} {took:5.2f}s {name}", flush=True)
        if not passed:
            print(f"       wanted {wanted!r}, logged {logged[-4:]}, note {note!r}", flush=True)
            print(f"       the driver said {self.refusals}", flush=True)
            print(re.sub(r"\n.*ListItem.*", "", self.tree), flush=True)

    def expect(self, name: str, passed: bool) -> None:
        self.failed += not passed
        print(f"{'ok' if passed else 'FAILED':6}       {name}", flush=True)

    def place(self, place: str | tuple[int, int]) -> dict[str, object]:
        if isinstance(place, str):
            return {"element": self.named(place[1:])}
        return {"x": place[0], "y": place[1]}

    def named(self, words: str) -> str:
        """The number in brackets of the one line that holds these words. A missing one fails later."""
        found = re.findall(rf"^\s*- \[(\w+)\] {re.escape(words)}", self.tree, re.MULTILINE)
        if len(found) != 1:
            print(f"       {len(found)} lines with {words}", flush=True)
        return str(found[0]) if found else "99999"


class _Thread(ctypes.Structure):
    """GUITHREADINFO"""

    _fields_ = (
        ("size", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("windows", wintypes.HWND * 6),
        ("caret", wintypes.RECT),
    )


def in_a_menu() -> bool:
    """Whether a menu has the keyboard of the window in front."""
    thread = _Thread(ctypes.sizeof(_Thread))
    if not ctypes.windll.user32.GetGUIThreadInfo(0, ctypes.byref(thread)):
        raise ctypes.WinError()
    return bool(thread.flags & 0x4)


async def use(check: Check) -> None:
    await check.use_another_app()
    await check.find()
    await check.look()
    step = check.step
    await step("press a button", "Press me alone", do="click", element='#Button "Press me"')
    await step("type in a field", "Name Ada", do="type", element='#Edit "Name"', text="Ada")
    await step(
        "leave a password field",
        msg.SECURE_FIELD_SENTENCE,
        do="type",
        element='#Edit "Secret"',
        text="x",
    )
    color, level = '#ComboBox "Color"', '#Slider "Level"'
    await step("choose in a list", "Color Blue", do="type", element=color, text="Blue")
    await step("name the choices", "Green", do="type", element=color, text="Pink")
    await step("set a slider", "Level 70", do="type", element=level, text="70")
    await step("click a row", "rows 3", do="click", element='#ListItem "Row 3"')
    await step(
        "drag over rows",
        "rows 2,3,4",
        do="touch",
        strokes=['#ListItem "Row 2"', '#ListItem "Row 4"'],
    )
    await step("start with one row", "rows 5", do="click", element='#ListItem "Row 5"')
    await step(
        "add a row", "rows 5,7", do="click_holding", element='#ListItem "Row 7"', keys=["ctrl"]
    )
    await step(
        "add up to a row",
        "rows 7,8,9",
        do="click_holding",
        element='#ListItem "Row 9"',
        keys=["shift"],
    )
    await step(
        "hold a key on a button",
        "Press me with Shift",
        do="click_holding",
        element='#Button "Press me"',
        keys=["shift"],
    )
    await step(
        "leave the Windows key",
        msg.WINDOWS_HELD_KEYS_SENTENCE,
        do="click_holding",
        element='#Button "Press me"',
        keys=["super"],
    )
    # The window has a password field, and an item can paste.
    await step(
        "leave a menu near a password",
        msg.WINDOWS_SECURE_MENU_SENTENCE,
        do="menu",
        path=["File", "Save Copy"],
    )


async def use_menus(check: Check) -> None:
    step = check.step
    await check.use_another_app()
    await check.find()
    await check.look()
    await step("use a menu", "menu Save Copy", do="menu", path=["File", "Save Copy"])
    await step(
        "use an item with a shortcut",
        "menu Export Report\u2026",
        do="menu",
        path=["File", "Export Report\u2026"],
    )
    await step(
        "use a menu in a menu", "menu Copy Link", do="menu", path=["File", "Share", "Copy Link"]
    )
    await step("miss a menu item", "Save Copy", do="menu", path=["File", "Nothing"])
    await step(
        "miss an item in a menu in a menu", "Copy Link", do="menu", path=["File", "Share", "No"]
    )
    check.expect("leave no menu open", not in_a_menu())
    await step(
        "leave a menu on the way", msg.OPENS_A_MENU_SENTENCE, do="menu", path=["File", "Share"]
    )
    await step(
        "press no item on the way",
        msg.OPENS_NO_MENU_SENTENCE,
        do="menu",
        path=["File", "Save Copy", "Copy Link"],
    )
    check.expect("leave no menu open again", not in_a_menu())
    await step(
        "leave the recycle bin",
        msg.REFUSED_MENU_SENTENCE,
        do="menu",
        path=["File", "Empty Recycle Bin"],
    )
    await check.look(picture=True)
    await check.use_another_app()
    check.jobs.take_over = False
    await step("stay behind another app", IN_BACKGROUND, do="menu", path=["File", "Save Copy"])
    await step(
        "hold no keys behind another app",
        IN_BACKGROUND,
        do="click_holding",
        element='#ListItem "Row 9"',
        keys=["ctrl"],
    )
    await step("click behind another app", "rows 6", do="click", element='#ListItem "Row 6"')
    await check.look(picture=True)
    x, y = PLACE_IN_ROWS
    await step("click a place behind another app", "rows 3", do="click", x=x, y=y)
    await step("open a row", "opened 5", do="click", element='#ListItem "Row 5"', twice=True)


async def main(app: Path, log: Path, driver: Path) -> int:
    if windows_host.is_locked():
        print("The screen is locked.")
        return 1
    pin = DriverPin.read()
    store = DriverStore(pin, pin.this_system(), driver)
    program = await store.ready()
    arguments, environment = pin.launch(store.artifact)
    process = await DriverProcess.start(program, arguments, environment)
    await process.initialize("0.0.0", 30)
    ask = process.call

    async def call(*asked: Any) -> DriverAnswer:
        answer = await ask(*asked)
        if answer.is_error:
            check.refusals.append(answer.texts)
        return answer

    process.call = call
    screen = CuaDriverScreen(
        process, replace(windows_host.screen_system(), as_png=as_png, as_jpeg=as_jpeg)
    )
    allowed = AllowedApps()
    allowed.add("fixture", "Fixture")
    jobs = ScreenJobs(screen, limits=ScreenLimits.for_platform("windows"), allowed=allowed)
    check = Check(jobs, app, log)
    try:
        async with asyncio.timeout(180):
            for work, more in ((use, []), (use_menus, ["plain"])):
                jobs.take_over = True
                log.write_text("")
                window = subprocess.Popen([app, *more, str(log)])
                try:
                    while "ready" not in log.read_text(encoding="utf8"):
                        await asyncio.sleep(0.1)
                    await work(check)
                finally:
                    window.kill()
                    window.wait()
                    check.end_other()
    finally:
        jobs.dispose()
        await screen.aclose()
    print("All steps reached the window." if not check.failed else f"{check.failed} steps failed.")
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(*map(Path, sys.argv[1:4]))))
