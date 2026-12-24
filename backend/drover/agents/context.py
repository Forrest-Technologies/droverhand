"""What fills a model's context: the parts of a request, in the tokens the provider reported."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, get_args

type ContextPart = Literal[
    "spaceInstructions",
    "instructions",
    "outputStyle",
    "tools",
    "notesAndSkills",
    "summary",
    "messages",
]
# In the order they are shown.
PARTS: tuple[ContextPart, ...] = get_args(ContextPart.__value__)


@dataclass(frozen=True, slots=True)
class ContextUse:
    """One model call: its reported input tokens, shared out by part, and its model's context."""

    tokens: int
    size: int | None
    parts: Mapping[ContextPart, int]


def shared_out(estimates: Mapping[ContextPart, int], tokens: int) -> dict[ContextPart, int]:
    """The reported tokens in proportion to the parts' estimates, adding up to exactly them."""
    total = sum(estimates.values())
    if total <= 0:
        return {"messages": tokens}
    shares = {part: tokens * estimate // total for part, estimate in estimates.items()}
    # What rounding down left over goes to the parts that lost the most by it.
    by_loss = sorted(estimates, key=lambda part: -(tokens * estimates[part] % total))
    for part in by_loss[: tokens - sum(shares.values())]:
        shares[part] += 1
    return shares
