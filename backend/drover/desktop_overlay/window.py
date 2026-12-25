"""The small program that draws a bot's pointer and marks over the screen.

It is a process of its own, so that nothing it does can stop or slow the one that works for the
bot. It reads one JSON object on each line from its input and ends when that closes. Its windows
take no click, no key and no focus.
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
from typing import BinaryIO

from drover.desktop_overlay.stage import Canvas, Stage

MAX_LINE = 64 * 1024


def open_canvas() -> Canvas:
    if sys.platform == "darwin":
        from drover.desktop_overlay.mac import MacCanvas

        return MacCanvas()
    if sys.platform == "win32":
        from drover.desktop_overlay.win import WindowsCanvas

        return WindowsCanvas()
    from drover.desktop_overlay.x11 import X11Canvas

    return X11Canvas()


def serve(canvas: Canvas, source: BinaryIO, answers: BinaryIO) -> None:
    lines: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()

    def read() -> None:
        try:
            while line := source.readline(MAX_LINE):
                lines.put(line)
        except (OSError, ValueError):
            pass
        finally:
            lines.put(None)

    def say(text: str) -> None:
        answers.write(text.encode("ascii") + b"\n")
        answers.flush()

    threading.Thread(target=read, daemon=True).start()
    stage = Stage(canvas)
    say("ready")
    while True:
        wait = stage.tick(time.monotonic())
        canvas.pump()
        try:
            line = lines.get(timeout=wait)
        except queue.Empty:
            continue
        while line is not None:
            try:
                message = json.loads(line)
            except ValueError:
                message = None
            if isinstance(message, dict) and (answer := stage.take(message, time.monotonic())):
                say(answer)
            try:
                line = lines.get_nowait()
            except queue.Empty:
                break
        if line is None:
            return


def main() -> None:
    try:
        serve(open_canvas(), sys.stdin.buffer, sys.stdout.buffer)
    except OSError:
        # There is no screen to draw on, or the one that sends the messages is gone.
        sys.exit(1)


if __name__ == "__main__":
    main()
