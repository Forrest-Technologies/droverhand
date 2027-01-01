"""Run limits shared by the bot editor and live model-call checks."""

import json
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Any
from uuid import UUID

from drover.agents.events import UsageRecorded
from drover.policy import UNLIMITED, Policy


def _lower(*values: object) -> int:
    candidates = [UNLIMITED]
    for value in values:
        if value is None or value == "No limit":
            continue
        if isinstance(value, bool) or not isinstance(value, (str, int)) or int(value) < 0:
            raise ValueError("Invalid run ceiling")
        candidates.append(int(value))
    return min(candidates)


@dataclass(frozen=True, slots=True)
class Limits:
    steps: int
    tokens: int
    delegations: int
    unmetered: int
    cents: int
    judged: int = UNLIMITED

    @staticmethod
    def unmetered_used(usage: dict[str, Any]) -> int:
        calls = int(usage.get("model_calls", 0))
        unknown = int(usage.get("unmetered_decisions", 0))
        return max(0, calls - int(usage.get("metered_calls", 0))) + unknown

    def unmetered_exhausted(self, usage: dict[str, Any]) -> bool:
        return bool(usage.get("model_calls") or usage.get("unmetered_decisions")) and (
            self.unmetered_used(usage) >= self.unmetered
        )

    @classmethod
    def resolve(cls, policy: Policy, space: str, bot: str = "{}") -> "Limits":
        settings = json.loads(space)
        limits = json.loads(bot)
        defaults = settings.get("bot_defaults") or {}
        if defaults.get("limits_changeable", True):
            defaults = {}

        def ceiling(key: str, stored: str) -> int:
            return _lower(policy.values[key], settings.get(stored))

        runs = ceiling("MaxRunsPerDelegationTree", "max_runs_per_delegation_tree")
        return cls(
            _lower(
                ceiling("MaxStepsPerRun", "max_steps_per_run"),
                defaults.get("max_steps"),
                limits.get("max_steps"),
            ),
            _lower(
                ceiling("MaxTokensPerRun", "max_tokens_per_run"),
                defaults.get("max_tokens"),
                limits.get("max_tokens"),
            ),
            _lower(
                UNLIMITED if runs == UNLIMITED else max(0, runs - 1),
                defaults.get("max_delegations"),
                limits.get("max_delegations"),
            ),
            ceiling("MaxUnmeteredModelCallsPerRun", "max_unmetered_model_calls_per_run"),
            ceiling("MaxDelegationTreeCostCents", "max_delegation_tree_cost_cents"),
            _lower(
                ceiling("MaxJudgedChecksPerRun", "max_judged_checks_per_run"),
                limits.get("max_judged_checks"),
            ),
        )


@dataclass(frozen=True, slots=True)
class TokenRates:
    input_price: Decimal | None
    output_price: Decimal | None
    cached_price: Decimal | None

    @classmethod
    def read(cls, price: dict[str, Any]) -> "TokenRates":
        def rate(key: str) -> Decimal | None:
            value = price.get(key)
            if value is None:
                return None
            amount = Decimal(str(value))
            if not amount.is_finite() or amount < 0:
                raise ValueError("Invalid model price")
            return amount

        return cls(rate("inputPerMillion"), rate("outputPerMillion"), rate("cachedInputPerMillion"))

    def cost(self, event: UsageRecorded) -> Decimal | None:
        if min(event.input_tokens, event.output_tokens, event.cached_input_tokens) < 0:
            raise ValueError("Negative token usage")
        if (event.input_tokens and self.input_price is None) or (
            event.output_tokens and self.output_price is None
        ):
            return None
        if not (event.input_tokens or event.output_tokens):
            return None
        cached = min(event.input_tokens, event.cached_input_tokens)
        regular = self.input_price or Decimal(0)
        discounted = regular if self.cached_price is None else self.cached_price
        with localcontext() as context:
            context.prec = 50
            return (
                (event.input_tokens - cached) * regular
                + cached * discounted
                + event.output_tokens * (self.output_price or 0)
            ) / 1000000


@dataclass(frozen=True, slots=True)
class Selection:
    connection: UUID
    model: str
    currency: str
    base: TokenRates
    tiers: tuple[tuple[int, TokenRates], ...] = ()

    @classmethod
    def create(
        cls,
        connection: UUID,
        model: str,
        price: dict[str, Any],
        *,
        tiers: tuple[tuple[int, TokenRates], ...] = (),
    ) -> "Selection":
        return cls(connection, model, price.get("currency") or "USD", TokenRates.read(price), tiers)

    def rates_for(self, input_tokens: int) -> TokenRates:
        for threshold, rates in reversed(self.tiers):
            if input_tokens > threshold:
                return rates
        return self.base

    def cost(self, event: UsageRecorded) -> Decimal | None:
        return self.rates_for(event.input_tokens).cost(event)


class RunLimit(RuntimeError):
    """Inference was refused before a provider call."""
