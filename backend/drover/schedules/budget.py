"""What a person's bots cost today when they worked on their own, and the limit on it.

Counted are the runs a planning pass, a dream or a skill review started, and the runs those started.
Ordinary chat and routines are not. Everything here reads in the person's own tenant scope.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, time
from decimal import Decimal
from typing import Any, Literal
from zoneinfo import ZoneInfo

import asyncpg

from drover.limits import _lower
from drover.models.connections import costs_nothing
from drover.policy import UNLIMITED, Policy
from drover.schedules import initiative as words

type Connection = asyncpg.Connection[Any] | asyncpg.pool.PoolConnectionProxy[Any]

type BudgetStop = Literal["limit", "currency_mismatch"]

# One row per connection and recorded currency, or one without calls on a quiet day.
_TODAY = """
SELECT s.settings->'max_initiative_daily_cost_cents' AS space_most,used.* FROM spaces s LEFT JOIN (
    SELECT c.kind,coalesce(c.base_url,d.address) AS address,u.currency,sum(u.cost) AS cost,
           sum(u.input_tokens) AS inputs,sum(u.output_tokens) AS outputs,
           bool_or(u.cost IS NULL) AS unpriced,bool_or(u.cost>0) AS has_positive_cost
    FROM runs root JOIN usage_records u ON u.space_id=root.space_id AND u.root_run_id=root.id
    LEFT JOIN model_connections c ON c.id=u.model_connection_id
    LEFT JOIN decision_connections d ON u.model_connection_id IS NULL AND d.model=u.model
    WHERE root.principal_user_id=$1 AND root.trigger='initiative' AND u.created_at>=$2
    GROUP BY c.id,c.kind,c.base_url,d.address,u.currency) used ON true
WHERE s.id=sys.current_space()
"""


@dataclass(frozen=True, slots=True)
class DailyLimit:
    """Both empty when the person has no limit."""

    cost: Decimal | None
    tokens: int | None


@dataclass(frozen=True, slots=True)
class Day:
    limit: DailyLimit
    cost: Decimal
    currency: str
    cost_by_currency: dict[str, Decimal] | None
    input_tokens: int
    output_tokens: int
    unpriced: bool
    """A call that costs money had no price, so the day's cost is not known."""
    free: bool
    """A call without a price went through a plan or to a private address, and counts as nothing."""
    ends_at: datetime

    @property
    def stop_reason(self) -> BudgetStop | None:
        cost, tokens = self.limit.cost, self.limit.tokens
        if tokens is not None and self.input_tokens + self.output_tokens >= tokens:
            return "limit"
        if cost is None:
            return None
        if self.unpriced:
            return "limit"
        if self.cost_by_currency is not None:
            return "currency_mismatch"
        return "limit" if self.cost >= cost else None


def most(policy: Policy, space: str | None = None) -> Decimal | None:
    """The highest daily cost a person may choose here, or None."""
    return _amount(
        _lower(policy.values["MaxInitiativeDailyCostCents"], json.loads(space) if space else None)
    )


def limit_of(policy: Policy, stored: object, highest: Decimal | None) -> DailyLimit:
    """The person's choice, or the server's default when they made none. A saved "No limit" holds two
    empty amounts, so the default never takes its place."""
    chosen = stored if isinstance(stored, dict) else {}
    if not chosen:
        cost, tokens = _amount(policy.limit("InitiativeDailyCostCents")), None
    else:
        cost, tokens = chosen.get("cost"), chosen.get("tokens")
        cost = None if cost is None else Decimal(str(cost))
    if highest is not None:
        cost = highest if cost is None else min(cost, highest)
    return DailyLimit(cost, tokens)


async def today(
    db: Connection, policy: Policy, user: object, stored: str | None, zone: ZoneInfo, now: datetime
) -> Day:
    """What was used since midnight where the person is, and the limit it is held against."""
    start = datetime.combine(now.astimezone(zone).date(), time.min, zone).astimezone(UTC)
    rows = await db.fetch(_TODAY, user, start)
    inputs = outputs = 0
    unpriced = free = False
    costs: dict[str, Decimal] = {}
    positive_currencies: set[str] = set()
    for row in rows:
        if row["currency"] is None:
            continue
        inputs += int(row["inputs"])
        outputs += int(row["outputs"])
        if row["cost"] is not None:
            currency = row["currency"].upper()
            costs[currency] = costs.get(currency, Decimal(0)) + row["cost"]
            if row["has_positive_cost"]:
                positive_currencies.add(currency)
        if row["unpriced"]:
            nothing = costs_nothing(row["kind"], row["address"])
            free, unpriced = free or nothing, unpriced or not nothing
    # Keep the legacy pair a single subtotal. Prefer USD on mixed days when it was charged.
    mixed = len(positive_currencies) > 1
    breakdown = {code: costs[code] for code in sorted(positive_currencies)} if mixed else None
    if positive_currencies:
        currency = "USD" if "USD" in positive_currencies else min(positive_currencies)
    else:
        currency = next(iter(costs)) if len(costs) == 1 else "USD"
    space = rows[0]["space_most"] if rows else None
    return Day(
        limit_of(policy, json.loads(stored or "{}", parse_float=Decimal), most(policy, space)),
        costs.get(currency, Decimal(0)),
        currency,
        breakdown,
        inputs,
        outputs,
        unpriced,
        free,
        words.next_midnight(zone, now),
    )


def _amount(cents: int) -> Decimal | None:
    return None if cents == UNLIMITED else Decimal(cents) / 100
