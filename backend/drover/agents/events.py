"""Vendor-free events emitted by the built-in agent runtime."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID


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


@dataclass(frozen=True, slots=True)
class RunFinished:
    outcome: Literal["completed", "waiting"]


@dataclass(frozen=True, slots=True)
class UsageRecorded:
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int


type AgentEvent = (
    TextDelta
    | ReasoningDelta
    | ToolCallRequested
    | ToolCallFinished
    | ApprovalRequested
    | UsageRecorded
    | RunFinished
)
