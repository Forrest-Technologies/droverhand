"""Aggregate usage without exposing another person's conversation metadata."""

import itertools
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import asyncpg
from fastapi import APIRouter, Request

from drover.accounts.routes import Authentication
from drover.agents.events import UsageRecorded
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.models.catalog import openai_key
from drover.models.connections import PLAN_KINDS, PROVIDER_NAMES
from drover.policy import DEFAULT, Policy
from drover.providers import model_prices, plan_prices
from drover.runs.contracts import ProviderLimits
from drover.runs.quotas import limits
from drover.vault import Vault

_CALLS = """WITH calls AS (
  SELECT u.* FROM usage_records u LEFT JOIN runs r ON r.id=u.run_id
  WHERE u.created_at>=$1 AND ($2::uuid IS NULL OR u.principal_user_id=$2 OR r.principal_user_id=$2)
) """
# Separate context tiers before summing. A week of short calls is never one long call.
_BY_MODEL = """
SELECT c.kind,c.name,c.base_url,c.auth_kind,u.model,u.currency,width_bucket(u.input_tokens::bigint-1,$3::bigint[]) AS tier,
       max(u.input_tokens) AS largest,
       u.cost IS NULL OR u.cost=0 AS needs_rate,
       u.input_tokens=0 AND u.output_tokens=0 AS unmetered,
       count(*) AS calls,sum(u.input_tokens) AS inputs,sum(u.output_tokens) AS outputs,
       sum(least(greatest(u.cached_tokens,0),u.input_tokens)) AS cached,
       sum(u.cost) AS cost,count(*) FILTER (WHERE u.cost IS NULL) AS unknown
FROM calls u LEFT JOIN model_connections c ON c.id=u.model_connection_id
GROUP BY c.id,u.model,u.currency,tier,needs_rate,unmetered
ORDER BY c.kind,c.name,u.model,u.currency
"""


def by_model(rows: list[asyncpg.Record]) -> list[dict[str, object]]:
    """Keep subscription equivalents out of the ledger and out of metered spending."""
    result = []
    for row in rows:
        kind = "openai" if openai_key(row) else row["kind"]
        plan = kind in PLAN_KINDS
        inputs, outputs, cached = int(row["inputs"]), int(row["outputs"]), int(row["cached"])
        cost = row["cost"]
        unknown = row["unknown"]
        if plan and row["needs_rate"]:
            rates = plan_prices.equivalent(kind, row["model"], row["largest"])
            cost = (
                rates.cost(UsageRecorded(inputs, outputs, cached, 0))
                if rates and row["currency"] == "USD"
                else None
            )
            unknown = row["calls"] if cost is None else 0
        result.append(
            {
                "provider": PROVIDER_NAMES.get(kind, "Other usage"),
                "connection": row["name"],
                "model": row["model"],
                "currency": row["currency"],
                "included": plan,
                "cost": None if plan else cost,
                "wouldHaveCost": cost if plan else None,
                "calls": row["calls"],
                "unpricedCalls": unknown,
                "inputTokens": inputs,
                "outputTokens": outputs,
                "cachedTokens": cached,
            }
        )
    return result


_TOTAL = """sum(input_tokens) AS inputs,sum(output_tokens) AS outputs,sum(cached_tokens) AS cached,
   sum(cost) FILTER (WHERE currency=$3) AS cost,bool_or(cost IS NULL) AS unpriced,
   array_agg(DISTINCT currency) FILTER (WHERE cost IS NOT NULL AND currency<>$3) AS currencies"""
_CURRENCY = """SELECT currency FROM calls WHERE cost IS NOT NULL GROUP BY currency
                 ORDER BY count(bot_id) DESC,currency LIMIT 1"""
_TREE = """WITH RECURSIVE subtree(id) AS (
 SELECT id FROM runs WHERE id=$1 UNION SELECT r.id FROM runs r JOIN subtree t ON r.parent_run_id=t.id
), calls AS (SELECT * FROM usage_records WHERE run_id IN (SELECT id FROM subtree)) """


