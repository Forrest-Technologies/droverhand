"""A bot listed under Choose bots works in the sandbox of the bot that chose it."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_sandbox_execution_postgres import ScriptedProvider, Seed
from test_sandbox_execution_postgres import _seed as seed_call
from test_sandbox_takeover_postgres import _waiting_handover
from test_sandboxes_postgres import SyntheticProvider, _seed

from drover.bots.contracts import UpdateBotRequest
from drover.bots.service import Access, BotProblem, Bots
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import DEFAULT, Policy
from drover.sandboxes import (
    GovernedSandbox,
    SandboxAuthorizationError,
    SandboxBroker,
    SandboxCallStamp,
    SandboxRunContext,
    sandbox_tools,
)
from drover.sandboxes.execution import _screen_held
from drover.sandboxes.runtime import SandboxRefusal, SandboxRuntime
from drover.sandboxes.screen_control import held_for_bot
from drover.vault import Vault
from drover.worker.ledger import Claim
from drover.worker.tools import Governor

type Database = asyncpg.Connection[Any]
_OPEN: Mapping[str, object] = {"network": "allowlist", "allowedHosts": ["example.test"]}


async def _bot(
    database: Database,
    like: UUID,
    name: str,
    policy: str = "private",
    *,
    parent: UUID | None = None,
    settings: Mapping[str, object] | None = None,
) -> UUID:
    bot = uuid4()
    await database.execute(
        """INSERT INTO bots(id,space_id,parent_bot_id,name,handle,description_for_bots,
           instructions,model_connection_id,model,sandbox_policy,sandbox_settings,status,
           depth,created_by_user_id)
           SELECT $1,space_id,$4,$2,$7,'','',model_connection_id,model,$5,
             coalesce($6::jsonb,sandbox_settings),'active',CASE WHEN $4::uuid IS NULL THEN 0 ELSE 1 END,
             created_by_user_id FROM bots WHERE id=$3""",
        bot,
        name,
        like,
        parent,
        policy,
        None if settings is None else json.dumps(settings),
        name.lower(),
    )
    await database.execute(
        """INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance)
           SELECT space_id,$1::uuid,$1::uuid,0 FROM bots WHERE id=$1
           UNION ALL SELECT space_id,$1::uuid,$2::uuid,1 FROM bots WHERE id=$2""",
        bot,
        parent,
    )
    return bot


async def _share(database: Database, owner: UUID, *members: UUID) -> None:
    await database.execute("UPDATE bots SET sandbox_policy='named' WHERE id=$1", owner)
    await database.executemany(
        """INSERT INTO bot_sandbox_shares(space_id,bot_id,shared_with_bot_id)
           SELECT space_id,id,$2 FROM bots WHERE id=$1""",
        [(owner, member) for member in members],
    )


async def _owner(database: Database, bot: UUID) -> UUID:
    found = await database.fetchval("SELECT sandbox_owner($1)", bot)
    assert isinstance(found, UUID)
    return found


async def test_the_owner_rule_for_every_policy(database: Database, app_pool: DatabasePool) -> None:
    _, _, _, lead = await _seed(database, app_pool)
    private = await _bot(database, lead, "Private")
    none = await _bot(database, lead, "None", "none")
    chooser = await _bot(database, lead, "Chooser", "named")
    team = await _bot(database, lead, "Team", "subtree")
    child = await _bot(database, lead, "Child", "subtree", parent=team)
    alone = await _bot(database, lead, "Alone", parent=team)
    outside = await _bot(database, lead, "Outside")

    assert await _owner(database, child) == team
    await _share(database, lead, private, none, chooser, team)

    assert await _owner(database, lead) == lead
    assert await _owner(database, private) == lead
    assert await _owner(database, team) == lead
    # Only the chosen bot comes in. Its team keeps the sandbox they already share.
    assert await _owner(database, child) == team
    assert await _owner(database, alone) == alone
    assert await _owner(database, outside) == outside
    # A bot that chooses for its own sandbox, or has none, does not join another's.
    assert await _owner(database, chooser) == chooser
    assert await _owner(database, none) == none

    # A list counts only while the bot that made it shares by name and is still here.
    await database.execute("UPDATE bots SET sandbox_policy='private' WHERE id=$1", lead)
    assert await _owner(database, private) == private
    await database.execute(
        "UPDATE bots SET sandbox_policy='named',status='removed' WHERE id=$1", lead
    )
    assert await _owner(database, private) == private
    assert await _owner(database, team) == team


async def test_a_chosen_bot_works_in_the_owners_sandbox_with_its_settings(
    database: Database, app_pool: DatabasePool
) -> None:
    owner, _, space, lead = await _seed(database, app_pool)
    await database.execute(
        "UPDATE bots SET sandbox_settings=$2::jsonb WHERE id=$1", lead, json.dumps(_OPEN)
    )
    member = await _bot(database, lead, "Member", settings={"network": "off", "desktop": True})
    outside = await _bot(database, lead, "Outside")
    provider = SyntheticProvider()
    runtime = SandboxRuntime(
        app_pool, Vault([os.urandom(32)]), provider, DEFAULT, space, owner.user_id
    )
    await runtime.run(member, "true")
    await _share(database, lead, member)

    # The member's first use makes the owner's sandbox, and the owner then uses the same one.
    await runtime.run(member, "true")
    await runtime.run(lead, "true")
    await runtime.run(outside, "true")
    assert [spec.group_id for spec in provider.created] == [member, lead, outside]
    assert provider.created[1].network == "allowlist"
    assert provider.created[1].allowed_hosts == ("example.test",)
    assert (await runtime.status(member))["desktop"] is False

    # Its own earlier sandbox and files are left alone, and it goes back to them off the list.
    await database.execute("DELETE FROM bot_sandbox_shares WHERE bot_id=$1", lead)
    await runtime.run(member, "true")
    assert len(provider.created) == 3
    assert (await runtime.status(member))["desktop"] is True

    await _share(database, lead, member)
    await database.execute("UPDATE bots SET sandbox_policy='none' WHERE id=$1", member)
    with pytest.raises(SandboxRefusal, match="does not have a sandbox"):
        await runtime.run(member, "true")


async def test_a_held_screen_holds_for_every_chosen_bot_and_no_other(
    database: Database, app_pool: DatabasePool
) -> None:
    owner, _, space, lead = await _seed(database, app_pool)
    member = await _bot(database, lead, "Member", "subtree")
    child = await _bot(database, lead, "Child", "subtree", parent=member)
    await _share(database, lead, member)
    runtime = SandboxRuntime(
        app_pool, Vault([os.urandom(32)]), SyntheticProvider(), DEFAULT, space, owner.user_id
    )
    await runtime.run(lead, "true")
    held, call = await _waiting_handover(database, owner, space, member)

    async def running(bot: UUID) -> UUID:
        thread, run = uuid4(), uuid4()
        await database.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin)
               VALUES($1,$2,$3,$4,$3,'chat')""",
            thread,
            space,
            owner.user_id,
            bot,
        )
        await database.execute(
            """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,
               root_run_id,depth,status,tainted,attempt,last_event_seq)
               VALUES($1,$2,$3,$4,$5,'message',$1,0,'running',false,1,0)""",
            run,
            space,
            thread,
            bot,
            owner.user_id,
        )
        return run

    lead_run, member_run, child_run = [await running(bot) for bot in (lead, member, child)]
    for viewed in (lead, member):
        hold = (await runtime.status(viewed))["hold"]
        assert isinstance(hold, dict) and hold["runId"] == str(held)
        assert (await runtime._control_state(viewed)).pending == (call,)
    assert (await runtime.status(child))["hold"] is None
    scope = TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id))
    async with scope.begin() as work:
        assert await _screen_held(work, lead_run, uuid4())
        assert await _screen_held(work, member_run, uuid4())
        assert not await _screen_held(work, child_run, uuid4())

    # A person who takes live control of the screen stops both bots, not the member's team.
    await database.execute(
        """INSERT INTO sandbox_screen_controls(sandbox_id,space_id,user_id,session_id,viewer_id,expires_at)
           SELECT id,space_id,$2,$3,$3,now()+interval '1 minute' FROM sandboxes
            WHERE owner_bot_id=$1""",
        lead,
        owner.user_id,
        uuid4(),
    )
    async with scope.begin() as work:
        assert await held_for_bot(work, lead_run)
        assert await held_for_bot(work, member_run)
        assert not await held_for_bot(work, child_run)


