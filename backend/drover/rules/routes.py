"""Space and bot rule HTTP contracts."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import cast
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.decisions.judge import draft as default_draft
from drover.decisions.judge import judgments
from drover.decisions.judge import read_sentence as translate
from drover.decisions.service import Decisions
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy
from drover.rules.runtime import RuleSet
from drover.rules.store import RuleProblem, RuleStore, validate
from drover.rules.suggestions import suggestion_view
from drover.rules.types import (
    Checkpoint,
    Effect,
    Rule,
    RuleBody,
    RuleCondition,
    RuleSubject,
    ToolKind,
    TryRules,
)
from drover.spaces import require_space
from drover.vault import Vault

SentenceReader = Callable[[str], Awaitable[RuleBody | None]]


class RuleForBot(BaseModel):
    model_config = ConfigDict(strict=True)
    on: bool


class SentenceBody(BaseModel):
    model_config = ConfigDict(strict=True)
    sentence: str | None


class SuggestionAnswer(BaseModel):
    model_config = ConfigDict(strict=True)
    answer: str | None
    allBots: bool = False


def rule_routes(
    auth: Authentication,
    pool: DatabasePool,
    policy: Policy,
    sentence_reader: SentenceReader | None = None,
    vault: Vault | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id}")
    store = RuleStore(policy)

    async def access(request: Request, space_id: UUID, *, admin: bool = False) -> UUID:
        identity = await auth.require(request)
        role = await require_space(pool, identity, space_id)
        if admin and role not in ("owner", "admin"):
            raise Problem(403)
        return identity.user_id

    async def mutate(
        space_id: UUID,
        user_id: UUID,
        bot_id: UUID | None,
        body: RuleBody,
        rule_id: UUID | None = None,
    ) -> dict[str, object]:
        try:
            async with TenantScope(pool.raw_pool, TenantContext(space_id, user_id)).begin() as work:
                saved = await store.save(
                    work,
                    bot_id=bot_id,
                    body=body,
                    actor_user_id=user_id,
                    rule_id=rule_id,
                )
                await work.commit()
            return await one(space_id, user_id, bot_id, saved)
        except LookupError as failure:
            raise Problem(404) from failure
        except RuleProblem as failure:
            raise Problem(400, str(failure)) from failure

    async def one(
        space_id: UUID, user_id: UUID, bot_id: UUID | None, rule_id: UUID
    ) -> dict[str, object]:
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user_id)).begin() as work:
            if bot_id is None:
                row = await work.connection.fetchrow(
                    "SELECT *,'' bot_name,false off_here FROM bot_rules WHERE id=$1 AND bot_id IS NULL",
                    rule_id,
                )
                if row is None:
                    raise Problem(404)
                return _row_view(row, all_bots=True)
            rules = (await store.list(work, bot_id)).rules
            found = next((rule for rule in rules if rule.id == rule_id), None)
            if found is None:
                raise Problem(404)
            return _rule_view(found, target_bot=bot_id, include_off_for=False)

    @router.get("/rules/options")
    async def space_options(request: Request, space_id: UUID) -> dict[str, object]:
        await access(request, space_id, admin=True)
        return {
            "writtenPatterns": policy.enabled("AllowWrittenRulePatterns"),
            "sentenceRules": "turned_off",
        }

    @router.get("/rules")
    async def list_space(request: Request, space_id: UUID) -> list[dict[str, object]]:
        user = await access(request, space_id, admin=True)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            rows = await work.connection.fetch(
                "SELECT *,'' bot_name,false off_here FROM bot_rules WHERE bot_id IS NULL ORDER BY position,id"
            )
            return [_row_view(row, all_bots=True) for row in rows]

    @router.post("/rules", status_code=201)
    async def create_space(
        request: Request, response: Response, space_id: UUID, body: RuleBody
    ) -> dict[str, object]:
        result = await mutate(space_id, await access(request, space_id, admin=True), None, body)
        response.headers["location"] = f"/api/spaces/{space_id}/rules/{result['id']}"
        return result

    @router.put("/rules/{rule_id}")
    async def update_space(
        request: Request, space_id: UUID, rule_id: UUID, body: RuleBody
    ) -> dict[str, object]:
        return await mutate(
            space_id, await access(request, space_id, admin=True), None, body, rule_id
        )

    @router.delete("/rules/{rule_id}", status_code=204)
    async def delete_space(request: Request, space_id: UUID, rule_id: UUID) -> None:
        user = await access(request, space_id, admin=True)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            if not await store.remove(work, bot_id=None, rule_id=rule_id):
                raise Problem(404)
            await work.commit()

    @router.put("/bots/{bot_id}/space-rules/{rule_id}")
    async def set_for_bot(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        rule_id: UUID,
        body: RuleForBot,
    ) -> dict[str, object]:
        user = await access(request, space_id, admin=True)
        try:
            async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
                await store.set_space_rule(work, bot_id, rule_id, on=body.on)
                await work.commit()
        except LookupError as failure:
            raise Problem(404) from failure
        except RuleProblem as failure:
            raise Problem(400, str(failure)) from failure
        return await one(space_id, user, None, rule_id)

    @router.get("/bots/{bot_id}/rules/options")
    async def bot_options(request: Request, space_id: UUID, bot_id: UUID) -> dict[str, object]:
        user = await access(request, space_id, admin=True)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            if not await work.connection.fetchval("SELECT true FROM bots WHERE id=$1", bot_id):
                raise Problem(404)
            ready = await work.connection.fetchval(
                "SELECT true FROM decision_connections WHERE status='ready'"
            )
        offer = (
            "available"
            if (ready or sentence_reader is not None) and policy.enabled("AllowJudgedRules")
            else "no_decision_model"
            if policy.enabled("AllowJudgedRules")
            else "turned_off"
        )
        return {
            "writtenPatterns": policy.enabled("AllowWrittenRulePatterns"),
            "sentenceRules": offer,
        }

    @router.get("/bots/{bot_id}/rules")
    async def list_bot(request: Request, space_id: UUID, bot_id: UUID) -> list[dict[str, object]]:
        user = await access(request, space_id, admin=True)
        try:
            async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
                rules = (await store.list(work, bot_id)).rules
                return [
                    _rule_view(rule, target_bot=bot_id, include_off_for=False) for rule in rules
                ]
        except LookupError as failure:
            raise Problem(404) from failure

    @router.post("/bots/{bot_id}/rules", status_code=201)
    async def create_bot(
        request: Request,
        response: Response,
        space_id: UUID,
        bot_id: UUID,
        body: RuleBody,
    ) -> dict[str, object]:
        result = await mutate(space_id, await access(request, space_id, admin=True), bot_id, body)
        response.headers["location"] = f"/api/spaces/{space_id}/bots/{bot_id}/rules/{result['id']}"
        return result

    @router.put("/bots/{bot_id}/rules/{rule_id}")
    async def update_bot(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        rule_id: UUID,
        body: RuleBody,
    ) -> dict[str, object]:
        return await mutate(
            space_id, await access(request, space_id, admin=True), bot_id, body, rule_id
        )

    @router.delete("/bots/{bot_id}/rules/{rule_id}", status_code=204)
    async def delete_bot(request: Request, space_id: UUID, bot_id: UUID, rule_id: UUID) -> None:
        user = await access(request, space_id, admin=True)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            if not await store.remove(work, bot_id=bot_id, rule_id=rule_id):
                raise Problem(404)
            await work.commit()

    @router.post("/bots/{bot_id}/rules/try")
    async def try_rules(
        request: Request, space_id: UUID, bot_id: UUID, body: TryRules
    ) -> dict[str, object]:
        user = await access(request, space_id, admin=True)
        if body.checkpoint is None:
            raise Problem(
                400,
                "Choose the moment to try: before_tool, after_tool, before_reply, or message_arrives.",
            )
        if len(body.json_ or "") + len(body.text or "") > 20_000:
            raise Problem(400, "A sample can be up to 20,000 characters. Try a shorter one.")
        at_tool = body.checkpoint in ("before_tool", "after_tool")
        try:
            sample = json.loads(body.json_) if body.json_ and at_tool else {} if at_tool else None
        except json.JSONDecodeError as failure:
            raise Problem(400, "The sample JSON is invalid.") from failure
        try:
            async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
                rules = await store.list(work, bot_id)
                tool_kind = (
                    await work.connection.fetchval(
                        "SELECT sensitivity FROM tools WHERE lower(name)=lower($1) ORDER BY id LIMIT 1",
                        (body.tool or "").strip(),
                    )
                    if at_tool and (body.tool or "").strip()
                    else None
                )
        except LookupError as failure:
            raise Problem(404) from failure
        trial_rules = list(rules.rules)
        if body.draft is not None:
            try:
                draft = validate(body.draft, policy)
            except RuleProblem as failure:
                raise Problem(400, str(failure)) from failure
            drafted = Rule(
                id=UUID(int=0),
                space_id=space_id,
                bot_id=bot_id,
                bot_name="",
                inherited=False,
                name=draft.name or "",
                enabled=draft.enabled,
                position=len(trial_rules),
                checkpoint=cast(Checkpoint, draft.checkpoint),
                effect=cast(Effect, draft.effect),
                conditions=tuple(draft.conditions or []),
            )
            if body.draftRuleId is None:
                trial_rules.append(drafted)
            else:
                index = next(
                    (
                        index
                        for index, rule in enumerate(trial_rules)
                        if rule.id == body.draftRuleId and rule.bot_id == bot_id
                    ),
                    None,
                )
                if index is None:
                    raise Problem(400, "The rule you are editing no longer belongs to this bot.")
                trial_rules[index] = drafted
        tried = RuleSet(tuple(trial_rules), policy)
        subject = RuleSubject(
            body.checkpoint,
            (body.tool or "").strip() if at_tool else None,
            cast(ToolKind | None, tool_kind),
            sample,
            None if at_tool else body.text or "",
        )
        scores = await judgments(Decisions(pool, policy, vault, space_id, user), tried, subject)
        decision = await tried.check(subject, scores)
        return _trial(decision, tried.rules)

    @router.post("/bots/{bot_id}/rules/read-sentence")
    async def read_sentence(
        request: Request, space_id: UUID, bot_id: UUID, body: SentenceBody
    ) -> dict[str, object]:
        user = await access(request, space_id, admin=True)
        sentence = (body.sentence or "").strip()
        if not sentence or len(sentence) > 200 or len(sentence.splitlines()) != 1:
            raise Problem(400, "Write one sentence of up to 200 characters.")
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            if not await work.connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM bots WHERE id=$1)", bot_id
            ):
                raise Problem(404)
        draft = (
            await sentence_reader(sentence)
            if sentence_reader is not None
            else await translate(Decisions(pool, policy, vault, space_id, user), sentence)
        )
        if draft is None:
            draft = default_draft(sentence)
            return {
                "draft": draft.model_dump(by_alias=True),
                "note": "The reading could not be made.",
            }
        return {"draft": draft.model_dump(by_alias=True), "note": None}

    @router.post("/rule-suggestions/{suggestion_id}/answer")
    async def answer_suggestion(
        request: Request,
        space_id: UUID,
        suggestion_id: UUID,
        body: SuggestionAnswer,
    ) -> dict[str, object]:
        identity = await auth.require(request)
        role = await require_space(pool, identity, space_id)
        answer = (body.answer or "").strip().lower()
        if answer not in ("yes", "no"):
            raise Problem(400, 'Answer "yes" or "no".')
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT * FROM rule_suggestions
                    WHERE id=$1 AND user_id=$2 FOR UPDATE""",
                suggestion_id,
                identity.user_id,
            )
            if row is None:
                raise Problem(404)
            status = cast(str, row["status"])
            if status == "added":
                if answer == "yes":
                    return suggestion_view(row)
                raise Problem(409, "This suggestion was already added.")
            if status == "declined" and answer == "no":
                raise Problem(409, "This suggestion was already declined.")
            if status == "closed":
                raise Problem(409, _closed_suggestion_problem(row["closed_reason"]))
            bot_active = await work.connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM bots WHERE id=$1 AND status<>'removed')",
                row["bot_id"],
            )
            closed_reason = (
                "bot_removed"
                if not bot_active
                else "no_longer_editor"
                if role not in ("owner", "admin")
                else "judged_rules_off"
                if not policy.enabled("AllowJudgedRules")
                else None
            )
            if closed_reason is not None:
                await work.connection.execute(
                    """UPDATE rule_suggestions
                          SET status='closed',closed_reason=$2,decided_at=now() WHERE id=$1""",
                    suggestion_id,
                    closed_reason,
                )
                await work.commit()
                raise Problem(409, _closed_suggestion_problem(closed_reason))
            if answer == "no":
                updated = await work.connection.fetchrow(
                    """UPDATE rule_suggestions SET status='declined',decided_at=now()
                        WHERE id=$1 RETURNING *""",
                    suggestion_id,
                )
                await work.commit()
                if updated is None:
                    raise RuntimeError("The answered rule suggestion disappeared.")
                return suggestion_view(updated)
            conditions = []
            if row["checkpoint"] == "before_tool" and row["tool_scope"] == "changes":
                conditions.append(RuleCondition(kind="tool_kind", toolKinds=["write", "critical"]))
            conditions.append(RuleCondition(kind="judged", statement=cast(str, row["statement"])))
            try:
                rule_id = await store.save(
                    work,
                    bot_id=None if body.allBots else cast(UUID, row["bot_id"]),
                    body=RuleBody(
                        name=_rule_name(cast(str, row["statement"])),
                        enabled=True,
                        checkpoint=cast(Checkpoint, row["checkpoint"]),
                        effect=cast(Effect, row["effect"]),
                        conditions=conditions,
                    ),
                    actor_user_id=identity.user_id,
                )
            except RuleProblem as failure:
                raise Problem(409, str(failure)) from failure
            await work.connection.execute(
                """INSERT INTO audit_log
                   (id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                   VALUES($1,$2,'user',$3,$4,$5,$6,$7::jsonb)""",
                uuid7(),
                space_id,
                identity.user_id,
                "space_rule.added" if body.allBots else "rule.added",
                "space" if body.allBots else "bot",
                space_id if body.allBots else row["bot_id"],
                json.dumps({"rule_id": str(rule_id), "suggestion_id": str(suggestion_id)}),
            )
            updated = await work.connection.fetchrow(
                """UPDATE rule_suggestions
                      SET status='added',rule_id=$2,for_all_bots=$3,decided_at=now()
                    WHERE id=$1 RETURNING *""",
                suggestion_id,
                rule_id,
                body.allBots,
            )
            await work.commit()
            if updated is None:
                raise RuntimeError("The answered rule suggestion disappeared.")
            return suggestion_view(updated)

    return router


