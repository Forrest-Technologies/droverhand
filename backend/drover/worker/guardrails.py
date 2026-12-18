"""Check complete text before publishing a guarded stream, including matches across chunks."""

from dataclasses import replace
from typing import cast
from uuid import UUID

from drover.agents.history import CanonicalMessage, CanonicalPart, TextPart
from drover.catalog import Builtin
from drover.data import TenantWork
from drover.decisions.judge import judgments
from drover.decisions.service import Decisions
from drover.rules.runtime import RuleSet
from drover.rules.types import Checkpoint, RuleDecision, RuleEnforcementError, RuleSubject, ToolKind
from drover.worker.ledger import Claim


def enabled(rules: RuleSet, checkpoint: Checkpoint, *, ask: bool = False) -> bool:
    return any(
        r.enabled
        and not r.off_here
        and r.checkpoint == checkpoint
        and (not ask or r.effect == "ask")
        for r in rules.rules
    )


async def counters(work: TenantWork, claim: Claim) -> dict[str, int]:
    record = await work.connection.fetchrow(
        """SELECT (SELECT count(*) FROM tool_calls WHERE run_id=$1) calls,
        coalesce((usage->>'input_tokens')::bigint,0)+coalesce((usage->>'output_tokens')::bigint,0) tokens
        FROM runs WHERE id=$1""",
        claim.run,
    )
    if not record:
        raise RuleEnforcementError("Run unavailable")
    return {"tokens": record["tokens"], "tool_calls": record["calls"]}


async def safe_text(
    rules: RuleSet,
    text: str,
    counts: dict[str, int],
    *,
    incoming: bool = False,
    service: Decisions | None = None,
) -> str:
    subject = RuleSubject(
        "message_arrives" if incoming else "before_reply",
        text=text,
        tool_calls=counts["tool_calls"],
        tokens=counts["tokens"],
    )
    scores = await judgments(service, rules, subject) if service else None
    outcome = await rules.check(subject, scores)
    if outcome is None:
        return text
    if outcome.effect == "redact" and outcome.redacted_text is not None:
        return outcome.redacted_text
    raise RuleEnforcementError("Message stopped by a rule")


async def guarded_history(
    rules: RuleSet,
    history: list[CanonicalMessage],
    counts: dict[str, int],
    service: Decisions | None = None,
) -> list[CanonicalMessage]:
    if not enabled(rules, "message_arrives"):
        return history
    messages = []
    for message in history:
        if message.role != "user":
            messages.append(message)
            continue
        parts: list[CanonicalPart] = []
        for part in message.parts:
            if isinstance(part, TextPart):
                part = TextPart(
                    await safe_text(rules, part.text, counts, incoming=True, service=service)
                )
            parts.append(part)
        messages.append(replace(message, parts=parts))
    return messages


async def tool_rule(
    work: TenantWork,
    claim: Claim,
    rules: RuleSet,
    tool: Builtin,
    value: object,
    *,
    after: bool = False,
    scores: dict[UUID, float | None] | None = None,
) -> RuleDecision | None:
    if not enabled(rules, "after_tool" if after else "before_tool"):
        return None
    kind = tool.sensitivity.lower()
    if kind not in {"read", "write", "critical"}:
        raise RuleEnforcementError("Unknown tool sensitivity")
    check = rules.after_tool if after else rules.before_tool
    counts = await counters(work, claim)
    return await check(
        tool.name,
        cast("ToolKind", kind),
        value,
        tool_calls=counts["tool_calls"],
        tokens=counts["tokens"],
        judgments=scores,
    )
