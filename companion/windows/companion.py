"""Windows companion. Pair once, choose access for each attended session."""

import asyncio
import os
import socket
import tkinter as tk
import winreg
from collections.abc import Awaitable, Callable
from pathlib import Path
from tkinter import filedialog, messagebox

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

TITLE = "DroverHand Companion"
DARK = ("#16181C", "#24282E", "#EDEEF0", "#B6BAC2", "#F08D5F")
LIGHT = ("#F6F6F7", "#EEEEF0", "#131518", "#454A53", "#A24A1C")


def palette() -> tuple[str, ...]:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            if winreg.QueryValueEx(key, "AppsUseLightTheme")[0]:
                return LIGHT
    except OSError:
        pass
    return DARK


class Companion:
    def __init__(self, root: tk.Tk, home: Path) -> None:
        self.root = root
        self.home = home
        self.tokens = FileTokenStore(home / "pairing.json")
        self.person: ConnectorCredential | None = None
        self.host: DesktopScreenHost | None = None
        self.task: asyncio.Task[None] | None = None
        self.closing = False
        self.folder = ""
        self.bg, self.card, self.text, self.muted, self.accent = palette()
        root.title(TITLE)
        root.iconbitmap(str(Path(__file__).with_name("DroverHand.ico")))
        root.configure(bg=self.bg)
        root.minsize(360, 480)
        root.geometry("460x640")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.area = tk.Frame(root, bg=self.bg)
        self.area.pack(fill="both", expand=True, padx=22, pady=18)
        self.status = tk.StringVar()
        self.address = tk.StringVar()
        self.code = tk.StringVar()
        self.screen = tk.BooleanVar()
        self.foreground = tk.BooleanVar()
        self.prompt_id: str | None = None
        root.bind("<Configure>", self.resize)

    def resize(self, event: tk.Event) -> None:
        if event.widget == self.root:
            for widget in self.area.winfo_children():
                if isinstance(widget, (tk.Label, tk.Checkbutton)):
                    widget.configure(wraplength=max(240, event.width - 82))

    def clear(self, heading: str) -> None:
        self.root.title(TITLE)
        for child in self.area.winfo_children():
            child.destroy()
        self.label(heading, title=True)

    def label(self, value: str, title: bool = False) -> tk.Label:
        label = tk.Label(
            self.area,
            text=value,
            bg=self.bg,
            fg=self.text if title else self.muted,
            font=("Segoe UI", 17, "bold") if title else ("Segoe UI", 11),
            anchor="w",
            justify="left",
            wraplength=max(278, self.root.winfo_width() - 82),
        )
        label.pack(fill="x", pady=4)
        return label

    def button(
        self, name: str, action: Callable[[], object], primary: bool = False
    ) -> tk.Button:
        button = tk.Button(
            self.area,
            text=name,
            command=action,
            relief="flat",
            bd=0,
            pady=8,
            font=("Segoe UI", 11, "bold"),
            bg=self.accent if primary else self.card,
            fg=self.bg if primary else self.text,
            activebackground=self.muted,
            activeforeground=self.bg,
            highlightcolor=self.accent,
        )
        button.pack(fill="x", pady=4)
        button.bind("<Return>", lambda _: button.invoke())
        return button

    def field(self, name: str, var: tk.StringVar, secret: bool = False) -> tk.Entry:
        self.label(name)
        field = tk.Entry(
            self.area,
            textvariable=var,
            show="•" if secret else "",
            bg=self.card,
            fg=self.text,
            insertbackground=self.text,
            font=("Segoe UI", 12),
        )
        field.pack(fill="x", ipady=7, pady=(0, 8))
        return field

    def option(self, name: str, var: tk.BooleanVar) -> tk.Checkbutton:
        item = tk.Checkbutton(
            self.area,
            text=name,
            variable=var,
            anchor="w",
            justify="left",
            bg=self.bg,
            fg=self.text,
            selectcolor=self.card,
            activebackground=self.bg,
            activeforeground=self.text,
            font=("Segoe UI", 11),
            wraplength=max(278, self.root.winfo_width() - 82),
        )
        item.pack(fill="x", pady=5)
        return item

    def idle(self, notice: str = "") -> None:
        self.screen.set(False)
        self.foreground.set(False)
        self.folder = ""
        if not self.person:
            self.clear("Pair this computer")
            self.label(
                "In DroverHand, open Computers and choose Add a computer. Enter the server and one-time code here."
            )
            server = self.field("Server address", self.address)
            code = self.field("Pairing code", self.code, True)
            server.bind("<Return>", lambda _: code.focus_set())
            code.bind("<Return>", lambda _: self.pair())
            self.button("Pair computer", self.pair, True)
            server.focus_set()
        else:
            self.clear("Share this computer")
            person = self.person
            self.label(f"{person.account_name} in {person.space_name}\n{person.origin}")
            screen = self.option("Allow screen access for this session", self.screen)
            foreground = self.option(
                "Allow control of the mouse and keyboard", self.foreground
            )
            foreground.configure(state="disabled")

            def changed() -> None:
                self.foreground.set(False)
                foreground.configure(
                    state="normal" if self.screen.get() else "disabled"
                )

            screen.configure(command=changed)
            self.folder_button = self.button("Choose a folder", self.choose)
            self.path = self.label("No folder or command access.")
            self.button("Start session", self.start, True)
            self.button("Unpair computer", self.unpair)
        self.status.set(notice)
        self.label("").configure(textvariable=self.status)

    def choose(self) -> None:
        if self.folder:
            self.folder = ""
        else:
            self.folder = (
                filedialog.askdirectory(parent=self.root, mustexist=True) or ""
            )
        self.folder_button.configure(
            text="Remove folder" if self.folder else "Choose a folder"
        )
        self.path.configure(text=self.folder or "No folder or command access.")

    def pair(self) -> None:
        origin, refusal = check_origin(self.address.get())
        code = self.code.get().strip()
        if not origin or not code:
            self.status.set(refusal or "Enter the code from Computers.")
            return
        self.code.set("")
        self.address.set(origin)
        self.launch("Pairing computer", lambda: self.register(origin, code))

    async def register(self, origin: str, code: str) -> None:
        async with ConnectorApi(origin, self.tokens) as api:
            await api.pair(code, socket.gethostname(), platform_name(), "0.1.0")

    def unpair(self) -> None:
        if self.person and messagebox.askyesno(
            TITLE,
            "Remove this pairing from DroverHand?",
            default="no",
            parent=self.root,
        ):
            self.launch("Removing pairing", self.remove)

    async def remove(self) -> None:
        assert self.person
        async with ConnectorApi(self.person.origin, self.tokens) as api:
            await api.remove_self()

    def start(self) -> None:
        if not self.screen.get() and not self.folder:
            self.status.set("Choose screen access or a folder first.")
            return
        if self.folder and not messagebox.askyesno(
            TITLE,
            "Allowed bots can read and change files here and run commands as you. "
            "Commands can access other files on this computer. Continue?\n\n"
            + self.folder,
            default="no",
            parent=self.root,
        ):
            return
        self.launch("Starting session", self.share)

    def launch(self, title: str, action: Callable[[], Awaitable[None]]) -> None:
        if self.task is not None:
            return
        self.clear(title)
        self.status.set("")
        self.button("Stop", self.stop, True)
        self.task = asyncio.create_task(self.perform(action))
        self.task.add_done_callback(self.finished)

    def finished(self, task: asyncio.Task[None]) -> None:
        if self.task is task and task.cancelled() and not self.closing:
            self.task = None
            self.idle("Stopped.")

    async def perform(self, action: Callable[[], Awaitable[None]]) -> None:
        notice = ""
        try:
            await action()
        except ConnectorRemovedError:
            notice = "Pairing removed. Add the computer again in DroverHand."
        except ConnectorRefusedError as error:
            notice = str(error)[:240]
        except asyncio.CancelledError:
            notice = "Stopped. No access is active."
        except Exception:  # noqa: BLE001 - keep transport and driver details out of the UI
            notice = "Could not connect. Check your server and Windows permissions."
        finally:
            if not self.closing:
                await self.load(notice)
            self.task = None

    async def load(self, notice: str = "") -> None:
        try:
            self.person = await self.tokens.load()
            self.idle(notice)
        except (OSError, ConnectorRefusedError):
            self.clear("Pairing unavailable")
            self.label(
                "Windows could not read this account’s pairing. Check your file permissions."
            )

    def stop(self) -> None:
        if self.host:
            self.host.pause()
        if self.task and not self.task.cancelling():
            self.task.cancel()

    def close(self) -> None:
        self.closing = True
        self.stop()

    async def share(self) -> None:
        assert self.person
        person = self.person
        folders = (
            [ConnectorFolder(Path(self.folder).name, self.folder)]
            if self.folder
            else []
        )
        guard = FolderGuard(folders, str(self.home))
        settings = ConnectorSettings(guard.folders, version="0.1.0")
        bridge = None
        try:
            if self.screen.get():
                self.host = create_host()
                await self.host.open(person.account_name)
                await self.host.set_allowed(True)
                if self.host.jobs is None:
                    state = self.host.state
                    raise ConnectorRefusedError(
                        state.problem
                        or "Screen unavailable. "
                        + state.readiness.value.replace("_", " ")
                    )
                await self.host.set_take_over(self.foreground.get())
                bridge = DesktopConnector(self.host, person.connector_id)
            async with ConnectorApi(person.origin, self.tokens) as api:

                def make_loop() -> ConnectorLoop:
                    return ConnectorLoop(
                        api, settings, guard, self.tokens, screen=bridge
                    )

                runner = ConnectorLoopRunner(make_loop, asyncio.Event())
                try:
                    if self.host:
                        self.host.reconnect = runner.reconnect
                    await runner.start()
                    self.active()
                    while not runner.failed.is_set():
                        self.refresh()
                        await asyncio.sleep(0.1)
                    if runner.failure:
                        raise runner.failure
                finally:
                    if self.host:
                        self.host.reconnect = None
                    await runner.stop()
        finally:
            if self.host:
                host, self.host = self.host, None
                try:
                    await host.close()
                finally:
                    host.dispose()

    def active(self) -> None:
        assert self.person
        self.clear("Session started")
        self.label(self.person.origin)
        self.button("Stop session", self.stop, True)
        self.button("Minimize to taskbar", self.root.iconify)
        if self.folder:
            self.label(f"Files and commands enabled\n{self.folder}")
        self.prompt_id = None
        if self.host:
            self.activity = self.label("")
            self.pause = self.button("Pause screen", self.toggle)
            self.prompt = self.label("")
            self.responses: list[tk.Button] = []

    def toggle(self) -> None:
        if self.host:
            if self.host.state.paused:
                self.host.resume()
            else:
                self.host.pause()

    def refresh(self) -> None:
        if not self.host:
            return
        state = self.host.state
        text = "Screen paused" if state.paused else "Screen available"
        if state.in_use and not state.paused:
            text = f"{state.bot or 'A bot'} is using {state.app or 'the screen'}."
        if state.esc_stops and not state.paused:
            text += "   Press Esc to pause."
        self.activity.configure(text=state.problem or text)
        self.pause.configure(text="Resume screen" if state.paused else "Pause screen")
        request = state.asking[0] if state.asking and not state.paused else None
        if self.prompt_id == (request.id if request else None):
            return
        self.prompt_id = request.id if request else None
        for button in self.responses:
            button.destroy()
        self.responses.clear()
        self.root.title(TITLE)
        self.prompt.configure(text="")
        if request:
            self.root.title("Approval needed - " + TITLE)
            self.prompt.configure(text=f"Allow {request.bot} to use {request.app}?")
            choices = [
                ("Deny", ScreenAppAnswer.DONT_ALLOW),
                ("Allow once", ScreenAppAnswer.ALLOW_ONCE),
            ]
            if request.can_remember:
                choices.append(
                    ("Allow app for this session", ScreenAppAnswer.ALWAYS_ALLOW)
                )
            for name, answer in choices:
                self.responses.append(
                    self.button(name, lambda a=answer: self.answer(request.id, a))
                )

    def answer(self, key: str, choice: ScreenAppAnswer) -> None:
        if self.host and self.prompt_id == key and not self.host.state.paused:
            self.host.answer(key, choice)
            self.refresh()


async def run() -> None:
    home = Path(os.environ["LOCALAPPDATA"]) / "DroverHand" / "Companion"
    os.environ["DROVER_CONNECTOR_HOME"] = str(home)
    root = tk.Tk()
    app = Companion(root, home)
    await app.load()
    try:
        while not app.closing:
            root.update()
            await asyncio.sleep(0.025)
    finally:
        app.close()
        if app.task:
            await asyncio.gather(app.task, return_exceptions=True)
        root.destroy()


if __name__ == "__main__":
    asyncio.run(run())
