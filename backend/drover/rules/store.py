"""Rule validation and mutation inside an already-open tenant transaction."""

from __future__ import annotations

import json
import re
from typing import cast
from uuid import UUID, uuid4

import asyncpg

from drover import audit
from drover.data import TenantWork
from drover.policy import Policy
from drover.rules.runtime import RuleRuntime, RuleSet
from drover.rules.types import RuleBody, RuleCondition, parse_stored_condition


class RuleProblem(ValueError):
    pass


class RuleStore:
    def __init__(self, policy: Policy) -> None:
        self._policy = policy
        self._runtime = RuleRuntime(policy)

    async def list(self, work: TenantWork, bot_id: UUID) -> RuleSet:
        return await self._runtime.load(work, bot_id)

    async def save(
        self,
        work: TenantWork,
        *,
        bot_id: UUID | None,
        body: RuleBody,
        actor_user_id: UUID,
        rule_id: UUID | None = None,
        managing_bot_id: UUID | None = None,
        suggestion_id: UUID | None = None,
    ) -> UUID:
        normalized = validate(body, self._policy)
        if managing_bot_id is not None:
            _validate_bot_authored(normalized)
        if bot_id is not None and not await work.connection.fetchval(
            "SELECT EXISTS(SELECT 1 FROM bots WHERE NOT is_chat_host AND id=$1 AND status<>'removed')",
            bot_id,
        ):
            raise LookupError("Bot not found.")
        space_id = cast(
            UUID,
            await work.connection.fetchval(
                "SELECT id FROM spaces WHERE id=current_setting('drover.space_id')::uuid FOR UPDATE"
            ),
        )
        before: dict[str, object] | None = None
        off_for: list[UUID] = []
        wanted = normalized.position
        rows = await work.connection.fetch(
            """SELECT id,position FROM bot_rules
                WHERE bot_id IS NOT DISTINCT FROM $1 ORDER BY position,id FOR UPDATE""",
            bot_id,
        )
        if rule_id is None:
            limit = _policy_int(self._policy, "MaxRulesPerBot")
            if len(rows) >= limit:
                raise RuleProblem(f"A bot has at most {limit} rules. Remove one first.")
            rule_id = uuid4()
            await work.connection.execute(
                """INSERT INTO bot_rules
                   (id,space_id,bot_id,name,enabled,position,checkpoint,effect,conditions,
                    created_by_user_id,managing_bot_id,locked,off_for_bot_ids)
                   VALUES($1,current_setting('drover.space_id')::uuid,$2,$3,$4,$5,$6,$7,$8::jsonb,
                          $9,$10,$11,'{}')""",
                rule_id,
                bot_id,
                normalized.name,
                normalized.enabled,
                len(rows),
                normalized.checkpoint,
                normalized.effect,
                _conditions_json(normalized.conditions or []),
                actor_user_id,
                managing_bot_id,
                normalized.locked if bot_id is None else False,
            )
        else:
            existing = await work.connection.fetchrow(
                """SELECT *,conditions::text conditions_text FROM bot_rules
                    WHERE id=$1 AND bot_id IS NOT DISTINCT FROM $2 FOR UPDATE""",
                rule_id,
                bot_id,
            )
            if existing is None:
                raise LookupError("Rule not found.")
            if managing_bot_id is not None and not await self._may_bot_change(
                work, cast(UUID | None, existing["managing_bot_id"]), managing_bot_id
            ):
                raise LookupError("Rule not found.")
            before = _row_snapshot(existing)
            if wanted is None:
                # Left out, a changed rule stays where it is. Only a new one goes last.
                wanted = [row["id"] for row in rows].index(rule_id)
            off_for = cast("list[UUID]", existing["off_for_bot_ids"])
            await work.connection.execute(
                """UPDATE bot_rules SET name=$3,enabled=$4,checkpoint=$5,effect=$6,
                       conditions=$7::jsonb,locked=$8,managing_bot_id=$9,
                       off_for_bot_ids=CASE WHEN $8 THEN '{}' ELSE off_for_bot_ids END
                     WHERE id=$1 AND bot_id IS NOT DISTINCT FROM $2""",
                rule_id,
                bot_id,
                normalized.name,
                normalized.enabled,
                normalized.checkpoint,
                normalized.effect,
                _conditions_json(normalized.conditions or []),
                normalized.locked if bot_id is None else False,
                managing_bot_id,
            )
        position = await self._place(work, bot_id, rule_id, wanted)
        locked = normalized.locked if bot_id is None else False
        # A locked rule is back on for every bot it was off for, and each bot's log says so.
        back_on = off_for if locked else []
        after = _snapshot(
            name=normalized.name,
            enabled=normalized.enabled,
            position=position,
            checkpoint=normalized.checkpoint,
            effect=normalized.effect,
            conditions=normalized.conditions or [],
            managing_bot_id=managing_bot_id,
            locked=locked,
            off_for=[] if locked else off_for,
            all_bots=bot_id is None,
        )
        about: dict[str, object] = {"rule_id": str(rule_id)}
        if suggestion_id is not None:
            about["suggestion_id"] = str(suggestion_id)
        await audit.record(
            work.connection,
            space_id,
            actor_user_id,
            ("rule." if bot_id is not None else "space_rule.")
            + ("added" if before is None else "changed"),
            "space" if bot_id is None else "bot",
            space_id if bot_id is None else bot_id,
            before,
            after,
            about,
            bot=managing_bot_id,
        )
        for bot in back_on:
            await audit.record(
                work.connection,
                space_id,
                actor_user_id,
                "space_rule.on_for_bot",
                "bot",
                bot,
                about={"rule_id": str(rule_id)},
            )
        return rule_id

    async def remove(
        self,
        work: TenantWork,
        *,
        bot_id: UUID | None,
        rule_id: UUID,
        actor_user_id: UUID,
        managing_bot_id: UUID | None = None,
    ) -> bool:
        if managing_bot_id is not None:
            row = await work.connection.fetchrow(
                """SELECT managing_bot_id FROM bot_rules
                    WHERE id=$1 AND bot_id IS NOT DISTINCT FROM $2 FOR UPDATE""",
                rule_id,
                bot_id,
            )
            if row is None or not await self._may_bot_change(
                work, cast(UUID | None, row["managing_bot_id"]), managing_bot_id
            ):
                return False
        deleted = await work.connection.fetchrow(
            """DELETE FROM bot_rules WHERE id=$1 AND bot_id IS NOT DISTINCT FROM $2
               RETURNING *,conditions::text conditions_text""",
            rule_id,
            bot_id,
        )
        if deleted is None:
            return False
        await self._renumber(work, bot_id)
        space_id = cast(UUID, deleted["space_id"])
        await audit.record(
            work.connection,
            space_id,
            actor_user_id,
            "space_rule.removed" if bot_id is None else "rule.removed",
            "space" if bot_id is None else "bot",
            space_id if bot_id is None else bot_id,
            _row_snapshot(deleted),
            None,
            {"rule_id": str(rule_id)},
            bot=managing_bot_id,
        )
        return True

    async def set_space_rule(
        self, work: TenantWork, bot_id: UUID, rule_id: UUID, *, on: bool, actor_user_id: UUID
    ) -> None:
        await work.connection.fetchval(
            "SELECT id FROM bots WHERE NOT is_chat_host AND id=$1 FOR UPDATE", bot_id
        )
        row = await work.connection.fetchrow(
            """SELECT space_id,locked,off_for_bot_ids FROM bot_rules
               WHERE id=$1 AND bot_id IS NULL FOR UPDATE""",
            rule_id,
        )
        if row is None:
            raise LookupError("Rule or bot not found.")
        if not on and row["locked"]:
            raise RuleProblem("A locked rule is on for every bot.")
        ids = set(cast("list[UUID]", row["off_for_bot_ids"]))
        if (bot_id in ids) != on:
            return
        if on:
            ids.discard(bot_id)
        else:
            ids.add(bot_id)
        await work.connection.execute(
            "UPDATE bot_rules SET off_for_bot_ids=$2 WHERE id=$1", rule_id, list(ids)
        )
        await audit.record(
            work.connection,
            cast(UUID, row["space_id"]),
            actor_user_id,
            "space_rule.on_for_bot" if on else "space_rule.off_for_bot",
            "bot",
            bot_id,
            about={"rule_id": str(rule_id)},
        )

    async def is_descendant(self, work: TenantWork, ancestor: UUID, candidate: UUID) -> bool:
        return bool(
            await work.connection.fetchval(
                """WITH RECURSIVE path AS (
                       SELECT id,parent_bot_id FROM bots WHERE NOT is_chat_host AND id=$1
                       UNION ALL SELECT bot.id,bot.parent_bot_id
                         FROM bots bot JOIN path ON bot.id=path.parent_bot_id)
                   SELECT EXISTS(SELECT 1 FROM path WHERE id=$2)""",
                candidate,
                ancestor,
            )
        )

    async def can_bot_change(self, work: TenantWork, rule: object, caller: UUID) -> bool:
        from drover.rules.types import Rule

        found = cast(Rule, rule)
        return found.bot_id is not None and await self._may_bot_change(
            work, found.managing_bot_id, caller
        )

    async def _may_bot_change(self, work: TenantWork, author: UUID | None, caller: UUID) -> bool:
        return author is not None and (
            author == caller or await self.is_descendant(work, caller, author)
        )

    async def _place(
        self, work: TenantWork, bot_id: UUID | None, rule_id: UUID, wanted: int | None
    ) -> int:
        ids = list(
            await work.connection.fetch(
                """SELECT id FROM bot_rules WHERE bot_id IS NOT DISTINCT FROM $1 AND id<>$2
                    ORDER BY position,id""",
                bot_id,
                rule_id,
            )
        )
        position = len(ids) if wanted is None else max(0, min(wanted, len(ids)))
        ordered = [cast("UUID", row["id"]) for row in ids]
        ordered.insert(position, rule_id)
        await _write_positions(work, ordered)
        return position

    async def _renumber(self, work: TenantWork, bot_id: UUID | None) -> None:
        rows = await work.connection.fetch(
            "SELECT id FROM bot_rules WHERE bot_id IS NOT DISTINCT FROM $1 ORDER BY position,id",
            bot_id,
        )
        await _write_positions(work, [cast("UUID", row["id"]) for row in rows])


