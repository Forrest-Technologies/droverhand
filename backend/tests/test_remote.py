"""Exercise a full granted MCP dispatch with a scripted transport."""

from typing import Any
from unittest.mock import AsyncMock, patch

import asyncpg
from test_mcp_postgres import _seed_execution

from drover.agents import ToolCallRequest
from drover.data import DatabasePool
from drover.decisions.service import Decisions
from drover.mcp import McpClient
from drover.policy import DEFAULT
from drover.vault import Vault
from drover.worker.ledger import Claim
from drover.worker.tools import Governor


async def test_remote_identity_and_replay(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    vault = Vault([b"x" * 32])
    seed = await _seed_execution(database, vault)
    claim = Claim(
        seed.run, seed.space, seed.user, "worker-one", 1, seed.thread, seed.bot, seed.user
    )
    governor = Governor(
        app_pool, claim, DEFAULT, Decisions(app_pool, DEFAULT, vault, seed.space, seed.user)
    )
    tools, _ = await governor.prepare()
    tool = next(t for t in tools if t.tool_id == str(seed.tool))
    assert tool.name == "documents__documents_read"
    request = ToolCallRequest(
        str(seed.run), "unique", str(seed.tool), tool.name, {"document": "one"}, False
    )

    async def reply(name: str, arguments: dict[str, Any]) -> dict[str, object]:
        assert name == "documents.read"
        assert arguments == {"document": "one"}
        assert (
            await database.fetchval("SELECT status FROM tool_calls WHERE model_call_id='unique'")
            == "running"
        )
        return {"content": [{"type": "text", "text": "synthetic-secret"}]}

    mock = AsyncMock(side_effect=reply)
    with patch.object(McpClient, "call_tool", mock):
        actual = await governor.invoke(request)
        assert not actual.is_error
        assert "synthetic-secret" not in str(actual.result)
        assert (await governor.invoke(request)).is_error
        mock.assert_awaited_once()
    assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", seed.run)
    assert not await database.fetchval(
        "SELECT true FROM run_events WHERE data::text LIKE '%synthetic-secret%'"
    )
