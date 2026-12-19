from __future__ import annotations

from dataclasses import replace
from uuid import uuid4

from drover.worker.ledger import Claim
from drover.worker.runtime import screens


def _claim() -> Claim:
    return Claim(uuid4(), uuid4(), uuid4(), "worker", 1, uuid4(), uuid4(), uuid4())


def test_a_run_is_screened_for_a_rule_suggestion_on_its_first_execution_only() -> None:
    first = _claim()
    assert screens(first)
    # Taken up again after a step: .NET screened it once, at queue time.
    assert not screens(replace(first, placed=()))
    assert not screens(replace(first, placed=(uuid4(),)))
