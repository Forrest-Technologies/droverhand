"""Stage file bytes before governance. Publish only with a successful tool result."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from drover.agents import ToolOutcome
from drover.data import TenantWork


@dataclass(frozen=True, slots=True)
class PendingFile:
    outcome: ToolOutcome
    attach: Callable[[TenantWork], Awaitable[bool | dict[str, object]]]
    cleanup: Callable[[], Awaitable[None]]
