"""PostgreSQL proof that broker tokens resolve only live tenant-owned sandboxes."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import asyncpg

from drover.data import DatabasePool
from drover.egress.directory import EgressDirectory
from drover.egress.tokens import EgressTokens
from drover.policy import DEFAULT


async def test_directory_verifies_before_tenant_lookup_and_reads_current_rules(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    user, space, model, bot, sandbox = (uuid4() for _ in range(5))
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,
               email_confirmed,security_stamp,concurrency_stamp,phone_number_confirmed,
               two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,'egress','EGRESS','egress@test','EGRESS@TEST',true,$2,$3,false,false,false,0)""",
        user,
        uuid4().hex,
        uuid4().hex,
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'personal','Egress',$2)",
        space,
        f"egress-{space.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        space,
        user,
    )
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES($1,$2,'Model','openai','none','space','ready')""",
        model,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
               model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
           VALUES($1,$2,'Egress','egress','','',$3,'model','private',
                  '{"network":"allowlist","allowedHosts":["api.example.test"]}',
                  'active',0,$4)""",
        bot,
        space,
        model,
        user,
    )
    await database.execute(
        """INSERT INTO sandboxes(id,space_id,owner_bot_id,policy,provider,
               provider_sandbox_id,state)
           VALUES($1,$2,$3,'private','docker','container','running')""",
        sandbox,
        space,
        bot,
    )
    tokens = EgressTokens([b"e" * 32])
    directory = EgressDirectory(app_pool, tokens, DEFAULT)
    token = tokens.issue(sandbox)

    assert await directory.find(sandbox, "wrong") is None
    grant = await directory.find(sandbox, token)
    assert grant is not None
    assert grant.space_id == space
    assert grant.network.access == "allowlist"
    assert grant.network.allowed_hosts == ("api.example.test",)

    await database.execute("UPDATE sandboxes SET state='paused' WHERE id=$1", sandbox)
    assert await directory.find(sandbox, token) is not None
    await database.execute("UPDATE sandboxes SET state='destroyed' WHERE id=$1", sandbox)
    assert await directory.find(sandbox, token) is None