@dataclass(frozen=True, slots=True)
class Total:
    inputs: int = 0
    outputs: int = 0
    cached: int = 0
    cost: Decimal | None = None
    unpriced: bool = False
    other: frozenset[str] = frozenset()

    @classmethod
    def read(cls, row: asyncpg.Record | None) -> "Total":
        if not row:
            return cls()
        return cls(
            int(row["inputs"] or 0),
            int(row["outputs"] or 0),
            int(row["cached"] or 0),
            row["cost"],
            bool(row["unpriced"]),
            frozenset(row["currencies"] or []),
        )

    def plus(self, other: "Total") -> "Total":
        amount = (
            None
            if self.cost is None and other.cost is None
            else (self.cost or Decimal(0)) + (other.cost or Decimal(0))
        )
        return Total(
            self.inputs + other.inputs,
            self.outputs + other.outputs,
            self.cached + other.cached,
            amount,
            self.unpriced or other.unpriced,
            self.other | other.other,
        )

    def response(self) -> dict[str, object]:
        return {
            "cost": self.cost,
            "inputTokens": self.inputs,
            "outputTokens": self.outputs,
            "cachedTokens": self.cached,
            "leavesOutUnpriced": self.unpriced,
            "uncountedCurrencies": ", ".join(sorted(self.other)) or None,
        }


def since(period: str | None, zone: str | None, now: datetime) -> datetime:
    if period not in {"today", "7d", "30d"}:
        raise Problem(400, "Choose today, 7d, or 30d as the period.")
    try:
        if not zone or len(zone) > 255 or not zone.isascii():
            raise ValueError
        tz = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise Problem(
            400, "Name the time zone the period is counted in, such as Europe/Berlin."
        ) from exc
    days = 6 if period == "7d" else 29 if period == "30d" else 0
    return datetime.combine(
        now.astimezone(tz).date() - timedelta(days=days), time.min, tz
    ).astimezone(UTC)


def crew(bots: list[asyncpg.Record], calls: list[asyncpg.Record]) -> list[dict[str, object]]:
    totals = {r["bot_id"]: Total.read(r) for r in calls}
    known = {r["id"] for r in bots}
    children: dict[UUID | None, list[asyncpg.Record]] = defaultdict(list)
    for row in bots:
        parent = row["parent_bot_id"]
        children[parent if parent in known else None].append(row)

    def branch(parent: UUID | None) -> tuple[list[dict[str, object]], Total]:
        nodes = []
        total = Total()
        for bot in children[parent]:
            key = bot["id"]
            below, extra = branch(key)
            if not below and key not in totals:
                continue
            own = totals.get(key, Total())
            combined = own.plus(extra)
            total = total.plus(combined)
            nodes.append(
                {
                    "botId": key,
                    "botName": bot["name"],
                    "model": bot["model"],
                    "own": own.response(),
                    "withBeneath": combined.response() if below else None,
                    "children": below,
                    "isRemoved": bot["status"] == "removed",
                }
            )
        return nodes, total

    return branch(None)[0]


def rate(events: list[asyncpg.Record]) -> float | None:
    elapsed = 0.0
    tokens = 0
    for a, b in itertools.pairwise(events):
        if a["type"] != "step.started" or b["type"] != "usage.recorded":
            continue
        used = json.loads(b["data"])
        seconds = (b["created_at"] - a["created_at"]).total_seconds()
        if (
            seconds > 0
            and used.get("output", 0) > 0
            and used.get("step") == json.loads(a["data"]).get("step")
        ):
            elapsed += seconds
            tokens += used["output"]
    return tokens / elapsed if elapsed else None


