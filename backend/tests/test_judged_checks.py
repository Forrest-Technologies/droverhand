from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from test_connectors_postgres import _seed

from drover.data import DatabasePool
from drover.decisions.client import Client, DecisionAnswer, Failure
from drover.decisions.judge import judgments
from drover.decisions.service import Decisions
from drover.limits import Limits
from drover.policy import DEFAULT, Policy
from drover.rules.runtime import RuleSet
from drover.rules.types import Rule, RuleCondition, RuleSubject
from drover.worker.ledger import Claim


@pytest.mark.parametrize("cleared", [False, True])
async def test_concurrent_run_checks_share_a_durable_budget(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    cleared: bool,
) -> None:
    """ToolCallRepository.ListLatestFinishedCalls: every finished call of the run is evidence,
    a call a rule check cleared (ToolCall.ClearedAt) as any other."""
    seed = await _seed(database)
    await database.execute(
        """INSERT INTO decision_connections (id,space_id,kind,model,status,input_price_per_million)
           VALUES($1,$2,'typesafe','test','ready',2)""",
        uuid4(),
        seed.space,
    )
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,lease_owner='worker-1',
             lease_expires_at=now()+interval '45 seconds',attempt=1 WHERE id=$1""",
        seed.run,
    )
    await database.execute(
        """UPDATE bots SET run_limits='{"max_judged_checks":1}' WHERE id=$1""", seed.bot
    )
    claim = Claim(
        seed.run, seed.space, seed.owner, "worker-1", 1, seed.thread, seed.bot, seed.owner
    )
    service = Decisions(app_pool, DEFAULT, None, seed.space, seed.owner, claim=claim)
    rule = Rule(
        uuid4(),
        seed.space,
        seed.bot,
        "bot",
        False,
        "private",
        True,
        1,
        "before_reply",
        "block",
        (RuleCondition(kind="judged", statement="private rule"),),
    )
    rules = RuleSet((rule,), DEFAULT)
    subject = RuleSubject("before_reply", text="private reply")
    await database.executemany(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts,withheld)
           VALUES($1,$2,$3,$4,$5,'user',$6,$7::jsonb,$8)""",
        [
            (
                uuid4(),
                seed.space,
                seed.owner,
                seed.thread,
                index,
                user,
                json.dumps([{"type": "text", "text": message}]),
                hidden,
            )
            for index, (user, message, hidden) in enumerate(
                (
                    (seed.owner, "my instruction", False),
                    (seed.other, "other instruction", False),
                    (seed.owner, "withheld instruction", True),
                ),
                1,
            )
        ],
    )
    await database.execute(
        """UPDATE tool_calls SET status='completed',finished_at=now(),result='{"ok":true}',
             cleared_at=CASE WHEN $2 THEN now() END WHERE id=$1""",
        seed.call,
        cleared,
    )
    calls = 0

    async def ask(*args: object, **kwargs: object) -> DecisionAnswer:
        nonlocal calls
        calls += 1
        assert args[1] == {
            "action": "private reply",
            "person": "my instruction",
            "evidence": 'computer.handover: {"ok": true}',
        }
        return DecisionAnswer(
            {"q1": {"type": "noul", "noul": 0.9}, "q2": {"type": "noul", "noul": 0.1}}, 1000
        )

    monkeypatch.setattr(Client, "ask_metered", ask)
    results = await asyncio.gather(
        judgments(service, rules, subject), judgments(service, rules, subject)
    )
    assert calls == 1
    assert {} in results and {rule.id: 0.9} in results
    events = await database.fetch(
        "SELECT data FROM run_events WHERE run_id=$1 AND type='rule.checked'", seed.run
    )
    assert sorted(json.loads(row["data"])["outcome"] for row in events) == ["applies", "unsure"]
    assert "private" not in str(events)
    usage = json.loads(await database.fetchval("SELECT usage FROM runs WHERE id=$1", seed.run))
    assert usage["judged_checks"] == 1 and usage["input_tokens"] == 1000 and usage["cost"] == 0.002
    assert await database.fetchval(
        "SELECT cost FROM usage_records WHERE run_id=$1 AND model_connection_id IS NULL", seed.run
    ) == Decimal("0.002")
    await database.execute("DELETE FROM decision_connections WHERE space_id=$1", seed.space)
    assert await judgments(service, rules, subject) == {}
    assert calls == 1


