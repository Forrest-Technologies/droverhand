"""Child creation checks recorded model currencies before comparing a tree's cost."""

import json

import asyncpg
import pytest
from test_bot_mentions import ANSWER, _World

from drover.agents import ToolCallRequest
from drover.agents.events import UsageRecorded
from drover.data import DatabasePool
from drover.limits import Selection
from drover.policy import DEFAULT, Policy
from drover.worker.execute import Runner
from drover.worker.mentions import Mentions, refusal_text
from drover.worker.tools import Governor

_REFUSAL = (
    "This chain of tasks used models priced in more than one currency, "
    "so its cost cannot be checked against the limit."
)


@pytest.mark.parametrize("path", ["delegate", "mention"])
@pytest.mark.parametrize(
    ("other_currency", "capped", "refused"),
    [("USD", True, True), ("eur", True, False), ("EUR", True, False), ("USD", False, False)],
    ids=["mixed", "case", "single", "unlimited"],
)
async def test_child_creation_checks_the_tree_currency(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    path: str,
    other_currency: str,
    capped: bool,
    refused: bool,
) -> None:
    world = _World(database, app_pool)
    await world.create("Researcher")
    claim = world.claim
    target = world.bots["Researcher"]
    async with claim.begin(app_pool) as work:
        db = work.connection
        run = await claim.lock(work)
        if capped:
            await db.execute(
                """UPDATE spaces SET settings=settings||'{"max_delegation_tree_cost_cents":100}'
                   WHERE id=$1""",
                claim.space,
            )
        if path == "delegate":
            await db.execute(
                """UPDATE bots SET parent_bot_id=$2,depth=1,accepts_bot_requests=true
                   WHERE id=$1""",
                target,
                claim.bot,
            )
            await db.execute(
                "INSERT INTO bot_ancestors VALUES ($1,$2,$3,1)", claim.space, claim.bot, target
            )
            await db.execute(
                """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
                   SELECT space_id,$1,id,'allow','current' FROM tools WHERE name='delegate'""",
                claim.bot,
            )
        connection = await db.fetchval(
            "SELECT model_connection_id FROM bots WHERE id=$1", claim.bot
        )
        # Both priced calls belong to the same run. The combined scalar would be below the cap.
        # The two calls with no recorded price carry currency labels too.
        for number, (currency, rate) in enumerate(
            [
                ("EUR", "450000"),
                (other_currency, "500000"),
                ("JPY", None),
                ("GBP", None),
                ("CAD", "0"),
            ],
            start=1,
        ):
            selected = Selection.create(
                connection, f"fixture-{number}", {"currency": currency, "inputPerMillion": rate}
            )
            await Runner.record_model_usage(
                work, claim, run, selected, UsageRecorded(1, 0, 0, 0), number
            )
        await work.commit()
    assert await database.fetchval(
        "SELECT (usage->>'cost')::numeric = 0.95 FROM runs WHERE id=$1", claim.run
    )

    policy = (
        DEFAULT if capped else Policy.resolve(overrides={"MaxDelegationTreeCostCents": "No limit"})
    )
    if path == "delegate":
        governor = Governor(app_pool, claim, policy, run_child=world.runner())
        offered = {tool.name: tool for tool in (await governor.prepare())[0]}
        outcome = await governor.invoke(
            ToolCallRequest(
                str(claim.run),
                "delegate-cost",
                offered["delegate"].tool_id,
                "delegate",
                {"bot_id": str(target), "task": "Find the answer"},
                False,
            )
        )
        assert outcome.is_error == refused
        assert outcome.result == (
            {"error": _REFUSAL, "reason": "budget_exceeded", "detail": "cost"}
            if refused
            else ANSWER
        )
    else:
        await world.say({"type": "text", "text": "Ask "}, world.mention("Researcher"), run=True)
        await Mentions(app_pool, claim, policy, world.runner()).run()
        (call,) = await world.calls()
        assert call["is_error"] == refused
        assert call["status"] == ("failed" if refused else "completed")
        assert (call["child_run_id"] is None) == refused
        result = json.loads(call["result"])
        if refused:
            assert result == refusal_text("Researcher", f"budget_exceeded: {_REFUSAL}")
        else:
            assert ANSWER in result

    children = 0 if refused else 1
    assert len(world.children) == children
    assert (
        await database.fetchval("SELECT count(*) FROM runs WHERE parent_run_id=$1", claim.run)
        == children
    )
    events = await world.events()
    assert sum(e["type"] == "delegation.started" for e in events) == children
