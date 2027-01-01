"""A phone tool's authority reads that its call is running, nothing more.

The reference runs a phone tool inside its call (RunGovernor.InvokeTool, PhoneTools): the call is
in progress and its grant still allows it. Whether a person approved it or a rule check cleared
it (ToolCall.ClearedAt) does not change that, so both the worker's own check and the cellular
relay's accept a running call a rule check cleared, and refuse one that is no longer running.
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import asyncpg
import pytest
from test_connectors_postgres import _seed
from test_voice import _CountingCellularBridge, _CountingPhoneProvider

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import DEFAULT
from drover.vault import Vault
from drover.voice.protocols import PhoneCallDetails, PhoneProvider
from drover.voice.relay import CellularRelayServer
from drover.voice.tools import (
    PhoneToolContext,
    PhoneToolError,
    PhoneToolHandlers,
    _require_authority,
)
from drover.worker.remote import phone_failure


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


@pytest.mark.parametrize(
    ("provider", "ready", "expected"),
    [
        (None, False, "bland"),
        (None, True, "ambiguous"),
        (None, False, "revoked"),
        (None, False, "offline"),
        ("bland", True, "bland"),
        ("cellular", True, "cellular"),
        ("unknown", True, "unavailable"),
    ],
)
async def test_only_a_ready_sim_competes_with_a_ready_phone_connection(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    provider: str | None,
    ready: bool,
    expected: str,
) -> None:
    context = await _running_phone_call(database, False)
    await database.execute("UPDATE tools SET name='phone.call' WHERE name='phone.status'")
    await database.execute(
        "UPDATE tool_calls SET tool_name='phone_call' WHERE id=$1", context.tool_call
    )
    vault = Vault([secrets.token_bytes(32)])
    scope = TenantScope(app_pool.raw_pool, TenantContext(context.space, context.user))
    async with scope.begin() as work:
        secret = await vault.store(
            work, context.space, context.user, "phone_caller_key", secrets.token_hex()
        )
        await work.connection.execute(
            """INSERT INTO phone_connections(id,space_id,kind,key_secret_id,status)
               VALUES($1,$2,'bland',$3,'ready')""",
            uuid4(),
            context.space,
            secret,
        )
        await work.commit()

    class Bridge(_CountingCellularBridge):
        checked = False

        async def ready(self, current: PhoneToolContext) -> bool:
            assert current == context
            self.checked = True
            if expected == "revoked":
                await database.execute(
                    "UPDATE tool_calls SET status='completed' WHERE id=$1", current.tool_call
                )
            if expected == "offline":
                raise PhoneToolError("The cellular API relay is unavailable.")
            return ready

    bridge = Bridge()
    bland = _CountingPhoneProvider()
    bland.kind = "bland"
    handlers = PhoneToolHandlers(
        app_pool, vault, DEFAULT, {"bland": cast(PhoneProvider, bland)}, bridge
    )
    args = {"phone_number": "+14155550123", "task": "Ask for hours"}
    if provider:
        args["provider"] = provider
    try:
        async with scope.begin() as work:
            prepared = await handlers.prepare(work, context, "phone.call", args)
            assert not bridge.checked
        result = await handlers.invoke(prepared)
    except PhoneToolError as error:
        assert (
            phone_failure(error)
            == {
                "revoked": "This phone tool is no longer authorized.",
                "offline": "The cellular API relay is unavailable.",
                "ambiguous": "More than one phone provider can place calls. Name one.",
                "unavailable": "The requested phone provider is not ready in this space.",
            }[expected]
        )
    else:
        assert result.value["provider"] == expected
    assert bridge.checked == (provider is None)
    assert bland.placed == int(expected == "bland")
    assert bridge.placed == int(expected == "cellular")
    if expected == "cellular":
        assert result.value["max_duration_minutes"] == 10
        assert "phone_status" in str(result.value["note"])
    if expected == "bland":
        assert "phone_status" in str(result.value["note"])


@pytest.mark.parametrize(
    "scenario",
    ["status", "transcript", "revoked", "expired", "busy", "retry", "offline", "mismatch"],
)
async def test_one_authorized_read_follows_the_placed_call_without_redial(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    scenario: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = await _running_phone_call(database, False)
    tool = "phone.transcript" if scenario == "transcript" else "phone.status"
    await database.execute("UPDATE tools SET name=$1 WHERE name='phone.status'", tool)
    await database.execute(
        "UPDATE tool_calls SET tool_name=$1 WHERE id=$2", tool, context.tool_call
    )
    vault = Vault([secrets.token_bytes(32)])
    scope = TenantScope(app_pool.raw_pool, TenantContext(context.space, context.user))
    async with scope.begin() as work:
        secret = await vault.store(
            work, context.space, context.user, "phone_caller_key", secrets.token_hex()
        )
        await work.connection.execute(
            """INSERT INTO phone_connections(id,space_id,kind,key_secret_id,status)
               VALUES($1,$2,'bland',$3,'ready')""",
            uuid4(),
            context.space,
            secret,
        )
        await work.connection.execute(
            """INSERT INTO phone_calls(id,space_id,audience_user_id,bot_id,thread_id,run_id,
               principal_user_id,provider_kind,provider_call_id,phone_number,task_summary,status,created_at)
               VALUES($1,$2,$3,$4,$5,$6,$3,'bland','outbound','+14155550123','Hours','queued',
                 now()-CASE WHEN $7 THEN interval '1 hour' ELSE interval '0 seconds' END)""",
            uuid4(),
            context.space,
            context.user,
            context.bot,
            context.thread,
            context.run,
            scenario == "expired",
        )
        await work.commit()

    class Provider(_CountingPhoneProvider):
        reads = 0

        async def get_call(self, key: str, call_id: str) -> PhoneCallDetails:
            assert call_id == "outbound"
            self.reads += 1
            assert self.reads <= 3
            if scenario == "offline" or (scenario == "retry" and self.reads == 1):
                raise TimeoutError
            if scenario == "busy":
                return PhoneCallDetails(call_id, "no_answer", False, None, None, None, ())
            if scenario == "mismatch":
                return PhoneCallDetails("other", "completed", True, None, None, None, ())
            if self.reads == 1:
                return PhoneCallDetails(call_id, "in_progress", False, None, None, None, ())
            return PhoneCallDetails(call_id, "completed", True, 7, "voicemail", "No answer", ())

    async def pause(delay: float) -> None:
        assert 0 < delay <= 10
        if scenario == "revoked":
            await database.execute(
                "UPDATE tool_calls SET status='completed' WHERE id=$1", context.tool_call
            )

    monkeypatch.setattr("drover.voice.tools._pause", pause)
    provider = Provider()
    handlers = PhoneToolHandlers(app_pool, vault, DEFAULT, {"bland": cast(PhoneProvider, provider)})
    async with scope.begin() as work:
        prepared = await handlers.prepare(work, context, tool, {"call_id": "outbound"})
    if scenario in {"revoked", "offline", "mismatch"}:
        with pytest.raises(PhoneToolError):
            await handlers.invoke(prepared)
        assert provider.reads == (3 if scenario == "offline" else 1)
    else:
        result = await handlers.invoke(prepared)
        expected = {"busy": "no_answer", "expired": "in_progress"}.get(scenario, "completed")
        assert result.value["status"] == expected
        assert (
            await database.fetchval("SELECT status FROM phone_calls WHERE run_id=$1", context.run)
            == expected
        )
        if expected == "completed":
            assert provider.reads == 2
            assert result.value["duration_seconds"] == 7
            assert result.value["answered_by"] == "voicemail"
            assert result.taints_run
        else:
            assert provider.reads == 1
    assert provider.placed == 0


@pytest.mark.parametrize("tool", ["phone.status", "phone.transcript"])
async def test_sim_read_follows_queue_with_live_transcript_and_final_status(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
) -> None:
    context = await _running_phone_call(database, False)
    await database.execute("UPDATE tools SET name=$1 WHERE name='phone.status'", tool)
    await database.execute(
        "UPDATE tool_calls SET tool_name=$1 WHERE id=$2", tool, context.tool_call
    )
    call_id = f"sim-{uuid4().hex}"
    await database.execute(
        """INSERT INTO phone_calls(id,space_id,audience_user_id,bot_id,thread_id,run_id,
            principal_user_id,provider_kind,provider_call_id,phone_number,task_summary,status)
            VALUES($1,$2,$3,$4,$5,$6,$3,'cellular',$7,'+14155550123','Hours','queued')""",
        uuid4(),
        context.space,
        context.user,
        context.bot,
        context.thread,
        context.run,
        call_id,
    )
    connected = "2026-12-31T17:00:00+00:00"

    class Bridge(_CountingCellularBridge):
        reads = 0

        async def get_call(self, current: PhoneToolContext, call_id: str) -> PhoneCallDetails:
            assert current == context
            self.reads += 1
            if self.reads == 1:
                return PhoneCallDetails(call_id, "queued", False, None, None, None, ())
            if self.reads == 2:
                return PhoneCallDetails(call_id, "in_progress", False, 7, None, None, (), connected)
            assert self.reads == 3
            return PhoneCallDetails(
                call_id, "failed", True, 58, None, None, (), connected, "time_limit"
            )

    async def pause(delay: float) -> None:
        assert 0 < delay <= 10

    monkeypatch.setattr("drover.voice.tools._pause", pause)
    bridge = Bridge()
    handlers = PhoneToolHandlers(app_pool, Vault([secrets.token_bytes(32)]), DEFAULT, {}, bridge)
    scope = TenantScope(app_pool.raw_pool, TenantContext(context.space, context.user))
    async with scope.begin() as work:
        prepared = await handlers.prepare(work, context, tool, {"call_id": call_id})
    result = await handlers.invoke(prepared)
    assert not result.value["follow_up_timed_out"]
    assert result.value["connected_at"] == connected
    assert bridge.placed == 0
    if tool == "phone.status":
        assert result.value["status"] == "failed" and result.value["end_reason"] == "time_limit"
        assert result.value["duration_seconds"] == 58
    else:
        assert result.value["status"] == "in_progress" and result.value["end_reason"] is None
        assert result.taints_run
