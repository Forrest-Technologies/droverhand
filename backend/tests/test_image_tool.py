from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest

from drover.agents import ToolCallRequest
from drover.catalog import builtins
from drover.data import DatabasePool
from drover.files.settings import FileSettings
from drover.policy import DEFAULT
from drover.providers import ProviderConfig
from drover.rules.types import RuleDecision
from drover.worker.image import ImageTool
from drover.worker.ledger import Claim
from drover.worker.publication import PendingFile
from drover.worker.tools import Governor


async def _seed(database: asyncpg.Connection) -> tuple[Claim, UUID, UUID, UUID]:
    user, space, connection, bot, tool, thread, run, call, reply = (uuid4() for _ in range(9))
    image = next(item for item in builtins() if item.name == "image.create")
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,
               email_confirmed,security_stamp,concurrency_stamp,phone_number_confirmed,
               two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,'image','IMAGE','image@test','IMAGE@TEST',true,$2,$3,false,false,false,0)""",
        user,
        uuid4().hex,
        uuid4().hex,
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug,settings) VALUES($1,'personal','Images',$2,'{}')",
        space,
        f"images-{space.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        space,
        user,
    )
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,base_url,auth_kind,
               credential_scope,default_model,status)
           VALUES($1,$2,'Images','openai_compatible','https://images.invalid/v1',
                  'none','space','picture-model','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,
               capabilities,pricing,state,last_seen_at)
           VALUES($1,$2,'picture-model','Picture model',
                  '{"image_generation":true}',
                  '{"image_per_generation":0.03,"currency":"USD"}',
                  'available',now())""",
        space,
        connection,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
               model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Painter','painter','','Paint.',$3,'picture-model','none','active',0,$4)""",
        bot,
        space,
        connection,
        user,
    )
    await database.execute(
        """INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance)
           VALUES($1,$2,$2,0)""",
        space,
        bot,
    )
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
               definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           VALUES($1,$2,'builtin','image.create','Create image','Create one image.','{}',
                  $3,'write','available',now(),now())""",
        tool,
        space,
        image.definitionHash,
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,
               granted_by_user_id,is_direct)
           VALUES($1,$2,$3,'allow','current',$4,true)""",
        space,
        bot,
        tool,
        user,
    )
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,
               last_activity_at)
           VALUES($1,$2,$3,$4,$3,'chat',now())""",
        thread,
        space,
        user,
        bot,
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
               depth,status,status_reason,tainted,attempt,lease_owner,lease_expires_at,last_event_seq)
           VALUES($1,$2,$3,$4,$5,'message',$1,0,'running','working',false,1,'image-worker',
                  now()+interval '5 minutes',0)""",
        run,
        space,
        thread,
        bot,
        user,
    )
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,
               tool_name,arguments,status,is_error,started_at,tool_definition_hash)
           VALUES($1,$2,$3,$4,$5,$6,'image.create','{}','running',false,now(),$7)""",
        call,
        space,
        user,
        run,
        thread,
        tool,
        image.definitionHash,
    )
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
               author_bot_id,run_id,parts)
           VALUES($1,$2,$3,$4,1,'assistant',$5,$6,$7::jsonb)""",
        reply,
        space,
        user,
        thread,
        bot,
        run,
        json.dumps([{"type": "tool_call", "tool_call_id": str(call)}]),
    )
    return Claim(run, space, user, "image-worker", 1, thread, bot, user), call, reply, tool


def _png() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (16).to_bytes(4, "big") * 2


