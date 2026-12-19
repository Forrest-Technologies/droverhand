"""A phone tool's authority reads that its call is running, nothing more.

The reference runs a phone tool inside its call (RunGovernor.InvokeTool, PhoneTools): the call is
in progress and its grant still allows it. Whether a person approved it or a rule check cleared
it (ToolCall.ClearedAt) does not change that, so both the worker's own check and the cellular
relay's accept a running call a rule check cleared, and refuse one that is no longer running.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import asyncpg
import pytest
from test_connectors_postgres import _seed

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.voice.relay import CellularRelayServer
from drover.voice.tools import PhoneToolContext, PhoneToolError, _require_authority


async def _running_phone_call(database: asyncpg.Connection[Any], cleared: bool) -> PhoneToolContext:
    seed = await _seed(database)
    await database.execute(
        "UPDATE tools SET name='phone.status',definition_hash='phone' WHERE id=$1", seed.tool
    )
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,lease_owner='worker-1',attempt=1,
             lease_expires_at=now()+interval '1 minute' WHERE id=$1""",
        seed.run,
    )
    await database.execute(
        """UPDATE tool_calls SET tool_name='phone.status',status='running',
             cleared_at=CASE WHEN $2 THEN now() END WHERE id=$1""",
        seed.call,
        cleared,
    )
    return PhoneToolContext(
        seed.space,
        seed.owner,
        seed.owner,
        seed.bot,
        seed.thread,
        seed.run,
        seed.call,
        "worker-1",
        1,
    )


@pytest.mark.parametrize("cleared", [False, True])
async def test_a_running_phone_call_has_authority_however_it_was_let_run(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, tmp_path: Path, cleared: bool
) -> None:
    context = await _running_phone_call(database, cleared)
    async with TenantScope(
        app_pool.raw_pool, TenantContext(context.space, context.user)
    ).begin() as work:
        await _require_authority(work, context, "phone.status")
    relay = CellularRelayServer(tmp_path / "relay.sock", app_pool, None)  # type: ignore[arg-type]
    await relay._authorize(context, "read")


async def test_a_phone_call_that_is_no_longer_running_has_none(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, tmp_path: Path
) -> None:
    context = await _running_phone_call(database, True)
    await database.execute(
        "UPDATE tool_calls SET status='completed' WHERE id=$1", context.tool_call
    )
    async with TenantScope(
        app_pool.raw_pool, TenantContext(context.space, context.user)
    ).begin() as work:
        with pytest.raises(PhoneToolError):
            await _require_authority(work, context, "phone.status")
    relay = CellularRelayServer(tmp_path / "relay.sock", app_pool, None)  # type: ignore[arg-type]
    with pytest.raises(PhoneToolError):
        await relay._authorize(context, "read")
