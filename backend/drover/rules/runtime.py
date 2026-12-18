"""In-transaction rule loading and pure checkpoint enforcement."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import cast
from uuid import UUID

import asyncpg

from drover.data import TenantWork
from drover.policy import Policy
from drover.rules.evaluator import evaluate
from drover.rules.types import (
    Checkpoint,
    Effect,
    Rule,
    RuleCondition,
    RuleDecision,
    RuleEnforcementError,
    RuleSubject,
    ToolKind,
)


@dataclass(frozen=True, slots=True)
class JudgmentRequest:
    rule_id: UUID
    statement: str
    min_confidence: float


class RuleSet:
    def __init__(self, rules: tuple[Rule, ...], policy: Policy) -> None:
        self.rules = rules
        self._written_patterns = policy.enabled("AllowWrittenRulePatterns")
        self._judged_rules = policy.enabled("AllowJudgedRules")

    def judgments_due(self, subject: RuleSubject) -> tuple[JudgmentRequest, ...]:
        if not self._judged_rules:
            return ()
        return tuple(
            JudgmentRequest(rule.id, condition.statement or "", condition.minConfidence or 0.8)
            for rule in self.rules
            if rule.enabled and not rule.off_here and rule.checkpoint == subject.checkpoint
            for condition in rule.conditions
            if condition.kind == "judged"
        )

    async def check(
        self,
        subject: RuleSubject,
        judgments: dict[UUID, float | None] | None = None,
    ) -> RuleDecision | None:
        async def settled(statement: str, checked: RuleSubject) -> float | None:
            del statement, checked
            return None

        table = judgments or {}

        async def lookup(statement: str, checked: RuleSubject) -> float | None:
            del checked
            for rule in self.rules:
                if any(
                    condition.kind == "judged" and condition.statement == statement
                    for condition in rule.conditions
                ):
                    return table.get(rule.id)
            return None

        return await evaluate(
            self.rules,
            subject,
            written_patterns=self._written_patterns,
            judged_rules=self._judged_rules,
            judge=lookup if judgments is not None else settled,
        )

    async def before_tool(
        self,
        tool_name: str,
        tool_kind: ToolKind,
        arguments: object,
        *,
        tool_calls: int,
        tokens: int,
        judgments: dict[UUID, float | None] | None = None,
    ) -> RuleDecision | None:
        return await self.check(
            RuleSubject(
                "before_tool",
                tool_name,
                tool_kind,
                arguments,
                tool_calls=tool_calls,
                tokens=tokens,
            ),
            judgments,
        )

    async def after_tool(
        self,
        tool_name: str,
        tool_kind: ToolKind,
        result: object,
        *,
        tool_calls: int,
        tokens: int,
        judgments: dict[UUID, float | None] | None = None,
    ) -> RuleDecision | None:
        return await self.check(
            RuleSubject(
                "after_tool",
                tool_name,
                tool_kind,
                result,
                tool_calls=tool_calls,
                tokens=tokens,
            ),
            judgments,
        )

    async def before_reply(
        self,
        text: str,
        *,
        tool_calls: int,
        tokens: int,
        judgments: dict[UUID, float | None] | None = None,
    ) -> RuleDecision | None:
        return await self.check(
            RuleSubject("before_reply", text=text, tool_calls=tool_calls, tokens=tokens), judgments
        )

    async def message_arrives(
        self,
        text: str,
        *,
        tool_calls: int,
        tokens: int,
    ) -> RuleDecision | None:
        return await self.check(
            RuleSubject("message_arrives", text=text, tool_calls=tool_calls, tokens=tokens)
        )


class RuleRuntime:
    def __init__(self, policy: Policy) -> None:
        self._policy = policy

    async def load(self, work: TenantWork, bot_id: UUID) -> RuleSet:
        status = await work.connection.fetchrow(
            """WITH RECURSIVE path AS (
                   SELECT id,parent_bot_id,0 distance,ARRAY[id] seen,false cycle
                     FROM bots WHERE id=$1
                   UNION ALL
                   SELECT parent.id,parent.parent_bot_id,path.distance+1,
                          path.seen || parent.id,parent.id=ANY(path.seen)
                     FROM bots parent JOIN path ON path.parent_bot_id=parent.id
                    WHERE path.distance < 63 AND NOT path.cycle
               )
               SELECT count(*) count,
                      COALESCE(bool_or(cycle OR (distance=63 AND parent_bot_id IS NOT NULL)),false)
                        incomplete
                 FROM path""",
            bot_id,
        )
        if status is None or status["count"] == 0:
            raise LookupError("Bot not found.")
        if status["incomplete"]:
            raise RuleEnforcementError("The bot ancestry could not be read safely.")
        rows = await work.connection.fetch(
            """WITH RECURSIVE path AS (
                   SELECT id,parent_bot_id,0 distance,name,ARRAY[id] seen FROM bots WHERE id=$1
                   UNION ALL
                   SELECT parent.id,parent.parent_bot_id,path.distance+1,parent.name,
                          path.seen || parent.id
                     FROM bots parent JOIN path ON path.parent_bot_id=parent.id
                    WHERE path.distance < 63 AND NOT parent.id=ANY(path.seen)
               )
               SELECT rule.*,COALESCE(path.name,'') bot_name,
                      COALESCE(path.distance,2147483647) distance,
                      $1=ANY(rule.off_for_bot_ids) off_here
                 FROM bot_rules rule
                 LEFT JOIN path ON path.id=rule.bot_id
                WHERE rule.bot_id IS NULL OR path.id IS NOT NULL
                ORDER BY CASE WHEN rule.bot_id IS NULL THEN 0 ELSE 1 END,
                         path.distance DESC NULLS LAST,rule.position,rule.id""",
            bot_id,
        )
        return RuleSet(tuple(_row(row) for row in rows), self._policy)


def _row(row: asyncpg.Record) -> Rule:
    item = dict(row)
    raw = item["conditions"]
    values = json.loads(raw) if isinstance(raw, str) else raw
    conditions = tuple(
        RuleCondition.model_validate(value) for value in cast("list[object]", values)
    )
    return Rule(
        id=cast(UUID, item["id"]),
        space_id=cast(UUID, item["space_id"]),
        bot_id=cast(UUID | None, item["bot_id"]),
        bot_name=cast(str, item["bot_name"]),
        inherited=cast(int, item["distance"]) > 0,
        name=cast(str, item["name"]),
        enabled=cast(bool, item["enabled"]),
        position=cast(int, item["position"]),
        checkpoint=cast(Checkpoint, item["checkpoint"]),
        effect=cast(Effect, item["effect"]),
        conditions=conditions,
        locked=cast(bool, item["locked"]),
        managing_bot_id=cast(UUID | None, item["managing_bot_id"]),
        off_here=cast(bool, item["off_here"]),
        off_for=tuple(cast(list[UUID], item["off_for_bot_ids"])),
    )
