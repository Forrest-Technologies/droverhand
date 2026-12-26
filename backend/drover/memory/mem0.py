"""The memory service that ships beside DroverHand (docs/adr/0072), over its own small HTTP form.

The other end is backend/mem0, which holds the Mem0 package. Nothing of it is imported here. It is
given ids and words, never a name or an address of a person.
"""

import json
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, ClassVar, Self
from uuid import UUID

from drover.config import secret
from drover.memory.facts import bounded, person_in_space
from drover.memory.provider import MemoryLimits, MemoryRefused, MemoryState
from drover.policy import Policy
from drover.providers.transport import SecureTransport

_PREFIX = "Drover__Memory__Mem0__"
_REQUEST_SECONDS = 10
# The service takes 8 MiB and 1,000 messages at once, and a character is up to 12 bytes of JSON.
_CHARACTERS_AT_ONCE = 500_000
_MESSAGES_AT_ONCE = 1_000
# Its embedding model reads the start of a longer question, which says what it is about.
_SEARCH_CHARACTERS = 4_000
_MAX_FACTS = 100
_MAX_RESPONSE_BYTES = 4 * 1024 * 1024


def _parts(messages: Iterator[dict[str, str]]) -> Iterator[list[dict[str, str]]]:
    """The messages in groups the service takes at once. The same turn always makes the same ones,
    by which the service knows a turn it already has."""
    group: list[dict[str, str]] = []
    size = 0
    for message in messages:
        length = len(message["content"])
        if group and (size + length > _CHARACTERS_AT_ONCE or len(group) == _MESSAGES_AT_ONCE):
            yield group
            group, size = [], 0
        group.append(message)
        size += length
    if group:
        yield group


def _fact(item: Any) -> str:
    if (
        not isinstance(item, dict)
        or not isinstance(text := item.get("text"), str)
        or not isinstance(at := item.get("learned_at"), str)
        or (learned := datetime.fromisoformat(at)).tzinfo is None
    ):
        raise ValueError("Invalid memory fact")
    # Nothing here replaces an older fact, so the day says which of two that disagree is newer.
    return f"[{learned.astimezone(UTC).date().isoformat()}] {text}"


@dataclass(frozen=True, slots=True)
class Mem0:
    kind: ClassVar[str] = "mem0"
    name: ClassVar[str] = "Mem0"
    settings: ClassVar[tuple[str, ...]] = (
        _PREFIX + "BaseUrl",
        _PREFIX + "ApiKey",
        _PREFIX + "ApiKeyFile",
    )
    lead_recalls_all: ClassVar[bool] = True
    tells_state: ClassVar[bool] = True

    transport: SecureTransport
    key: str = field(repr=False)
    limits: MemoryLimits = field(default_factory=MemoryLimits)

    @classmethod
    def is_set_up(cls) -> bool:
        return bool(os.getenv(_PREFIX + "BaseUrl", "").strip())

    @classmethod
    def load(cls, policy: Policy) -> Self:
        del policy
        if not cls.is_set_up():
            raise ValueError(f"Set {_PREFIX}BaseUrl to the address of the memory service")
        key = secret(_PREFIX + "ApiKey")
        limits = MemoryLimits.load()
        transport = SecureTransport(
            os.environ[_PREFIX + "BaseUrl"].strip(),
            # The operator's own service, on a private network by design. Nobody else can name it.
            allow_private_network=True,
            timeout_seconds=_REQUEST_SECONDS,
            # It serves every space. A recall that read a late answer to another call would hand one
            # person's facts to another's bot.
            reuse=False,
        )
        return cls(transport, key, limits)

    async def aclose(self) -> None:
        await self.transport.aclose()

    async def _ask(self, method: str, path: str, body: object | None = None) -> Any:
        headers = {"Authorization": f"Bearer {self.key}"}
        async with self.transport.stream(method, path, headers=headers, body=body) as reply:
            if not 200 <= reply.status < 300:
                raise MemoryRefused(reply.status)
            if reply.status != 200:
                return None
            raw = bytearray()
            async for chunk in reply.content.iter_chunked(65536):
                raw.extend(chunk)
                if len(raw) > _MAX_RESPONSE_BYTES:
                    raise ValueError("Memory response too large")
        return json.loads(raw)

    async def state(self) -> MemoryState:
        answer = await self._ask("GET", "/v1/status")
        if not isinstance(answer, dict) or not isinstance(models := answer.get("models"), bool):
            raise ValueError("Invalid memory status")  # noqa: TRY004 - a malformed reply
        return "working" if models else "waiting"

    async def remember(
        self, space: UUID, person: UUID, bot: UUID, thread: UUID, turns: list[tuple[UUID, str, str]]
    ) -> None:
        """Answered as soon as the words are kept. Facts are taken from them later."""
        messages = (
            {
                "role": "user" if speaker == person else "assistant",
                "content": text[start : start + _CHARACTERS_AT_ONCE],
                "at": at,
            }
            for speaker, text, at in turns
            for start in range(0, len(text), _CHARACTERS_AT_ONCE)
        )
        for part in _parts(messages):
            await self._ask(
                "POST",
                "/v1/turns",
                {
                    "user_id": person_in_space(space, person),
                    "agent_id": bot.hex,
                    "run_id": thread.hex,
                    "messages": part,
                },
            )

    async def recall(
        self,
        space: UUID,
        person: UUID,
        bot: UUID,
        sources: list[UUID],
        query: str,
        maximum: int,
        others: Sequence[UUID] = (),
    ) -> str:
        if not sources or maximum <= 0:
            return ""
        answer = await self._ask(
            "POST",
            "/v1/recall",
            {
                "user_id": person_in_space(space, person),
                "agent_ids": [item.hex for item in (bot, *others)],
                "run_ids": [item.hex for item in sources],
                "query": query[:_SEARCH_CHARACTERS],
                "limit": min(_MAX_FACTS, max(1, maximum // 80)),
            },
        )
        if not isinstance(answer, dict) or not isinstance(facts := answer.get("facts"), list):
            raise ValueError("Invalid memory answer")  # noqa: TRY004 - a malformed reply
        # The newest first, as the service sends them, so that those left out are the oldest.
        return bounded(map(_fact, facts), maximum)

    async def forget(self, space: UUID, person: UUID, thread: UUID | None) -> None:
        await self._ask(
            "POST",
            "/v1/forget",
            {
                "user_id": person_in_space(space, person),
                "run_id": thread.hex if thread is not None else None,
            },
        )
