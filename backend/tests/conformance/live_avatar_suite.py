"""What every live avatar session must do, ported from
tests/Drover.Adapters.Conformance/Voice/LiveAvatarConformance.cs: it takes the bot's speech and an
interruption, and yields client-ready JPEG pictures.

Differences from the .NET protocol, so a reader can map one to the other:

- ``ILiveAvatar`` is ``drover.voice.avatar_signaling.AvatarSession``: ``Speak`` is ``speak``,
  ``Interrupt`` is ``interrupt`` and ``Video`` is ``video``. A cancellation token is asyncio
  cancellation, and the suite's 15 s bound is an ``asyncio.timeout``.
- The rig's hooks read the provider's side of the wire: what speech reached it, that it was told
  to stop, and a picture it sends on request.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass

from drover.voice.avatar_signaling import AvatarSession


@dataclass(frozen=True, slots=True)
class LiveAvatarUnderTest:
    """LiveAvatarUnderTest: the session, and the provider's side of its wire."""

    avatar: AvatarSession
    speech: Callable[[], Awaitable[bytes]]
    """The next speech the provider received, without its wire framing."""
    interrupted: Callable[[], Awaitable[None]]
    """Returns once the provider's next message says to stop speaking; fails on anything else."""
    produce_frame: Callable[[], Awaitable[None]]
    """The provider sends pictures of its face."""


type Start = Callable[[], AbstractAsyncContextManager[LiveAvatarUnderTest]]


async def drives_a_live_face_and_interrupts_its_speech(start: Start) -> None:
    async with asyncio.timeout(15), start() as subject:
        avatar = subject.avatar
        pcm = bytes([0, 0, 42, 0, 84, 0, 0, 0])
        await avatar.speak(pcm)
        assert await subject.speech() == pcm
        await avatar.interrupt()
        await subject.interrupted()

        frames = avatar.video()
        try:
            reading = asyncio.ensure_future(anext(frames))
            await asyncio.gather(reading, subject.produce_frame())
            frame = reading.result()
        finally:
            await frames.aclose()
        assert frame.jpeg[:3] == b"\xff\xd8\xff"


CHECKS: dict[str, Callable[[Start], Awaitable[None]]] = {
    "drives_a_live_face_and_interrupts_its_speech": drives_a_live_face_and_interrupts_its_speech,
}
