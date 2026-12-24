"""The screen capture command, run by a real shell with a stand-in for the capture program."""

from __future__ import annotations

import asyncio
from pathlib import Path

from drover.sandboxes import desktop

# Writes a mark of its own call to the file it was given, then lingers so that calls overlap.
_SCROT = """#!/bin/sh
echo "$2" >> "$CAPTURES"
echo "screen of $PPID" > "$2"
sleep 0.3
"""


async def _capture(script: str, tools: Path) -> tuple[int, bytes]:
    process = await asyncio.create_subprocess_exec(
        "/bin/bash",
        "-p",
        "-c",
        script,
        env={"PATH": f"{tools}:/usr/bin:/bin", "CAPTURES": str(tools / "captures")},
        stdout=asyncio.subprocess.PIPE,
    )
    output, _ = await process.communicate()
    return process.pid, output


async def test_two_screen_captures_at_once_each_get_their_own_picture(tmp_path: Path) -> None:
    scrot = tmp_path / "scrot"
    scrot.write_text(_SCROT)
    scrot.chmod(0o755)
    command = desktop.screenshot()
    # The command names the sandbox's own tool folders first; the stand-in must be found.
    script = command.arguments[2].removeprefix(desktop._TOOL_PATH)

    captures = await asyncio.gather(_capture(script, tmp_path), _capture(script, tmp_path))

    for shell, picture in captures:
        assert picture == f"screen of {shell}\n".encode()
    files = [Path(line) for line in (tmp_path / "captures").read_text().splitlines()]
    assert len(set(files)) == 2
    assert not [file for file in files if file.exists()]


def test_a_screen_capture_first_clears_folders_a_killed_capture_left() -> None:
    script = desktop.screenshot().arguments[2]

    clear = script.index("-name 'drover-screen.*' -mmin +1")
    assert clear < script.index("mktemp -d /tmp/drover-screen.")
