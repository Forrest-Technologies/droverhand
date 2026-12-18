"""Resolve effective grants and bind each approval to one exact call and run."""

import json
from datetime import UTC, datetime
from uuid import uuid4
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
from drover.catalog import builtins
from drover.data import DatabasePool, TenantWork
from drover.worker.ledger import Claim, append

_CLOCK = next(tool for tool in builtins() if tool.name == "time.now")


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
    def __init__(self, pool: DatabasePool, claim: Claim) -> None:
        self.pool = pool
        self.claim = claim

    async def _grant(self, work: TenantWork) -> asyncpg.Record | None:
        c = self.claim
        if (await c.lock(work))["cancel_requested_at"]:
            return None
        return await work.connection.fetchrow(
            """SELECT t.id,g.effect FROM effective_grants($1) g JOIN tools t ON t.id=g.tool_id
               JOIN bots b ON b.id=$1 AND b.status='active' AND b.space_id=t.space_id
               JOIN memberships m ON m.space_id=b.space_id AND m.user_id=$2
               WHERE t.name='time.now' AND t.source_kind='builtin' AND t.state='available'
               AND g.effect IN ('ask','allow') AND t.definition_hash=$3""",
            c.bot,
            c.user,
            _CLOCK.definitionHash,
        )

    async def prepare(self) -> tuple[list[ToolDefinition], list[ApprovalResponse]]:
        async with self.claim.begin(self.pool) as work:
            grant = await self._grant(work)
            decisions = await work.connection.fetch(
                """SELECT approval_request_id,status FROM tool_calls WHERE run_id=$1
                   AND approval_request_id IS NOT NULL AND status IN ('approved','denied')
                   AND cleared_at IS NULL ORDER BY id""",
                self.claim.run,
            )
            tools = (
                []
                if not grant
                else [
                    ToolDefinition(
                        str(grant["id"]),
                        "time_now",
                        _CLOCK.description,
                        _CLOCK.inputSchema,
                        grant["effect"] == "ask",
                    )
                ]
            )
            return tools, [
                ApprovalResponse(r["approval_request_id"], r["status"] == "approved")
                for r in decisions
            ]

    async def decide(self, request: ToolCallRequest) -> ToolCallDecision:
        if (
            request.tool_name == "time_now"
            and request.run_id == str(self.claim.run)
            and 0 < len(request.call_id) <= 200
        ):
            async with self.claim.begin(self.pool) as work:
                grant = await self._grant(work)
                if grant and str(grant["id"]) == request.tool_id:
                    return ToolCallDecision("run")
        return ToolCallDecision("refuse", "This tool is no longer available.")

    async def _record(
        self, work: TenantWork, grant: asyncpg.Record, call: str, args: str, approval: str | None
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
               VALUES($1,$2,$3,$4,$5,$6,'time.now',$7,$8,false,$9,$10,$11) RETURNING *""",
            uuid4(),
            c.space,
            c.audience,
            c.run,
            c.thread,
            grant["id"],
            args,
            "pending_approval" if approval else "running",
            call,
            approval,
            _CLOCK.definitionHash,
        )
        if not row:
            raise RuntimeError("Tool request was not recorded")
        await append(
            work,
            c,
            "tool.requested",
            {
                "toolCallId": row["id"],
                "toolName": _CLOCK.name,
                "title": _CLOCK.title,
                "arguments": args,
                "effect": grant["effect"],
                "via": None,
            },
        )
        return row

    async def wait(self, event: ApprovalRequested) -> None:
        c = self.claim
        async with c.begin(self.pool) as work:
            grant = await self._grant(work)
            if event.tool_name != "time_now" or not grant or grant["effect"] != "ask":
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
        if request.run_id != str(c.run) or request.tool_name != "time_now":
            return refused
        async with c.begin(self.pool) as work:
            grant = await self._grant(work)
            if not grant or str(grant["id"]) != request.tool_id:
                return refused
            db = work.connection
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
                    and row["tool_definition_hash"] == _CLOCK.definitionHash
                    and row["tool_id"] == grant["id"]
                    and row["decided_at"]
                    and not row["cleared_at"]
                ):
                    return refused
            elif grant["effect"] == "allow" and not request.approved:
                row = await self._record(work, grant, request.call_id, args, None)
            else:
                return refused
            await append(work, c, "tool.started", {"toolCallId": row["id"]})
            result = read_time(request.arguments.get("time_zone"))
            encoded = json.dumps(result.result)
            await db.execute(
                """UPDATE tool_calls SET status='completed',started_at=now(),
                finished_at=clock_timestamp(),result=$2 WHERE id=$1""",
                row["id"],
                encoded,
            )
            await append(
                work,
                c,
                "tool.completed",
                {
                    "toolCallId": row["id"],
                    "outcome": "completed",
                    "isError": False,
                    "preview": encoded[:500],
                    "durationMs": 0,
                },
            )
            await work.commit()
            return result
