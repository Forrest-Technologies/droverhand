"""Child runs share a fenced event stream and persist across process loss."""

import asyncio
import json
from collections.abc import AsyncIterator
from uuid import uuid4

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from fixed_authentication import FixedAuthentication
from stored_replies import stores_replies
from test_mcp_postgres import _seed_execution

from drover.accounts.credentials import Identity
from drover.agents import ApprovalRequested, ToolCallRequest
from drover.agents.events import AgentEvent, RunFinished, TextDelta, UsageRecorded
from drover.agents.governance import ChildWaiting
from drover.catalog import seed_tools
from drover.data import DatabasePool
from drover.threads.service import Threads
from drover.vault import Vault
from drover.worker.commands import command_routes
from drover.worker.execute import Runner
from drover.worker.ledger import Claim, LeaseLost, claim_next
from drover.worker.tools import Governor


@pytest.mark.parametrize(
    ("interrupt", "approval", "tainted"),
    [(False, False, False), (True, False, False), (False, True, False), (False, False, True)],
)
async def test_child_run(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    interrupt: bool,
    approval: bool,
    tainted: bool,
) -> None:
    seed = await _seed_execution(database, Vault([b"x" * 32]))
    await database.execute("UPDATE runs SET tainted=$2 WHERE id=$1", seed.run, tainted)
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
        assert not await database.fetchval(
            "SELECT requires_call_approval FROM runs WHERE id=$1", c.run
        )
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
        await Runner(app_pool, stores_replies(scripted)).run(c)

    governor = Governor(app_pool, parent, run_child=run_child)
    offered = {t.name: t for t in (await governor.prepare())[0]}
    assert not offered["delegate"].requires_approval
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
        await Runner(app_pool, stores_replies(scripted))._finish(
            parent, None, "waiting", "awaiting_approval"
        )
        assert await claim_next(app_pool) is None
        call = await database.fetchval(
            "SELECT id FROM tool_calls WHERE approval_request_id='request-one'"
        )
        app = FastAPI()
        app.include_router(
            command_routes(
                FixedAuthentication(Identity(seed.user, uuid4(), "stamp"), app_pool), app_pool
            )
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


async def test_a_delegation_redacts_the_parents_key_from_the_task_title_and_summary(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    """RunExecutor.Delegation: the child's task and title pass parent.Redactor, and
    RunGovernor.CompleteChildRun shows session.Preview of the result: redacted, then cut."""
    seed = await _seed_execution(database, Vault([b"x" * 32]))
    parent = Claim(
        seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user
    )
    child = uuid4()
    async with parent.begin(app_pool) as work:
        await seed_tools(work, seed.space)
        await work.connection.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
            SELECT space_id,$1,id,'allow','current' FROM tools WHERE name='delegate'""",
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
        await work.commit()
    key = "parent-key-" + uuid4().hex

    async def scripted(c: Claim) -> AsyncIterator[AgentEvent]:
        yield TextDelta(f"It was {key}. " + "y" * 600, None)
        yield RunFinished("completed")

    async def run_child(c: Claim) -> None:
        await Runner(app_pool, stores_replies(scripted)).run(c)

    governor = Governor(app_pool, parent, run_child=run_child)
    governor.secrets = (key,)
    offered = {t.name: t for t in (await governor.prepare())[0]}
    task = f"  Look up {key} " + "x" * 100
    outcome = await governor.invoke(
        ToolCallRequest(
            str(seed.run),
            "delegate-1",
            offered["delegate"].tool_id,
            "delegate",
            {"bot_id": str(child), "task": task},
            False,
        )
    )

    redacted = f"  Look up [redacted] {'x' * 100}"
    row = await database.fetchrow(
        """SELECT t.title,m.parts->0->>'text' AS text FROM runs r JOIN threads t ON t.id=r.thread_id
           JOIN messages m ON m.thread_id=t.id AND m.role='user' WHERE r.parent_run_id=$1""",
        seed.run,
    )
    assert row is not None
    # ThreadService.Shorten: trimmed and up to 500 characters, not cut at 80.
    assert row["title"] == redacted.strip()
    assert row["text"] == redacted
    summary = json.loads(
        await database.fetchval(
            "SELECT data FROM run_events WHERE run_id=$1 AND type='delegation.completed'",
            seed.run,
        )
    )["summary"]
    assert summary == f"It was [redacted]. {'y' * 600}"[:500]
    assert outcome.result == f"It was [redacted]. {'y' * 600}"
    # RunSession.Preview for tool.completed too: a string as it is, not JSON-quoted.
    shown = json.loads(
        await database.fetchval(
            "SELECT data FROM run_events WHERE run_id=$1 AND type='tool.completed'", seed.run
        )
    )["preview"]
    assert shown == summary
    page = await Threads(app_pool, seed.space, seed.user).page(
        seed.thread, before=None, from_id=None, around=None, limit=50, exchanges=True
    )
    entries = page["exchanges"]
    assert isinstance(entries, list)
    assert [e["text"] for e in entries] == [redacted.strip(), outcome.result]
    assert key not in str(entries)


@pytest.mark.parametrize("running", [False, True])
async def test_cancelling_one_branch_spares_root_and_sibling_then_root_ends_tree(
    database: asyncpg.Connection, app_pool: DatabasePool, running: bool
) -> None:
    from test_connectors_postgres import _seed

    seed = await _seed(database)
    if running:
        await database.execute("UPDATE runs SET status='queued' WHERE id=$1", seed.run)
        claimed = await claim_next(app_pool)
        assert claimed and claimed.run == seed.run
    child, sibling, grandchild = uuid4(), uuid4(), uuid4()
    for identifier, parent, depth in (
        (child, seed.run, 1),
        (sibling, seed.run, 1),
        (grandchild, child, 2),
    ):
        thread = uuid4()
        await database.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,last_activity_at)
               VALUES($1,$2,$3,$4,$3,'delegation',now())""",
            thread,
            seed.space,
            seed.owner,
            seed.bot,
        )
        await database.execute(
            """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,parent_run_id,
               root_run_id,depth,status,tainted,attempt,last_event_seq,usage)
               VALUES($1,$2,$3,$4,$5,'delegation',$6,$7,$8,'waiting',false,1,0,'{"input_tokens":3}')""",
            identifier,
            seed.space,
            thread,
            seed.bot,
            seed.owner,
            parent,
            seed.run,
            depth,
        )
    app = FastAPI()
    app.include_router(
        command_routes(
            FixedAuthentication(Identity(seed.owner, uuid4(), "owner"), app_pool), app_pool
        )
    )
    root = f"/api/spaces/{seed.space}/runs"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        assert (await client.post(f"{root}/{child}/cancel")).status_code == 200
        requested = await database.fetch(
            "SELECT id FROM runs WHERE cancel_requested_at IS NOT NULL"
        )
        assert {row["id"] for row in requested} == {child, grandchild}
        results = await asyncio.gather(
            *(client.post(f"{root}/{seed.run}/cancel") for _ in range(2))
        )
        assert all(result.json()["lastEventSeq"] == (0 if running else 4) for result in results)
        if running:

            async def unused(_: Claim) -> AsyncIterator[AgentEvent]:
                yield RunFinished("completed")

            assert claimed is not None
            async with asyncio.timeout(10):
                _, child_response, root_response = await asyncio.gather(
                    Runner(app_pool, unused)._finish(claimed, None, "completed", None),
                    client.post(f"{root}/{grandchild}/cancel"),
                    client.post(f"{root}/{seed.run}/cancel"),
                )
            assert child_response.status_code == root_response.status_code == 200
    assert await database.fetchval("SELECT count(*) FROM runs WHERE status='cancelled'") == 4
    assert (
        await database.fetchval("SELECT status FROM tool_calls WHERE id=$1", seed.call) == "denied"
    )
    assert (
        await database.fetchval(
            "SELECT subtree_usage->>'input_tokens' FROM runs WHERE id=$1", seed.run
        )
        == "9"
    )
    events = await database.fetch(
        "SELECT seq,run_id,data->>'reason' reason FROM run_events ORDER BY seq"
    )
    assert [event["seq"] for event in events] == [1, 2, 3, 4]
    assert {event["run_id"] for event in events} == {seed.run, child, grandchild, sibling}
    assert [event["reason"] for event in events] == ["cancelled_by_user"] + [
        "cancelled_by_parent"
    ] * 3


@pytest.mark.parametrize("name", ["computer.ask_secret", "computer_ask_secret"])
async def test_declining_secret_never_records_reason_or_approves_typing(
    database: asyncpg.Connection, app_pool: DatabasePool, name: str
) -> None:
    from test_connectors_postgres import _seed

    from drover.http import Problem, problem_reply
    from drover.runs.signals import Notifications

    seed = await _seed(database)
    await database.execute("UPDATE tool_calls SET tool_name=$1 WHERE id=$2", name, seed.call)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        command_routes(
            FixedAuthentication(Identity(seed.owner, uuid4(), "owner"), app_pool), app_pool
        )
    )
    path = f"/api/spaces/{seed.space}/tool-calls/{seed.call}/decision"
    async with (
        Notifications(app_pool).user(seed.space, seed.owner) as signals,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client,
    ):
        assert (await client.post(path, json={"approved": True})).status_code == 409
        decision = await client.post(path, json={"approved": False, "reason": "never persist this"})
        assert decision.status_code == 200
        assert decision.json()["statusReason"] == "awaiting_approval"
        signal = await asyncio.wait_for(signals.get(), 3)
        assert (signal.kind, signal.threadId, signal.runId) == (
            "thread.changed",
            seed.thread,
            seed.run,
        )
        assert (await client.post(path, json={"approved": False})).status_code == 409
    assert await database.fetchval(
        """SELECT status='denied' AND NOT is_error AND finished_at IS NOT NULL
           AND result='{"typed":false,"note":"The person cancelled."}'::jsonb
           FROM tool_calls WHERE id=$1""",
        seed.call,
    )
    assert (
        await database.fetchval(
            """SELECT count(*) FROM audit_log WHERE action='sandbox.secret_input' AND actor_id=$1
           AND target_id=$2 AND data=jsonb_build_object('tool_call_id',$3::uuid,'outcome','cancelled')""",
            seed.owner,
            seed.bot,
            seed.call,
        )
        == 1
    )
    assert await database.fetchval("SELECT array_agg(type) FROM run_events") == ["tool.denied"]
