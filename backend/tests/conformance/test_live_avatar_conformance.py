"""Every Python live avatar through the one live avatar suite (live_avatar_suite.py), offline.

Ports TalkingAvatarConformanceTests.cs, and runs Simli through the same suite: each provider's
signaling service is the stand-in in tests/test_avatar_sessions.py, with a real sending media peer
on loopback behind it, so the pictures are real H.264 decoded by the adapter's media stack. The
stand-in sends pictures only when the suite asks (``ProduceFrame``), not on its own.
"""

from __future__ import annotations

import asyncio
import json
import struct
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import pytest

pytest.register_assert_rewrite("live_avatar_suite")

from live_avatar_suite import CHECKS, LiveAvatarUnderTest
from test_avatar_sessions import RED, Opened, ProviderSocket

_TALKING_HEADER = struct.pack("<dI", 0.0, 16_000)
"""Talking Avatar frames speech with its start offset and sample rate; Simli takes it bare."""

_STOP: dict[str, Callable[[str | bytes], bool]] = {
    "simli": lambda heard: heard == "SKIP",
    "talking": lambda heard: isinstance(heard, str) and json.loads(heard) == {"type": "clear"},
}


class _OnRequest(ProviderSocket):
    """The provider's side, sending pictures only when asked."""

    async def _send(self) -> None:
        return None

    async def produce_frame(self) -> None:
        # The first unit is a keyframe with its parameter sets, so the first decoded picture
        # is whole; a few follow so one is ready whichever the decoder hands on.
        for timestamp in range(6000, 18_001, 3000):
            await self.media.send_access_unit(RED, timestamp)
            await asyncio.sleep(0.02)

    async def speech(self) -> bytes:
        while isinstance(heard := await self.heard.get(), str):
            pass  # Setup messages sent before the speech.
        if self.kind == "simli":
            return heard
        assert heard[:12] == _TALKING_HEADER
        return heard[12:]

    async def interrupted(self) -> None:
        heard = await self.heard.get()
        assert _STOP[self.kind](heard), heard


def _start(kind: str) -> Callable[[], AbstractAsyncContextManager[LiveAvatarUnderTest]]:
    @asynccontextmanager
    async def start() -> AsyncIterator[LiveAvatarUnderTest]:
        call = Opened(kind)
        socket = _OnRequest(kind)
        call.socket = socket
        try:
            session = await call.open()
            yield LiveAvatarUnderTest(
                session, socket.speech, socket.interrupted, socket.produce_frame
            )
        finally:
            if call.session:
                await call.session.close()
            await call.peer.close()
            await socket.stop()

    return start


ADAPTERS = {"simli": _start("simli"), "talking_avatar": _start("talking")}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_live_avatar_suite(adapter: str, check: str) -> None:
    await CHECKS[check](ADAPTERS[adapter])