async def _prepare(
    database: Database, pool: DatabasePool, broker: SandboxBroker, seed: Seed, environment: str
) -> bool:
    arguments: dict[str, object] = {"command": "printf worked", "environment": environment}
    await database.execute(
        "UPDATE tool_calls SET arguments=$2::jsonb WHERE id=$1", seed.call, json.dumps(arguments)
    )
    scope = TenantScope(pool.raw_pool, TenantContext(seed.space, seed.user))
    async with scope.begin() as work:
        prepared = await GovernedSandbox(broker).prepare(
            work,
            SandboxRunContext(
                seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1
            ),
            SandboxCallStamp(seed.call, seed.tool, "sandbox.run", seed.definition, arguments),
        )
        await work.commit()
    return prepared.taints_reads


async def test_a_call_reads_the_owners_network_and_names_only_bots_it_shares_with(
    database: Database, app_pool: DatabasePool
) -> None:
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), ScriptedProvider(), DEFAULT)
    seed = await seed_call(database, app_pool, broker)
    lead = await _bot(database, seed.bot, "Lead", settings=_OPEN)
    await _bot(database, seed.bot, "Outside")

    assert await _prepare(database, app_pool, broker, seed, "") is False
    for other in ("lead", "outside", "nobody"):
        with pytest.raises(SandboxAuthorizationError, match="does not share a sandbox"):
            await _prepare(database, app_pool, broker, seed, other)

    await _share(database, lead, seed.bot)
    # The owner's sandbox reaches the network, so what it prints is recorded as untrusted.
    assert await _prepare(database, app_pool, broker, seed, "") is True
    assert await _prepare(database, app_pool, broker, seed, "lead") is True
    assert await _prepare(database, app_pool, broker, seed, "@sandbox") is True
    with pytest.raises(SandboxAuthorizationError, match="does not share a sandbox"):
        await _prepare(database, app_pool, broker, seed, "outside")


