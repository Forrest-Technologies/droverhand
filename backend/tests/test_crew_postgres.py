from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg

from drover.agents import ToolOutcome
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import DEFAULT, Policy
from drover.worker.crew import crew_change
from drover.worker.ledger import Claim


@dataclass(frozen=True, slots=True)
class _Seed:
    space: UUID
    owner: UUID
    member: UUID
    caller: UUID
    sibling: UUID
    model: UUID
    tool: UUID


async def _seed(database: asyncpg.Connection[Any]) -> _Seed:
    seed = _Seed(*(uuid4() for _ in range(7)))
    await database.executemany(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
           security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,$2::varchar,upper($2::varchar),$3::varchar,upper($3::varchar),true,$4,$5,false,false,false,0)""",
        [
            (seed.owner, "owner", "owner@crew.test", uuid4().hex, uuid4().hex),
            (seed.member, "member", "member@crew.test", uuid4().hex, uuid4().hex),
        ],
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Crew',$2)",
        seed.space,
        f"crew-{seed.space.hex}",
    )
    await database.executemany(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,$4)",
        [
            (uuid4(), seed.space, seed.owner, "owner"),
            (uuid4(), seed.space, seed.member, "member"),
        ],
    )
    await database.execute(
        """INSERT INTO model_connections
           (id,space_id,name,kind,auth_kind,credential_scope,default_model,status)
           VALUES($1,$2,'Primary','openai','none','space','scripted','ready')""",
        seed.model,
        seed.space,
    )
    await database.execute(
        """INSERT INTO model_catalog
           (space_id,model_connection_id,model,display_name,state,last_seen_at)
           VALUES($1,$2,'scripted','Scripted','available',now())""",
        seed.space,
        seed.model,
    )
    await database.executemany(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
           model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,$3,$4,'','',$5,'scripted','none','active',0,$6)""",
        [
            (seed.caller, seed.space, "Caller", "caller", seed.model, seed.owner),
            (seed.sibling, seed.space, "Sibling", "sibling", seed.model, seed.owner),
        ],
    )
    await database.executemany(
        "INSERT INTO bot_ancestors(space_id,ancestor_bot_id,descendant_bot_id,distance) VALUES($1,$2,$2,0)",
        [(seed.space, seed.caller), (seed.space, seed.sibling)],
    )
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
           definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           VALUES($1,$2,'builtin','time.now','Current time','Time','{}','time','read','available',now(),now())""",
        seed.tool,
        seed.space,
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
           VALUES($1,$2,$3,'allow','current')""",
        seed.space,
        seed.caller,
        seed.tool,
    )
    return seed


def _claim(seed: _Seed, user: UUID) -> Claim:
    return Claim(
        uuid4(),
        seed.space,
        user,
        "crew-worker",
        1,
        uuid4(),
        seed.caller,
        user,
    )


async def _call(
    pool: DatabasePool,
    seed: _Seed,
    claim: Claim,
    name: str,
    args: dict[str, object],
) -> ToolOutcome:
    async with TenantScope(pool.raw_pool, TenantContext(seed.space, claim.user)).begin() as work:
        outcome = await crew_change(work, pool, claim, DEFAULT, name, args)
        if not outcome.is_error:
            await work.commit()
        return outcome