async def test_image_tool_enforces_review_meters_and_attaches_one_bounded_file(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    tmp_path: Path,
) -> None:
    claim, call, reply, tool = await _seed(database)
    generated: list[tuple[str, str, int]] = []

    async def fake(config: ProviderConfig, prompt: str, transparent: bool, limit: int) -> bytes:
        assert not transparent
        generated.append((config.model, prompt, limit))
        return _png()

    image = ImageTool(
        app_pool,
        None,
        FileSettings(root=tmp_path, max_file_bytes=1024, max_space_bytes=4096),
        DEFAULT,
        fake,
    )
    result = await image.create(
        claim,
        call,
        reply,
        {
            "prompt": "A careful technical illustration",
            "size": "1536x1024",
            "caption": "  Generated\n illustration  ",
        },
    )
    assert isinstance(result, PendingFile)
    assert not await database.fetchval("SELECT true FROM files WHERE message_id=$1", reply)
    async with claim.begin(app_pool) as work:
        assert await result.attach(work)
        await work.commit()
    await result.cleanup()
    result = result.outcome
    assert not result.is_error
    assert generated == [("picture-model", "A careful technical illustration", 1024)]
    assert isinstance(result.result, dict)
    raw_file_id = result.result.get("file_id")
    assert isinstance(raw_file_id, str)
    file_id = UUID(raw_file_id)
    stored = await database.fetchrow("SELECT * FROM files WHERE id=$1", file_id)
    assert stored is not None
    assert stored["message_id"] == reply
    assert stored["created_by_bot_id"] == claim.bot
    assert stored["created_by_user_id"] is None
    assert stored["reading_note"] == "Generated illustration"
    parts = json.loads(
        await database.fetchval("SELECT parts::text FROM messages WHERE id=$1", reply)
    )
    assert parts[-1]["type"] == "image"
    assert parts[-1]["tool_call_id"] == str(call)
    usage = await database.fetchrow("SELECT * FROM usage_records WHERE run_id=$1", claim.run)
    assert usage is not None and usage["cost"] == Decimal("0.03")
    assert (
        await database.fetchval("SELECT usage->>'model_calls' FROM runs WHERE id=$1", claim.run)
        == "1"
    )

    await database.execute(
        "UPDATE tool_grants SET review_state='needs_review' WHERE bot_id=$1 AND tool_id=$2",
        claim.bot,
        tool,
    )
    denied = await image.create(claim, call, reply, {"prompt": "Try again"})
    assert not isinstance(denied, PendingFile) and denied.is_error
    assert len(generated) == 1


@pytest.mark.parametrize("stop", ["block", "redact", "cancel"])
async def test_no_publication_after_veto(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stop: str,
) -> None:
    claim, call, reply, tool = await _seed(database)

    async def fake(config: ProviderConfig, prompt: str, transparent: bool, limit: int) -> bytes:
        return _png()

    image = ImageTool(
        app_pool,
        None,
        FileSettings(root=tmp_path, max_file_bytes=1024, max_space_bytes=4096),
        DEFAULT,
        fake,
    )
    governor = Governor(app_pool, claim)
    async with claim.begin(app_pool) as work:
        grant = (await governor.grants(work))["image_create"]
    pending = await image.create(claim, call, reply, {"prompt": "A drawing"})
    assert isinstance(pending, PendingFile)
    if stop == "cancel":
        await database.execute("UPDATE runs SET cancel_requested_at=now() WHERE id=$1", claim.run)
    else:

        async def veto(*args: object, **kwargs: object) -> RuleDecision:
            assert kwargs["after"]
            return RuleDecision(
                "redact" if stop == "redact" else "block", "test", uuid4(), "test", redacted_json={}
            )

        monkeypatch.setattr("drover.worker.tools.tool_rule", veto)
    request = ToolCallRequest(str(claim.run), "call", str(tool), grant.model_name, {}, False)
    try:
        outcome = await governor._external(
            grant, request, call, pending.outcome, False, pending=pending
        )
        assert outcome.is_error or outcome.result == {}
    finally:
        await pending.cleanup()
    assert not await database.fetchval("SELECT true FROM files WHERE thread_id=$1", claim.thread)
    assert (
        await database.fetchval("SELECT jsonb_array_length(parts) FROM messages WHERE id=$1", reply)
        == 1
    )