def _rule_view(rule: Rule, *, target_bot: UUID, include_off_for: bool) -> dict[str, object]:
    return {
        "id": rule.id,
        "botId": rule.bot_id,
        "botName": rule.bot_name,
        "inherited": rule.bot_id != target_bot,
        "name": rule.name,
        "enabled": rule.enabled,
        "position": rule.position,
        "checkpoint": rule.checkpoint,
        "effect": rule.effect,
        "conditions": [
            item.model_dump(by_alias=True, exclude_none=True) for item in rule.conditions
        ],
        "notes": [],
        "allBots": rule.bot_id is None,
        "locked": rule.locked,
        "offHere": rule.off_here,
        "offFor": list(rule.off_for) if include_off_for else [],
    }


def _row_view(row: asyncpg.Record, *, all_bots: bool) -> dict[str, object]:
    item = dict(row)
    values = item["conditions"]
    conditions = json.loads(values) if isinstance(values, str) else values
    return {
        "id": item["id"],
        "botId": item["bot_id"],
        "botName": item["bot_name"],
        "inherited": False,
        "name": item["name"],
        "enabled": item["enabled"],
        "position": item["position"],
        "checkpoint": item["checkpoint"],
        "effect": item["effect"],
        "conditions": conditions,
        "notes": [],
        "allBots": all_bots,
        "locked": item["locked"],
        "offHere": item["off_here"],
        "offFor": item["off_for_bot_ids"],
    }


