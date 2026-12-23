"""A scoped approval is reusable only for the same audience, root, and device."""

import json
from uuid import uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fixed_authentication import FixedAuthentication
from test_connectors_postgres import _paired, _seed

from drover.accounts.credentials import Identity, Tickets
from drover.agents import ApprovalRequested, ToolCallRequest
from drover.catalog import builtins
from drover.connectors.broker import ConnectorBroker
from drover.connectors.consent import resolve
from drover.connectors.previews import ScreenPreviews
from drover.data import DatabasePool
from drover.http import Problem, problem_reply
from drover.policy import DEFAULT
from drover.rules import RuleBody, RuleCondition, RuleStore
from drover.worker.commands import command_routes
from drover.worker.ledger import Claim
from drover.worker.tools import Governor


@pytest.mark.parametrize(("name", "scope"), [("local.run", "folder"), ("local.look", "screen")])
@pytest.mark.parametrize("approved", [True, False])
async def test_consent_binds_one_computer_and_scope(
    database: asyncpg.Connection, app_pool: DatabasePool, name: str, scope: str, approved: bool
) -> None:
    seed = await _seed(database)
    paired, _ = await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
    definition = next(t for t in builtins() if t.name == name)
    await database.execute(
        "UPDATE tools SET name=$2,definition_hash=$3 WHERE id=$1",
        seed.tool,
        name,
        definition.definitionHash,
    )
    await database.execute("DELETE FROM tool_calls WHERE id=$1", seed.call)
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,attempt=1,lease_owner='worker',
        lease_expires_at=now()+interval '90 seconds' WHERE id=$1""",
        seed.run,
    )
    claim = Claim(seed.run, seed.space, seed.owner, "worker", 1, seed.thread, seed.bot, seed.owner)
    governor = Governor(app_pool, claim)
    tools, _ = await governor.prepare()
    tool = next(t for t in tools if t.name == name.replace(".", "_"))
    assert tool.requires_approval
    request = ToolCallRequest(str(seed.run), "call", str(seed.tool), tool.name, {}, False)
    first = await governor.decide(request)
    assert not first.reuse_consent and first.arguments == {"computer": "Mac mini"}
    await governor.wait(
        ApprovalRequested("approval", "call", tool.name, json.dumps(first.arguments))
    )
    event = json.loads(
        await database.fetchval("SELECT data FROM run_events WHERE type='tool.approval_requested'")
    )
    assert event["details"][-1]["name"] == "consent"
    assert "Mac mini" in event["details"][-1]["text"]
    assert len(event["details"]) == (2 if scope == "folder" else 1)
    await governor.wait(
        ApprovalRequested("second", "second", tool.name, json.dumps(first.arguments))
    )
    store = RuleStore(DEFAULT)
    async with claim.begin(app_pool) as work:
        rule_id = await store.save(
            work,
            bot_id=seed.bot,
            actor_user_id=seed.owner,
            body=RuleBody(
                name="Always ask",
                enabled=True,
                checkpoint="before_tool",
                effect="ask",
                conditions=[RuleCondition(kind="tool_is", tools=[name])],
            ),
        )
        await work.commit()
    independent = await governor.decide(
        ToolCallRequest(str(seed.run), "independent", str(seed.tool), tool.name, {}, False)
    )
    assert independent.rule and independent.rule.id == rule_id
    await governor.wait(
        ApprovalRequested(
            "independent",
            "independent",
            tool.name,
            json.dumps(independent.arguments),
            independent.rule,
        )
    )
    assert (
        await database.fetchval(
            """SELECT count(*) FROM run_events e JOIN tool_calls c ON e.data->>'toolCallId'=c.id::text
           WHERE e.type='rule.fired' AND c.model_call_id='independent' AND e.data->>'ruleId'=$1""",
            str(rule_id),
        )
        == 1
    )
    async with claim.begin(app_pool) as work:
        assert await store.remove(work, bot_id=seed.bot, rule_id=rule_id, actor_user_id=seed.owner)
        await work.commit()
    await database.execute("UPDATE runs SET status='waiting' WHERE id=$1", seed.run)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        command_routes(
            FixedAuthentication(Identity(seed.owner, uuid4(), "owner"), app_pool), app_pool
        )
    )
    path = f"/api/spaces/{seed.space}/tool-calls/{event['toolCallId']}/decision"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        blocked = await client.post(path, json={"approved": True, "approveFor15Minutes": True})
        assert blocked.status_code == 409
        response = await client.post(path, json={"approved": approved})
        assert response.status_code == 200, response.text
        if not approved:
            assert response.json()["lastEventSeq"] == 10
            assert (
                await database.fetchval("SELECT count(*) FROM tool_calls WHERE status='denied'")
                == 3
            )
            assert await database.fetchval("SELECT count(*) FROM connector_thread_approvals") == 0
            assert (
                await database.fetchval("SELECT count(*) FROM run_events WHERE type='tool.denied'")
                == 3
            )
            assert (
                await database.fetchval(
                    "SELECT count(*) FROM audit_log WHERE action='connector.approval_denied'"
                )
                == 1
            )
            return
        assert response.json()["lastEventSeq"] == 9
        assert await database.fetchval(
            "SELECT array_agg(status ORDER BY model_call_id) FROM tool_calls"
        ) == ["approved", "pending_approval", "approved"]
        assert await database.fetchval(
            "SELECT array_agg(seq ORDER BY seq) FROM run_events WHERE type='tool.approved'"
        ) == [8, 9]
    assert (
        await database.fetchval(
            "SELECT scope FROM connector_thread_approvals WHERE connector_id=$1",
            paired.identity.connector_id,
        )
        == scope
    )
    assert (
        await database.fetchval("SELECT count(*) FROM audit_log WHERE action='connector.approved'")
        == 1
    )
    await database.execute("UPDATE runs SET status='running' WHERE id=$1", seed.run)
    assert (await governor.decide(request)).reuse_consent
    await database.execute("UPDATE tool_calls SET status='running' WHERE run_id=$1", seed.run)
    broker = ConnectorBroker(app_pool, ScreenPreviews())
    async with claim.begin(app_pool) as work:
        assert await broker._authorized(
            work.connection, event["toolCallId"], paired.identity.connector_id, False
        )
        other = await resolve(
            work, seed.run, "local.look" if scope == "folder" else "local.run", {}
        )
        assert other and not other.allowed
    await database.execute(
        "UPDATE threads SET audience_user_id=sys.everyone() WHERE id=$1", seed.thread
    )
    assert not (await governor.decide(request)).reuse_consent
    async with claim.begin(app_pool) as work:
        assert not await broker._authorized(
            work.connection, event["toolCallId"], paired.identity.connector_id, False
        )
    await database.execute(
        "UPDATE threads SET audience_user_id=$2 WHERE id=$1", seed.thread, seed.owner
    )
    await database.execute("DELETE FROM connector_thread_approvals")
    async with claim.begin(app_pool) as work:
        assert not await broker._authorized(
            work.connection, event["toolCallId"], paired.identity.connector_id, False
        )


async def test_shared_routine_requires_shared_folder_approval(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    paired, _ = await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
    schedule, message = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO bot_schedules(id,space_id,bot_id,owner_user_id,cron,time_zone,
            prompt,thread_mode,enabled) VALUES($1,$2,$3,$4,'0 9 * * *','UTC','Test','same_thread',true)""",
        schedule,
        seed.space,
        seed.bot,
        seed.owner,
    )
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts,schedule_id)
           VALUES($1,$2,$3,$4,1,'user',$3,'[]',$5)""",
        message,
        seed.space,
        seed.owner,
        seed.thread,
        schedule,
    )
    await database.execute(
        "UPDATE runs SET trigger='schedule',trigger_message_id=$1 WHERE id=$2", message, seed.run
    )
    await database.execute(
        """INSERT INTO connector_thread_approvals(space_id,connector_id,thread_id,bot_id,audience_user_id,approved_by,scope)
           VALUES($1,$2,$3,$4,$5,$5,'folder')""",
        seed.space,
        paired.identity.connector_id,
        seed.thread,
        seed.bot,
        seed.owner,
    )
    claim = Claim(seed.run, seed.space, seed.owner, "worker", 1, seed.thread, seed.bot, seed.owner)
    async with claim.begin(app_pool) as work:
        private = await resolve(work, seed.run, "local.run", {})
        assert private and private.allowed and private.routine
        assert not await resolve(work, seed.run, "local.look", {})
    await database.execute(
        "UPDATE threads SET audience_user_id=sys.everyone() WHERE id=$1", seed.thread
    )
    async with claim.begin(app_pool) as work:
        assert not await resolve(work, seed.run, "local.run", {})
    await database.execute("UPDATE connector_thread_approvals SET approved_shared=true")
    async with claim.begin(app_pool) as work:
        shared = await resolve(work, seed.run, "local.run", {})
        assert shared and shared.allowed and shared.shared


@pytest.mark.parametrize("timed", [True, False])
async def test_timed_click(
    database: asyncpg.Connection, app_pool: DatabasePool, timed: bool
) -> None:
    name = "local.click"
    seed = await _seed(database)
    await _paired(app_pool, Tickets([Fernet.generate_key()]), seed)
    definition = next(t for t in builtins() if t.name == name)
    await database.execute(
        "UPDATE tools SET name=$2,definition_hash=$3 WHERE id=$1",
        seed.tool,
        name,
        definition.definitionHash,
    )
    await database.execute("DELETE FROM tool_calls WHERE id=$1", seed.call)
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,attempt=1,lease_owner='worker',
        lease_expires_at=now()+interval '90 seconds' WHERE id=$1""",
        seed.run,
    )
    await database.execute("UPDATE tool_grants SET effect='ask' WHERE tool_id=$1", seed.tool)
    claim = Claim(seed.run, seed.space, seed.owner, "worker", 1, seed.thread, seed.bot, seed.owner)
    governor = Governor(app_pool, claim)
    tools, _ = await governor.prepare()
    tool = next(t for t in tools if t.name == name.replace(".", "_"))
    assert tool.requires_approval
    request = ToolCallRequest(str(seed.run), "call", str(seed.tool), tool.name, {}, False)
    first = await governor.decide(request)
    assert not first.reuse_consent and first.arguments == {"computer": "Mac mini"}
    await governor.wait(
        ApprovalRequested("approval", "call", tool.name, json.dumps(first.arguments))
    )

    event = json.loads(
        await database.fetchval("SELECT data FROM run_events WHERE type='tool.approval_requested'")
    )
    assert event.get("canApproveFor15Minutes"), event
    await database.execute("UPDATE runs SET status='waiting' WHERE id=$1", seed.run)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        command_routes(
            FixedAuthentication(Identity(seed.owner, uuid4(), "owner"), app_pool), app_pool
        )
    )
    path = f"/api/spaces/{seed.space}/tool-calls/{event['toolCallId']}/decision"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        response = await client.post(path, json={"approved": True, "approveFor15Minutes": timed})
        assert response.status_code == 200, response.text
    await database.execute("UPDATE runs SET status='running' WHERE id=$1", seed.run)
    next_click = ToolCallRequest(
        str(seed.run),
        "next",
        str(seed.tool),
        tool.name,
        {"computer": "Mac mini", "window": "other"},
        False,
    )
    assert (await governor.decide(next_click)).reuse_consent is timed
    async with claim.begin(app_pool) as work:
        other = await resolve(work, seed.run, "local.scroll", {}, timed_tool=seed.tool)
        assert other and not other.recent_screen_action
    await database.execute("UPDATE runs SET tainted=true WHERE id=$1", seed.run)
    assert not (await governor.decide(request)).reuse_consent
    await database.execute("UPDATE runs SET tainted=false WHERE id=$1", seed.run)
    await database.execute(
        "UPDATE run_events SET created_at=now()-interval '16 minutes' WHERE type='tool.approved'"
    )
    assert not (await governor.decide(request)).reuse_consent