def usage_routes(
    auth: Authentication, pool: DatabasePool, vault: Vault | None = None, policy: Policy = DEFAULT
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def access(request: Request, space: UUID) -> tuple[TenantScope, UUID | None]:
        identity, role = await auth.require_member(request, space)
        return TenantScope(pool.raw_pool, TenantContext(space, identity.user_id)), None if role in {
            "admin",
            "owner",
        } else identity.user_id

    @router.get("/usage/limits", response_model=list[ProviderLimits])
    async def current_limits(request: Request, space_id: UUID) -> list[dict[str, object]]:
        identity, role = await auth.require_member(request, space_id)
        viewer = identity.user_id
        scope = TenantScope(pool.raw_pool, TenantContext(space_id, viewer))
        return await limits(
            pool, scope, space_id, viewer, role in {"owner", "admin"}, vault, policy
        )

    @router.get("/usage")
    async def report(
        request: Request, space_id: UUID, period: str | None = None, zone: str | None = None
    ) -> dict[str, object]:
        scope, user = await access(request, space_id)
        start = since(period, zone, datetime.now(UTC))
        async with scope.begin() as work:
            db = work.connection
            currency = await db.fetchval(_CALLS + _CURRENCY, start, user) or "USD"
            sums = await db.fetch(
                _CALLS + "SELECT bot_id," + _TOTAL + " FROM calls GROUP BY bot_id",  # noqa: S608 -- static SQL fragments only. Inputs are bound below.
                start,
                user,
                currency,
            )
            models = (
                await db.fetch(_CALLS + _BY_MODEL, start, user, model_prices.thresholds())
                if sums
                else []
            )
            bots = (
                await db.fetch("SELECT id,name,parent_bot_id,model,status FROM bots")
                if sums
                else []
            )
            return {
                "period": period,
                "since": start,
                "currency": currency,
                "crew": crew(bots, sums),
                "usageByModel": by_model(models),
                # What a memory service spent through this space's connections: no bot, no run and
                # no person, so only an owner or an admin is told, as the filter above decides.
                "memory": next(
                    (Total.read(row).response() for row in sums if row["bot_id"] is None), None
                ),
            }

    @router.get("/usage/bots/{bot_id:uuid}/runs")
    async def costliest(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        period: str | None = None,
        zone: str | None = None,
    ) -> dict[str, object]:
        scope, user = await access(request, space_id)
        start = since(period, zone, datetime.now(UTC))
        async with scope.begin() as work:
            db = work.connection
            currency = await db.fetchval(_CALLS + _CURRENCY, start, user) or "USD"
            rows = await db.fetch(
                _CALLS  # noqa: S608 -- static SQL fragments only. Inputs are bound below.
                + """, amounts AS (SELECT run_id,min(created_at) AS at,"""
                + _TOTAL
                + """
               FROM calls WHERE bot_id=$4 AND run_id IS NOT NULL GROUP BY run_id)
               SELECT a.*,t.id AS thread,t.title,t.bot_id,t.is_main FROM amounts a JOIN runs r ON r.id=a.run_id
               JOIN threads t ON t.id=r.thread_id ORDER BY a.cost DESC NULLS LAST,a.inputs+a.outputs DESC,run_id LIMIT 10""",
                start,
                user,
                currency,
                bot_id,
            )
            hidden = await db.fetchrow(
                _CALLS  # noqa: S608 -- static SQL fragments only. Inputs are bound below.
                + """SELECT count(DISTINCT run_id) AS count,"""
                + _TOTAL
                + """
                FROM calls WHERE bot_id=$4 AND run_id IS NOT NULL AND NOT EXISTS
                (SELECT 1 FROM runs r JOIN threads t ON t.id=r.thread_id WHERE r.id=calls.run_id)""",
                start,
                user,
                currency,
                bot_id,
            )
            return {
                "botId": bot_id,
                "currency": currency,
                "runs": [
                    {
                        "runId": r["run_id"],
                        "threadId": r["thread"],
                        "threadBotId": r["bot_id"],
                        "isMain": r["is_main"],
                        "threadTitle": r["title"],
                        "at": r["at"],
                        "usage": Total.read(r).response(),
                    }
                    for r in rows
                ],
                "unopened": {"count": hidden["count"], "usage": Total.read(hidden).response()}
                if hidden and hidden["count"]
                else None,
            }

    @router.get("/runs/{run_id:uuid}/usage")
    async def detail(request: Request, space_id: UUID, run_id: UUID) -> dict[str, object]:
        scope, user = await access(request, space_id)
        async with scope.begin() as work:
            db = work.connection
            if not await db.fetchval(
                """SELECT true FROM runs r JOIN threads t ON t.id=r.thread_id
               WHERE r.id=$1 AND ($2::uuid IS NULL OR r.principal_user_id=$2)""",
                run_id,
                user,
            ):
                raise Problem(404)
            currency = await db.fetchval(_TREE + _CURRENCY, run_id) or "USD"
            totals = await db.fetch(
                _TREE  # noqa: S608 -- static SQL fragments only. Inputs are bound below.
                + "SELECT run_id=$1 own,"
                + _TOTAL.replace("$3", "$2")
                + " FROM calls GROUP BY run_id=$1",
                run_id,
                currency,
            )
            own = Total.read(next((r for r in totals if r["own"]), None))
            below = Total.read(next((r for r in totals if not r["own"]), None))
            children = await db.fetchval("SELECT true FROM runs WHERE parent_run_id=$1", run_id)
            events = (
                await db.fetch(
                    """SELECT type,created_at,data FROM run_events WHERE run_id=$1
                AND type IN ('step.started','step.discarded','usage.recorded','tool.started','run.waiting') ORDER BY seq""",
                    run_id,
                )
                if own.outputs
                else []
            )
            return {
                "runId": run_id,
                "currency": currency,
                "own": own.response(),
                "tree": own.plus(below).response() if children else None,
                "modelOutputRate": rate(events),
            }

    return router
