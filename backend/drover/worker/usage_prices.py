"""Fill missing costs after upgrades and price changes."""

import logging
from decimal import Decimal
from uuid import UUID

from drover.agents.events import UsageRecorded
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.limits import Selection
from drover.models import price_cache
from drover.models.catalog import select_model
from drover.models.connections import PLAN_KINDS

_LOG = logging.getLogger(__name__)
_BATCH = 1000

# Use the recorded connection and model, never the bot's current choice.
_CALLS = """
SELECT u.id AS call_id,u.model,u.input_tokens,u.output_tokens,u.cached_tokens,u.currency,
       c.id,c.kind,c.auth_kind,c.base_url,m.pricing,m.operator_pricing
FROM usage_records u JOIN model_connections c ON c.id=u.model_connection_id
LEFT JOIN model_catalog m ON m.model_connection_id=c.id AND m.model=u.model
WHERE c.kind <> ALL($3::text[]) AND u.cost IS NULL
  AND u.input_tokens>=0 AND u.output_tokens>=0 AND u.cached_tokens BETWEEN 0 AND u.input_tokens
  AND (u.input_tokens>0 OR u.output_tokens>0) AND u.id>$1
ORDER BY u.id LIMIT $2 FOR UPDATE OF u
"""

# Only the calls that actually changed contribute to a run or its ancestors.
# Preserve all other counters, charges and immutable events.
_APPLY = """
WITH RECURSIVE changed AS (
    UPDATE usage_records u SET cost=p.cost
    FROM unnest($1::uuid[], $2::numeric[]) AS p(id,cost)
    WHERE u.id=p.id AND u.cost IS NULL RETURNING u.run_id,u.cost
), own AS (
    SELECT run_id,sum(cost) AS cost FROM changed WHERE run_id IS NOT NULL GROUP BY run_id
), ancestors(id,source,cost) AS (
    SELECT run_id,run_id,cost FROM own
    UNION
    SELECT r.parent_run_id,a.source,a.cost FROM ancestors a JOIN runs r ON r.id=a.id
    WHERE r.parent_run_id IS NOT NULL
), totals AS (
    SELECT id,sum(cost) AS cost FROM ancestors GROUP BY id
)
UPDATE runs r SET
    usage=CASE WHEN o.cost IS NULL THEN r.usage ELSE r.usage || jsonb_build_object(
        'cost',coalesce((r.usage->>'cost')::numeric,0)+o.cost) END,
    subtree_usage=r.subtree_usage || jsonb_build_object(
        'cost',coalesce((r.subtree_usage->>'cost')::numeric,0)+t.cost)
FROM totals t LEFT JOIN own o ON o.run_id=t.id WHERE r.id=t.id
"""


async def price_space(pool: DatabasePool, space: UUID) -> None:
    scope = TenantScope(pool.raw_pool, TenantContext(space))
    version = price_cache.version
    revision: int | None = None
    after = UUID(int=0)
    while True:
        async with scope.begin() as work:
            db = work.connection
            # A stale worker must not turn old rates into permanent ledger entries.
            # Hold only this batch's snapshot, never a lock across the whole pass.
            current = await db.fetchval(
                """SELECT usage_pricing_revision FROM spaces CROSS JOIN model_price_cache
                   WHERE id=$1 AND changed_at IS NOT DISTINCT FROM $2::timestamptz
                   FOR SHARE OF model_price_cache FOR NO KEY UPDATE OF spaces""",
                space,
                version,
            )
            if current is None or (revision is not None and current != revision):
                return
            revision = current
            rows = await db.fetch(_CALLS, after, _BATCH, list(PLAN_KINDS))
            models: dict[tuple[UUID, str], Selection] = {}
            costs: dict[UUID, Decimal] = {}
            for row in rows:
                key = (row["id"], row["model"])
                if key not in models:
                    models[key] = select_model(row, row["model"], row)
                selected = models[key]
                if selected.currency != row["currency"]:
                    continue
                cost = selected.cost(
                    UsageRecorded(
                        row["input_tokens"], row["output_tokens"], row["cached_tokens"], 0
                    )
                )
                if cost is not None:
                    costs[row["call_id"]] = cost
            if costs:
                await db.execute(_APPLY, list(costs), list(costs.values()))
            if len(rows) < _BATCH:
                await db.execute(
                    """UPDATE spaces SET usage_priced_at=now() WHERE id=$1
                       AND usage_pricing_revision=$2""",
                    space,
                    revision,
                )
                await work.commit()
                return
            after = rows[-1]["call_id"]
            await work.commit()


async def price_history(pool: DatabasePool) -> None:
    """Unfinished spaces remain eligible on the next pass."""
    after: UUID | None = None
    while True:
        try:
            async with TenantScope(pool.raw_pool, TenantContext()).begin() as work:
                spaces = await work.connection.fetch(
                    "SELECT space_id FROM sys.usage_pricing_due($1) ORDER BY space_id", after
                )
                await work.commit()
        except Exception as error:  # noqa: BLE001 - a failed upgrade pass must not stop live runs.
            _LOG.warning("Could not list spaces for usage pricing (%s)", type(error).__name__)
            return
        if not spaces:
            return
        for row in spaces:
            space: UUID = row["space_id"]
            after = space
            try:
                await price_space(pool, space)
            except Exception as error:  # noqa: BLE001 - other spaces must still get their history.
                _LOG.warning("Usage pricing for space %s stopped (%s)", space, type(error).__name__)


async def update_prices(pool: DatabasePool) -> None:
    await price_cache.refresh(pool)
    await price_history(pool)
