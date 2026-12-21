"""Run inside the staged distribution. No user profile, real jobs or desktop input."""

import asyncio
import os
import secrets
import sysconfig
import tempfile
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from drover.desktop_screen.driver_pin import DriverPin
from drover.desktop_screen.models import (
    ScreenAppAnswer,
    ScreenAppQuestion,
    ScreenCaller,
)

from companion import Companion


async def exercise(home: Path, root: tk.Tk) -> None:
    code = secrets.token_hex(4)
    states = []
    jobs = ["sample.txt", "../outside.txt"]
    results = {}
    token = secrets.token_urlsafe()
    removed = asyncio.Event()

    async def respond(request: web.Request) -> web.Response:
        fields = {
            "accessToken": token,
            "refreshToken": secrets.token_urlsafe(),
            "expiresIn": 1200,
        }
        if request.path.endswith("/pair"):
            assert (await request.json())["code"] == code.upper()
            return web.json_response(
                dict(
                    fields,
                    connectorId="1",
                    connectorName="Test",
                    accountName="Tester",
                    spaceName="Local space",
                )
            )
        if request.path.endswith("/refresh"):
            return web.json_response(fields)
        assert request.headers.get("Authorization") == "Bearer " + token
        if request.path.endswith("/state"):
            states.append(await request.json())
        elif request.path.endswith("/claim") and jobs:
            name = jobs.pop(0)
            return web.json_response(
                {
                    "id": str(len(jobs)),
                    "claimId": secrets.token_hex(8),
                    "kind": "read_file",
                    "request": {"path": name},
                    "unattended": False,
                    "shared": False,
                }
            )
        elif request.path.endswith("/result"):
            results[request.path.split("/")[-2]] = await request.json()
        elif request.method == "DELETE":
            removed.set()
        else:
            await asyncio.sleep(0.05)
        return web.Response(status=204)

    server = web.Application()
    server.router.add_route("*", "/api/connector{rest:.*}", respond)
    runner = web.AppRunner(server)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    try:
        app = Companion(root, home / "data")
        await app.load()
        app.pair()
        assert app.status.get() and not app.task
        app.address.set(f"http://127.0.0.1:{runner.addresses[0][1]}")
        app.code.set(code)
        root.update()
        pair = next(w for w in app.area.winfo_children() if isinstance(w, tk.Button))
        pair.focus_force()
        root.update()
        pair.event_generate("<Return>")
        root.update()
        assert app.task
        await app.task
        assert app.person and not app.code.get(), app.status.get()
        assert not states and not app.screen.get() and not app.folder
        app.start()
        assert app.task is None
        folder = home / "My folder"
        folder.mkdir()
        (folder / "sample.txt").write_text("shared", encoding="utf8")
        (home / "outside.txt").write_text("private", encoding="utf8")
        app.folder = str(folder)
        with patch("companion.messagebox.askyesno", return_value=False):
            app.start()
            assert app.task is None
        with patch("companion.messagebox.askyesno", return_value=True):
            app.start()
        async with asyncio.timeout(5):
            while len(results) < 2:
                await asyncio.sleep(0.02)
                assert app.task, app.status.get()
        assert results["1"]["result"]["content"] == "shared"
        assert results["0"]["isError"] and "content" not in results["0"]["result"]
        assert states[0]["folders"] == [{"name": folder.name, "path": str(folder)}]
        assert states[0]["screen"] is None and not states[0]["allowRoutines"]
        active = app.task
        root.update()
        stop = next(w for w in app.area.winfo_children() if isinstance(w, tk.Button))
        stop.event_generate("<Enter>")
        stop.event_generate("<ButtonPress-1>", x=6, y=6)
        stop.event_generate("<ButtonRelease-1>", x=6, y=6)
        root.update()
        await asyncio.wait_for(asyncio.shield(active), timeout=3)
        assert app.person and not app.folder
        if os.environ.get("TEST_WINDOWS_DRIVER") == "1":
            # Exercise the target binary even when running x64 emulated on ARM.
            with (
                patch.dict(os.environ, {"DROVER_CONNECTOR_HOME": str(home / "data")}),
                patch.object(DriverPin, "this_system", return_value=arch),
            ):
                app.screen.set(True)
                app.start()
                async with asyncio.timeout(90):
                    while len(states) < 2:
                        await asyncio.sleep(0.05)
                        assert app.task, app.status.get()
                assert not states[1]["folders"] and states[1]["screen"]["width"] > 0
                assert app.host and not app.host.state.take_over
                root.update()
                minimize = next(
                    w
                    for w in app.area.winfo_children()
                    if isinstance(w, tk.Button)
                    and w.cget("text") == "Minimize to taskbar"
                )
                minimize.invoke()
                root.update()
                assert root.state() == "iconic"
                for app_id in ("editor", "*"):
                    question = ScreenAppQuestion(
                        "Editor",
                        app_id,
                        "conversation",
                        ScreenCaller("1", "Test", "Tester"),
                        "Bot",
                    )
                    prompt = asyncio.create_task(app.host._ask(question))
                    await asyncio.sleep(0)
                    app.refresh()
                    root.update()
                    assert root.state() == "iconic"
                    assert len(app.responses) == (3 if app_id == "editor" else 2)
                    app.responses[-1].invoke()
                    assert await prompt == (
                        ScreenAppAnswer.ALWAYS_ALLOW
                        if app_id == "editor"
                        else ScreenAppAnswer.ALLOW_ONCE
                    )
                    app.refresh()
                root.deiconify()
                app.toggle()
                assert app.host.state.paused
                app.toggle()
                assert not app.host.state.paused
                active = app.task
                app.stop()
                await active
                assert not app.host and not app.screen.get()
                # An emulated x64 process can briefly retain its image on ARM after exit.
                for image in home.rglob("cua-driver.exe"):
                    async with asyncio.timeout(5):
                        while image.exists():
                            try:
                                image.unlink()
                            except PermissionError:
                                await asyncio.sleep(0.1)
                print(arch, "screen offer, pause, resume and shutdown passed")
        await app.remove()
        assert removed.is_set() and not await app.tokens.load()
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    arch = {"win-amd64": "windows-x64", "win-arm64": "windows-arm64"}[
        sysconfig.get_platform()
    ]
    assert DriverPin.read().for_system(arch)
    window = tk.Tk()
    window.geometry("360x660+4000+4000")
    try:
        with tempfile.TemporaryDirectory() as temp:
            asyncio.run(exercise(Path(temp), window))
        print(arch, "pairing, permissions, state, stop and unpair passed")
    finally:
        window.destroy()
