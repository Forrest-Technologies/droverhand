"""A tool_calls row keeps the name the model was given, and every reader takes either name.

The reference writes the model's name into the row (GovernedToolFunction: ToolName =
definition.Name, the RunTool's ModelName: BuiltinTool.ModelName for a built-in, a tool server's
ToolNames.ForConnection name for its tools) and reads either form (ComputerTools.IsAskSecret,
ActivityService's secret tool names), since rows written by other versions hold the catalog name.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
from cryptography.fernet import Fernet
from test_image_tool import _seed as _image_seed
from test_mcp_postgres import _seed_execution
from test_phone_authority_postgres import _running_phone_call
from test_run_stream import scripted, seed_runs
from test_sandbox_execution_postgres import ScriptedProvider
from test_sandbox_execution_postgres import _seed as _sandbox_seed
from test_sandboxes_postgres import SyntheticProvider, _app, _client, _secret_request
from test_sandboxes_postgres import _seed as _screen_seed
from test_tool_lifecycle_postgres import _call, _logged, _tool

from drover.accounts.credentials import Tickets
from drover.agents import ApprovalRequested
from drover.agents.events import RunFinished
from drover.catalog import catalog_name, model_name, seed_tools, stored_names
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.mcp.execution import GovernedMcp, McpCallStamp, McpRunContext
from drover.policy import DEFAULT
from drover.runs.repository import Runs
from drover.sandboxes import SandboxBroker
from drover.sandboxes.execution import GovernedSandbox, SandboxCallStamp, SandboxRunContext
from drover.vault import Vault
from drover.voice.relay import CellularRelayServer
from drover.voice.tools import _require_authority
from drover.worker.execute import Runner, recover
from drover.worker.image import ImageTool
from drover.worker.ledger import Claim
from drover.worker.tools import Governor


def test_either_name_resolves_to_the_catalog_name() -> None:
    assert model_name("computer.ask_secret") == "computer_ask_secret"
    assert catalog_name("computer_ask_secret") == "computer.ask_secret"
    assert catalog_name("computer.ask_secret") == "computer.ask_secret"
    assert catalog_name("delegate") == "delegate"
    # A tool server's name and a mention are no built-in's: they come back as they are.
    assert catalog_name("documents__documents_read") == "documents__documents_read"
    assert catalog_name("bot_mention") == "bot_mention"
    assert stored_names("local.run", "local.look") == [
        "local.run",
        "local.look",
        "local_run",
        "local_look",
    ]


async def test_a_held_call_keeps_the_name_the_model_was_given(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """ToolCallLedger.RecordPendingApproval writes NewToolCallRow(..., call.Name, ...): the model's
    name, which the waiting list returns as the call's toolName (ActivityService.ListAnswerable)."""
    seed = await _seed_execution(database, Vault([b"t" * 32]))
    claim = Claim(
        seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user
    )
    async with claim.begin(app_pool) as work:
        await seed_tools(work, seed.space)
        await work.connection.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
            SELECT space_id,$1,id,'ask','current' FROM tools WHERE name='time.now'""",
            seed.bot,
        )
        await work.connection.execute(
            "UPDATE tool_grants SET effect='ask' WHERE tool_id=$1", seed.tool
        )
        await work.commit()
    governor = Governor(app_pool, claim)
    offered = {tool.tool_id: tool.name for tool in (await governor.prepare())[0]}
    server = offered[str(seed.tool)]
    assert server == "documents__documents_read"
    await governor.wait(ApprovalRequested("held-clock", "clock", "time_now", "{}"))
    await governor.wait(ApprovalRequested("held-server", "server", server, '{"document":"one"}'))
    held = {
        row["model_call_id"]: row["tool_name"]
        for row in await database.fetch(
            "SELECT model_call_id,tool_name FROM tool_calls WHERE run_id=$1 AND status=$2",
            seed.run,
            "pending_approval",
        )
    }
    assert held == {"clock": "time_now", "server": "documents__documents_read"}

    await database.execute(
        "UPDATE runs SET status='waiting',waiting_since=now() WHERE id=$1", seed.run
    )
    waiting = await Runs(app_pool).waiting(seed.space, seed.user, True, None)
    assert sorted((call.toolName, call.kind) for call in waiting.calls) == [
        ("documents__documents_read", "approval"),
        ("time_now", "approval"),
    ]


async def test_a_tool_servers_row_in_the_models_name_still_authorizes_its_call(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    vault = Vault([b"x" * 32])
    seed = await _seed_execution(database, vault)
    await database.execute(
        "UPDATE tool_calls SET tool_name='documents__documents_read' WHERE id=$1", seed.tool_call
    )
    context = McpRunContext(seed.run, seed.bot, seed.thread, seed.space, seed.user, "worker-one", 1)
    stamp = McpCallStamp(
        seed.tool_call, seed.tool, "documents.read", "definition-one", {"document": "one"}
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        prepared = await GovernedMcp(vault, DEFAULT).prepare(work, context, stamp)
    assert prepared.tool_call_id == seed.tool_call


async def test_a_sandbox_row_in_the_models_name_still_authorizes_its_call(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = ScriptedProvider()
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), provider, DEFAULT)
    seed = await _sandbox_seed(database, app_pool, broker)
    await database.execute("UPDATE tool_calls SET tool_name='sandbox_run' WHERE id=$1", seed.call)
    context = SandboxRunContext(
        seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1
    )
    stamp = SandboxCallStamp(
        seed.call, seed.tool, "sandbox.run", seed.definition, {"command": "printf worked"}
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        prepared = await GovernedSandbox(broker).prepare(work, context, stamp)
        await work.commit()
    assert (await GovernedSandbox(broker).invoke(prepared)).result["stdout"] == "worked"


async def test_a_phone_row_in_the_models_name_has_authority(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, tmp_path: Path
) -> None:
    context = await _running_phone_call(database, False)
    await database.execute(
        "UPDATE tool_calls SET tool_name='phone_status' WHERE id=$1", context.tool_call
    )
    async with TenantScope(
        app_pool.raw_pool, TenantContext(context.space, context.user)
    ).begin() as work:
        await _require_authority(work, context, "phone.status")
    relay = CellularRelayServer(tmp_path / "relay.sock", app_pool, None)  # type: ignore[arg-type]
    await relay._authorize(context, "read")


async def test_a_cut_off_read_in_the_models_name_runs_again(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """RunTool.MayRunAgain: a read the stop cut off is asked again, whichever name its row holds."""
    seed = await _seed_execution(database, Vault([b"t" * 32]))
    claim = Claim(
        seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user
    )
    async with claim.begin(app_pool) as work:
        await seed_tools(work, seed.space)
        await work.commit()
    cut = uuid4()
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
           arguments,status,is_error,model_call_id,started_at)
           SELECT $1,space_id,$3,$2,$4,id,'time_now','{}','running',false,'clock',now()
           FROM tools WHERE space_id=$5 AND name='time.now'""",
        cut,
        seed.run,
        seed.user,
        seed.thread,
        seed.space,
    )
    await database.execute("DELETE FROM tool_calls WHERE id=$1", seed.tool_call)
    await _logged(database, seed.run, ("tool.requested", cut))
    async with claim.begin(app_pool) as work:
        await recover(work, claim, quiet=True)
        await work.commit()
    assert claim.calls.rerun == [cut]


