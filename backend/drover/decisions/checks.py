"""Reserve a run check under the lease. No transaction spans inference."""

import json
from decimal import Decimal
from uuid import UUID

import asyncpg

from drover.decisions.service import Decisions
from drover.ids import uuid7
from drover.limits import Limits
from drover.rules.runtime import JudgmentRequest
from drover.worker.ledger import append


async def reserve(service: Decisions, model: asyncpg.Record) -> bool:
    claim = service.claim
    if not claim:
        return True
    async with service.scope.begin() as work:
        run = await claim.lock(work)
        if run["cancel_requested_at"] or run["bot_id"] != claim.bot:
            return False
        row = await work.connection.fetchrow(
            """SELECT b.run_limits,s.settings FROM bots b
               JOIN spaces s ON s.id=b.space_id
               JOIN memberships m ON m.space_id=s.id AND m.user_id=$2
               JOIN decision_connections d ON d.space_id=s.id
               WHERE b.id=$1 AND b.status='active' AND d.id=$3 AND d.status='ready'
                 AND d.xmin::text=$4""",
            claim.bot,
            claim.user,
            model["id"],
            model["revision"],
        )
        if not row:
            return False
        limit = Limits.resolve(service.policy, row["settings"], row["run_limits"])
        usage = json.loads(run["usage"])
        count = usage.get("judged_checks", 0)
        if (
            count >= limit.judged
            or usage.get("input_tokens", 0) + usage.get("output_tokens", 0) >= limit.tokens
        ):
            return False
        await work.connection.execute(
            """UPDATE runs SET usage=usage||jsonb_build_object('judged_checks',$2::int)
               WHERE id=$1""",
            claim.run,
            count + 1,
        )
        await work.commit()
        return True


async def record(
    service: Decisions,
    batch: tuple[JudgmentRequest, ...],
    checkpoint: str,
    tool_call: UUID | None,
    model: asyncpg.Record | None,
    tokens: int,
    elapsed_ms: int,
    scores: dict[UUID, float | None],
    raw: dict[UUID, float | None],
) -> None:
    claim = service.claim
    if not claim:
        return
    async with service.scope.begin() as work:
        await claim.lock(work)
        if model is not None:
            price = model["input_price_per_million"]
            cost = Decimal(tokens) * price / 1000000 if tokens and price is not None else None
            await work.connection.execute(
                """WITH charged AS (
                    UPDATE runs SET usage=usage||jsonb_build_object(
                       'input_tokens',coalesce((usage->>'input_tokens')::bigint,0)+$7::bigint,
                       'cost',coalesce((usage->>'cost')::numeric,0)+coalesce($8::numeric,0))
                    WHERE id=$3 RETURNING id)
                   INSERT INTO usage_records
                   (id,space_id,run_id,root_run_id,bot_id,model_connection_id,model,
                    input_tokens,output_tokens,cached_tokens,cost,currency,principal_user_id)
                   SELECT $1,$2,id,$4,$5,NULL,$6,$7,0,0,$8,'USD',$9 FROM charged""",
                uuid7(),
                claim.space,
                claim.run,
                claim.root or claim.run,
                claim.bot,
                model["model"],
                tokens,
                cost,
                claim.user,
            )
        for item in batch:
            score = scores.get(item.rule_id)
            if model is None:
                outcome = "unsure"
            elif score is None:
                outcome = "failed"
            elif score <= round(1 - item.min_confidence, 6):
                outcome = "passes"
            elif score < item.min_confidence:
                outcome = "unsure"
            else:
                outcome = "applies"
            await append(
                work,
                claim,
                "rule.checked",
                {
                    "ruleId": item.rule_id,
                    "checkpoint": checkpoint,
                    "outcome": outcome,
                    "probability": raw.get(item.rule_id),
                    "elapsedMs": elapsed_ms,
                    "toolCallId": tool_call,
                },
            )
        await work.commit()
