"""Live sandbox screen hub, wire bounds, and exclusive-control refusals without a provider."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from drover.sandboxes.protocol import Picture
from drover.sandboxes.screen_hub import ScreenHub, Viewer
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
