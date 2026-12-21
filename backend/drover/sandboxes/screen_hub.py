"""One capture loop per running sandbox, shared by its viewers, with a latest-frame slot each."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import UUID

from drover.sandboxes.protocol import Picture
from drover.sandboxes.screen_wire import encode_frame

_LOG = logging.getLogger(__name__)

Capture = Callable[[], Awaitable[Picture]]
Keep = Callable[[], Awaitable[None]]
Closed = Callable[[str], Awaitable[None]]


@dataclass
class Viewer:
    key: UUID
    send: Callable[[bytes | dict[str, object]], Awaitable[None]]
    close: Closed
    pending: bytes | None = None
    sending: bool = False
    control: bool = False
    last_use: float = field(default_factory=time.monotonic)


class ScreenHub:
    def __init__(
        self,
        capture: Capture,
        keep: Keep,
        *,
        updates_per_second: int,
        watch_seconds: int,
        viewers_limit: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._capture = capture
        self._keep = keep
        self._interval = 1 / max(1, updates_per_second)
        self._watch = max(1, watch_seconds)
        self._limit = max(1, viewers_limit)
        self._clock = clock
        self._viewers: dict[UUID, Viewer] = {}
        self._task: asyncio.Task[None] | None = None
        self._kept = 0.0
        self._started = clock()
        self._idle_sent = False
        self.captures = 0

    @property
    def viewers(self) -> int:
        return len(self._viewers)

    async def attach(self, viewer: Viewer) -> None:
        if len(self._viewers) >= self._limit:
            raise OverflowError(f"{self._limit} people are already watching this screen.")
        self._viewers[viewer.key] = viewer
        if self._task is None:
            self._started = self._clock()
            self._idle_sent = False
            self._task = asyncio.create_task(self._run())

    async def detach(self, key: UUID) -> None:
        self._viewers.pop(key, None)
        if not self._viewers and self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def touch(self, key: UUID) -> None:
        viewer = self._viewers.get(key)
        if viewer is not None:
            viewer.last_use = self._clock()
            self._idle_sent = False

    async def offer(self, viewer: Viewer, frame: bytes) -> None:
        viewer.pending = frame
        if viewer.sending:
            return
        viewer.sending = True
        try:
            while viewer.pending is not None:
                payload = viewer.pending
                viewer.pending = None
                await viewer.send(payload)
        finally:
            viewer.sending = False

    async def _run(self) -> None:
        try:
            while self._viewers:
                started = self._clock()
                try:
                    picture = await self._capture()
                    frame = encode_frame(picture)
                    self.captures += 1
                except Exception:  # noqa: BLE001 - a capture failure ends the stream, never the process.
                    _LOG.info("A live sandbox screen capture ended.")
                    await self._close_all("The screen stream ended.")
                    return
                await self._maybe_keep()
                await self._maybe_idle()
                for viewer in list(self._viewers.values()):
                    asyncio.create_task(self.offer(viewer, frame))
                delay = self._interval - (self._clock() - started)
                if delay > 0:
                    await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return

    async def _maybe_keep(self) -> None:
        now = self._clock()
        used = max((viewer.last_use for viewer in self._viewers.values()), default=self._started)
        if now - used > self._watch:
            await self._close_all("The sandbox will pause because nobody has used this screen.")
            return
        if now - self._kept >= 60:
            self._kept = now
            try:
                await self._keep()
            except Exception:  # noqa: BLE001 - keep-awake failure is logged and watching continues.
                _LOG.info("A watched sandbox was not kept awake.")

    async def _maybe_idle(self) -> None:
        if self._idle_sent:
            return
        now = self._clock()
        used = max((viewer.last_use for viewer in self._viewers.values()), default=self._started)
        left = self._watch - (now - used)
        if 0 < left <= 60:
            self._idle_sent = True
            pauses = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + left))
            notice: dict[str, object] = {
                "type": "idle",
                "pausesAt": pauses,
                "text": (
                    "The sandbox will pause soon because nobody has used this screen. "
                    "Move the pointer to keep it awake."
                ),
            }
            for viewer in list(self._viewers.values()):
                await viewer.send(notice)

    async def _close_all(self, problem: str) -> None:
        viewers = list(self._viewers.values())
        self._viewers.clear()
        for viewer in viewers:
            await viewer.close(problem)


class ScreenHubs:
    def __init__(self) -> None:
        self._hubs: dict[tuple[UUID, UUID], ScreenHub] = {}

    def get(self, space: UUID, sandbox: UUID) -> ScreenHub | None:
        return self._hubs.get((space, sandbox))

    def put(self, space: UUID, sandbox: UUID, hub: ScreenHub) -> ScreenHub:
        current = self._hubs.get((space, sandbox))
        if current is not None:
            return current
        self._hubs[(space, sandbox)] = hub
        return hub

    async def drop_if_empty(self, space: UUID, sandbox: UUID) -> None:
        hub = self._hubs.get((space, sandbox))
        if hub is not None and hub.viewers == 0:
            self._hubs.pop((space, sandbox), None)


HUBS = ScreenHubs()
