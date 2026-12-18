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
from drover.decisions.client import Client, DecisionAnswer
from drover.decisions.judge import judgments
from drover.decisions.service import Decisions
from drover.policy import DEFAULT
from drover.rules.runtime import RuleSet
from drover.rules.types import Rule, RuleCondition, RuleSubject
from drover.worker.ledger import Claim


async def test_concurrent_run_checks_share_a_durable_budget(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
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
        """UPDATE tool_calls SET status='completed',finished_at=now(),result='{"ok":true}'
                            WHERE id=$1""",
        seed.call,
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
