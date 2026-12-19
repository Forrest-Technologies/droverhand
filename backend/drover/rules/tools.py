"""Exact catalog rule.* handlers for an already-open fenced tenant transaction."""

from __future__ import annotations

from typing import cast
from uuid import UUID

from drover.data import TenantWork
from drover.rules.store import RuleProblem, RuleStore
from drover.rules.types import RuleBody

RULE_TOOL_NAMES = (
    "rule.list",
    "rule.manage_own",
    "rule.add_for_descendant",
    "rule.change_for_descendant",
)


class RuleToolHandlers:
    def __init__(
        self,
        work: TenantWork,
        store: RuleStore,
        acting_bot_id: UUID,
        acting_user_id: UUID,
    ) -> None:
        self._work = work
        self._store = store
        self._acting_bot_id = acting_bot_id
        self._acting_user_id = acting_user_id

    async def call(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
        if name not in RULE_TOOL_NAMES:
            raise RuleProblem("Unknown rule tool.")
        allowed = (
            {"bot_id"}
            if name == "rule.list"
            else {"operation", "id", "rule"}
            if name == "rule.manage_own"
            else {"bot_id", "operation", "id", "rule"}
        )
        if arguments.keys() - allowed:
            raise RuleProblem("The rule tool received an unknown argument.")
        target = _uuid(arguments.get("bot_id")) or self._acting_bot_id
        if not await self._store.is_descendant(self._work, self._acting_bot_id, target):
            raise RuleProblem("That bot is not beneath the calling bot.")
        if name == "rule.list":
            return await self._list(target)
        operation = arguments.get("operation")
        if not isinstance(operation, str):
            raise RuleProblem("Choose a rule operation.")
        if name == "rule.manage_own" and target != self._acting_bot_id:
            raise RuleProblem("This tool only manages the calling bot's own rules.")
        if name == "rule.add_for_descendant" and (
            target == self._acting_bot_id or operation != "add"
        ):
            raise RuleProblem("Choose a descendant and the add operation.")
        if name == "rule.change_for_descendant" and (
            target == self._acting_bot_id or operation not in ("change", "remove")
        ):
            raise RuleProblem("Choose a descendant and change or remove.")
        return await self._mutate(target, operation, arguments)

    async def _list(self, target: UUID) -> dict[str, object]:
        rules = (await self._store.list(self._work, target)).rules
        descendants = await self._work.connection.fetch(
            """WITH RECURSIVE children AS (
                   SELECT id,name,handle,parent_bot_id FROM bots WHERE parent_bot_id=$1
                   UNION ALL SELECT bot.id,bot.name,bot.handle,bot.parent_bot_id
                     FROM bots bot JOIN children ON bot.parent_bot_id=children.id)
               SELECT id,name,handle FROM children ORDER BY name,id""",
            target,
        )
        return {
            "rules": [
                {
                    "rule": _rule_json(rule, target),
                    "may_change": rule.bot_id == target
                    and await self._store.can_bot_change(self._work, rule, self._acting_bot_id),
                }
                for rule in rules
            ],
            "bots_beneath": [
                {"id": str(row["id"]), "name": row["name"], "handle": row["handle"]}
                for row in descendants
            ],
        }

    async def _mutate(
        self, target: UUID, operation: str, arguments: dict[str, object]
    ) -> dict[str, object]:
        rule_id = _uuid(arguments.get("id"))
        if operation == "remove":
            if rule_id is None:
                raise RuleProblem("Give the id of the rule to remove.")
            if not await self._store.remove(
                self._work,
                bot_id=target,
                rule_id=rule_id,
                actor_user_id=self._acting_user_id,
                managing_bot_id=self._acting_bot_id,
            ):
                raise RuleProblem("That rule is not the selected bot's own rule.")
            return {"removed": str(rule_id)}
        body = arguments.get("rule")
        if not isinstance(body, dict):
            raise RuleProblem("Give the full rule to add or change.")
        if operation == "change" and rule_id is None:
            raise RuleProblem("Give the id of the rule to change.")
        saved = await self._store.save(
            self._work,
            bot_id=target,
            body=RuleBody.model_validate(body),
            actor_user_id=self._acting_user_id,
            rule_id=rule_id if operation == "change" else None,
            managing_bot_id=self._acting_bot_id,
        )
        return {"id": str(saved), "operation": operation}


def _uuid(value: object) -> UUID | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise RuleProblem("A bot or rule id must be a UUID string.")
    try:
        return UUID(value)
    except ValueError:
        raise RuleProblem("A bot or rule id must be a UUID string.") from None


def _rule_json(rule: object, target: UUID) -> dict[str, object]:
    from drover.rules.types import Rule

    item = cast("Rule", rule)
    return {
        "id": str(item.id),
        "bot_id": None if item.bot_id is None else str(item.bot_id),
        "bot_name": item.bot_name,
        "inherited": item.bot_id != target,
        "name": item.name,
        "enabled": item.enabled,
        "position": item.position,
        "checkpoint": item.checkpoint,
        "effect": item.effect,
        "conditions": [_tool_condition(condition) for condition in item.conditions],
        "notes": [],
        "all_bots": item.bot_id is None,
        "locked": item.locked,
        "off_here": item.off_here,
        "off_for": [],
    }


def _tool_condition(condition: object) -> dict[str, object]:
    from drover.rules.types import RuleCondition

    result = cast(RuleCondition, condition).model_dump(by_alias=True, exclude_none=True)
    for camel, snake in (
        ("toolKinds", "tool_kinds"),
        ("timeZone", "time_zone"),
        ("minConfidence", "min_confidence"),
    ):
        if camel in result:
            result[snake] = result.pop(camel)
    return result
