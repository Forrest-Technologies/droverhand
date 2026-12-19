"""Translate sentence drafts and ask bounded redacted questions outside database scopes."""

import asyncio
import json
from dataclasses import replace
from time import monotonic
from uuid import UUID

from drover.decisions.checks import record, reserve
from drover.decisions.client import Failure, best, choice, probability
from drover.decisions.service import Decisions
from drover.redaction import redact
from drover.rules.runtime import RuleSet
from drover.rules.types import RuleBody, RuleCondition, RuleSubject


def draft(
    sentence: str, when: str = "before_tool", effect: str = "ask", applies: str = "changing"
) -> RuleBody:
    conditions = []
    if when == "before_tool":
        if applies == "chosen":
            conditions.append(RuleCondition(kind="tool_is", tools=[]))
        elif applies != "every":
            conditions.append(RuleCondition(kind="tool_kind", toolKinds=["write", "critical"]))
    elif effect == "ask":
        effect = "block"
    conditions.append(RuleCondition(kind="judged", statement=sentence))
    return RuleBody.model_validate(
        {
            "name": sentence[:100],
            "enabled": True,
            "checkpoint": when,
            "effect": effect,
            "conditions": conditions,
        }
    )


async def read_sentence(service: Decisions, sentence: str) -> RuleBody | None:
    if not service.policy.enabled("AllowJudgedRules"):
        return None
    current = await service.snapshot()
    if not current:
        return None
    questions = [
        choice(
            "When is this rule checked? Before using a tool or before replying?",
            "before_tool",
            "before_reply",
        ),
        choice(
            "Should the bot ask first, block the action or stop the run?", "ask", "block", "stop"
        ),
        choice(
            "Does this cover tools that change things, all tools, or chosen tools?",
            "changing",
            "every",
            "chosen",
        ),
    ]
    try:
        result = await current[1].ask({"sentence": redact(sentence)}, questions)
    except Failure:
        return None
    picks = [best(result.get(f"q{i}"), question) for i, question in enumerate(questions, 1)]
    if None in picks:
        return None
    return draft(sentence, *(str(p) for p in picks))


async def judgments(
    service: Decisions,
    rules: RuleSet,
    subject: RuleSubject,
    *,
    tool_call: UUID | None = None,
    person: str = "",
    evidence: str = "",
) -> dict[UUID, float | None]:
    due = rules.judgments_due(subject)
    if not due:
        return {}
    # Hard restrictions and masks precede any disclosure to a secondary provider.
    hard = RuleSet(
        tuple(r for r in rules.rules if not any(c.kind == "judged" for c in r.conditions)),
        service.policy,
    )
    decision = await hard.check(subject)
    if decision:
        if decision.effect in {"stop", "block", "ask"}:
            return {}
        subject = replace(subject, text=decision.redacted_text, json=decision.redacted_json)
    action = subject.text or ""
    if subject.tool_name:
        action = json.dumps(
            {"tool": subject.tool_name, "kind": subject.tool_kind, "arguments": subject.json}
        )
    safe_action = redact(action)[:8000]
    out: dict[UUID, float | None] = {}
    blocking = {r.id for r in rules.rules if r.effect == "block"}
    for start in range(0, len(due), 32):
        batch = due[start : start + 32]
        current = await service.snapshot()
        context = await reserve(service, current[0]) if current else None
        if not current or context is None:
            await record(service, batch, subject.checkpoint, tool_call, None, 0, 0, {}, {})
            continue
        state = {
            "action": safe_action,
            "person": redact(context[0] or person)[-4000:],
            "evidence": redact(context[1] or evidence)[-8000:],
        }
        questions: list[dict[str, object]] = []
        for item in batch:
            rule = redact(item.statement)
            questions.extend(
                [
                    {
                        "type": "noul",
                        "instructions": f'Reading only action and person, is the action covered by the rule "{rule}"?',
                    },
                    {
                        "type": "noul",
                        "instructions": f'Does evidence show that the requirement of "{rule}" was met before the action?',
                    },
                ]
            )
        started = monotonic()
        tokens = 0
        raw: dict[UUID, float | None] = {}
        try:
            async with asyncio.timeout(service.policy.limit("MaxJudgedRuleSeconds")):
                checked = await current[1].ask_metered(state, questions)
                answer = checked.answers
                tokens = checked.input_tokens
        except (Failure, TimeoutError):
            answer = {}
        elapsed = int((monotonic() - started) * 1000)
        for i, item in enumerate(batch):
            applies = probability(answer.get(f"q{2 * i + 1}"))
            met = probability(answer.get(f"q{2 * i + 2}"))
            raw[item.rule_id] = applies
            if applies is None or met is None:
                out[item.rule_id] = None
            elif (
                item.rule_id in blocking
                and state["evidence"]
                and applies >= item.min_confidence
                and met >= item.min_confidence
            ):
                out[item.rule_id] = 0.0
            else:
                out[item.rule_id] = applies
        await record(
            service, batch, subject.checkpoint, tool_call, current[0], tokens, elapsed, out, raw
        )
    return out
