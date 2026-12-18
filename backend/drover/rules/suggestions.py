"""Private, confidence-gated standing-rule suggestions."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Literal, cast
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.decisions.client import Failure, best, choice, probability
from drover.decisions.service import Decisions
from drover.ids import uuid7
from drover.policy import Policy
from drover.redaction import redact
from drover.rules.runtime import RuleRuntime
from drover.runs.signals import RUN_CHANNEL
from drover.vault import Vault

logger = logging.getLogger(__name__)

MAX_MESSAGE_CHARACTERS = 4_000
MAX_SENTENCES = 20
MAX_STATEMENT_CHARACTERS = 200
STANDING_THRESHOLD = 0.90
SENTENCE_THRESHOLD = 0.80
SELF_CONTAINED_THRESHOLD = 0.80
COVERED_THRESHOLD = 0.20
PICK_THRESHOLD = 0.50

Checkpoint = Literal["before_tool", "before_reply"]
SuggestionEffect = Literal["ask", "block", "stop"]
ToolScope = Literal["changes", "all"]


@dataclass(frozen=True, slots=True)
class SuggestionPrompt:
    message: str
    rules: str
    sentences: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SuggestionAssessment:
    standing: float
    sentence: str
    sentence_probability: float
    self_contained: float
    covered: float
    checkpoint: str
    checkpoint_probability: float
    effect: str
    effect_probability: float
    tool_scope: str | None
    tool_scope_probability: float


SuggestionJudge = Callable[[SuggestionPrompt], Awaitable[SuggestionAssessment | None]]


@dataclass(frozen=True, slots=True)
class _Gate:
    space: UUID
    user: UUID
    run: UUID
    root: UUID
    thread: UUID
    message: UUID
    bot: UUID
    audience: UUID
    prompt: SuggestionPrompt
    declined: frozenset[str]


@dataclass(frozen=True, slots=True)
class _Decision:
    statement: str
    statement_key: str
    checkpoint: Checkpoint
    effect: SuggestionEffect
    tool_scope: ToolScope | None


@dataclass(frozen=True, slots=True)
class _Metering:
    model: str
    input_tokens: int
    input_price_per_million: Decimal | None


@dataclass(frozen=True, slots=True)
class _Outcome:
    assessment: SuggestionAssessment
    metering: _Metering


class RuleSuggestions:
    def __init__(
        self,
        pool: DatabasePool,
        policy: Policy,
        vault: Vault | None,
        judge: SuggestionJudge | None = None,
    ) -> None:
        self._pool = pool
        self._policy = policy
        self._vault = vault
        self._judge = judge
        self._tasks: set[asyncio.Task[UUID | None]] = set()

    def screen_later(self, space: UUID, user: UUID, run: UUID) -> None:
        task = asyncio.create_task(self.screen_run(space, user, run))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def screen_run(self, space: UUID, user: UUID, run: UUID) -> UUID | None:
        try:
            gate = await self._gate(space, user, run)
            if gate is None:
                return None
            metering = None
            async with asyncio.timeout(max(1, int(self._policy.values["MaxJudgedRuleSeconds"]))):
                if self._judge is not None:
                    assessment = await self._judge(gate.prompt)
                else:
                    outcome = await self._ask(space, user, gate.prompt)
                    if outcome is None:
                        return None
                    assessment = outcome.assessment
                    metering = outcome.metering
            if metering is not None:
                await self._record_usage(gate, metering)
            decision = _accept(gate, assessment)
            if decision is None:
                return None
            return await self._store(gate, decision)
        except asyncpg.UniqueViolationError:
            return None
        except Exception as failure:  # noqa: BLE001 - screening must never fail a run
            logger.warning(
                "Rule suggestion screening failed for run %s: %s",
                run,
                type(failure).__name__,
            )
            return None

    async def _gate(self, space: UUID, user: UUID, run: UUID) -> _Gate | None:
        if not self._policy.enabled("AllowJudgedRules"):
            return None
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT r.id run_id,r.root_run_id,r.thread_id,r.bot_id,r.trigger,
                          r.principal_user_id,
                          m.id message_id,m.role,m.author_user_id,m.schedule_id,m.withheld,
                          m.shelved_at,m.deleted_at,m.parts,t.audience_user_id,
                          b.status bot_status,b.suggest_rules,member.role member_role
                     FROM runs r
                     JOIN threads t ON t.id=r.thread_id
                     JOIN bots b ON b.id=r.bot_id
                     JOIN memberships member ON member.space_id=r.space_id
                         AND member.user_id=$2
                     LEFT JOIN messages m ON m.id=r.trigger_message_id
                    WHERE r.id=$1 AND r.principal_user_id=$2""",
                run,
                user,
            )
            if row is None or not _screenable(row):
                return None
            parts = _parts(row["parts"])
            text = redact("\n".join(_text_parts(parts)))[:MAX_MESSAGE_CHARACTERS]
            sentences = split_sentences(text)
            if not sentences or await work.connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM rule_suggestions WHERE thread_id=$1 AND status='waiting')",
                row["thread_id"],
            ):
                return None
            keys = [_statement_key(sentence) for sentence in sentences]
            declined_rows = await work.connection.fetch(
                """SELECT statement_key FROM rule_suggestions
                    WHERE bot_id=$1 AND status='declined' AND statement_key=ANY($2::text[])""",
                row["bot_id"],
                keys,
            )
            declined = frozenset(cast(str, item["statement_key"]) for item in declined_rows)
            if all(key in declined for key in keys):
                return None
            rules = await RuleRuntime(self._policy).load(work, cast(UUID, row["bot_id"]))
            prompt = SuggestionPrompt(text, _rule_lines(rules.rules), tuple(sentences))
            return _Gate(
                space,
                user,
                cast(UUID, row["run_id"]),
                cast(UUID, row["root_run_id"]),
                cast(UUID, row["thread_id"]),
                cast(UUID, row["message_id"]),
                cast(UUID, row["bot_id"]),
                cast(UUID, row["audience_user_id"]),
                prompt,
                declined,
            )

    async def _ask(self, space: UUID, user: UUID, prompt: SuggestionPrompt) -> _Outcome | None:
        snapshot = await Decisions(self._pool, self._policy, self._vault, space, user).snapshot()
        if snapshot is None:
            return None
        sentence_keys = tuple(f"s{index}" for index in range(1, len(prompt.sentences) + 1))
        questions: list[dict[str, object]] = [
            {
                "type": "noul",
                "instructions": (
                    'Read "message". Does it state a standing instruction about how the bot '
                    "must act from now on, rather than a request about this one task?"
                ),
            },
            choice(
                'Which numbered sentence in "sentences" states the standing instruction?',
                *sentence_keys,
            ),
            {
                "type": "noul",
                "instructions": (
                    "Does the chosen sentence make sense on its own, without the rest of the "
                    '"message" or its conversation?'
                ),
            },
            {
                "type": "noul",
                "instructions": (
                    'Do any of the rules in "rules" already say the same thing as the chosen '
                    "sentence?"
                ),
            },
            choice(
                "When must the bot follow the chosen sentence?",
                "before a tool is used",
                "before the bot replies",
            ),
            choice(
                "What must the bot do when the chosen sentence applies?",
                "ask me first",
                "hold the bot to it",
                "stop the run",
            ),
            choice(
                "Which tools does the chosen sentence cover?",
                "only tools that change something",
                "every tool",
            ),
        ]
        try:
            answer = await snapshot[1].ask_metered(
                {
                    "message": prompt.message,
                    "rules": redact(prompt.rules),
                    "sentences": "\n".join(
                        f"s{index}. {sentence}"
                        for index, sentence in enumerate(prompt.sentences, 1)
                    ),
                },
                questions,
            )
        except Failure:
            return None
        answers = answer.answers
        sentence = best(answers.get("q2"), questions[1])
        when = best(answers.get("q5"), questions[4])
        effect = best(answers.get("q6"), questions[5])
        scope = best(answers.get("q7"), questions[6])
        return _Outcome(
            SuggestionAssessment(
                _probability(answers.get("q1")),
                sentence or "",
                _choice_probability(answers.get("q2"), sentence),
                _probability(answers.get("q3")),
                _probability(answers.get("q4")),
                {
                    "before a tool is used": "before_tool",
                    "before the bot replies": "before_reply",
                }.get(when or "", ""),
                _choice_probability(answers.get("q5"), when),
                {
                    "ask me first": "ask",
                    "hold the bot to it": "block",
                    "stop the run": "stop",
                }.get(effect or "", ""),
                _choice_probability(answers.get("q6"), effect),
                {
                    "only tools that change something": "changes",
                    "every tool": "all",
                }.get(scope or ""),
                _choice_probability(answers.get("q7"), scope),
            ),
            _Metering(
                cast(str, snapshot[0]["model"]),
                answer.input_tokens,
                cast(Decimal | None, snapshot[0]["input_price_per_million"]),
            ),
        )

    async def _record_usage(self, gate: _Gate, metering: _Metering) -> None:
        cost = None
        if metering.input_tokens > 0 and metering.input_price_per_million is not None:
            price = metering.input_price_per_million
            if price.is_finite():
                with localcontext() as context:
                    context.prec = 50
                    cost = max(
                        Decimal(0),
                        (Decimal(metering.input_tokens) * price) / Decimal(1_000_000),
                    )
        async with TenantScope(
            self._pool.raw_pool, TenantContext(gate.space, gate.user)
        ).begin() as work:
            await work.connection.execute(
                """INSERT INTO usage_records
                   (id,space_id,run_id,root_run_id,bot_id,model_connection_id,model,
                    input_tokens,output_tokens,cached_tokens,cost,currency,principal_user_id)
                   VALUES($1,$2,$3,$4,$5,NULL,$6,$7,0,0,$8,'USD',$9)""",
                uuid7(),
                gate.space,
                gate.run,
                gate.root,
                gate.bot,
                metering.model,
                metering.input_tokens,
                cost,
                gate.user,
            )
            await work.commit()

    async def _store(self, gate: _Gate, decision: _Decision) -> UUID | None:
        async with TenantScope(
            self._pool.raw_pool, TenantContext(gate.space, gate.user)
        ).begin() as work:
            if not await _still_current(work, gate, decision.statement_key):
                return None
            suggestion = uuid7()
            await work.connection.execute(
                """INSERT INTO rule_suggestions
                   (id,space_id,audience_user_id,thread_id,message_id,bot_id,user_id,
                    statement,statement_key,checkpoint,effect,tool_scope,status)
                   VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,'waiting')""",
                suggestion,
                gate.space,
                gate.audience,
                gate.thread,
                gate.message,
                gate.bot,
                gate.user,
                decision.statement,
                decision.statement_key,
                decision.checkpoint,
                decision.effect,
                decision.tool_scope,
            )
            sequence = await work.connection.fetchval(
                "UPDATE runs SET last_event_seq=last_event_seq+1 WHERE id=$1 RETURNING last_event_seq",
                gate.root,
            )
            if sequence is None:
                raise RuntimeError("The suggestion's root run disappeared.")
            await work.connection.execute(
                """INSERT INTO run_events
                   (space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
                   VALUES($1,$2,$3,$4,$5,$6,'rule.suggested',$7::jsonb)""",
                gate.space,
                gate.root,
                sequence,
                gate.run,
                gate.thread,
                gate.audience,
                json.dumps({"suggestionId": str(suggestion), "messageId": str(gate.message)}),
            )
            await work.connection.execute("SELECT pg_notify($1,$2)", RUN_CHANNEL, gate.root.hex)
            await work.commit()
            return suggestion


