"""What DroverHand asks of a memory service, whichever one the operator set."""

import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar, Literal, Protocol, Self
from uuid import UUID

from drover.policy import Policy

# "waiting": it takes and gives what it has, but no model answers it, so it learns nothing new.
type MemoryState = Literal["working", "waiting"]


class MemoryRefused(OSError):
    """The memory service answered with an error status; the status says why, no content."""

    def __init__(self, status: int) -> None:
        super().__init__("Memory service refused operation")
        self.status = status


@dataclass(frozen=True, slots=True)
class MemoryLimits:
    """How long the callers wait for the service, and how much it may tell a run."""

    # Seconds for sending a run's words, and for forgetting.
    remember_timeout: int = 5
    recall_timeout: int = 5
    recall_characters: int = 4000

    @classmethod
    def load(cls) -> Self:
        limits = cls(
            int(os.getenv("Drover__Memory__RememberTimeoutSeconds", "5")),
            int(os.getenv("Drover__Memory__RecallTimeoutSeconds", "5")),
            int(os.getenv("Drover__Memory__RecallMaxCharacters", "4000")),
        )
        if min(limits.remember_timeout, limits.recall_timeout, limits.recall_characters) <= 0:
            raise ValueError("Invalid memory service limits")
        return limits


class MemoryProvider(Protocol):
    """One memory service. It raises ``MemoryRefused`` when the service answers with an error."""

    # The value of Drover__Memory__Provider that chooses it, which run events also carry.
    kind: ClassVar[str]
    # What people see the service called.
    name: ClassVar[str]
    # The settings only this service has, by their full names.
    settings: ClassVar[tuple[str, ...]]
    # Whether a person's lead is given what their other bots learned too.
    lead_recalls_all: ClassVar[bool]
    # Whether it says itself how it is. Of one that does not, only failed calls are known.
    tells_state: ClassVar[bool]

    @classmethod
    def load(cls, policy: Policy) -> Self:
        """The service as the environment sets it up."""
        ...

    @classmethod
    def is_set_up(cls) -> bool:
        """Whether the environment says where the service is."""
        ...

    @property
    def limits(self) -> MemoryLimits: ...

    async def state(self) -> MemoryState:
        """How the service says it is. Asked only of one that ``tells_state``."""
        ...

    async def remember(
        self, space: UUID, person: UUID, bot: UUID, thread: UUID, turns: list[tuple[UUID, str, str]]
    ) -> None: ...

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
        """Facts from the ``sources``, which are conversations of ``bot``, or of ``others`` when it
        leads and the service has ``lead_recalls_all``."""
        ...

    async def forget(self, space: UUID, person: UUID, thread: UUID | None) -> None:
        """Forget one conversation, or everything about the person when ``thread`` is None."""
        ...

    async def aclose(self) -> None: ...
