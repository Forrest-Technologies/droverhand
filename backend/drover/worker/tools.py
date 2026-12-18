"""Resolve effective grants and bind each approval to one exact call and run."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import asyncpg

from drover.agents import (
    ApprovalRequested,
    ApprovalResponse,
    ToolCallDecision,
    ToolCallRequest,
    ToolDefinition,
    ToolOutcome,
)
from drover.agents.governance import JsonValue
from drover.approvals import bot_limit, effect
from drover.catalog import Builtin, builtins
from drover.data import DatabasePool, TenantWork
from drover.decisions.judge import judgments
from drover.decisions.service import Decisions
from drover.ids import uuid7
from drover.policy import DEFAULT, Policy
from drover.rules.runtime import RuleRuntime
from drover.rules.store import RuleStore
from drover.rules.tools import RULE_TOOL_NAMES, RuleToolHandlers
from drover.rules.types import Rule, RuleDecision, RuleSubject, ToolKind
from drover.worker.conversations import conversation
from drover.worker.guardrails import enabled, tool_rule
from drover.worker.ledger import Claim, append
from drover.worker.notes import NAMES, notes
from drover.worker.plans import crew, plan

ENABLED = (
    NAMES
    | set(RULE_TOOL_NAMES)
    | {
        "conversation.search",
        "conversation.read",
        "time.now",
        "crew.list",
        "plan.read",
        "plan.update",
    }
)
_CATALOG = {t.name: t for t in builtins() if t.name in ENABLED}


@dataclass(frozen=True, slots=True)
class Grant:
    id: UUID
    tool: Builtin
    effect: str

    @property
    def model_name(self) -> str:
        return self.tool.name.replace(".", "_")


def _iso(value: datetime) -> str:
    stamp = value.isoformat(timespec="microseconds")
    return stamp[:-6] + "0" + stamp[-6:]


def read_time(zone: object) -> ToolOutcome:
    now = datetime.now(UTC)
    utc = _iso(now)
    if not isinstance(zone, str) or not zone.strip():
        return ToolOutcome({"utc": utc})
    try:
        if len(zone) > 255 or not zone.isascii():
            raise ValueError
        local = now.astimezone(ZoneInfo(zone))
    except (ValueError, ZoneInfoNotFoundError, OSError):
        return ToolOutcome(
            {
                "utc": utc,
                "error": f"The time zone {zone} is not known. Use an IANA name such as Europe/Berlin.",
            }
        )
    return ToolOutcome({"utc": utc, "time_zone": zone, "local": _iso(local)})


class Governor:
    def __init__(
        self,
        pool: DatabasePool,
        claim: Claim,
        policy: Policy = DEFAULT,
        service: Decisions | None = None,
    ) -> None:
        self.service = service
        self.scores: dict[str, tuple[str, str, tuple[Rule, ...], dict[UUID, float | None]]] = {}
        self.pool = pool
        self.claim = claim
        self.policy = policy

    async def grants(self, work: TenantWork) -> dict[str, Grant]:
        c = self.claim
        run = await c.lock(work)
        if run["cancel_requested_at"]:
            return {}
        level = await bot_limit(work, c.bot, self.policy)
        rows = await work.connection.fetch(
            """SELECT t.id,t.name,t.definition_hash,g.effect,
            (b.memory_settings->'enabled'='true'::jsonb AND h.audience_user_id=$2) AS memory,
            (b.initiative_allowed AND h.audience_user_id=$2 AND NOT EXISTS(SELECT 1 FROM bot_initiative i
                WHERE i.bot_id=b.id AND i.audience_user_id=$2 AND i.level='off')) AS plans,
            NOT EXISTS (SELECT 1 FROM tool_grants x JOIN bot_ancestors a ON a.ancestor_bot_id=x.bot_id
                WHERE a.descendant_bot_id=b.id AND x.tool_id=t.id AND x.review_state<>'current') AS reviewed
            FROM effective_grants($1) g JOIN tools t ON t.id=g.tool_id
            JOIN bots b ON b.id=$1 AND b.status='active' AND b.space_id=t.space_id
            JOIN memberships m ON m.space_id=b.space_id AND m.user_id=$2
            JOIN threads h ON h.id=$3 AND h.bot_id=b.id
            WHERE t.name=ANY($4::text[]) AND t.source_kind='builtin' AND t.state='available'
            AND g.effect IN ('ask','allow') ORDER BY t.name""",
            c.bot,
            c.user,
            c.thread,
            list(ENABLED),
        )
        rules = await RuleRuntime(self.policy).load(work, c.bot)
        ask = enabled(rules, "before_tool", ask=True) or any(
            rule.enabled
            and not rule.off_here
            and rule.checkpoint == "before_tool"
            and any(c.kind == "judged" for c in rule.conditions)
            for rule in rules.rules
        )
        grants = {}
        for row in rows:
            tool = _CATALOG[row["name"]]
            if row["definition_hash"] != tool.definitionHash or (
                tool.name in NAMES and not row["memory"]
            ):
                continue
            if tool.name.startswith("plan.") and not (
                row["plans"] and self.policy.enabled("AllowInitiative")
            ):
                continue
            if tool.name == "crew.list" and not self.policy.enabled("AllowBotsBuildingBots"):
                continue
            current = effect(
                tool,
                row["effect"],
                level,
                reviewed=row["reviewed"],
                force=run["requires_call_approval"]
                or run["tainted"]
                or run["trigger"] == "initiative",
            )
            grant = Grant(row["id"], tool, "ask" if ask else current)
            grants[grant.model_name] = grant
        return grants

    async def prepare(self) -> tuple[list[ToolDefinition], list[ApprovalResponse]]:
        async with self.claim.begin(self.pool) as work:
            grants = await self.grants(work)
            decisions = await work.connection.fetch(
                """SELECT approval_request_id,status FROM tool_calls WHERE run_id=$1
                   AND approval_request_id IS NOT NULL AND status IN ('approved','denied')
                   AND cleared_at IS NULL ORDER BY id""",
                self.claim.run,
            )
            tools = [
                ToolDefinition(
                    str(g.id),
                    g.model_name,
                    g.tool.description,
                    g.tool.inputSchema,
                    g.effect == "ask",
                )
                for g in grants.values()
            ]
            return tools, [
                ApprovalResponse(r["approval_request_id"], r["status"] == "approved")
                for r in decisions
            ]

    async def decide(self, request: ToolCallRequest) -> ToolCallDecision:
        denied = ToolCallDecision("refuse", "This tool is no longer available.", {})
        if request.run_id != str(self.claim.run) or not 0 < len(request.call_id) <= 200:
            return denied
        args = dict(request.arguments)
        async with self.claim.begin(self.pool) as work:
            grant = (await self.grants(work)).get(request.tool_name)
            if not grant or str(grant.id) != request.tool_id:
                return denied
            rules = await RuleRuntime(self.policy).load(work, self.claim.bot)
            subject = RuleSubject(
                "before_tool",
                grant.tool.name,
                cast("ToolKind", grant.tool.sensitivity.lower()),
                args,
            )
            if not self.service or not rules.judgments_due(subject):
                decision = await tool_rule(work, self.claim, rules, grant.tool, args)
                return self.verdict(decision)
        scores = await judgments(self.service, rules, subject)
        async with self.claim.begin(self.pool) as work:
            if (await self.grants(work)).get(request.tool_name) != grant:
                return denied
            live = await RuleRuntime(self.policy).load(work, self.claim.bot)
            if live.rules != rules.rules:
                return denied
            decision = await tool_rule(work, self.claim, rules, grant.tool, args, scores=scores)
            verdict = self.verdict(decision)
            if verdict.verdict == "run":
                encoded = json.dumps(
                    dict(verdict.arguments if verdict.arguments is not None else args),
                    sort_keys=True,
                    allow_nan=False,
                )
                self.scores[request.call_id] = (grant.model_name, encoded, live.rules, scores)
            return verdict

    @staticmethod
    def verdict(decision: RuleDecision | None) -> ToolCallDecision:
        if not decision or decision.effect == "ask":
            return ToolCallDecision("run")
        if decision.effect == "redact" and isinstance(decision.redacted_json, dict):
            return ToolCallDecision("run", arguments=decision.redacted_json)
        return ToolCallDecision("refuse", "Stopped by a rule.", {})

    async def _record(
        self, work: TenantWork, grant: Grant, call: str, args: str, approval: str | None
    ) -> asyncpg.Record:
        c = self.claim
        if (
            not 0 < len(call) <= 200
            or len(args) > 65536
            or (approval is not None and not 0 < len(approval) <= 200)
        ):
            raise ValueError("Invalid tool request")
        row = await work.connection.fetchrow(
            """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
               arguments,status,is_error,model_call_id,approval_request_id,tool_definition_hash)
               VALUES($1,$2,$3,$4,$5,$6,$12,$7,$8,false,$9,$10,$11) RETURNING *""",
            uuid7(),
            c.space,
            c.audience,
            c.run,
            c.thread,
            grant.id,
            args,
            "pending_approval" if approval else "running",
            call,
            approval,
            grant.tool.definitionHash,
            grant.tool.name,
        )
        if not row:
            raise RuntimeError("Tool request was not recorded")
        await append(
            work,
            c,
            "tool.requested",
            {
                "toolCallId": row["id"],
                "toolName": grant.tool.name,
                "title": grant.tool.title,
                "arguments": args,
                "effect": grant.effect,
                "via": None,
            },
        )
        return row

    async def wait(self, event: ApprovalRequested) -> None:
        c = self.claim
        async with c.begin(self.pool) as work:
            await work.connection.fetchval(
                "SELECT id FROM threads WHERE id=$1 FOR UPDATE", c.thread
            )
            grant = (await self.grants(work)).get(event.tool_name)
            if not grant or grant.effect != "ask":
                raise ValueError("Grant changed during approval")
            if await work.connection.fetchval(
                "SELECT true FROM tool_calls WHERE run_id=$1 AND (model_call_id=$2 OR approval_request_id=$3)",
                c.run,
                event.call_id,
                event.request_id,
            ):
                raise ValueError("Duplicate tool request")
            row = await self._record(work, grant, event.call_id, event.arguments, event.request_id)
            await append(
                work,
                c,
                "tool.approval_requested",
                {
                    "toolCallId": row["id"],
                    "requestId": event.request_id,
                    "callId": event.call_id,
                    "details": None,
                },
            )
            await work.commit()

    async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
        c = self.claim
        refused = ToolOutcome({"error": "This call is not authorized."}, True)
        if request.run_id != str(c.run):
            return refused
        async with c.begin(self.pool) as work:
            await work.connection.fetchval(
                "SELECT id FROM threads WHERE id=$1 FOR UPDATE", c.thread
            )
            grant = (await self.grants(work)).get(request.tool_name)
            if not grant or str(grant.id) != request.tool_id:
                return refused
            db = work.connection
            rules = await RuleRuntime(self.policy).load(work, c.bot)
            stamp = self.scores.pop(request.call_id, None)
            scores = None
            if stamp and stamp[:3] == (
                grant.model_name,
                json.dumps(dict(request.arguments), sort_keys=True, allow_nan=False),
                rules.rules,
            ):
                scores = stamp[3]
            decision = await tool_rule(
                work, c, rules, grant.tool, dict(request.arguments), scores=scores
            )
            if decision and not (
                (decision.effect == "ask" and request.approved)
                or (
                    decision.effect == "redact"
                    and decision.redacted_json == dict(request.arguments)
                )
            ):
                return refused
            args = json.dumps(dict(request.arguments), allow_nan=False)
            row = await db.fetchrow(
                """SELECT *,arguments=$3::jsonb AS same_args FROM tool_calls
                 WHERE run_id=$1 AND model_call_id=$2 FOR UPDATE""",
                c.run,
                request.call_id,
                args,
            )
            if row:
                if not (
                    request.approved
                    and row["status"] == "approved"
                    and row["approval_request_id"]
                    and row["same_args"]
                    and row["tool_definition_hash"] == grant.tool.definitionHash
                    and row["tool_id"] == grant.id
                    and row["decided_at"]
                    and not row["cleared_at"]
                ):
                    return refused
            elif grant.effect == "allow" and not request.approved:
                row = await self._record(work, grant, request.call_id, args, None)
            else:
                return refused
            await append(work, c, "tool.started", {"toolCallId": row["id"]})
            source = await self._message(
                work,
                "assistant",
                {
                    "type": "tool_call",
                    "tool_call_id": str(row["id"]),
                    "call_id": request.call_id,
                    "tool_name": grant.model_name,
                    "arguments": dict(request.arguments),
                },
            )
            if grant.tool.name == "time.now":
                result = read_time(request.arguments.get("time_zone"))
            elif grant.tool.name in {"conversation.read", "conversation.search"}:
                result = await conversation(work, c, request, source)
            elif grant.tool.name == "crew.list":
                result = await crew(work, c)
            elif grant.tool.name.startswith("plan."):
                result = await plan(work, c, self.policy, request, source)
            elif grant.tool.name in RULE_TOOL_NAMES:
                handler = RuleToolHandlers(work, RuleStore(self.policy), c.bot, c.user)
                data = await handler.call(grant.tool.name, dict(request.arguments))
                result = ToolOutcome(cast("JsonValue", data))
            elif grant.tool.name in NAMES:
                result = await notes(work, c, self.policy, request, source)
            else:
                raise ValueError("Unsupported tool")
            outcome = await tool_rule(work, c, rules, grant.tool, result.result, after=True)
            if outcome:
                if outcome.effect == "redact":
                    result = ToolOutcome(cast("JsonValue", outcome.redacted_json), result.is_error)
                else:
                    return refused
            await self._message(
                work,
                "tool",
                {
                    "type": "tool_result",
                    "tool_call_id": str(row["id"]),
                    "call_id": request.call_id,
                    "is_error": result.is_error,
                    "result": result.result,
                },
            )
            encoded = json.dumps(result.result)
            await db.execute(
                """UPDATE tool_calls SET status='completed',started_at=now(),
                finished_at=clock_timestamp(),result=$2,is_error=$3 WHERE id=$1""",
                row["id"],
                encoded,
                result.is_error,
            )
            await append(
                work,
                c,
                "tool.completed",
                {
                    "toolCallId": row["id"],
                    "outcome": "completed",
                    "isError": result.is_error,
                    "preview": encoded[:500],
                    "durationMs": 0,
                },
            )
            await work.commit()
            return result

    async def _message(self, work: TenantWork, role: str, part: dict[str, object]) -> UUID:
        c = self.claim
        message = uuid7()
        await work.connection.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_bot_id,run_id,parts,parent_id)
            SELECT $1,$2,$3,$4,coalesce(last.position,0)+1,$5,$6,$7,$8,last.id FROM (SELECT 1) seed
            LEFT JOIN LATERAL (SELECT position,id FROM messages WHERE thread_id=$4 AND position IS NOT NULL
                AND shelved_at IS NULL ORDER BY position DESC LIMIT 1) last ON true""",
            message,
            c.space,
            c.audience,
            c.thread,
            role,
            c.bot,
            c.run,
            json.dumps([part]),
        )
        return message