async def briefs(
    work: TenantWork, message_ids: Iterable[UUID], user: UUID
) -> dict[UUID, dict[str, object]]:
    ids = list(message_ids)
    if not ids:
        return {}
    rows = await work.connection.fetch(
        """SELECT * FROM rule_suggestions
            WHERE message_id=ANY($1::uuid[]) AND user_id=$2
            ORDER BY created_at DESC,id DESC""",
        ids,
        user,
    )
    found: dict[UUID, dict[str, object]] = {}
    for row in rows:
        found.setdefault(cast(UUID, row["message_id"]), suggestion_view(row))
    return found


def suggestion_view(row: asyncpg.Record) -> dict[str, object]:
    checkpoint = cast(str, row["checkpoint"])
    effect = cast(str, row["effect"])
    scope = cast(str | None, row["tool_scope"])
    when = (
        "Before every tool."
        if checkpoint == "before_tool" and scope == "all"
        else "Before a tool that changes something."
        if checkpoint == "before_tool"
        else "Before the bot replies."
    )
    then = (
        "Asks you."
        if effect == "ask"
        else "Holds the bot to it."
        if effect == "block"
        else "Stops the run."
    )
    return {
        "id": row["id"],
        "messageId": row["message_id"],
        "botId": row["bot_id"],
        "sentence": row["statement"],
        "whatItDoes": f"{when} {then}",
        "status": row["status"],
        "ruleId": row["rule_id"],
        "closedReason": row["closed_reason"],
        "allBots": row["for_all_bots"],
    }


