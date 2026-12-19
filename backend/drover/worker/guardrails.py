"""Check complete text before publishing a guarded stream, including matches across chunks."""

import json
from collections.abc import Sequence
from typing import cast
from uuid import UUID

from drover.catalog import Builtin
from drover.data import DatabasePool, TenantWork
from drover.decisions.judge import judgments
from drover.decisions.service import Decisions
from drover.rules.runtime import RuleSet
from drover.rules.types import Checkpoint, RuleDecision, RuleEnforcementError, RuleSubject, ToolKind
from drover.worker.ledger import Claim, append
from drover.worker.meter import Refused

STOPPED_BY_RULE = "stopped_by_rule"
BLOCKED_BY_RULE = "blocked_by_rule"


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


def fired(
    outcome: RuleDecision, checkpoint: Checkpoint, tool_call: UUID | None = None
) -> dict[str, object]:
    """RunRules.Record: a rule that applied, as the run's log keeps it, without what matched.
    A rule on a tool call or its result names the call (ToolCallIds.For)."""
    return {
        "ruleId": outcome.rule_id,
        "ruleName": outcome.rule_name,
        "checkpoint": checkpoint,
        "effect": outcome.effect,
        "why": outcome.why,
        "toolCallId": tool_call,
    }


def stopped(outcome: RuleDecision) -> Refused:
    """RunSession.EndByRule: the run fails with stopped_by_rule and the sentence naming the rule."""
    return Refused(
        STOPPED_BY_RULE,
        f'Stopped by the rule "{outcome.rule_name}": {outcome.why}.',
        is_reason=True,
    )


def call_refusal(outcome: RuleDecision) -> str:
    """RunGovernor.RuleOnCall: what the bot is told about a call a rule blocks or stops. A rule
    written as a sentence is quoted, so the bot can do what it requires first and try again."""
    name, why = outcome.rule_name, outcome.why
    if outcome.effect == "stop":
        return f'The rule "{name}" stopped the run: {why}.'
    if outcome.statement is not None:
        return (
            f'The rule "{name}" does not allow this yet: {why}. The rule says: '
            f'"{outcome.statement}" Do what it requires first, then try again.'
        )
    return f'The rule "{name}" does not allow this: {why}.'


def withheld_result(outcome: RuleDecision) -> str:
    """RunGovernor.RuleOnResult: the tool ran; what it answered is kept from the model."""
    return f'The rule "{outcome.rule_name}" withheld this tool\'s result: {outcome.why}.'


async def rule_on_reply(
    rules: RuleSet,
    text: str,
    counts: dict[str, int],
    claim: Claim,
    service: Decisions | None = None,
) -> str:
    """RunGovernor.RuleOnReply: a reply's words (or its reasoning) as the rules leave them.

    A rule that applies is kept for the run's log (``claim.calls.fired``). A redaction leaves
    the text without what matched; a block or a stop puts the sentence that names the rule in
    its place, and a stop also ends the run by the rule (``claim.calls.ended``; RunSession.
    EndByRule keeps the first).
    """
    subject = RuleSubject(
        "before_reply", text=text, tool_calls=counts["tool_calls"], tokens=counts["tokens"]
    )
    scores = await judgments(service, rules, subject) if service else None
    outcome = await rules.check(subject, scores)
    if outcome is None:
        return text
    claim.calls.fired.append(fired(outcome, "before_reply"))
    if outcome.effect == "redact":
        return outcome.redacted_text if outcome.redacted_text is not None else text
    if outcome.effect == "stop" and claim.calls.ended is None:
        claim.calls.ended = stopped(outcome)
    return f'[This reply was withheld by the rule "{outcome.rule_name}": {outcome.why}.]'


async def arrived_at_start(work: TenantWork, claim: Claim) -> list[tuple[UUID, str]]:
    """RunExecutor.Arrived: the run's trigger and its person's messages placed for it, with their words.

    Once the run has taken a step, only what this execution placed (``claim.placed``) is new: the
    rest was checked before that step, and a judged rule is not asked about it again. Read only
    when the bot has a rule for arriving messages.
    """
    if claim.placed is not None:
        if not claim.placed:
            return []
        rows = await work.connection.fetch(
            """SELECT id,parts::text parts FROM messages WHERE id=ANY($1::uuid[]) AND NOT withheld
               ORDER BY position""",
            list(claim.placed),
        )
        return [(row["id"], arrival_text(json.loads(row["parts"]))) for row in rows]
    rows = await work.connection.fetch(
        """SELECT m.id,m.parts::text parts FROM runs r JOIN messages m ON m.space_id=r.space_id
           AND (m.id=r.trigger_message_id OR (m.run_id=r.id AND m.role='user'
                AND m.position IS NOT NULL))
           WHERE r.id=$1 AND m.thread_id=$2 AND NOT m.withheld
           ORDER BY m.id=r.trigger_message_id DESC,m.position""",
        claim.run,
        claim.thread,
    )
    return [(row["id"], arrival_text(json.loads(row["parts"]))) for row in rows]


def arrival_text(parts: object) -> str:
    """A message's own words, as a rule reads them: its text parts, one per line."""
    if not isinstance(parts, list):
        return ""
    return "\n".join(
        p["text"]
        for p in parts
        if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
    )


async def check_arrivals(
    pool: DatabasePool,
    claim: Claim,
    rules: RuleSet,
    arrived: Sequence[tuple[UUID, str]],
    counts: dict[str, int],
    service: Decisions | None = None,
) -> None:
    """RunRules.CheckArrivals: a person's messages are checked before the model sees them.

    Every message is checked, also after one was refused. Each that a rule refuses is marked
    withheld, so no later run reads it either, the rule is written to the run's log, and the run
    ends with the sentence that names the first rule (``Refused``). ``arrived`` holds each
    message's id and its text parts joined by line breaks.
    """
    if not enabled(rules, "message_arrives"):
        return
    refused: list[tuple[UUID, RuleDecision]] = []
    for message, text in arrived:
        subject = RuleSubject(
            "message_arrives", text=text, tool_calls=counts["tool_calls"], tokens=counts["tokens"]
        )
        scores = await judgments(service, rules, subject) if service else None
        outcome = await rules.check(subject, scores)
        if outcome is not None:
            refused.append((message, outcome))
    if not refused:
        return
    async with claim.begin(pool) as work:
        await claim.lock(work)
        for message, outcome in refused:
            await append(work, claim, "rule.fired", fired(outcome, "message_arrives"))
            await work.connection.execute("UPDATE messages SET withheld=true WHERE id=$1", message)
        await work.commit()
    first = refused[0][1]
    stopped = any(outcome.effect == "stop" for _, outcome in refused)
    raise Refused(
        STOPPED_BY_RULE if stopped else BLOCKED_BY_RULE,
        f'The rule "{first.rule_name}" did not let this message through: {first.why}.',
        is_reason=True,
    )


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
