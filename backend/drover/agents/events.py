"""Vendor-free events emitted by the built-in agent runtime."""

from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from drover.agents.context import ContextUse


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str
    message_id: str | None


@dataclass(frozen=True, slots=True)
class ReasoningDelta:
    text: str
    message_id: str | None


@dataclass(frozen=True, slots=True)
class ToolCallRequested:
    call_id: str
    tool_name: str
    arguments: str


@dataclass(frozen=True, slots=True)
class ToolCallFinished:
    call_id: str
    is_error: bool
    result: str


@dataclass(frozen=True, slots=True)
class ApprovalRule:
    id: UUID
    name: str
    why: str


@dataclass(frozen=True, slots=True)
class ApprovalRequested:
    request_id: str
    call_id: str
    tool_name: str
    arguments: str
    rule: ApprovalRule | None = None
    # "tools.use" when the model reached the tool through tools_use, as the engine's event says.
    via: str | None = None


@dataclass(frozen=True, slots=True)
class RunFinished:
    outcome: Literal["completed", "waiting"]


# The most tokens one call is recorded with: the largest whole number every client reads exactly
# from JSON. A run at it is past any token limit, and a thousand of them add up within a bigint.
MOST_TOKENS = 2**53 - 1


@dataclass(frozen=True, slots=True)
class UsageRecorded:
    """A model call's token counts. A provider's count is only its word, and one too large to
    store must not cost the run its reply: it is recorded as the most there can be."""

    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    # What the input was made of, when the call's request was measured.
    context: ContextUse | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        for name in ("input_tokens", "output_tokens", "cached_input_tokens", "reasoning_tokens"):
            if getattr(self, name) > MOST_TOKENS:
                object.__setattr__(self, name, MOST_TOKENS)


@dataclass(frozen=True, slots=True)
class StepEstimated:
    """What a model call was estimated to read, and whether its request was shortened to fit."""

    estimated_input_tokens: int
    shortened: bool


type AgentEvent = (
    TextDelta
    | ReasoningDelta
    | ToolCallRequested
    | ToolCallFinished
    | ApprovalRequested
    | UsageRecorded
    | StepEstimated
    | RunFinished
)