def validate(body: RuleBody, policy: Policy) -> RuleBody:
    name = (body.name or "").strip()
    if not name or len(name) > 100:
        raise RuleProblem("Give the rule a name of up to 100 characters.")
    if body.checkpoint is None or body.effect is None or body.conditions is None:
        raise RuleProblem("Choose the rule's moment, effect, and conditions.")
    if len(body.conditions) > 10:
        raise RuleProblem("A rule has at most 10 conditions.")
    if body.effect == "ask" and body.checkpoint != "before_tool":
        raise RuleProblem("A person can be asked first only before a tool is used.")
    if body.effect == "redact" and body.checkpoint == "message_arrives":
        raise RuleProblem("A person's own message cannot be redacted.")
    for condition in body.conditions:
        _validate_condition(condition, policy)
    if any(item.kind == "judged" for item in body.conditions):
        if not policy.enabled("AllowJudgedRules"):
            raise RuleProblem("Rules written as a sentence are turned off on this server.")
        if sum(item.kind == "judged" for item in body.conditions) > 1:
            raise RuleProblem("A rule holds one sentence to check.")
        if body.checkpoint not in ("before_tool", "before_reply") or body.effect == "redact":
            raise RuleProblem("A sentence can only ask, block, or stop before a tool or reply.")
    if body.effect == "redact" and not any(
        item.kind in ("text_contains", "text_matches", "text_holds") for item in body.conditions
    ):
        raise RuleProblem("To redact, add a condition that finds text.")
    if any(item.kind == "not_in_list" and item.argument for item in body.conditions) and not any(
        item.kind == "tool_is" for item in body.conditions
    ):
        raise RuleProblem("A list for a named input has to name the tools it is about.")
    return body.model_copy(update={"name": name})