def split_sentences(text: str) -> list[str]:
    sentences: list[str] = []
    current: list[str] = []
    boundary = False
    for character in text[:MAX_MESSAGE_CHARACTERS]:
        if len(sentences) >= MAX_SENTENCES:
            break
        if character in "\r\n":
            _flush(current, sentences)
            boundary = False
            continue
        if boundary and character.isspace():
            _flush(current, sentences)
            boundary = False
            continue
        current.append(character)
        boundary = character in ".!?…"
    _flush(current, sentences)
    return list(dict.fromkeys(sentences))


def _flush(current: list[str], sentences: list[str]) -> None:
    value = _strip_list_marker("".join(current).strip())
    current.clear()
    if 0 < len(value) <= MAX_STATEMENT_CHARACTERS and len(sentences) < MAX_SENTENCES:
        sentences.append(value)


def _strip_list_marker(value: str) -> str:
    value = value.lstrip("-*•–— ")
    return re.sub(r"^\d+[.)]\s*", "", value)


def _screenable(row: asyncpg.Record) -> bool:
    return bool(
        row["trigger"] == "message"
        and row["message_id"] is not None
        and row["role"] == "user"
        and row["author_user_id"] == row["principal_user_id"]
        and row["schedule_id"] is None
        and not row["withheld"]
        and row["shelved_at"] is None
        and row["deleted_at"] is None
        and row["bot_status"] != "removed"
        and row["suggest_rules"]
        and row["member_role"] in {"owner", "admin"}
        and not any(item.get("type") == "answer" for item in _parts(row["parts"]))
    )


