"""tool.output while a sandbox command runs (RunSession.ToolOutput and RunEventWriter.Output).

The command's read loop only queues text here; one writer task per call writes it, so the
command is never slowed by the database. Text waits until 512 characters are queued or 100 ms
have passed, then everything queued is written in one short transaction of its own, one event
per run of the same stream. No transaction is held across the command. A call shows at most
MAX_TOOL_OUTPUT_CHARACTERS; past that the log says once that the rest is left out.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

from drover.data import DatabasePool
from drover.redaction import redact
from drover.worker.ledger import Claim, append

MAX_TOOL_OUTPUT_CHARACTERS = 200_000
"""RunOptions.MaxToolOutputCharacters: what one call's output may add to the run's log."""


def cut_note(limit: int) -> str:
    return (
        f"\n[The rest of the output is not shown here: a call shows at most {limit} characters.]\n"
    )


_FLUSH_CHARACTERS = 512
_FLUSH_SECONDS = 0.1


class LiveToolOutput:
    """Queues one call's output and writes it as ``tool.output`` events in short transactions."""

    def __init__(self, pool: DatabasePool, claim: Claim, call: UUID) -> None:
        self._pool = pool
        self._claim = claim
        self._call = call
        self._room = MAX_TOOL_OUTPUT_CHARACTERS
        self._queued: list[list[str]] = []
        self._size = 0
        self._any = asyncio.Event()
        self._full = asyncio.Event()
        self._closing = False
        self._writer: asyncio.Task[None] | None = None

    async def take(self, stream: str, text: str) -> bool:
        """Queue text; never waits for the database. Answers whether more is wanted
        (transcript.OnOutput)."""
        if self._room <= 0 or not text:
            return self._room > 0
        # As RunSession.ToolOutput: every piece is redacted by shape before it counts or is stored.
        shown = redact(text)[: self._room]
        self._room -= len(shown)
        if self._room == 0:
            # As TakeOutput: output that reaches the limit exactly is also marked as cut.
            shown += cut_note(MAX_TOOL_OUTPUT_CHARACTERS)
        if self._queued and self._queued[-1][0] == stream:
            self._queued[-1].append(shown)
        else:
            self._queued.append([stream, shown])
        self._size += len(shown)
        if self._writer is None:
            self._writer = asyncio.create_task(self._write())
        self._any.set()
        if self._size >= _FLUSH_CHARACTERS or self._room == 0:
            self._full.set()
        return self._room > 0

    async def close(self) -> None:
        """Writes what is queued and waits for it. A failed write is raised here."""
        self._closing = True
        self._any.set()
        self._full.set()
        if self._writer is not None:
            await self._writer

    def cancel(self) -> None:
        if self._writer is not None:
            self._writer.cancel()

    async def _write(self) -> None:
        while True:
            await self._any.wait()
            if not self._full.is_set():
                try:
                    async with asyncio.timeout(_FLUSH_SECONDS):
                        await self._full.wait()
                except TimeoutError:
                    pass
            self._any.clear()
            self._full.clear()
            queued, self._queued, self._size = self._queued, [], 0
            if queued:
                async with self._claim.begin(self._pool) as work:
                    for stream, *parts in queued:
                        await append(
                            work,
                            self._claim,
                            "tool.output",
                            {"toolCallId": self._call, "stream": stream, "text": "".join(parts)},
                        )
                    await work.commit()
            if self._closing and not self._queued:
                return