def _validate_condition(condition: RuleCondition, policy: Policy) -> None:
    lists = (condition.tools or []) + (condition.toolKinds or []) + (condition.entries or [])
    if any(not value.strip() or len(value) > 200 for value in lists) or any(
        len(values or []) > 50
        for values in (condition.tools, condition.toolKinds, condition.entries, condition.weekdays)
    ):
        raise RuleProblem("A condition list has invalid or too-long values.")
    if condition.kind == "tool_is" and not condition.tools:
        raise RuleProblem("Choose at least one tool.")
    if condition.kind == "tool_kind" and not condition.toolKinds:
        raise RuleProblem("Choose at least one tool kind.")
    if condition.argument is not None and (
        not condition.argument.strip() or len(condition.argument) > 200
    ):
        raise RuleProblem("Name the argument in up to 200 characters.")
    if condition.kind in ("text_contains", "not_in_list") and not condition.entries:
        raise RuleProblem("Give the condition at least one value.")
    if condition.kind == "text_matches":
        if not policy.enabled("AllowWrittenRulePatterns"):
            raise RuleProblem("Written patterns are turned off on this server.")
        pattern = condition.pattern or ""
        if (
            len(pattern) > 200
            or "(?" in pattern
            or re.search(r"\\\d|[+*}]\s*[+*{]|\([^)]*[+*{][^)]*\)\s*[+*{]", pattern)
        ):
            raise RuleProblem("Use a bounded pattern without lookarounds or backreferences.")
        try:
            re.compile(pattern)
        except re.error:
            raise RuleProblem("The written pattern is invalid.") from None
    if condition.kind == "text_holds" and condition.builtin is None:
        raise RuleProblem("Choose the kind of text to find.")
    if condition.kind == "time_is":
        _validate_time(condition)
    if condition.kind == "run_exceeds" and (
        condition.counter is None
        or condition.limit is None
        or not 0 <= condition.limit <= 1_000_000_000
    ):
        raise RuleProblem("Choose a counter and a limit up to 1000000000.")
    if condition.kind == "judged" and (
        not (condition.statement or "").strip()
        or len((condition.statement or "").strip()) > 200
        or not 0.5 <= (condition.minConfidence or 0.8) <= 0.99
    ):
        raise RuleProblem("Write one sentence and confidence from 0.50 to 0.99.")