async def test_add_change_and_keep_descendant_are_atomic(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    claim = _claim(seed, seed.owner)
    added = await _call(
        app_pool,
        seed,
        claim,
        "crew.add",
        {
            "name": "Researcher",
            "description": "Finds facts",
            "instructions": "Research carefully.",
            "tools": ["time.now"],
        },
    )
    assert not added.is_error
    result = cast(dict[str, object], added.result)
    child = UUID(cast(str, result["id"]))
    assert result["parent_id"] == str(seed.caller)
    assert result["tools"] == ["time.now"]
    row = await database.fetchrow(
        "SELECT created_by_bot_id,created_by_user_id FROM bots WHERE id=$1", child
    )
    assert row is not None and row["created_by_bot_id"] == seed.caller
    audit = await database.fetchrow(
        "SELECT actor_kind,actor_id,data FROM audit_log WHERE target_id=$1 AND action='bot.created'",
        child,
    )
    assert audit is not None and (audit["actor_kind"], audit["actor_id"]) == (
        "bot",
        seed.caller,
    )

    changed = await _call(
        app_pool,
        seed,
        claim,
        "crew.change",
        {"bot_id": str(child), "name": "Analyst", "status": "paused"},
    )
    assert not changed.is_error
    assert cast(dict[str, object], changed.result)["status"] == "paused"

    grandchild = await _call(
        app_pool,
        seed,
        claim,
        "crew.add",
        {
            "name": "Reader",
            "description": "Reads",
            "instructions": "Read.",
            "parent_id": str(child),
        },
    )
    grandchild_id = UUID(cast(str, cast(dict[str, object], grandchild.result)["id"]))
    refused = await _call(app_pool, seed, claim, "crew.remove", {"bot_id": str(child)})
    assert refused.is_error
    assert await database.fetchval("SELECT status FROM bots WHERE id=$1", child) == "paused"

    removed = await _call(
        app_pool,
        seed,
        claim,
        "crew.remove",
        {"bot_id": str(child), "beneath": "keep"},
    )
    assert not removed.is_error
    assert await database.fetchval("SELECT status FROM bots WHERE id=$1", child) == "removed"
    assert (
        await database.fetchval("SELECT parent_bot_id FROM bots WHERE id=$1", grandchild_id)
        == seed.caller
    )


async def test_target_and_member_authority_fail_closed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    owner = _claim(seed, seed.owner)
    outside = await _call(
        app_pool,
        seed,
        owner,
        "crew.change",
        {"bot_id": str(seed.sibling), "name": "No"},
    )
    assert outside.is_error
    assert await database.fetchval("SELECT name FROM bots WHERE id=$1", seed.sibling) == "Sibling"

    member = await _call(
        app_pool,
        seed,
        _claim(seed, seed.member),
        "crew.add",
        {"name": "No", "description": "", "instructions": ""},
    )
    assert member.is_error
    assert (
        await database.fetchval("SELECT count(*) FROM bots WHERE created_by_bot_id=$1", seed.caller)
        == 0
    )


async def test_bot_issued_connected_tool_grant_follows_the_parent(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    claim = _claim(seed, seed.owner)
    connection, tool = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO tool_connections(id,space_id,name,slug,url,transport,auth_kind,
           credential_scope,trust,status,protocol_mode)
           VALUES($1,$2,'Connected','connected','https://tools.example.test','streamable_http',
                  'none','space','trusted','ready','automatic')""",
        connection,
        seed.space,
    )
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
           definition_hash,sensitivity,state,first_seen_at,last_seen_at,tool_connection_id)
           VALUES($1,$2,'mcp','send_money','Send','Send','{}','h','write','available',now(),now(),$3)""",
        tool,
        seed.space,
        connection,
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,granted_by_user_id)
           VALUES($1,$2,$3,'allow','current',$4)""",
        seed.space,
        seed.caller,
        tool,
        seed.owner,
    )

    async def grant(bot: UUID) -> tuple[str, bool, UUID | None, UUID | None] | None:
        row = await database.fetchrow(
            """SELECT effect,is_direct,granted_by_bot_id,granted_by_user_id
                 FROM tool_grants WHERE bot_id=$1 AND tool_id=$2""",
            bot,
            tool,
        )
        return (
            cast("tuple[str, bool, UUID | None, UUID | None]", tuple(row.values())) if row else None
        )

    async def effective(bot: UUID) -> str | None:
        async with database.transaction():
            await database.execute("SELECT set_config('drover.space_id',$1,true)", str(seed.space))
            return cast(
                "str | None",
                await database.fetchval(
                    "SELECT effect FROM effective_grants($1) WHERE tool_id=$2", bot, tool
                ),
            )

    added = await _call(
        app_pool,
        seed,
        claim,
        "crew.add",
        {"name": "Kid", "description": "d", "instructions": "i", "tools": ["send_money"]},
    )
    assert not added.is_error
    child = UUID(cast(str, cast(dict[str, object], added.result)["id"]))
    assert await grant(child) == ("allow", False, seed.caller, None)
    assert await effective(child) == "allow"

    # A grant a bot writes again stays a narrowing one.
    again = await _call(
        app_pool, seed, claim, "crew.change", {"bot_id": str(child), "tools": ["send_money"]}
    )
    assert not again.is_error
    assert await grant(child) == ("allow", False, seed.caller, None)

    # The admin narrows the parent, then takes the tool away. The child follows both times.
    await database.execute(
        "UPDATE tool_grants SET effect='ask' WHERE bot_id=$1 AND tool_id=$2", seed.caller, tool
    )
    assert await effective(seed.caller) == "ask"
    assert await effective(child) == "ask"
    await database.execute(
        "UPDATE tool_grants SET effect='deny' WHERE bot_id=$1 AND tool_id=$2", seed.caller, tool
    )
    assert await effective(child) in {None, "deny"}
    await database.execute(
        "DELETE FROM tool_grants WHERE bot_id=$1 AND tool_id=$2", seed.caller, tool
    )
    assert await effective(seed.caller) is None
    assert await effective(child) is None

    # A direct grant belongs to the admin who made it. A bot naming the same effect leaves it
    # alone; a bot changing the effect takes the grant over and it stops being direct.
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,granted_by_user_id)
           VALUES($1,$2,$3,'ask','current',$4)""",
        seed.space,
        seed.caller,
        tool,
        seed.owner,
    )
    await database.execute(
        """UPDATE tool_grants SET effect='ask',is_direct=true,granted_by_bot_id=NULL,
                  granted_by_user_id=$3 WHERE bot_id=$1 AND tool_id=$2""",
        child,
        tool,
        seed.owner,
    )
    same = await _call(
        app_pool, seed, claim, "crew.change", {"bot_id": str(child), "tools": ["send_money"]}
    )
    assert not same.is_error
    assert await grant(child) == ("ask", True, None, seed.owner)

    await database.execute(
        "UPDATE tool_grants SET effect='allow' WHERE bot_id=$1 AND tool_id=$2", seed.caller, tool
    )
    await database.execute(
        "UPDATE tool_grants SET effect='allow' WHERE bot_id=$1 AND tool_id=$2", child, tool
    )
    await database.execute(
        "UPDATE tool_grants SET effect='ask' WHERE bot_id=$1 AND tool_id=$2", seed.caller, tool
    )
    assert await effective(child) == "allow"  # the admin's direct grant stands on its own
    lowered = await _call(
        app_pool, seed, claim, "crew.change", {"bot_id": str(child), "tools": ["send_money"]}
    )
    assert not lowered.is_error
    assert await grant(child) == ("ask", False, seed.caller, None)
    await database.execute(
        "DELETE FROM tool_grants WHERE bot_id=$1 AND tool_id=$2", seed.caller, tool
    )
    assert await effective(child) is None


