"""Walks through the main screens of the app as a person would, and saves a picture of each one.

    session.sh /usr/bin/python3 journey.py PROGRAM PICTURES [--mode dark] [--screen]

It finds the controls the way assistive software does and uses the mouse and the keyboard. The app
talks to the sample server of client/windows/tools. --screen also shares the screen of the session,
which downloads the pinned driver. session.sh keeps all of it away from a person's own desktop.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, TypeVar

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib

Found = TypeVar("Found")
SAMPLE = Path(__file__).resolve().parents[2] / "windows/tools/sample.mjs"
APP_ID = "com.forresttechnologies.drover.client"
WIDTH, HEIGHT = 1180, 840


class Journey:
    def __init__(self, program: Path, pictures: Path, mode: str, port: int) -> None:
        self.program = program
        self.pictures = pictures
        self.mode = mode
        self.port = port
        self.window = ""
        self.server_log = pictures / f"server-{mode}.log"
        self.app_log = pictures / f"app-{mode}.log"
        self.server = subprocess.Popen(
            ["node", str(SAMPLE), str(port)],
            stdout=self.server_log.open("w"),
            env={**os.environ, "SAMPLE_MODE": mode},
        )
        # What the app announces when the text of a field changes.
        self.announced: list[str] = []
        self.listener = Atspi.EventListener.new(lambda event: self.announced.append(str(event.any_data)))
        self.listener.register("object:text-changed")
        self.app = self.start()

    def start(self) -> subprocess.Popen[bytes]:
        app = subprocess.Popen(
            [str(self.program)], stdout=self.app_log.open("ab"), stderr=subprocess.STDOUT
        )
        self.app = app
        self.window = self.wait("the window", self.find_window, 40)
        xdotool("windowsize", "--sync", self.window, str(WIDTH), str(HEIGHT))
        return app

    def find_window(self) -> str:
        shown = xdotool("search", "--onlyvisible", "--pid", str(self.app.pid), check=False)
        return shown.split("\n")[0]

    # -- reading the app

    def tree(self) -> Iterator[Any]:
        for index in range(Atspi.get_desktop_count()):
            desktop = Atspi.get_desktop(index)
            for child in children(desktop):
                if child.get_process_id() == self.app.pid:
                    # What was read before can be out of date.
                    child.set_cache_mask(Atspi.Cache.NONE)
                    yield from walk(child)

    def find(self, name: str, role: str = "", *, seconds: float = 20) -> Any:
        """The first control that shows this name. ``role`` is a name such as "button"."""

        def look() -> Any:
            for item in self.tree():
                if fnmatch.fnmatchcase(label(item), name) and role in item.get_role_name():
                    if item.get_state_set().contains(Atspi.StateType.SHOWING):
                        return item
            return None

        return self.wait(f"'{name}'", look, seconds)

    def shows(self, name: str) -> bool:
        return any(fnmatch.fnmatchcase(label(item), name) for item in self.tree())

    def wait(self, what: str, test: Callable[[], Found], seconds: float = 20) -> Found:
        end = time.monotonic() + seconds
        while True:
            if self.app.poll() is not None:
                raise SystemExit(f"The app ended with {self.app.returncode} while waiting for {what}.")
            try:
                found = test()
            except GLib.Error:
                # A control went away while it was read.
                found = None  # type: ignore[assignment]
            if found:
                return found
            if time.monotonic() > end:
                self.picture("failed")
                for item in self.tree():
                    print(f"{item.get_role_name()}: {label(item)!r} {bounds(item)}")
                raise SystemExit(f"Timed out waiting for {what}.")
            time.sleep(0.2)

    def wait_server(self, line: str, seconds: float = 20) -> None:
        self.wait(
            f"the server to log '{line}'",
            lambda: re.search(line, self.server_log.read_text()),
            seconds,
        )

    # -- using the app

    def press(self, name: str, role: str = "") -> None:
        """Clicks the middle of a control, once it stands still."""
        place = None
        while place != (place := bounds(item := self.find(name, role))):
            time.sleep(0.25)
        self.click(item)

    def click(self, item: Any) -> None:
        left, top, width, height = bounds(item)
        end = time.monotonic() + 20
        while top < 0 or top + height > HEIGHT:
            if time.monotonic() > end:
                raise SystemExit(f"'{label(item)}' did not come into view.")
            # GTK 4 shows a control to nobody who asks, so the wheel does it, as for a person.
            self.click_at(left + width // 2, HEIGHT // 2, "4" if top < 0 else "5")
            time.sleep(0.2)
            left, top, width, height = bounds(item)
        self.click_at(left + width // 2, top + height // 2)

    def click_at(self, x: int, y: int, button: str = "1") -> None:
        # In the window. xdotool counts the title bar twice when it says where the window is.
        xdotool("mousemove", "--window", self.window, str(x), str(y))
        time.sleep(0.1)
        xdotool("click", button)

    def type(self, name: str, text: str, *, shows: str = "") -> None:
        """Types into a field with the keyboard. Shift+Enter starts a new line."""
        self.press(name, "text")
        self.wait(f"the focus in '{name}'", lambda: self.has_focus(name))
        for index, line in enumerate(text.split("\n")):
            if index:
                xdotool("key", "shift+Return")
            xdotool("type", "--delay", "8", line)
        self.wait(f"the text in '{name}'", lambda: self.value(name) == (shows or text))

    def type_secret(self, name: str, text: str) -> None:
        """No other program may read what a hidden field holds, or hear it while the person types."""
        self.hear()
        self.announced.clear()
        self.type(name, text, shows="•" * len(text))
        self.hear()
        if set("".join(self.announced)) != {"•"}:
            raise SystemExit(f"'{name}' announced {self.announced}.")
        field = self.find(name, "text")
        for size in (Atspi.TextGranularity.CHAR, Atspi.TextGranularity.WORD, Atspi.TextGranularity.LINE):
            read = Atspi.Text.get_string_at_offset(field, len(text) - 1, size).content
            if set(read) != {"•"}:
                raise SystemExit(f"'{name}' gave {read!r} for {size}.")

    def hear(self) -> None:
        time.sleep(0.5)
        while GLib.MainContext.default().iteration(False):
            pass

    def has_focus(self, name: str) -> bool:
        return self.find(name, "text").get_state_set().contains(Atspi.StateType.FOCUSED)

    def value(self, name: str) -> str:
        # The method of the same name on the control itself is an older one without a range.
        return Atspi.Text.get_text(self.find(name, "text"), 0, -1)

    def picture(self, name: str) -> None:
        time.sleep(0.5)
        subprocess.run(
            ["import", "-window", "root", str(self.pictures / f"{self.mode}-{name}.png")], check=True
        )

    def resize(self, width: int) -> None:
        xdotool("windowsize", "--sync", self.window, str(width), str(HEIGHT))
        time.sleep(1)

    def close(self) -> None:
        """Closes the window as its button does. The desktop control program ends with it."""
        subprocess.run(["wmctrl", "-i", "-c", hex(int(self.window))], check=True)
        if self.app.wait(15):
            raise SystemExit(f"The app ended with {self.app.returncode}.")
        end = time.monotonic() + 10
        while subprocess.run(["pgrep", "-x", "DroverHandDeskt"], stdout=subprocess.DEVNULL).returncode == 0:
            if time.monotonic() > end:
                raise SystemExit("Desktop control outlived the app.")
            time.sleep(0.2)

    # -- the way through the app

    def walk(self, screen: bool) -> None:
        self.type("Server address", f"http://127.0.0.1:{self.port}")
        self.picture("01-connect")
        self.press("Connect", "button")
        self.type("Email address", "sample@example.test")
        # Also between the edge of a field and its text.
        left, top, _, _ = bounds(self.find("Password", "text"))
        self.click_at(left, top - 5)
        self.wait("the focus in 'Password'", lambda: self.has_focus("Password"))
        self.type_secret("Password", "sample-password")
        self.picture("02-sign-in")
        self.press("Sign in", "button")
        self.wait_server("signed in")
        self.wait_server("session")
        self.find("Chats", "button")
        self.picture("03-chats")

        self.press("*Sample Planner*", "button")
        self.find("*northern trail is closed*")
        # Without Intl the engine ignores how a date is asked for.
        self.find("December 18, 2026")
        self.type("Message*", "A message from\nthe Linux app")
        self.picture("04-composer")
        xdotool("key", "Return")
        self.wait_server(r'message "A message from\\nthe Linux app"')
        self.wait_server("reply streamed")
        self.find("*over one open connection*")
        self.wait("the message field to empty", lambda: not self.value("Message*").strip())
        self.picture("05-reply")

        # Typing @ offers the bot's skills, and pressing one puts its name in the message.
        self.press("Message*", "text")
        xdotool("type", "@")
        self.find("Skill trail-check,*")
        self.picture("05-skills")
        xdotool("type", "tr")
        self.press("Skill trail-check,*, 1 of 1")
        self.wait("the skill in the message", lambda: self.value("Message*").strip() == "@trail-check")
        self.press("Send", "button")
        self.wait_server("message names a skill")

        if not self.shows("Projects"):
            self.press("More", "button")
        for tab in ("Projects", "Knowledge", "Crew", "Connections", "Settings", "Computers"):
            self.press(tab, "button")
            time.sleep(1)
            self.picture(f"06-{tab.lower()}")
        self.resize(420)
        self.find("Reload your computers", "button")
        self.picture("06-narrow")
        self.resize(WIDTH)
        self.press("Settings", "button")
        for opens, closes, name in (
            ("Change password*", "Keep password", "password"),
            ("About", "Close About", "about"),
        ):
            self.press(opens, "button")
            self.find(closes, "button")
            self.picture(f"06-dialog-{name}")
            self.press(closes, "button")
            self.wait(f"the {name} dialog to close", lambda closes=closes: not self.shows(closes))

        self.press("Computers", "button")
        self.press("Pair this computer", "button")
        self.wait_server("paired linux")
        self.find("Start sharing", "button")
        self.picture("07-paired")
        if screen:
            # What a switch is called there.
            self.press("Screen", "check box")
            self.press("Start sharing", "button")
            # The first session downloads the pinned driver.
            self.wait_server(r"shared screen \d+x\d+", 120)
            self.find("Stop sharing", "button")
            self.picture("08-sharing")
            self.press("Pause screen", "button")
            self.find("Resume screen", "button")
            self.resize(420)
            self.picture("09-narrow-sharing")
            self.resize(WIDTH)
            self.press("Stop sharing", "button")
            self.find("Stopped. No access is active.")

        # A second start shows the window that is open.
        subprocess.run([str(self.program)], check=True, timeout=15)
        subprocess.run([str(self.program), f"{APP_ID}://unknown"], check=True, timeout=15)
        if self.find_window() != self.window or self.app.poll() is not None:
            raise SystemExit("A second start replaced the window.")
        self.close()

        # The next start keeps the sign-in and the pairing.
        self.start()
        self.find("Chats", "button")
        self.press("Computers", "button")
        self.find("Start sharing", "button")
        self.picture("10-restored")
        self.press("Settings", "button")
        self.press("Sign out", "button")
        self.find("Server address")
        self.close()

    def end(self) -> None:
        for process in (self.app, self.server):
            if process.poll() is None:
                process.kill()
                process.wait()
        print(self.server_log.read_text())
        print("\n".join(self.app_log.read_text(errors="replace").splitlines()[-60:]))


def xdotool(*words: str, check: bool = True) -> str:
    done = subprocess.run(["xdotool", *words], check=check, stdout=subprocess.PIPE, text=True)
    return done.stdout.strip()


def children(item: Any) -> Iterator[Any]:
    for index in range(item.get_child_count()):
        child = item.get_child_at_index(index)
        if child:
            yield child


def walk(item: Any) -> Iterator[Any]:
    yield item
    for child in children(item):
        yield from walk(child)


def label(item: Any) -> str:
    return item.get_name() or ""


def bounds(item: Any) -> tuple[int, int, int, int]:
    """Where it is in its window."""
    component = item.get_component_iface()
    if not component:
        return 0, 0, 0, 0
    place = component.get_extents(Atspi.CoordType.WINDOW)
    return place.x, place.y, place.width, place.height


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("program", type=Path)
    parser.add_argument("pictures", type=Path)
    parser.add_argument("--mode", choices=("light", "dark"), default="light")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--screen", action="store_true")
    given = parser.parse_args()
    if os.environ.get("XDG_CURRENT_DESKTOP") != "X-Generic":
        # The app would use the sign-in of the person who runs this.
        raise SystemExit("Start this with session.sh.")
    given.pictures.mkdir(parents=True, exist_ok=True)
    journey = Journey(given.program, given.pictures, given.mode, given.port)
    try:
        journey.walk(given.screen)
    finally:
        journey.end()
    print(f"The {given.mode} journey passed.")


if __name__ == "__main__":
    sys.exit(main())