def _parts(value: object) -> list[dict[str, object]]:
    loaded = json.loads(value) if isinstance(value, str) else value
    return [item for item in loaded if isinstance(item, dict)] if isinstance(loaded, list) else []


def _text_parts(parts: Iterable[dict[str, object]]) -> Iterable[str]:
    for part in parts:
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            yield cast(str, part["text"])


def _statement_key(statement: str) -> str:
    return hashlib.sha256(statement.strip().lower().encode()).hexdigest()


def _rule_lines(rules: Iterable[object]) -> str:
    from drover.rules.types import Rule

    lines: list[str] = []
    length = 0
    for rule in cast(Iterable[Rule], rules):
        if len(lines) >= 50 or length >= 4_000:
            break
        if not rule.enabled or rule.off_here:
            continue
        statement = next(
            (condition.statement for condition in rule.conditions if condition.kind == "judged"),
            None,
        )
        line = f"- {rule.name}" if statement is None else f"- {rule.name}: {statement}"
        lines.append(line)
        length += len(line) + 1
    return "\n".join(lines)[:4_000]


def _choice_probability(answer: object, selected: str | None) -> float:
    if not isinstance(answer, dict) or selected is None:
        return -1
    values = answer.get("probabilities")
    value = values.get(selected) if isinstance(values, dict) else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else -1


