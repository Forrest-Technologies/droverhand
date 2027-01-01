"""Reserve a run check under the lease. No transaction spans inference."""

import json
from decimal import Decimal
from uuid import UUID

import asyncpg

from drover.decisions.service import Decisions
from drover.ids import uuid7
from drover.limits import Limits
from drover.policy import UNLIMITED
from drover.rules.runtime import JudgmentRequest
from drover.worker.ledger import append


async def reserve(
    service: Decisions, model: asyncpg.Record, *, pilot: bool = False, requests: int = 1
) -> tuple[str, str] | None:
    claim = service.claim
    if not claim:
        return ("", "")
    async with service.scope.begin() as work:
        run = await claim.lock(work)
        if run["cancel_requested_at"] or run["bot_id"] != claim.bot:
            return None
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
            return None
        limit = Limits.resolve(service.policy, row["settings"], row["run_limits"])
        usage = json.loads(run["usage"])
        count = usage.get("judged_checks", 0)
        if (
            (not pilot and count >= limit.judged)
            or limit.unmetered_exhausted(
                {**usage, "unmetered_decisions": usage.get("unmetered_decisions", 0) + requests - 1}
            )
            or usage.get("input_tokens", 0) + usage.get("output_tokens", 0) >= limit.tokens
        ):
            return None
        if limit.cents != UNLIMITED:
            cost = await work.connection.fetchval(
                """SELECT CASE WHEN (SELECT count(DISTINCT upper(currency))>1
                       FROM usage_records WHERE space_id=$2 AND root_run_id=$1 AND cost>0)
                   THEN NULL ELSE (SELECT coalesce(sum((usage->>'cost')::numeric),0)
                       FROM runs WHERE space_id=$2 AND root_run_id=$1) END""",
                run["root_run_id"],
                claim.space,
            )
            if cost is None or Decimal(cost) * 100 >= limit.cents:
                return None
        # Each in-flight decision remains unmetered until the provider reports usage.
        await work.connection.execute(
            """UPDATE runs SET usage=usage||jsonb_build_object(
                'unmetered_decisions',coalesce((usage->>'unmetered_decisions')::int,0)+$2::int)
                WHERE id=$1""",
            claim.run,
            requests,
        )
        if pilot:
            await work.commit()
            return ("", "")
        # Restrict the candidate window before expanding text parts. Never send attachments,
        # other authors' messages, withdrawn content or results from sibling runs.
        context = await work.connection.fetchrow(
            """WITH recent AS MATERIALIZED (
                 SELECT position,parts,author_user_id,role,withheld,deleted_at FROM messages
                  WHERE thread_id=$1 AND position IS NOT NULL AND shelved_at IS NULL
                  ORDER BY position DESC LIMIT 30
               ), own AS (
                 SELECT position,parts FROM recent WHERE role='user' AND author_user_id=$2
                  AND NOT withheld AND deleted_at IS NULL ORDER BY position DESC LIMIT 10
               ), finished AS (
                 SELECT coalesce(t.name,c.tool_name) AS name,c.finished_at,c.id,
                        CASE WHEN c.result IS NULL THEN
                          CASE WHEN c.result_file_id IS NULL THEN 'no result' ELSE 'a file' END
                        WHEN length(c.result::text)>1000 THEN left(c.result::text,1000)||'[cut]'
                        ELSE c.result::text END AS result
                 FROM tool_calls c LEFT JOIN tools t ON t.id=c.tool_id
                 WHERE c.run_id=$3 AND c.finished_at IS NOT NULL
                 ORDER BY c.finished_at DESC,c.id DESC LIMIT 20
               )
               SELECT (SELECT string_agg(body,chr(10) ORDER BY position) FROM (
                   SELECT position,string_agg(part->>'text',' ' ORDER BY n) AS body
                   FROM own CROSS JOIN LATERAL jsonb_array_elements(parts)
                     WITH ORDINALITY AS p(part,n)
                   WHERE part->>'type'='text' GROUP BY position) AS lines) AS person,
                   (SELECT string_agg(name||': '||result,chr(10) ORDER BY finished_at,id)
                    FROM finished) AS evidence""",
            claim.thread,
            claim.user,
            claim.run,
        )
        if context is None:
            return None
        await work.connection.execute(
            """UPDATE runs SET usage=usage||jsonb_build_object('judged_checks',$2::int)
               WHERE id=$1""",
            claim.run,
            count + 1,
        )
        await work.commit()
        return context["person"] or "", context["evidence"] or ""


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
    *,
    metered: int = 1,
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
                       'unmetered_decisions',greatest(0,(usage->>'unmetered_decisions')::int-CASE WHEN $7>0 THEN $10::int ELSE 0 END),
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
                metered,
            )
            step = await work.connection.fetchval(
                "SELECT count(*) FROM run_events WHERE run_id=$1 AND type='step.started'", claim.run
            )
            await append(
                work,
                claim,
                "usage.recorded",
                {
                    "step": step,
                    "input": tokens,
                    "output": 0,
                    "cached": 0,
                    "cost": float(cost) if cost is not None else None,
                    "currency": "USD",
                },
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
