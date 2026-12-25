"""One capture loop per running sandbox, shared by its viewers, with a latest-frame slot each."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from uuid import UUID

from drover.sandboxes.protocol import Picture
from drover.sandboxes.screen_wire import encode_frame

_LOG = logging.getLogger(__name__)
# A screen that has not changed is sent again this often, well inside the idle time after which a
# proxy or a device closes a quiet connection (usually 60 s or more).
_REPEAT_SECONDS = 15.0

Capture = Callable[[], Awaitable[Picture]]
Keep = Callable[[], Awaitable[None]]
Closed = Callable[[str], Awaitable[None]]


@dataclass
class Viewer:
    key: UUID
    send: Callable[[bytes | dict[str, object]], Awaitable[None]]
    close: Closed
    pending: bytes | None = None
    sent: bytes | None = None
    sent_at: float = 0.0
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
        self._sends: set[asyncio.Task[None]] = set()
        self._closing: set[asyncio.Task[None]] = set()
        self._kept = 0.0
        self._started = clock()
        self._idle_sent = False
        self.stopped = False
        self.captures = 0

    @property
    def viewers(self) -> int:
        return len(self._viewers)

    async def attach(self, viewer: Viewer) -> None:
        if self.stopped:
            raise RuntimeError("This screen stream has ended.")
        if len(self._viewers) >= self._limit:
            raise OverflowError(f"{self._limit} people are already watching this screen.")
        self._viewers[viewer.key] = viewer
        if self._task is None or self._task.done():
            self._started = self._clock()
            self._idle_sent = False
            self._task = asyncio.create_task(self._run())

    async def detach(self, key: UUID) -> None:
        self._viewers.pop(key, None)
        if not self._viewers:
            await self._stop()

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
            while viewer.pending is not None and viewer.key in self._viewers:
                payload = viewer.pending
                viewer.pending = None
                now = self._clock()
                if payload == viewer.sent and now - viewer.sent_at < _REPEAT_SECONDS:
                    continue
                await viewer.send(payload)
                viewer.sent, viewer.sent_at = payload, now
        except Exception:  # noqa: BLE001 - one viewer ending must not end the shared hub.
            _LOG.info("A live sandbox screen viewer send ended.")
            await self._drop(viewer, "The screen stream ended.")
        finally:
            viewer.sending = False

    async def _run(self) -> None:
        try:
            while self._viewers and not self.stopped:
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
                    self._spawn(self.offer(viewer, frame))
                delay = self._interval - (self._clock() - started)
                if delay > 0:
                    await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        finally:
            self.stopped = True
            self._task = None
            pending = list(self._sends)
            for send in pending:
                send.cancel()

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
                self._spawn(self._notify(viewer, notice))

    async def _notify(self, viewer: Viewer, notice: dict[str, object]) -> None:
        try:
            await viewer.send(notice)
        except Exception:  # noqa: BLE001 - a stalled viewer is dropped; others keep watching.
            _LOG.info("A live sandbox screen notice was not sent.")
            await self._drop(viewer, "The screen stream ended.")

    async def _drop(self, viewer: Viewer, problem: str) -> None:
        if self._viewers.get(viewer.key) is not viewer:
            return
        self._viewers.pop(viewer.key, None)
        # The caller may be a send. Once no viewer is left the capture loop ends and cancels every
        # send it knows, so this one leaves that set first and finishes its close.
        self._set_aside()
        try:
            await viewer.close(problem)
        except Exception:  # noqa: BLE001 - a closed socket cannot take the notice.
            _LOG.info("A live sandbox screen viewer was not closed.")
        if not self._viewers:
            await self._stop()

    async def _close_all(self, problem: str) -> None:
        viewers = list(self._viewers.values())
        self._viewers.clear()
        self.stopped = True
        await asyncio.gather(
            *(self._close_one(viewer, problem) for viewer in viewers),
            return_exceptions=True,
        )

    async def _close_one(self, viewer: Viewer, problem: str) -> None:
        await viewer.close(problem)

    async def _stop(self) -> None:
        self.stopped = True
        # A send that failed may be the caller. It ends by itself and must not be cancelled.
        self._set_aside()
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        pending = list(self._sends)
        for send in pending:
            send.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def _set_aside(self) -> None:
        current = asyncio.current_task()
        if current in self._sends:
            self._sends.discard(current)
            # The loop holds tasks weakly, so the hub keeps this one until it ends.
            self._closing.add(current)
            current.add_done_callback(self._closing.discard)

    def _spawn(self, work: Coroutine[object, object, None]) -> None:
        task = asyncio.create_task(work)
        self._sends.add(task)
        task.add_done_callback(self._sends.discard)
        task.add_done_callback(self._observe)

    def _observe(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            _LOG.info("A live sandbox screen viewer task ended.")


class ScreenHubs:
    def __init__(self) -> None:
        self._hubs: dict[tuple[UUID, UUID], ScreenHub] = {}

    def get(self, space: UUID, sandbox: UUID) -> ScreenHub | None:
        return self._hubs.get((space, sandbox))

    def put(self, space: UUID, sandbox: UUID, hub: ScreenHub) -> ScreenHub:
        current = self._hubs.get((space, sandbox))
        if current is not None and not current.stopped:
            return current
        self._hubs[(space, sandbox)] = hub
        return hub

    async def drop_if_empty(self, space: UUID, sandbox: UUID, hub: ScreenHub | None = None) -> None:
        current = self._hubs.get((space, sandbox))
        if current is None or current.viewers:
            return
        if hub is not None and current is not hub:
            return
        self._hubs.pop((space, sandbox), None)

    def reset(self) -> None:
        self._hubs.clear()


HUBS = ScreenHubs()