def _probability(answer: object) -> float:
    value = probability(answer)
    return value if value is not None else -1


def _accept(gate: _Gate, answer: SuggestionAssessment | None) -> _Decision | None:
    if answer is None or not answer.sentence.startswith("s") or not answer.sentence[1:].isdigit():
        return None
    index = int(answer.sentence[1:]) - 1
    if not 0 <= index < len(gate.prompt.sentences):
        return None
    statement = gate.prompt.sentences[index]
    key = _statement_key(statement)
    probabilities = [
        answer.standing,
        answer.sentence_probability,
        answer.self_contained,
        answer.covered,
        answer.checkpoint_probability,
        answer.effect_probability,
    ]
    if answer.checkpoint == "before_tool":
        probabilities.append(answer.tool_scope_probability)
    if (
        not all(math.isfinite(value) and 0 <= value <= 1 for value in probabilities)
        or answer.standing < STANDING_THRESHOLD
        or answer.sentence_probability < SENTENCE_THRESHOLD
        or answer.self_contained < SELF_CONTAINED_THRESHOLD
        or answer.covered > COVERED_THRESHOLD
        or answer.checkpoint_probability <= PICK_THRESHOLD
        or answer.effect_probability <= PICK_THRESHOLD
        or key in gate.declined
        or "[redacted]" in statement
        or answer.checkpoint not in {"before_tool", "before_reply"}
        or answer.effect not in {"ask", "block", "stop"}
        or (answer.checkpoint == "before_reply" and answer.effect == "ask")
        or (
            answer.checkpoint == "before_tool"
            and (
                answer.tool_scope not in {"changes", "all"}
                or answer.tool_scope_probability <= PICK_THRESHOLD
            )
        )
    ):
        return None
    return _Decision(
        statement,
        key,
        cast(Checkpoint, answer.checkpoint),
        cast(SuggestionEffect, answer.effect),
        cast(ToolScope | None, answer.tool_scope if answer.checkpoint == "before_tool" else None),
    )


async def _still_current(work: TenantWork, gate: _Gate, statement_key: str) -> bool:
    await work.connection.fetchval("SELECT id FROM runs WHERE id=$1 FOR UPDATE", gate.root)
    row = await work.connection.fetchrow(
        """SELECT m.deleted_at,m.withheld,m.shelved_at,m.author_user_id,t.audience_user_id,
                  b.status bot_status,b.suggest_rules,member.role member_role
             FROM messages m
             JOIN threads t ON t.id=m.thread_id
             JOIN bots b ON b.id=$3
             JOIN memberships member ON member.space_id=m.space_id AND member.user_id=$4
            WHERE m.id=$1 AND m.thread_id=$2 AND m.role='user'""",
        gate.message,
        gate.thread,
        gate.bot,
        gate.user,
    )
    return bool(
        row
        and row["author_user_id"] == gate.user
        and row["audience_user_id"] == gate.audience
        and row["deleted_at"] is None
        and not row["withheld"]
        and row["shelved_at"] is None
        and row["bot_status"] != "removed"
        and row["suggest_rules"]
        and row["member_role"] in {"owner", "admin"}
        and not await work.connection.fetchval(
            "SELECT EXISTS(SELECT 1 FROM rule_suggestions WHERE thread_id=$1 AND status='waiting')",
            gate.thread,
        )
        and not await work.connection.fetchval(
            """SELECT EXISTS(SELECT 1 FROM rule_suggestions
                 WHERE bot_id=$1 AND statement_key=$2 AND status='declined')""",
            gate.bot,
            statement_key,
        )
    )