def _trial(decision: object, rules: tuple[Rule, ...]) -> dict[str, object]:
    from drover.rules.types import RuleDecision

    outcome = cast("RuleDecision | None", decision)
    return {
        "effect": None if outcome is None else outcome.effect,
        "ruleId": None if outcome is None or outcome.rule_id.int == 0 else outcome.rule_id,
        "ruleName": None if outcome is None else outcome.rule_name,
        "why": None if outcome is None else outcome.why,
        "redactedText": None if outcome is None else outcome.redacted_text,
        "redactedJson": (
            None
            if outcome is None or outcome.redacted_json is None
            else json.dumps(outcome.redacted_json)
        ),
        "applied": [] if outcome is None else list(outcome.applied),
        "catchesCommonForms": any(
            condition.kind in ("text_contains", "text_matches", "text_holds", "not_in_list")
            for rule in rules
            for condition in rule.conditions
        ),
        "judgment": None if outcome is None else outcome.judgment,
        "probability": None if outcome is None else outcome.probability,
    }


def _rule_name(statement: str) -> str:
    if len(statement) <= 100:
        return statement
    return f"{statement[:97].rstrip()}..."


def _closed_suggestion_problem(reason: object) -> str:
    key = reason if isinstance(reason, str) else ""
    return {
        "bot_removed": "The bot is gone, so the rule was not added.",
        "no_longer_editor": (
            "Only an owner or an admin of the space can change what this bot may do."
        ),
        "judged_rules_off": (
            "Rules written as a sentence are turned off on this server "
            "(deployment rule AllowJudgedRules)."
        ),
    }.get(key, "This suggestion can no longer be added.")
