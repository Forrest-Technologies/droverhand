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


@dataclass(frozen=True, slots=True)
class UsageRecorded:
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    # What the input was made of, when the call's request was measured.
    context: ContextUse | None = field(default=None, kw_only=True)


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