async def test_a_secret_request_in_the_models_name_is_answered_and_keeps_the_screen_held(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """SecretInputService: the request is the secret's whichever name its row holds
    (ComputerTools.IsAskSecret), and a second one in the run keeps the screen held."""
    owner, _, space, bot = await _screen_seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    provider = SyntheticProvider()
    app = _app(app_pool, tickets, Vault([os.urandom(32)]), provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with _client(app, tickets, owner) as client:
        assert (await client.post(path + "/commands", json={"command": "true"})).status_code == 200
        run, call = await _secret_request(database, owner, space, bot)
        other = uuid4()
        await database.execute(
            """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,
               tool_name,arguments,status,is_error)
               SELECT $1,space_id,audience_user_id,run_id,thread_id,tool_id,
               'computer_ask_secret',arguments,'pending_approval',false
               FROM tool_calls WHERE id=$2""",
            other,
            call,
        )
        await database.execute(
            "UPDATE tool_calls SET tool_name='computer_ask_secret' WHERE id=$1", call
        )
        provider.secret_failure = RuntimeError("the screen went away")
        answered = await client.post(
            path + "/secret-input",
            json={"toolCallId": str(call), "value": "one-time-value", "x": 21, "y": 31},
        )
        assert answered.status_code == 204, answered.text
    saved = await database.fetchrow("SELECT status,result FROM tool_calls WHERE id=$1", call)
    assert saved is not None and saved["status"] == "completed"
    assert json.loads(saved["result"])["typed"] is False
    assert (
        await database.fetchval("SELECT status_reason FROM runs WHERE id=$1", run)
        == "awaiting_takeover"
    )


async def test_an_image_row_in_the_models_name_still_authorizes_its_call(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    claim, call, _, _ = await _image_seed(database)
    await database.execute("UPDATE tool_calls SET tool_name='image_create' WHERE id=$1", call)
    async with claim.begin(app_pool) as work:
        assert await ImageTool._authorized(work.connection, claim, call) is not None


async def test_a_secret_input_a_crash_cut_off_in_the_models_name_ends_as_not_typed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """A live private input a worker lost is finished as not confirmed typed, never retyped."""
    seed = await seed_runs(database)
    run = seed.runs[0]
    secret = await _tool(database, seed, "computer.ask_secret")
    call = await _call(database, seed, run, secret, "computer_ask_secret", "claimed")
    assert await Runner(app_pool, scripted(RunFinished("completed"))).run_one()
    saved = await database.fetchrow("SELECT status,result FROM tool_calls WHERE id=$1", call)
    assert saved is not None and saved["status"] == "completed"
    assert json.loads(saved["result"]) == {
        "typed": False,
        "note": "The value was not confirmed typed.",
    }
