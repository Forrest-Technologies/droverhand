"""Typed contracts shared by rule routes, tools, and run enforcement."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

Checkpoint = Literal["before_tool", "after_tool", "before_reply", "message_arrives"]
Effect = Literal["redact", "ask", "block", "stop"]
Judgment = Literal["applies", "passes", "unsure", "failed"]
ToolKind = Literal["read", "write", "critical"]
ConditionKind = Literal[
    "tool_is",
    "tool_kind",
    "text_contains",
    "text_matches",
    "not_in_list",
    "text_holds",
    "time_is",
    "run_exceeds",
    "judged",
]


class RuleCondition(BaseModel):
    model_config = ConfigDict(strict=True, populate_by_name=True, extra="forbid")
    kind: ConditionKind
    tools: list[str] | None = None
    toolKinds: list[ToolKind] | None = Field(
        default=None, validation_alias=AliasChoices("toolKinds", "tool_kinds")
    )
    argument: str | None = None
    entries: list[str] | None = None
    pattern: str | None = None
    builtin: Literal["email_address", "card_number", "key"] | None = None
    from_: str | None = Field(default=None, alias="from")
    to: str | None = None
    weekdays: list[str] | None = None
    timeZone: str | None = Field(
        default=None, validation_alias=AliasChoices("timeZone", "time_zone")
    )
    counter: Literal["tool_calls", "tokens"] | None = None
    limit: int | None = None
    statement: str | None = None
    minConfidence: float | None = Field(
        default=None, validation_alias=AliasChoices("minConfidence", "min_confidence")
    )


def parse_stored_condition(value: object) -> RuleCondition:
    """Parse a stored bot_rules.conditions item, ignoring legacy .NET computed fields."""
    return RuleCondition.model_validate(value, strict=False, extra="ignore")


class RuleBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: str | None
    enabled: bool
    checkpoint: Checkpoint | None
    effect: Effect | None
    conditions: list[RuleCondition] | None
    position: int | None = None
    locked: bool = False


class TryRules(BaseModel):
    model_config = ConfigDict(strict=True, populate_by_name=True, extra="forbid")
    checkpoint: Checkpoint | None
    tool: str | None = None
    json_: str | None = Field(default=None, alias="json")
    text: str | None = None
    draft: RuleBody | None = None
    draftRuleId: UUID | None = Field(
        default=None, validation_alias=AliasChoices("draftRuleId", "draft_rule_id")
    )


@dataclass(frozen=True, slots=True)
class Rule:
    id: UUID
    space_id: UUID
    bot_id: UUID | None
    bot_name: str
    inherited: bool
    name: str
    enabled: bool
    position: int
    checkpoint: Checkpoint
    effect: Effect
    conditions: tuple[RuleCondition, ...]
    locked: bool = False
    managing_bot_id: UUID | None = None
    off_here: bool = False
    off_for: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class RuleSubject:
    checkpoint: Checkpoint
    tool_name: str | None = None
    tool_kind: ToolKind | None = None
    json: object | None = None
    text: str | None = None
    now: datetime | None = None
    tool_calls: int = 0
    tokens: int = 0


@dataclass(frozen=True, slots=True)
class RuleDecision:
    effect: Effect
    why: str
    rule_id: UUID
    rule_name: str
    redacted_text: str | None = None
    redacted_json: object | None = None
    applied: tuple[str, ...] = ()
    judgment: Judgment | None = None
    probability: float | None = None
    # ActiveRule.Judged.Statement: the sentence of the deciding rule's first judged condition.
    statement: str | None = None


class RuleEnforcementError(RuntimeError):
    """The caller must refuse the guarded action when rule enforcement fails."""
