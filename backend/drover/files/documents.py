"""Bound native preview work per user and per API process."""

import asyncio
import json
import sys
import time
from collections import deque
from pathlib import Path
from uuid import UUID

from drover.files.preview import MAX_IMAGE_BYTES, native_preview

_EMPTY: dict[str, object] = dict.fromkeys(("markdown", "image", "pages", "diagram", "refusal"))


class Documents:
    def __init__(self) -> None:
        self._gate = asyncio.Semaphore(2)
        self._attempts: dict[UUID, deque[float]] = {}

    def _allow(self, user: UUID) -> bool:
        now = time.monotonic()
        if user not in self._attempts and len(self._attempts) >= 4096:
            self._attempts = {
                key: values for key, values in self._attempts.items() if values[-1] > now - 60
            }
            if len(self._attempts) >= 4096:
                return False
        attempts = self._attempts.setdefault(user, deque())
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= 10:
            return False
        attempts.append(now)
        return True

    async def read(self, content: bytes | None, user: UUID) -> dict[str, object]:
        if content is None or len(content) > MAX_IMAGE_BYTES:
            return {**_EMPTY, "refusal": "tooLarge"}
        if not content.startswith(b"%PDF-"):
            if content.startswith(b"\x89PNG\r\n\x1a\n"):
                return native_preview(content, "image/png")
            if content.startswith(b"\xff\xd8\xff"):
                return native_preview(content, "image/jpeg")
            return native_preview(content, "text/plain")
        if self._allow(user):
            try:
                await asyncio.wait_for(self._gate.acquire(), timeout=0.25)
                try:
                    async with asyncio.timeout(2):
                        return {**_EMPTY, **await _parse(content)}
                finally:
                    self._gate.release()
            except (TimeoutError, OSError, ValueError):
                pass
        return {**_EMPTY, "refusal": "tooComplex"}


async def _parse(content: bytes) -> dict[str, object]:
    result = await isolated(content)
    if set(result) not in ({"pages"}, {"refusal"}):
        raise ValueError
    return result


async def isolated(content: bytes, *arguments: str) -> dict[str, object]:
    worker = "reading_worker.py" if arguments else "pdf_worker.py"
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-B",
        str(Path(__file__).with_name(worker)),
        *arguments,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={},
    )
    try:
        output, _ = await process.communicate(content)
        if process.returncode or len(output) > 14 * 1024 * 1024:
            raise ValueError
        result = json.loads(output)
        if not isinstance(result, dict):
            raise OSError("Invalid parser reply")
        return result
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