async def test_child_board_grants_need_policy_and_keep_approval(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    seed = await _seed(database)
    await database.execute("UPDATE tools SET name='board.report' WHERE id=$1", seed.tool)
    claim = _claim(seed, seed.owner)
    args: dict[str, object] = {
        "name": "Planner",
        "description": "Plan releases",
        "instructions": "Plan work.",
        "tools": ["board.report"],
    }
    off = Policy.resolve(overrides={"AllowProjectBoards": "false"})
    async with TenantScope(
        app_pool.raw_pool, TenantContext(seed.space, claim.user)
    ).begin() as work:
        assert (await crew_change(work, app_pool, claim, off, "crew.add", args)).is_error
    policy = Policy.resolve(overrides={"AllowProjectBoards": "true"})
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space, claim.user))
    async with scope.begin() as work:
        added = await crew_change(work, app_pool, claim, policy, "crew.add", args)
        assert not added.is_error
        child = UUID(cast(dict[str, str], added.result)["id"])
        assert (
            await work.connection.fetchval(
                "SELECT effect FROM effective_grants($1) WHERE tool_id=$2", child, seed.tool
            )
            == "ask"
        )
        await work.connection.execute(
            """UPDATE spaces SET settings=settings||'{"allow_project_boards":false}'::jsonb"""
        )
        denied = await crew_change(
            work,
            app_pool,
            claim,
            policy,
            "crew.change",
            {"bot_id": str(child), "tools": ["board.report"]},
        )
        assert denied.is_error
