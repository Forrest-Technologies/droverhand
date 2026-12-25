"""Live sandbox screen hub, wire bounds, and exclusive-control refusals without a provider."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from drover.sandboxes.protocol import Picture
from drover.sandboxes.screen_hub import HUBS, ScreenHub, Viewer
from drover.sandboxes.screen_wire import ScreenWireError, decode_frame, encode_frame, input_of


def _png(width: int = 2, height: int = 3) -> Picture:
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 8 + width.to_bytes(4, "big") + height.to_bytes(4, "big")
    return Picture(png, width, height)


def test_a_frame_round_trips_and_a_bad_frame_is_refused() -> None:
    encoded = encode_frame(_png())
    width, height, png = decode_frame(encoded)
    assert (width, height) == (2, 3)
    assert png.startswith(b"\x89PNG")
    with pytest.raises(ScreenWireError):
        decode_frame(b"\x00\x00")
    with pytest.raises(ScreenWireError):
        input_of({"type": "input", "kind": "click", "x": 2000, "y": 1})


async def test_two_viewers_share_one_capture_and_a_slow_viewer_keeps_only_the_latest() -> None:
    pictures = [_png(), _png(4, 5)]
    captures = 0

    async def capture() -> Picture:
        nonlocal captures
        picture = pictures[min(captures, len(pictures) - 1)]
        captures += 1
        return picture

    async def keep() -> None:
        return None

    hub = ScreenHub(capture, keep, updates_per_second=50, watch_seconds=30, viewers_limit=8)
    first: list[bytes] = []
    second: list[bytes] = []
    held = asyncio.Event()

    async def slow(payload: bytes | dict[str, object]) -> None:
        if isinstance(payload, bytes):
            await held.wait()
            first.append(payload)

    async def fast(payload: bytes | dict[str, object]) -> None:
        if isinstance(payload, bytes):
            second.append(payload)

    async def closed(problem: str) -> None:
        del problem

    await hub.attach(Viewer(uuid4(), slow, closed))
    await hub.attach(Viewer(uuid4(), fast, closed))
    await asyncio.sleep(0.08)
    held.set()
    await asyncio.sleep(0.05)
    assert captures >= 1
    assert hub.captures == captures
    assert second
    await hub.detach(next(iter(hub._viewers)))
    remaining = list(hub._viewers)
    for key in remaining:
        await hub.detach(key)


async def test_a_ninth_viewer_is_refused() -> None:
    async def capture() -> Picture:
        return _png()

    async def keep() -> None:
        return None

    hub = ScreenHub(capture, keep, updates_per_second=5, watch_seconds=30, viewers_limit=8)

    async def send(payload: bytes | dict[str, object]) -> None:
        del payload

    async def closed(problem: str) -> None:
        del problem

    keys = [uuid4() for _ in range(8)]
    for key in keys:
        await hub.attach(Viewer(key, send, closed))
    with pytest.raises(OverflowError, match="8 people"):
        await hub.attach(Viewer(uuid4(), send, closed))
    for key in keys:
        await hub.detach(key)


async def test_a_failing_viewer_does_not_end_the_shared_hub() -> None:
    captures = 0

    async def capture() -> Picture:
        nonlocal captures
        captures += 1
        return _png()

    async def keep() -> None:
        return None

    hub = ScreenHub(capture, keep, updates_per_second=40, watch_seconds=30, viewers_limit=8)
    seen: list[bytes] = []
    closed_keys: list[str] = []

    async def boom(payload: bytes | dict[str, object]) -> None:
        del payload
        raise RuntimeError("viewer send failed")

    async def fast(payload: bytes | dict[str, object]) -> None:
        if isinstance(payload, bytes):
            seen.append(payload)

    async def closed(problem: str) -> None:
        closed_keys.append(problem)

    failing = uuid4()
    watching = uuid4()
    await hub.attach(Viewer(failing, boom, closed))
    await hub.attach(Viewer(watching, fast, closed))
    await asyncio.sleep(0.1)
    assert captures >= 1
    assert seen
    assert watching in hub._viewers
    await hub.detach(watching)


async def test_a_slow_idle_notice_does_not_stall_other_viewers() -> None:
    captures = 0

    async def capture() -> Picture:
        nonlocal captures
        captures += 1
        return _png()

    async def keep() -> None:
        return None

    hub = ScreenHub(capture, keep, updates_per_second=40, watch_seconds=2, viewers_limit=8)
    seen: list[bytes] = []
    held = asyncio.Event()

    async def slow(payload: bytes | dict[str, object]) -> None:
        if isinstance(payload, dict):
            await held.wait()

    async def fast(payload: bytes | dict[str, object]) -> None:
        if isinstance(payload, bytes):
            seen.append(payload)

    async def closed(problem: str) -> None:
        del problem

    slow_key = uuid4()
    fast_key = uuid4()
    await hub.attach(Viewer(slow_key, slow, closed))
    await hub.attach(Viewer(fast_key, fast, closed))
    await asyncio.sleep(0.12)
    assert captures >= 2
    assert seen
    held.set()
    await hub.detach(slow_key)
    await hub.detach(fast_key)


async def test_a_stopped_hub_is_replaced_before_the_next_viewer_attaches() -> None:
    captures = 0

    async def capture() -> Picture:
        nonlocal captures
        captures += 1
        if captures == 1:
            raise RuntimeError("capture failed")
        return _png()

    async def keep() -> None:
        return None

    space, sandbox = uuid4(), uuid4()
    first = ScreenHub(capture, keep, updates_per_second=20, watch_seconds=30, viewers_limit=8)
    notices: list[str] = []

    async def send(payload: bytes | dict[str, object]) -> None:
        del payload

    async def closed(problem: str) -> None:
        notices.append(problem)

    key = uuid4()
    hub = HUBS.put(space, sandbox, first)
    await hub.attach(Viewer(key, send, closed))
    await asyncio.sleep(0.08)
    assert first.stopped
    replacement = ScreenHub(capture, keep, updates_per_second=20, watch_seconds=30, viewers_limit=8)
    current = HUBS.put(space, sandbox, replacement)
    assert current is replacement
    seen: list[bytes] = []

    async def watching(payload: bytes | dict[str, object]) -> None:
        if isinstance(payload, bytes):
            seen.append(payload)

    next_key = uuid4()
    await current.attach(Viewer(next_key, watching, closed))
    await asyncio.sleep(0.08)
    assert seen
    await current.detach(next_key)
    await HUBS.drop_if_empty(space, sandbox, current)
    HUBS.reset()


@pytest.mark.parametrize("failure", [ConnectionError, TimeoutError])
async def test_the_last_viewer_failing_stops_the_hub_without_cancelling_its_own_send(
    failure: type[Exception],
) -> None:
    async def capture() -> Picture:
        return _png()

    async def keep() -> None:
        return None

    sends: list[asyncio.Task[object]] = []
    closed: list[str] = []

    async def send(payload: bytes | dict[str, object]) -> None:
        del payload
        task = asyncio.current_task()
        assert task is not None
        sends.append(task)
        raise failure

    async def close(problem: str) -> None:
        # Longer than several frames, as a notice to a stalled socket is.
        await asyncio.sleep(0.2)
        closed.append(problem)

    hub = ScreenHub(capture, keep, updates_per_second=50, watch_seconds=3600, viewers_limit=1)
    await hub.attach(Viewer(uuid4(), send, close))
    await asyncio.sleep(0.5)

    assert closed == ["The screen stream ended."]
    assert hub.stopped and not hub.viewers
    assert sends[0].done() and not sends[0].cancelled()


async def test_an_unchanged_screen_is_sent_again_only_to_keep_the_stream_open() -> None:
    now = [0.0]
    pictures = [_png()]
    captures = 0

    async def capture() -> Picture:
        nonlocal captures
        captures += 1
        return pictures[-1]

    async def keep() -> None:
        return None

    async def captured() -> None:
        wanted = captures + 5
        async with asyncio.timeout(30):
            while captures < wanted:  # noqa: ASYNC110 - the capture counts; nothing to await.
                await asyncio.sleep(0.01)

    def viewer(frames: list[bytes]) -> Viewer:
        async def send(payload: bytes | dict[str, object]) -> None:
            if isinstance(payload, bytes):
                frames.append(payload)

        async def closed(problem: str) -> None:
            del problem

        return Viewer(uuid4(), send, closed)

    hub = ScreenHub(
        capture,
        keep,
        updates_per_second=100,
        watch_seconds=3600,
        viewers_limit=8,
        clock=lambda: now[0],
    )
    first: list[bytes] = []
    late: list[bytes] = []
    watching = viewer(first)
    await hub.attach(watching)
    await captured()
    assert len(first) == 1
    now[0] = 14.0
    await captured()
    assert len(first) == 1
    now[0] = 15.0
    await captured()
    assert first == [first[0]] * 2
    pictures.append(_png(4, 5))
    await captured()
    assert len(first) == 3 and first[2] != first[1]
    joined = viewer(late)
    await hub.attach(joined)
    await captured()
    assert late == [first[2]]
    assert len(first) == 3
    await hub.detach(watching.key)
    await hub.detach(joined.key)
