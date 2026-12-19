"""A call a person approved runs while a decision about it may arrive, and neither waits on the
other in a circle: the governor locks the run's root, then the run (Governor.grants, Claim.lock),
then the call's row, and only then the sandbox or tool server statements that lock all three
(FOR UPDATE OF root,r,tc); a decision takes them in the same order (the root, the acting run,
then the call)."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import asyncpg
from conftest import connect_test_database
from test_mcp_postgres import _seed_execution

from drover.agents import ToolCallRequest
from drover.agents.history import _tool_call_id
from drover.catalog import seed_tools
from drover.data import DatabasePool
from drover.vault import Vault
from drover.worker.ledger import Claim
from drover.worker.tools import Governor


async def _blocked(database: asyncpg.Connection, holder: int) -> bool:
    """Whether a backend waits on a lock the holder's backend holds."""
    return bool(
        await database.fetchval(
            "SELECT true FROM pg_stat_activity WHERE $1=ANY(pg_blocking_pids(pid))", holder
        )
    )


async def test_an_approved_call_locks_its_root_and_run_before_its_row(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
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
        await work.commit()
    await database.execute(
        """UPDATE runs SET status='running',lease_owner='worker-one',attempt=1,
           lease_expires_at=now()+interval '1 hour',cancel_requested_at=NULL WHERE id=$1""",
        seed.run,
    )
    governor = Governor(app_pool, claim)
    tool = next(t for t in (await governor.prepare())[0] if t.name == "time_now")
    name = await database.fetchval("SELECT current_database()")
    for attempt in range(25):
        model_call = f"held-{attempt}"
        call = _tool_call_id(seed.run, model_call)
        await database.execute(
            """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,
                 tool_name,arguments,status,is_error,model_call_id,approval_request_id,
                 tool_definition_hash,decided_at,decided_by_user_id)
               SELECT $1,r.space_id,r.principal_user_id,r.id,r.thread_id,t.id,t.name,'{}',
                 'approved',false,$3,$4,t.definition_hash,now(),r.principal_user_id
               FROM runs r JOIN tools t ON t.space_id=r.space_id AND t.name='time.now'
               WHERE r.id=$2""",
            call,
            seed.run,
            model_call,
            "approval-" + uuid4().hex,
        )
        decision = await connect_test_database(name)
        try:
            # A decision has its root locked, then asks for the call (RunService.Decide).
            async with decision.transaction():
                await decision.execute("SELECT id FROM runs WHERE id=$1 FOR UPDATE", seed.run)
                holder = await decision.fetchval("SELECT pg_backend_pid()")
                invoked = asyncio.create_task(
                    governor.invoke(
                        ToolCallRequest(
                            str(seed.run), model_call, tool.tool_id, tool.name, {}, True
                        )
                    )
                )
                for _ in range(1000):
                    if await _blocked(database, holder):
                        break
                    await asyncio.sleep(0.01)
                else:
                    raise AssertionError("The governor never waited for the root")
                # The governor waits for the root and holds nothing the decision asks for next.
                await decision.execute("SET LOCAL lock_timeout='2s'")
                await decision.execute("SELECT id FROM tool_calls WHERE id=$1 FOR UPDATE", call)
            outcome = await asyncio.wait_for(invoked, 10)
        finally:
            await decision.close()
        assert not outcome.is_error, outcome.result
