"""Child runs share a fenced event stream and persist across process loss."""

from collections.abc import AsyncIterator
from uuid import uuid4

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from test_bots_postgres import FixedAuthentication
from test_mcp_postgres import _seed_execution

from drover.accounts.credentials import Identity
from drover.agents import ApprovalRequested, ToolCallRequest
from drover.agents.events import AgentEvent, RunFinished, TextDelta, UsageRecorded
from drover.agents.governance import ChildWaiting
from drover.catalog import seed_tools
from drover.data import DatabasePool
from drover.vault import Vault
from drover.worker.commands import command_routes
from drover.worker.execute import Runner
from drover.worker.ledger import Claim, LeaseLost, claim_next
from drover.worker.tools import Governor


@pytest.mark.parametrize(("interrupt", "approval"), [(False, False), (True, False), (False, True)])
async def test_child_run(
    database: asyncpg.Connection, app_pool: DatabasePool, interrupt: bool, approval: bool
) -> None:
    seed = await _seed_execution(database, Vault([b"x" * 32]))
    parent = Claim(
        seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user
    )
    child = uuid4()
    async with parent.begin(app_pool) as work:
        await seed_tools(work, seed.space)
        await work.connection.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
            SELECT space_id,$1,id,'allow','current' FROM tools WHERE name IN ('delegate','message_bot')""",
            seed.bot,
        )
        await work.connection.execute(
            """INSERT INTO bots(id,parent_bot_id,space_id,name,handle,description_for_bots,instructions,
            model_connection_id,model,sandbox_policy,status,depth,created_by_user_id,accepts_bot_requests)
            SELECT $1,id,space_id,'Child','child','','',model_connection_id,model,'none','active',1,created_by_user_id,true FROM bots WHERE id=$2""",
            child,
            seed.bot,
        )
        await work.connection.execute(
            "INSERT INTO bot_ancestors VALUES ($1,$2,$2,0),($1,$3,$2,1)",
            seed.space,
            child,
            seed.bot,
        )
        await work.connection.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
            SELECT space_id,bot,id,'ask','current' FROM tools CROSS JOIN unnest($1::uuid[]) AS bot WHERE name='time.now'""",
            [seed.bot, child],
        )
        await work.commit()
    invoked: list[Claim] = []

    async def scripted(c: Claim) -> AsyncIterator[AgentEvent]:
        invoked.append(c)
        assert c.bot == child and c.thread != parent.thread and c.user == parent.user
        assert (
            await database.fetchval(
                "SELECT parts->0->>'text' FROM messages WHERE thread_id=$1", c.thread
            )
            == "Find the answer"
        )
        if approval and len(invoked) == 1:
            yield ApprovalRequested("request-one", "clock", "time_now", "{}")
            yield RunFinished("waiting")
            return
        yield UsageRecorded(11, 7, 3, 0)
        yield TextDelta("Forty-two", None)
        yield RunFinished("completed")

    async def run_child(c: Claim) -> None:
        if interrupt:
            raise LeaseLost()
        await Runner(app_pool, scripted).run(c)

    governor = Governor(app_pool, parent, run_child=run_child)
    offered = {t.name: t for t in (await governor.prepare())[0]}
    request = ToolCallRequest(
        str(seed.run),
        "delegate-1",
        offered["delegate"].tool_id,
        "delegate",
        {"bot_id": str(child), "task": "Find the answer"},
        False,
    )
    if approval:
        with pytest.raises(ChildWaiting):
            await governor.invoke(request)
        await Runner(app_pool, scripted)._finish(parent, None, "waiting", "awaiting_approval")
        assert await claim_next(app_pool) is None
        call = await database.fetchval(
            "SELECT id FROM tool_calls WHERE approval_request_id='request-one'"
        )
        app = FastAPI()
        app.include_router(
            command_routes(FixedAuthentication(Identity(seed.user, uuid4(), "stamp")), app_pool)
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client:
            response = await client.post(
                f"/api/spaces/{seed.space}/tool-calls/{call}/decision", json={"approved": True}
            )
            assert response.status_code == 200 and response.json()["id"] == str(seed.run)
        reclaimed = await claim_next(app_pool)
        assert reclaimed and reclaimed.run == parent.run
        governor = Governor(app_pool, reclaimed, run_child=run_child)
        await governor.resume_children()
    elif interrupt:
        with pytest.raises(LeaseLost):
            await governor.invoke(request)
        interrupt = False
        await Governor(app_pool, parent, run_child=run_child).resume_children()
    else:
        outcome = await governor.invoke(request)
        assert outcome.result == "Forty-two", outcome
    assert len(invoked) == 1 + int(approval)
    assert (await governor.invoke(request)).is_error
    assert (
        await database.fetchval("SELECT count(*) FROM runs WHERE parent_run_id=$1", seed.run) == 1
    )
    assert (
        await database.fetchval(
            "SELECT subtree_usage->>'input_tokens' FROM runs WHERE id=$1", seed.run
        )
        == "11"
    )
    assert (
        await database.fetchval(
            "SELECT subtree_usage->>'cached_tokens' FROM runs WHERE id=$1", invoked[0].run
        )
        == "3"
    )
    events = await database.fetch(
        "SELECT * FROM run_events WHERE root_run_id=$1 ORDER BY seq", seed.run
    )
    assert [r["seq"] for r in events] == list(range(1, len(events) + 1))
    assert "delegation.completed" in [r["type"] for r in events]
    assert any(r["run_id"] == invoked[0].run and r["type"] == "message.completed" for r in events)
    assert (
        await database.fetchval(
            "SELECT result#>>'{}' FROM tool_calls WHERE model_call_id='delegate-1'"
        )
        == "Forty-two"
    )