def _validate_bot_authored(body: RuleBody) -> None:
    conditions = body.conditions or []
    if (
        body.enabled
        and body.checkpoint == "before_tool"
        and any(item.kind == "judged" for item in conditions)
        and not any(item.kind in ("tool_is", "tool_kind") for item in conditions)
    ):
        raise RuleProblem("Choose which tools this sentence applies to with tool_is or tool_kind.")


def _validate_time(condition: RuleCondition) -> None:
    from datetime import time
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        start = time.fromisoformat(condition.from_ or "")
        end = time.fromisoformat(condition.to or "")
        ZoneInfo(condition.timeZone or "")
        if start.tzinfo or end.tzinfo:
            raise ValueError
    except (ValueError, ZoneInfoNotFoundError):
        raise RuleProblem("Choose two HH:mm times and an IANA time zone.") from None
    if start == end:
        raise RuleProblem("The two times are the same, so the hours cover nothing.")
    weekdays = [value.lower() for value in condition.weekdays or []]
    allowed = {
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    }
    if len(set(weekdays)) != len(weekdays) or any(value not in allowed for value in weekdays):
        raise RuleProblem("Choose each weekday once.")


async def _write_positions(work: TenantWork, ids: list[UUID]) -> None:
    for position, rule_id in enumerate(ids):
        await work.connection.execute(
            "UPDATE bot_rules SET position=$2 WHERE id=$1", rule_id, position
        )


def _conditions_json(conditions: list[RuleCondition]) -> str:
    return json.dumps(
        [condition.model_dump(by_alias=True, exclude_none=True) for condition in conditions],
        separators=(",", ":"),
    )


_TEXT_KINDS = frozenset({"text_contains", "text_matches", "text_holds"})
_DEFAULT_CONFIDENCE = 0.8


def _condition_snapshot(condition: RuleCondition) -> dict[str, object]:
    """A condition as the audit log has always kept it: every field, with what is derived."""
    return {
        "kind": condition.kind,
        "tools": condition.tools or [],
        "tool_kinds": condition.toolKinds or [],
        "argument": condition.argument,
        "entries": condition.entries or [],
        "pattern": condition.pattern,
        "builtin": condition.builtin,
        "from": condition.from_,
        "to": condition.to,
        "weekdays": condition.weekdays or [],
        "time_zone": condition.timeZone,
        "counter": condition.counter,
        "limit": condition.limit,
        "statement": condition.statement,
        "min_confidence": condition.minConfidence,
        "confidence": _DEFAULT_CONFIDENCE
        if condition.minConfidence is None
        else condition.minConfidence,
        "is_judged": condition.kind == "judged",
        "is_pattern": condition.kind in _TEXT_KINDS
        or (condition.kind == "not_in_list" and condition.argument is None),
    }


def _snapshot(
    *,
    name: object,
    enabled: object,
    position: object,
    checkpoint: object,
    effect: object,
    conditions: list[RuleCondition],
    managing_bot_id: UUID | None,
    locked: object,
    off_for: list[UUID],
    all_bots: bool,
) -> dict[str, object]:
    kept: dict[str, object] = {
        "name": name,
        "enabled": enabled,
        "position": position,
        "checkpoint": checkpoint,
        "effect": effect,
        "conditions": [_condition_snapshot(condition) for condition in conditions],
    }
    if all_bots:
        return kept | {"locked": locked, "off_for_bot_ids": [str(bot) for bot in off_for]}
    return kept | {"managing_bot_id": str(managing_bot_id) if managing_bot_id else None}


def _row_snapshot(row: asyncpg.Record) -> dict[str, object]:
    return _snapshot(
        name=row["name"],
        enabled=row["enabled"],
        position=row["position"],
        checkpoint=row["checkpoint"],
        effect=row["effect"],
        conditions=[
            parse_stored_condition(condition) for condition in json.loads(row["conditions_text"])
        ],
        managing_bot_id=row["managing_bot_id"],
        locked=row["locked"],
        off_for=cast("list[UUID]", row["off_for_bot_ids"]),
        all_bots=row["bot_id"] is None,
    )


def _policy_int(policy: Policy, name: str) -> int:
    value = policy.values[name]
    return 2_147_483_647 if value == "No limit" else int(value)
