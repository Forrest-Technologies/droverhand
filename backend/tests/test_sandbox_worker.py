"""Check the production worker dispatch boundary with a recording sandbox."""

import os

import asyncpg
from test_sandbox_execution_postgres import ScriptedProvider, _seed

from drover.agents import ToolCallRequest
from drover.bots.service import Access, Bots
from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.sandboxes import SandboxBroker
from drover.vault import Vault
from drover.worker.ledger import Claim
from drover.worker.tools import Governor


async def test_sandbox_grants_and_worker_dispatch(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    provider = ScriptedProvider()
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), provider, DEFAULT)
    s = await _seed(database, app_pool, broker)
    c = Claim(s.run, s.space, s.user, s.owner, 1, s.thread, s.bot, s.user)
    tools = await Bots(app_pool, sandbox=provider).list_tools(Access(s.space, s.user), s.bot)
    assert tools and any(t.name == "computer.ask_secret" and t.alwaysAsks for t in tools)
    disabled, _ = await Governor(app_pool, c).prepare()
    assert not any(t.name == "sandbox_run" for t in disabled)
    governor = Governor(app_pool, c, sandbox=broker)
    enabled, _ = await governor.prepare()
    assert any(t.name == "sandbox_run" for t in enabled)
    request = ToolCallRequest(
        str(s.run), "new-call", str(s.tool), "sandbox_run", {"command": "printf worked"}, False
    )
    result = await governor.invoke(request)
    assert not result.is_error
    assert "worked" in str(result.result)
    assert (await governor.invoke(request)).is_error
    assert len(provider.commands) == 1