async def test_pilot_bills_without_spending_rule_checks_or_steps(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed(database)
    await database.execute(
        """INSERT INTO decision_connections (id,space_id,kind,model,status,input_price_per_million)
           VALUES($1,$2,'typesafe','pilot','ready',5)""",
        uuid4(),
        seed.space,
    )
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,lease_owner='worker-1',
             lease_expires_at=now()+interval '45 seconds',attempt=1 WHERE id=$1""",
        seed.run,
    )
    await database.execute(
        """UPDATE bots SET run_limits='{"max_judged_checks":0,"max_tokens":2000}' WHERE id=$1""",
        seed.bot,
    )
    claim = Claim(
        seed.run, seed.space, seed.owner, "worker-1", 1, seed.thread, seed.bot, seed.owner
    )
    service = Decisions(app_pool, DEFAULT, None, seed.space, seed.owner, claim=claim)
    snapshot = await service.snapshot()
    assert snapshot
    calls = 0

    async def ask(*args: object, **kwargs: object) -> DecisionAnswer:
        nonlocal calls
        calls += 1
        assert kwargs["picture"] == b"private"
        # Seventy questions take two requests, and one of them did not say what it used.
        return DecisionAnswer({"q1": "answer"}, 2000, 1)

    monkeypatch.setattr(Client, "ask_metered", ask)

    async def infer() -> dict[str, object]:
        return await service.ask_pilot(
            {"screen": "private"}, [{"type": "noul"}] * 70, snapshot=snapshot, picture=b"private"
        )

    # Its two requests need room for both before either is sent.
    await database.execute(
        """UPDATE runs SET usage=jsonb_build_object('unmetered_decisions',$2::int) WHERE id=$1""",
        seed.run,
        Limits.resolve(DEFAULT, "{}").unmetered - 1,
    )
    with pytest.raises(Failure):
        await infer()
    assert calls == 0
    await database.execute("UPDATE runs SET usage='{}' WHERE id=$1", seed.run)
    assert await infer() == {"q1": "answer"}
    with pytest.raises(Failure):
        await infer()
    assert calls == 1
    usage = json.loads(await database.fetchval("SELECT usage FROM runs WHERE id=$1", seed.run))
    assert usage["input_tokens"] == 2000 and usage["cost"] == 0.01
    assert usage["unmetered_decisions"] == 1
    assert not usage.get("judged_checks") and not usage.get("model_calls")
    assert await database.fetchval(
        "SELECT cost FROM usage_records WHERE run_id=$1 AND model_connection_id IS NULL", seed.run
    ) == Decimal("0.01")
    event = json.loads(
        await database.fetchval(
            "SELECT data FROM run_events WHERE run_id=$1 AND type='usage.recorded'", seed.run
        )
    )
    assert event == {
        "step": 0,
        "input": 2000,
        "output": 0,
        "cached": 0,
        "cost": 0.01,
        "currency": "USD",
    }
    await database.execute("""UPDATE bots SET run_limits='{}' WHERE id=$1""", seed.bot)
    await database.execute(
        "UPDATE decision_connections SET model='changed' WHERE space_id=$1", seed.space
    )
    with pytest.raises(Failure):
        await infer()
    assert calls == 1
    await service.close()


@pytest.mark.parametrize("pilot", [False, True], ids=["judged", "pilot"])
@pytest.mark.parametrize(
    ("currency", "cap", "refused"),
    [("EUR", "100", True), ("usd", "100", False), ("USD", "95", True), ("EUR", "No limit", False)],
    ids=["mixed", "case", "at-cap", "unlimited"],
)
async def test_judged_and_pilot_reservations_check_tree_currency(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    pilot: bool,
    currency: str,
    cap: str,
    refused: bool,
) -> None:
    seed = await _seed(database)
    await database.execute(
        """INSERT INTO decision_connections (id,space_id,kind,model,status)
           VALUES($1,$2,'typesafe','test','ready')""",
        uuid4(),
        seed.space,
    )
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,lease_owner='worker-1',
             lease_expires_at=now()+interval '45 seconds',attempt=1,usage='{"cost":0.95}'
           WHERE id=$1""",
        seed.run,
    )
    await database.executemany(
        """INSERT INTO usage_records
           (id,space_id,run_id,root_run_id,bot_id,model,input_tokens,output_tokens,
            cached_tokens,cost,currency,principal_user_id)
           VALUES($1,$2,$3,$3,$4,'fixture',1,0,0,$5,$6,$7)""",
        [
            (uuid4(), seed.space, seed.run, seed.bot, cost, unit, seed.owner)
            for cost, unit in [
                (Decimal("0.45"), "USD"),
                (Decimal("0.50"), currency),
                (Decimal(0), "CAD"),
                (None, "JPY"),
            ]
        ],
    )
    claim = Claim(
        seed.run, seed.space, seed.owner, "worker-1", 1, seed.thread, seed.bot, seed.owner
    )
    policy = Policy.resolve(overrides={"MaxDelegationTreeCostCents": cap})
    service = Decisions(app_pool, policy, None, seed.space, seed.owner, claim=claim)
    calls = 0

    async def ask(*args: object, **kwargs: object) -> DecisionAnswer:
        nonlocal calls
        calls += 1
        return DecisionAnswer(
            {"q1": {"type": "noul", "noul": 0.9}, "q2": {"type": "noul", "noul": 0.1}}, 1, 1
        )

    monkeypatch.setattr(Client, "ask_metered", ask)
    if pilot:
        snapshot = await service.snapshot()
        assert snapshot
        answer = service.ask_pilot({}, [{"type": "noul"}], snapshot=snapshot, picture=None)
        if refused:
            with pytest.raises(Failure, match="pilot inference unavailable"):
                await answer
        else:
            assert await answer
    else:
        rule = Rule(
            uuid4(),
            seed.space,
            seed.bot,
            "bot",
            False,
            "private",
            True,
            1,
            "before_reply",
            "block",
            (RuleCondition(kind="judged", statement="private rule"),),
        )
        result = await judgments(
            service, RuleSet((rule,), policy), RuleSubject("before_reply", text="reply")
        )
        assert result == ({} if refused else {rule.id: 0.9})
    await service.close()
    assert calls == (0 if refused else 1)
    usage = json.loads(await database.fetchval("SELECT usage FROM runs WHERE id=$1", seed.run))
    if refused:
        assert usage == {"cost": 0.95}
    else:
        assert usage.get("judged_checks", 0) == (0 if pilot else 1)
        assert usage["input_tokens"] == 1
