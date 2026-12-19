import json
from decimal import Decimal
from uuid import uuid4

from drover.agents.events import UsageRecorded
from drover.limits import Limits, Selection
from drover.policy import DEFAULT


def test_ceilings_compose_in_one_direction() -> None:
    settings = {
        "max_steps_per_run": 8,
        "max_runs_per_delegation_tree": 4,
        "bot_defaults": {"limits_changeable": False, "max_steps": 5, "max_tokens": 250},
    }
    limits = Limits.resolve(DEFAULT, json.dumps(settings), '{"max_steps":75,"max_tokens":200}')
    assert (limits.steps, limits.tokens, limits.delegations) == (5, 200, 3)


def test_cache_cost_is_clamped_and_zero_distinct_from_unknown() -> None:
    prices = Selection.create(
        uuid4(),
        "selected",
        {"inputPerMillion": 2, "outputPerMillion": 10, "cachedInputPerMillion": 0},
    )
    assert prices.cost(UsageRecorded(5, 3, 20, 0)) == Decimal("0.00003")
    assert prices.cost(UsageRecorded(5, 0, 5, 0)) == 0
    unknown = Selection.create(uuid4(), "unknown", {"inputPerMillion": 1})
    assert unknown.cost(UsageRecorded(1, 1, 0, 0)) is None
    assert unknown.cost(UsageRecorded(1, 0, 0, 0)) == Decimal("0.000001")
