"""What DroverHand asks of a memory service, whichever one the operator set."""

import os
from dataclasses import dataclass
from typing import ClassVar, Protocol, Self
from uuid import UUID

from drover.policy import Policy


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

    @classmethod
    def load(cls, policy: Policy) -> Self:
        """The service as the environment sets it up."""
        ...

    @property
    def limits(self) -> MemoryLimits: ...

    async def remember(
        self, space: UUID, person: UUID, bot: UUID, thread: UUID, turns: list[tuple[UUID, str, str]]
    ) -> None: ...

    async def recall(
        self, space: UUID, person: UUID, bot: UUID, sources: list[UUID], query: str, maximum: int
    ) -> str: ...

    async def forget(self, space: UUID, person: UUID, thread: UUID | None) -> None:
        """Forget one conversation, or everything about the person when ``thread`` is None."""
        ...

    async def aclose(self) -> None: ...
