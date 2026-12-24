"""Uses a real window on this Mac as a bot would, and reads in the window's own log what arrived.

It needs an unlocked desktop session with the Accessibility and Screen Recording permissions.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

from drover.desktop_screen import posix_host
from drover.desktop_screen import sentences as msg
from drover.desktop_screen.allowed_apps import AllowedApps
from drover.desktop_screen.codec import as_jpeg, as_png
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.driver_process import DriverProcess
from drover.desktop_screen.driver_screen import CuaDriverScreen
from drover.desktop_screen.driver_store import DriverStore
from drover.desktop_screen.jobs import ScreenJobs
from drover.desktop_screen.limits import ScreenLimits
from drover.desktop_screen.models import ScreenCaller

APP = "org.example.fixture"
CALLER = ScreenCaller("0" * 32, "This Mac", "Someone")
ROOT = {"run": "a" * 32, "conversation": "b" * 32}


class Check:
    def __init__(self, jobs: ScreenJobs, log: Path) -> None:
        self.jobs = jobs
        self.log = log
        self.window = ""
        self.tree = ""
        self.failed = 0

    async def find(self) -> None:
        for _ in range(20):
            listed = (await self.jobs.do("screen_windows", ROOT, CALLER)).result["windows"]
            ours = [item["id"] for item in listed if item["title"] == "Screen fixture"]
            if ours:
                self.window = ours[0]
                return
            await asyncio.sleep(0.5)
        raise LookupError(f"The window is not among {listed}")

    async def look(self, *, find: str | None = None, picture: bool = False) -> None:
        request = {**ROOT, "window": self.window, "treeOnly": not picture}
        if find is not None:
            request["find"] = find
        answer = await self.jobs.do("screen_look" if picture else "screen_tree", request, CALLER)
        self.tree = str(answer.result.get("tree"))

    def named(self, words: str) -> str:
        """The name in brackets of the one line that ends in or holds these words."""
        found = re.findall(rf"^\s*- \[(\w+)\] .*{re.escape(words)}", self.tree, re.MULTILINE)
        if len(found) != 1:
            raise LookupError(f"{len(found)} lines with {words}")
        return str(found[0])

    def lists(self, name: str, words: str) -> None:
        passed = words in self.tree
        self.failed += not passed
        print(f"{'ok' if passed else 'FAILED':13} {name}", flush=True)

    async def step(self, name: str, wanted: str, **step: object) -> None:
        """Does one step. Wanted is what the window logs last, or words that refuse the step."""
        self.log.write_text("")
        began = time.monotonic()
        request = {**ROOT, "window": self.window, "steps": [step], "settleMs": 250}
        answer = await self.jobs.do("screen_queue", request, CALLER)
        took = time.monotonic() - began
        # A step that needs the person comes back without the window.
        self.tree = str(answer.result.get("tree") or self.tree)
        logged = self.log.read_text().splitlines()
        names = answer.result.get("names") or []
        note = " ".join([str(answer.result.get("note") or ""), *map(str, names)]).strip()
        # The last thing the window noticed is what was asked for, or nothing reached it at all.
        passed = (
            bool(wanted) and wanted in note and not logged
            if note
            else logged[-1:] == ([wanted] if wanted else [])
        )
        self.failed += not passed
        print(f"{'ok' if passed else 'FAILED':6} {took:5.2f}s {name}", flush=True)
        if not passed:
            print(f"       wanted {wanted!r}, logged {logged[-4:]}, note {note!r}")


async def use_another_app() -> None:
    """A bot never acts in the window that the person is in, so the person is somewhere else."""
    subprocess.run(["open", "-a", "Calculator"], check=True)
    await asyncio.sleep(3)


async def use(check: Check) -> None:
    await use_another_app()
    await check.find()
    await check.look()
    print(check.tree[:1600])
    await check.step("press a button", "Press me 1", do="click", element=check.named('"Press me"'))
    await check.step(
        "type in a field", "Name Ada", do="type", element=check.named("(Name)"), text="Ada"
    )
    await check.step("type on where the keyboard is", "Name Ada L", do="type", text=" L")
    notes = check.named("(Notes)")
    await check.step(
        "type in a text view",
        "Notes one/two",
        do="type",
        element=notes,
        text="one\ntwo",
    )
    secret = check.named("(Secret)")
    long = "".join(f" {number}" for number in range(150))
    await check.step(
        "type a long text in a text view",
        f"Notes one/two{long}",
        do="type",
        element=notes,
        text=long,
    )
    await check.step(
        "leave a password field", msg.SECURE_FIELD_SENTENCE, do="type", element=secret, text="x"
    )
    await check.step(
        "choose in a pop-up button",
        "Color Blue",
        do="type",
        element=check.named("(Color)"),
        text="Blue",
    )
    await check.step(
        "name the choices", "Green", do="type", element=check.named("(Color)"), text="Pink"
    )
    await check.step(
        "set a slider", "Level 70", do="type", element=check.named("(Level)"), text="70"
    )
    await check.step("press a shortcut", "menu Save Copy", do="key", keys=["super", "s"])
    await check.step(
        "use a menu", "menu Export Report…", do="menu", path=["File", "Export Report…"]
    )
    await check.step(
        "use a menu in a menu", "menu Copy Link", do="menu", path=["File", "Share", "Copy Link"]
    )
    await check.step("name the menu items", "Save Copy", do="menu", path=["File", "Nothing"])
    await check.step(
        "leave the Apple menu", msg.REFUSED_MENU_SENTENCE, do="menu", path=["Apple", "Lock Screen"]
    )
    await check.step(
        "leave the trash", msg.REFUSED_MENU_SENTENCE, do="menu", path=["File", "Empty Trash…"]
    )
    await check.step(
        "hold a key on a button",
        "Press me 0",
        do="click_holding",
        element=check.named('"Press me"'),
        keys=["shift"],
    )
    await check.step("click a row", "rows 3", do="click", element=check.named('"Row 3"'))
    await check.step(
        "open a row", "opened 5", do="click", element=check.named('"Row 5"'), twice=True
    )
    await check.step(
        "add a row", "rows 5,7", do="click_holding", element=check.named('"Row 7"'), keys=["super"]
    )
    await check.step(
        "add up to a row",
        "rows 5,7,8,9",
        do="click_holding",
        element=check.named('"Row 9"'),
        keys=["shift"],
    )
    check.lists("list a row out of view without a name", '- AXStaticText = "Row 40"')
    await check.step(
        "scroll",
        "scrolled",
        do="scroll",
        element=check.named('"Row 6"'),
        direction="down",
        amount=5,
    )
    await check.step(
        "click a row after a scroll", "rows 12", do="click", element=check.named('"Row 12"')
    )
    await check.look(find='"Row 400"')
    check.lists("find a row far below", '"Row 400"')
    await check.look(picture=True)
    await check.step(
        "drag in a drawing", "box 220,180", do="touch", strokes=[drag((60, 302), (260, 462))]
    )
    await check.step(
        "type behind what a field holds",
        "Name Ada L.",
        do="type",
        element=check.named("(Name)"),
        text=".",
    )
    # Each piece of a long text lands behind the one before it.
    rest = " and more of it" * 6
    await check.step(
        "type a long text in a field",
        f"Name Ada L.{rest}",
        do="type",
        element=check.named("(Name)"),
        text=rest,
    )
    await use_another_app()
    await check.step(
        "leave the field", f"Notes one/two{long}.", do="type", element=notes, text="."
    )
    await check.step("click in a field", "", do="click", element=check.named("(Name)"))
    await check.step("type where that click went", f"Name Ada L.{rest}?", do="type", text="?")
    check.jobs.take_over = False
    await use_another_app()
    await check.look()
    await check.step(
        "type behind another app",
        f"Name Ada L.{rest}?!",
        do="type",
        element=check.named("(Name)"),
        text="!",
    )
    row = check.named('"Row 15"')
    await check.step("click behind another app", "rows 15", do="click", element=row)
    await check.step(
        "stay behind another app", "in the background", do="menu", path=["File", "Save Copy"]
    )
    row = check.named('"Row 16"')
    await check.step(
        "hold no keys behind another app",
        "in the background",
        do="click_holding",
        element=row,
        keys=["super"],
    )


def drag(start: tuple[int, int], end: tuple[int, int]) -> dict[str, object]:
    return {"points": [{"x": x, "y": y} for x, y in (start, end)], "ms": 500}


async def main(app: Path, log: Path, driver: Path) -> int:
    if (
        not posix_host.macos_accessibility_allowed()
        or not posix_host.macos_screen_recording_allowed()
    ):
        print("This program needs the Accessibility and Screen Recording permissions.")
        return 1
    if posix_host.macos_is_locked():
        print("The screen is locked.")
        return 1
    pin = DriverPin.read()
    store = DriverStore(pin, "macos", driver)
    program = await store.ready()
    arguments, environment = pin.launch(store.artifact)
    process = await DriverProcess.start(program, arguments, environment)
    await process.initialize("0.0.0", 30)
    system = replace(posix_host.screen_system(system="macos"), as_png=as_png, as_jpeg=as_jpeg)
    screen = CuaDriverScreen(process, system)
    allowed = AllowedApps()
    allowed.add(APP, "Fixture")
    jobs = ScreenJobs(screen, limits=ScreenLimits.for_platform("macos"), allowed=allowed)
    jobs.take_over = True
    check = Check(jobs, log)
    log.write_text("")
    subprocess.run(["open", "-n", str(app), "--args", str(log)], check=True)
    try:
        async with asyncio.timeout(150):
            while "ready" not in log.read_text():
                await asyncio.sleep(0.1)
            await asyncio.sleep(1)
            await use(check)
    finally:
        subprocess.run(["pkill", "-f", str(app)], check=False)
        jobs.dispose()
        await screen.aclose()
    print("All steps reached the window." if not check.failed else f"{check.failed} steps failed.")
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(*map(Path, sys.argv[1:4]))))
