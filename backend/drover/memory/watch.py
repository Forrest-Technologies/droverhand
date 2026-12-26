"""Whether this server's memory service works, for the people who look after it."""

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Literal

import aiohttp
import asyncpg

from drover.data import DatabasePool
from drover.memory.model_choice import models_chosen
from drover.memory.provider import MemoryProvider
from drover.memory.registry import load_watched
from drover.policy import Policy
from drover.startup import SettingError

type Seen = Literal["working", "waiting", "unreachable"]

_ANSWER_SECONDS = 2.0
# One answer serves everyone who looks within this time, so a page does not wait for each of them.
_KNOWN_SECONDS = 10.0


class MemoryWatch:
    def __init__(self, provider: MemoryProvider, chosen: Callable[[], Awaitable[bool]]) -> None:
        self._provider = provider
        self._chosen = chosen
        self._known: tuple[float, Seen] | None = None
        self._asking = asyncio.Lock()

    async def state(self) -> Seen:
        async with self._asking:
            if self._known is None or time.monotonic() >= self._known[0]:
                seen = await self._ask()
                self._known = (time.monotonic() + _KNOWN_SECONDS, seen)
            return self._known[1]

    async def _ask(self) -> Seen:
        try:
            async with asyncio.timeout(_ANSWER_SECONDS):
                state = await self._provider.state()
        except (OSError, ValueError, RecursionError, aiohttp.ClientError):
            return "unreachable"
        if state != "working":
            return "waiting"
        try:
            # The service learns that one of the two is missing only when it needs it.
            return "working" if await self._chosen() else "waiting"
        except (OSError, asyncpg.PostgresError):
            return "working"


@asynccontextmanager
async def watch_memory(policy: Policy, pool: DatabasePool) -> AsyncIterator[MemoryWatch | None]:
    """The watch on this server's memory service, or None where no service says how it is."""
    try:
        provider = load_watched(policy)
    except ValueError as error:
        # It names the setting and never its value.
        raise SettingError(str(error)) from None
    if provider is None:
        yield None
        return
    try:
        yield MemoryWatch(provider, partial(models_chosen, pool))
    finally:
        await provider.aclose()