async def test_screen_tools_and_secret_requests_follow_the_owners_sandbox(
    database: Database, app_pool: DatabasePool
) -> None:
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), ScriptedProvider(), DEFAULT)
    seed = await seed_call(database, app_pool, broker)
    lead = await _bot(database, seed.bot, "Lead", settings={"network": "off", "desktop": True})
    await database.execute(
        """UPDATE bots SET sandbox_settings='{"network":"off","desktop":false}'::jsonb WHERE id=$1""",
        seed.bot,
    )
    secret = next(
        tool
        for tool in sandbox_tools(broker.provider, broker.policy)
        if tool.name == "computer.ask_secret"
    )
    tool = await database.fetchval(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
           SELECT space_id,$1,id,'ask','current' FROM tools
            WHERE space_id=$2 AND name=$3 RETURNING tool_id""",
        seed.bot,
        seed.space,
        secret.name,
    )
    claim = Claim(seed.run, seed.space, seed.user, seed.owner, 1, seed.thread, seed.bot, seed.user)
    governor = Governor(app_pool, claim, sandbox=broker)
    async with claim.begin(app_pool) as work:
        grants = await governor.grants(work)
    assert "sandbox_run" in grants and "computer_ask_secret" not in grants

    await _share(database, lead, seed.bot)
    async with claim.begin(app_pool) as work:
        assert "computer_ask_secret" in await governor.grants(work)

    runtime = broker.for_user(seed.space, seed.user)
    await runtime.run(lead, "true")
    call = uuid4()
    arguments: dict[str, object] = {"label": "API key", "x": 12, "y": 34, "submit": True}
    await database.execute(
        """INSERT INTO tool_calls
           (id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,arguments,status,
            is_error,model_call_id,approval_request_id,tool_definition_hash)
           VALUES($1,$2,$3,$4,$5,$6,$7,$8::jsonb,'pending_approval',false,
            'secret-call','secret-approval',$9)""",
        call,
        seed.space,
        seed.user,
        seed.run,
        seed.thread,
        tool,
        secret.name,
        json.dumps(arguments),
        secret.definitionHash,
    )
    async with claim.begin(app_pool) as work:
        await GovernedSandbox(broker).bind_pending_hold(
            work,
            SandboxRunContext(
                seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1
            ),
            SandboxCallStamp(call, tool, secret.name, secret.definitionHash, arguments),
        )
        await work.commit()
    bound = await database.fetchval(
        """SELECT s.owner_bot_id FROM tool_calls c JOIN sandboxes s ON s.id=c.sandbox_id
            WHERE c.id=$1""",
        call,
    )
    assert bound == lead


async def test_saving_keeps_each_bot_in_one_sandbox(
    database: Database, app_pool: DatabasePool
) -> None:
    owner, _, space, lead = await _seed(database, app_pool)
    second = await _bot(database, lead, "Second")
    member = await _bot(database, lead, "Member")
    bots = Bots(app_pool, Policy.load({}))
    access = Access(space, owner.user_id)

    def named(*members: UUID) -> UpdateBotRequest:
        return UpdateBotRequest(sandboxPolicy="named", sandboxSharedWith=list(members))

    saved = await bots.update(access, lead, named(member))
    assert saved is not None and saved.sandboxSharedWith == [member]
    assert await _owner(database, member) == lead

    with pytest.raises(BotProblem, match="Member already uses Sandbox's sandbox"):
        await bots.update(access, second, named(member))
    with pytest.raises(BotProblem, match="This bot uses Sandbox's sandbox"):
        await bots.update(access, member, named(second))
    with pytest.raises(BotProblem, match="Sandbox chooses which bots share its own sandbox"):
        await bots.update(access, second, named(lead))
    # A refused save changed nothing, and saving the same list again is not a conflict.
    assert await _owner(database, second) == second
    assert await bots.update(access, lead, named(member)) is not None
    # An edit that says nothing about sharing keeps the list.
    kept = await bots.update(access, lead, UpdateBotRequest(name="Lead"))
    assert kept is not None and kept.sandboxSharedWith == [member]

    # A copy starts with nobody chosen: the member already works in the original's sandbox.
    copy = await bots.duplicate(access, lead)
    assert copy is not None
    assert copy.sandboxPolicy == "named" and copy.sandboxSharedWith == []

    # Another policy lets everyone go, and coming back to it starts from an empty list.
    assert await bots.update(access, lead, UpdateBotRequest(sandboxPolicy="private")) is not None
    assert await _owner(database, member) == member
    again = await bots.update(access, lead, UpdateBotRequest(sandboxPolicy="named"))
    assert again is not None and again.sandboxSharedWith == []
    assert await bots.update(access, second, named(member)) is not None
    assert await _owner(database, member) == second
