"""Sandbox screen holds: status, sharing group refusal, and personal-call separation."""

from __future__ import annotations

import os
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_sandboxes_postgres import SyntheticProvider, _seed

from drover.accounts.credentials import Identity
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import DEFAULT
from drover.runs.screen import release_screen
from drover.sandboxes.execution import _screen_held
from drover.sandboxes.runtime import SandboxRefusal, SandboxRuntime
from drover.vault import Vault


async def _waiting_handover(
    database: asyncpg.Connection[Any], owner: Identity, space: UUID, bot: UUID
) -> tuple[UUID, UUID]:
    thread, run, tool, call = (uuid4() for _ in range(4))
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin)
           VALUES($1,$2,$3,$4,$3,'chat')""",
        thread,
        space,
        owner.user_id,
        bot,
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
           depth,status,status_reason,tainted,attempt,last_event_seq,waiting_since)
           VALUES($1,$2,$3,$4,$5,'message',$1,0,'waiting','awaiting_takeover',false,0,0,now())""",
        run,
        space,
        thread,
        bot,
        owner.user_id,
    )
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
           definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           VALUES($1,$2,'builtin','computer.handover','Hand over','Waits for a person.','{}',
           $3,'read','available',now(),now())""",
        tool,
        space,
        uuid4().hex,
    )
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,
           tool_name,arguments,status,is_error)
           VALUES($1,$2,$3,$4,$5,$6,'computer.handover','{"reason":"help"}',
           'pending_approval',false)""",
        call,
        space,
        owner.user_id,
        run,
        thread,
        tool,
    )
    return run, call


async def test_status_reports_the_run_holding_the_screen_and_ends_with_cancel_or_answer(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, bot = await _seed(database, app_pool)
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    assert (await runtime.status(bot))["hold"] is None

    run, call = await _waiting_handover(database, owner, space, bot)
    held = cast("dict[str, object] | None", (await runtime.status(bot))["hold"])
    assert held is not None
    assert held["runId"] == str(run)
    assert held["forYou"] is True
    assert held["since"] is not None

    member_runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, member.user_id)
    member_held = cast("dict[str, object]", (await member_runtime.status(bot))["hold"])
    assert member_held["forYou"] is False
    with pytest.raises(SandboxRefusal, match="held for another task"):
        await member_runtime.screen(bot, wake=False)

    await database.execute(
        "UPDATE runs SET cancel_requested_at=now() WHERE id=$1",
        run,
    )
    assert (await runtime.status(bot))["hold"] is None

    await database.execute("UPDATE runs SET cancel_requested_at=NULL WHERE id=$1", run)
    await database.execute(
        "UPDATE tool_calls SET status='denied',finished_at=now() WHERE id=$1",
        call,
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        await release_screen(work, run, call)
        await work.commit()
    assert (await runtime.status(bot))["hold"] is None
    assert (await member_runtime.status(bot))["hold"] is None


async def test_a_handover_in_a_shared_sandbox_holds_the_screen_for_the_share_group(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    await database.execute("UPDATE bots SET sandbox_policy='subtree' WHERE id=$1", bot)
    child, unrelated = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO bots(id,space_id,parent_bot_id,name,handle,description_for_bots,
           instructions,model_connection_id,model,sandbox_policy,sandbox_settings,status,
           depth,created_by_user_id)
           SELECT $1,space_id,id,'Child',$2,'','',model_connection_id,model,
           sandbox_policy,sandbox_settings,status,1,created_by_user_id FROM bots WHERE id=$3""",
        child,
        "child-" + child.hex[:8],
        bot,
    )
    await database.execute(
        """INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance)
           VALUES($1,$2,$2,0),($1,$2,$3,1)""",
        space,
        child,
        bot,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
           model_connection_id,model,sandbox_policy,sandbox_settings,status,
           depth,created_by_user_id)
           SELECT $1,space_id,'Other',$2,'','',model_connection_id,model,'private',
           sandbox_settings,status,0,created_by_user_id FROM bots WHERE id=$3""",
        unrelated,
        "other-" + unrelated.hex[:8],
        bot,
    )
    await database.execute(
        """INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance)
           VALUES($1,$2,$2,0)""",
        space,
        unrelated,
    )

    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    held_run, hold_call = await _waiting_handover(database, owner, space, child)

    for viewed in (bot, child):
        held = cast("dict[str, object] | None", (await runtime.status(viewed))["hold"])
        assert held is not None
        assert held["runId"] == str(held_run)

    async def running_run(which: UUID) -> UUID:
        thread, run = uuid4(), uuid4()
        await database.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin)
               VALUES($1,$2,$3,$4,$3,'chat')""",
            thread,
            space,
            owner.user_id,
            which,
        )
        await database.execute(
            """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,
               root_run_id,depth,status,tainted,attempt,last_event_seq)
               VALUES($1,$2,$3,$4,$5,'message',$1,0,'running',false,1,0)""",
            run,
            space,
            thread,
            which,
            owner.user_id,
        )
        return run

    shared_use = await running_run(bot)
    unrelated_use = await running_run(unrelated)
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        assert await _screen_held(work, shared_use, uuid4())
        assert not await _screen_held(work, held_run, hold_call)
        assert not await _screen_held(work, unrelated_use, uuid4())

    # A private descendant owns its own sandbox even when its parent shares one.
    await database.execute("UPDATE bots SET parent_bot_id=$2,depth=1 WHERE id=$1", unrelated, bot)
    await database.execute(
        """INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance)
           VALUES($1,$2,$3,1)""",
        space,
        unrelated,
        bot,
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        assert not await _screen_held(work, unrelated_use, uuid4())
