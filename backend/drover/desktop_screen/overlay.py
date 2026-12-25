"""Starts the program that draws on the screen, and tells it what to draw.

Nothing here can hold up a bot's work. A message that cannot be sent is dropped, and a program
that does not start or that ends leaves the screen as it is.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from typing import Protocol

_LOGGER = logging.getLogger(__name__)
START_SECONDS = 10.0
END_SECONDS = 2.0
# How long a picture for a bot waits until the pointer and the marks are gone from it.
AWAY_SECONDS = 0.5
_MOST_WAITING = 256 * 1024
_NO_WINDOW = 0x08000000


class Overlay(Protocol):
    @property
    def process(self) -> int | None:
        """The program that owns the windows, while it works."""
        ...

    async def ready(self) -> bool: ...

    def send(self, message: dict[str, object]) -> None: ...

    async def away(self) -> None: ...

    def back(self) -> None: ...

    def rest(self) -> None:
        """Ends the program. The next message starts it again."""
        ...


class OverlayProcess:
    def __init__(self, command: Sequence[str]) -> None:
        self._command = tuple(command)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._running: asyncio.Task[None] | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._works: asyncio.Future[bool] | None = None
        self._early: list[bytes] = []
        self._hidden: dict[str, asyncio.Future[None]] = {}
        self._count = 0
        # How many pictures are being taken now that must not have the pointer in them.
        self._aways = 0
        # Set when the program does not start, so that not each step tries again.
        self._broken = False

    @property
    def process(self) -> int | None:
        return self._process.pid if self._process is not None else None

    async def ready(self) -> bool:
        self._start()
        works = self._works
        if works is None:
            return False
        try:
            async with asyncio.timeout(START_SECONDS):
                return await asyncio.shield(works)
        except TimeoutError:
            return False

    def send(self, message: dict[str, object]) -> None:
        self._in_loop(lambda: self._send(message))

    async def away(self) -> None:
        self._aways += 1
        process = self._process
        if process is None:
            # Nothing is drawn yet. A program that starts meanwhile begins hidden, see _run.
            return
        self._count += 1
        answer = f"hidden {self._count}"
        gone = self._hidden[answer] = asyncio.get_running_loop().create_future()
        self._send({"do": "hide", "id": self._count})
        try:
            async with asyncio.timeout(AWAY_SECONDS):
                await gone
        except TimeoutError:
            # What it drew would be in the picture. The system takes that away with the program.
            with suppress(ProcessLookupError):
                process.kill()
            with suppress(TimeoutError):
                async with asyncio.timeout(END_SECONDS):
                    await process.wait()
        finally:
            self._hidden.pop(answer, None)

    def back(self) -> None:
        self._aways -= 1
        if self._process is not None and self._aways == 0:
            self._send({"do": "unhide"})

    def rest(self) -> None:
        self._in_loop(self._rest)

    def _in_loop(self, work: Callable[[], None]) -> None:
        """A key of the person can stop a bot from another thread."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None and self._loop in (None, loop):
            work()
        elif self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(work)

    def _rest(self) -> None:
        running = self._running
        self._process = self._running = self._works = None
        self._broken = False
        self._early.clear()
        if running is not None:
            # On its way out it closes the program's input, and ends one that does not listen.
            running.cancel()

    def _send(self, message: dict[str, object]) -> None:
        line = json.dumps(message, separators=(",", ":")).encode("ascii") + b"\n"
        process = self._process
        if process is None or process.stdin is None:
            if message.get("do") in ("point", "marks"):
                self._start()
                self._early = [*self._early[-8:], line]
            elif message.get("do") == "clear":
                self._early.clear()
            return
        if process.stdin.is_closing():
            return
        if process.stdin.transport.get_write_buffer_size() > _MOST_WAITING:
            # It does not read any more.
            with suppress(ProcessLookupError):
                process.kill()
            return
        process.stdin.write(line)

    def _start(self) -> None:
        if self._running is not None or self._broken:
            return
        self._loop = asyncio.get_running_loop()
        self._works = self._loop.create_future()
        self._running = self._loop.create_task(self._run(self._works))

    async def _run(self, works: asyncio.Future[bool]) -> None:
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                *self._command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=_NO_WINDOW if sys.platform == "win32" else 0,
            )
            answers = process.stdout
            if answers is None:
                raise OSError("The pointer gives no answers.")
            async with asyncio.timeout(START_SECONDS):
                first = await answers.readline()
            if first.strip() != b"ready":
                raise OSError("The pointer could not be shown.")
            if self._running is not asyncio.current_task():
                return
            self._process = process
            works.set_result(True)
            early, self._early = self._early, []
            if self._aways and process.stdin is not None:
                process.stdin.write(b'{"do":"hide","id":0}\n')
            for line in early:
                if process.stdin is not None:
                    process.stdin.write(line)
            while line := await answers.readline():
                gone = self._hidden.get(line.decode("ascii", "replace").strip())
                if gone is not None and not gone.done():
                    gone.set_result(None)
        except (OSError, ValueError, TimeoutError) as error:
            _LOGGER.info("A bot's pointer is not shown (%s).", type(error).__name__)
        finally:
            if self._running is asyncio.current_task():
                self._broken = self._process is None
                self._process = self._running = None
                self._early.clear()
            if not works.done():
                works.set_result(False)
            if process is not None:
                await self._end(process)

    @staticmethod
    async def _end(process: asyncio.subprocess.Process) -> None:
        """Its input closing is what ends it. One that does not listen is ended."""
        if process.stdin is not None:
            process.stdin.close()
        try:
            with suppress(TimeoutError):
                async with asyncio.timeout(END_SECONDS):
                    await process.wait()
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()


def own_command() -> list[str]:
    """The program as a part of the Python that runs this one."""
    return [sys.executable, "-m", "drover.desktop_overlay.window"]


@asynccontextmanager
async def out_of_the_picture(overlay: Overlay | None) -> AsyncIterator[None]:
    if overlay is None:
        yield
        return
    try:
        await overlay.away()
        yield
    finally:
        overlay.back()
