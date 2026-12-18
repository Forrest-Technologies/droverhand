"""A scoped approval is reusable only for the same audience, root, and device."""

import json
from uuid import uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from test_connectors_postgres import FixedAuthentication, _paired, _seed

from drover.accounts.credentials import Identity, Tickets
from drover.agents import ApprovalRequested, ToolCallRequest
from drover.catalog import builtins
from drover.connectors.broker import ConnectorBroker
from drover.connectors.consent import resolve
from drover.connectors.previews import ScreenPreviews
from drover.data import DatabasePool
from drover.http import Problem, problem_reply
from drover.worker.commands import command_routes
from drover.worker.ledger import Claim
from drover.worker.tools import Governor


@pytest.mark.parametrize(("name", "scope"), [("local.run", "folder"), ("local.look", "screen")])
async def test_consent_binds_one_computer_and_scope(
    database: asyncpg.Connection, app_pool: DatabasePool, name: str, scope: str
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
    await database.execute("UPDATE runs SET status='waiting' WHERE id=$1", seed.run)
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        command_routes(FixedAuthentication(Identity(seed.owner, uuid4(), "owner")), app_pool)
    )
    path = f"/api/spaces/{seed.space}/tool-calls/{event['toolCallId']}/decision"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        response = await client.post(path, json={"approved": True})
        assert response.status_code == 200, response.text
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
