from __future__ import annotations

import asyncio
import json
import os
import secrets
from collections.abc import AsyncIterator, Mapping
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.routes import Authentication
from drover.accounts.service import Accounts
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem, problem_reply
from drover.policy import DEFAULT, Policy
from drover.sandboxes import retire_live_for_owners, sandbox_retention, sandbox_routes
from drover.sandboxes.protocol import (
    Button,
    Capabilities,
    Command,
    Entry,
    Handle,
    LetGo,
    Output,
    Picture,
    SandboxInfo,
    SecretPayload,
    Spec,
)
from drover.sandboxes.runtime import ControlState, SandboxRuntime
from drover.vault import Vault


class SyntheticProvider:
    kind = "synthetic"
    capabilities = Capabilities(
        desktop=True,
        networks=frozenset({"off", "allowlist"}),
        cpu_at_create=True,
        memory_at_create=True,
        can_lock_egress=True,
    )

    def __init__(self) -> None:
        self.created: list[Spec] = []
        self.commands: list[Command] = []
        self.inputs: list[Mapping[str, object]] = []
        self.down: set[str] = set()
        self.destroyed: list[str] = []
        self.paused: set[str] = set()
        self.resumed_handles: list[Handle] = []
        self.described: list[str] = []
        self.token = "synthetic-access-token"  # noqa: S105 - inert test credential
        self.secret_submissions: list[tuple[int, int, bool]] = []
        self.block_secret = False
        self.secret_failure: Exception | None = None
        self.secret_started = asyncio.Event()
        self.secret_release = asyncio.Event()
        self.run_started = asyncio.Event()
        self.network_policies: list[tuple[str, tuple[str, ...]]] = []

    async def create(self, spec: Spec) -> Handle:
        self.created.append(spec)
        return Handle(
            "provider-" + spec.idempotency_key.hex,
            spec.space_id,
            spec.group_id,
            self.token,
        )

    async def describe(self, handle: Handle) -> SandboxInfo:
        self.described.append(handle.provider_id)
        if handle.provider_id in self.destroyed:
            return SandboxInfo("gone")
        return SandboxInfo("stopped" if handle.provider_id in self.paused else "running")

    async def pause(self, handle: Handle) -> None:
        self.paused.add(handle.provider_id)

    async def needs_wake(self, handle: Handle) -> bool:
        return handle.provider_id in self.paused

    async def resume(self, handle: Handle, idle_seconds: int) -> Handle:
        assert idle_seconds > 0
        self.resumed_handles.append(handle)
        self.paused.discard(handle.provider_id)
        return handle

    async def restart(self, handle: Handle, idle_seconds: int) -> Handle:
        assert idle_seconds > 0
        return handle

    async def destroy(self, handle: Handle) -> None:
        self.destroyed.append(handle.provider_id)

    async def set_network_policy(
        self, handle: Handle, network: str, allowed_hosts: tuple[str, ...]
    ) -> Handle:
        self.network_policies.append((network, allowed_hosts))
        return handle

    async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        assert handle.access_token == self.token
        self.run_started.set()
        self.commands.append(command)
        yield Output("stdout", b"hello " + self.token.encode())
        yield Output("stderr", b"warning")
        yield Output("exit", exit_code=7)

    async def screen(self, handle: Handle) -> Picture:
        assert handle.access_token == self.token
        png = b"\x89PNG\r\n\x1a\n" + b"\0" * 8 + (2).to_bytes(4, "big") + (3).to_bytes(4, "big")
        return Picture(png, 2, 3)

    async def input(self, handle: Handle, action: Mapping[str, object]) -> LetGo | None:
        assert handle.access_token == self.token
        kind, button = action["kind"], str(action.get("button") or "left")
        self.inputs.append(action)
        if kind == "down":
            self.down.add(button)
        elif kind == "up":
            # ``down`` is the sandbox's own record of a press, which a real one keeps as a
            # marker file. A lift that checks it reports the button only when it was there.
            recorded = button in self.down
            self.down.discard(button)
            if action.get("recorded") and recorded:
                return (cast("Button", button),)
        elif kind == "release_held":
            self.down.clear()
        return None

    async def secret_input(self, handle: Handle, payload: SecretPayload) -> None:
        assert handle.access_token == self.token
        assert payload.value == "one-time-value"
        self.secret_started.set()
        if self.block_secret:
            await self.secret_release.wait()
        if self.secret_failure is not None:
            raise self.secret_failure
        self.secret_submissions.append((payload.x, payload.y, payload.submit))

    # The file calls and keep-alive of the provider protocol; nothing here uses them.
    async def keep_alive(self, handle: Handle, idle_seconds: int) -> None:
        del handle, idle_seconds

    async def read_file(self, handle: Handle, path: str) -> AsyncIterator[bytes]:
        del handle, path
        raise AssertionError("not used")
        yield b""

    async def write_file(self, handle: Handle, path: str, content: bytes) -> None:
        del handle, path, content
        raise AssertionError("not used")

    async def list_files(self, handle: Handle, path: str) -> list[Entry]:
        del handle, path
        raise AssertionError("not used")


class FailingStoreVault(Vault):
    async def store(
        self,
        work: TenantWork,
        space: UUID,
        user: UUID,
        kind: str,
        value: str,
        *,
        private: bool = False,
    ) -> UUID:
        del work, space, user, kind, value, private
        raise RuntimeError("synthetic vault failure")


@pytest.fixture(autouse=True)
async def clean_holds() -> AsyncIterator[None]:
    from drover.sandboxes.holds import HOLDS

    # The registry is the process's own: an app that stopped earlier in this run closed it.
    await HOLDS.reset()
    yield
    await HOLDS.reset()


async def _seed(
    database: asyncpg.Connection[Any], pool: DatabasePool
) -> tuple[Identity, Identity, UUID, UUID]:
    accounts = Accounts(pool)
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await accounts.register(
        f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), None
    )
    space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        space,
        member.user_id,
    )
    connection, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections
        (id,space_id,name,kind,auth_kind,credential_scope,status)
        VALUES($1,$2,'Sandbox','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
        model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
        VALUES($1,$2,'Sandbox','sandbox','','',$3,'model','private',
        '{"network":"off","desktop":true,"idleTimeoutMinutes":5,"size":"custom",
          "cpu":2,"memoryMb":512}'::jsonb,'active',0,$4)""",
        bot,
        space,
        connection,
        owner.user_id,
    )
    await database.execute(
        "INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance) VALUES($1,$2,$2,0)",
        space,
        bot,
    )
    return owner, member, space, bot


def _app(
    pool: DatabasePool, tickets: Tickets, vault: Vault, provider: SyntheticProvider
) -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        sandbox_routes(Authentication(Accounts(pool), tickets), pool, vault, provider, DEFAULT)
    )
    return app


def _client(app: FastAPI, tickets: Tickets, identity: Identity) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", identity)},
    )


async def test_removed_owner_sandbox_uses_bounded_recovery_retention(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    provider = SyntheticProvider()
    vault = Vault([os.urandom(32)])
    policy = Policy.resolve("self_hosted", {"MaxSandboxRetentionDays": "3"})
    runtime = SandboxRuntime(app_pool, vault, provider, policy, space, owner.user_id)
    await runtime.run(bot, "true")

    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        assert await retire_live_for_owners(work, [bot, bot], policy) == (bot,)
        await work.commit()
    row = await database.fetchrow(
        "SELECT state,retire_after-now() remaining FROM sandboxes WHERE owner_bot_id=$1", bot
    )
    assert row is not None and row["state"] == "retiring"
    assert row["remaining"] is not None
    assert 2.99 < row["remaining"].total_seconds() / 86400 <= 3

    assert sandbox_retention(DEFAULT).days == 7
    assert sandbox_retention(Policy.resolve("hosted", protected_keys=True)).days == 7
    assert sandbox_retention(policy).days == 3


async def test_sandbox_lifecycle_uses_synthetic_provider_and_hides_capabilities(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([os.urandom(32)])
    provider = SyntheticProvider()
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with (
        _client(app, tickets, owner) as owner_client,
        _client(app, tickets, member) as member_client,
    ):
        initial = await owner_client.get(path)
        assert initial.status_code == 200
        assert initial.json()["state"] == "none"
        assert initial.json()["hasSandbox"] is True
        refused = await member_client.get(path)
        # The reference server's own default body for a role that is too low, and an empty
        # answer for a bot that is not here.
        assert refused.status_code == 403
        assert refused.json() == {"status": 403, "title": "Forbidden"}
        missing = await owner_client.get(path.replace(str(bot), str(uuid4())))
        assert (missing.status_code, missing.content) == (404, b"")
        absent = await owner_client.post(path.replace(str(bot), str(uuid4())) + "/pause")
        assert (absent.status_code, absent.content) == (404, b"")
        # The previous server keeps the options under the bot editor, for owners and admins.
        assert (await member_client.get(path + "/options")).status_code == 403
        options = await owner_client.get(path + "/options")
        assert options.status_code == 200
        assert options.json() == {
            "available": True,
            "openNetwork": False,
            "maxIdleMinutes": 60,
            "desktop": True,
            "networks": ["off", "allowlist"],
            "pauseKeepsProcesses": True,
            "sizes": [
                {"name": "small", "label": "Small (1 core, 1 GB)", "cpu": 1, "memoryMb": 1024},
                {
                    "name": "standard",
                    "label": "Standard (2 cores, 2 GB)",
                    "cpu": 2,
                    "memoryMb": 2048,
                },
                {"name": "large", "label": "Large (4 cores, 8 GB)", "cpu": 4, "memoryMb": 8192},
            ],
            "maxCpu": None,
            "maxMemoryMb": None,
            "customSize": True,
            "terminal": False,
        }

        ran = await owner_client.post(path + "/commands", json={"command": "printf hello"})
        assert ran.status_code == 200, ran.text
        assert ran.json() == {
            "exitStatus": 7,
            "stdout": "hello [secret]",
            "stderr": "warning",
            "truncated": False,
            "timedOut": False,
            "newSandbox": True,
        }
        assert len(provider.created) == 1
        assert provider.created[0].cpu == 2 and provider.created[0].memory_mb == 512
        assert provider.commands[0].program == "/bin/bash"
        assert provider.commands[0].arguments == ("-l", "-c", "printf hello")
        assert provider.token not in ran.text and "provider-" not in ran.text

        await database.execute(
            """UPDATE bots SET sandbox_settings=sandbox_settings||
               '{"network":"allowlist","allowedHosts":["example.test"]}'::jsonb
               WHERE id=$1""",
            bot,
        )
        changed_network = await owner_client.post(
            path + "/commands", json={"command": "printf networked"}
        )
        assert changed_network.status_code == 200
        assert provider.network_policies == [("allowlist", ("example.test",))]
        applied = await database.fetchval(
            "SELECT applied_network FROM sandboxes WHERE owner_bot_id=$1", bot
        )
        assert json.loads(applied) == {
            "access": "allowlist",
            "allowedHosts": ["example.test"],
        }

        sandbox_id = await database.fetchval(
            "SELECT id FROM sandboxes WHERE owner_bot_id=$1 AND state='running'", bot
        )
        thread, run, tool, call = uuid4(), uuid4(), uuid4(), uuid4()
        await database.execute(
            """INSERT INTO threads
            (id,space_id,audience_user_id,bot_id,owner_user_id,origin)
            VALUES($1,$2,$3,$4,$3,'chat')""",
            thread,
            space,
            owner.user_id,
            bot,
        )
        await database.execute(
            """INSERT INTO runs
            (id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,depth,
             status,status_reason,tainted,attempt,last_event_seq)
            VALUES($1,$2,$3,$4,$5,'message',$1,0,'waiting','awaiting_takeover',false,0,0)""",
            run,
            space,
            thread,
            bot,
            owner.user_id,
        )
        await database.execute(
            """INSERT INTO tools
            (id,space_id,source_kind,name,title,description,input_schema,definition_hash,
             sensitivity,state,first_seen_at,last_seen_at)
            VALUES($1,$2,'builtin','computer.ask_secret','Secret','Secret','{}','ask-secret',
             'write','available',now(),now())""",
            tool,
            space,
        )
        await database.execute(
            """INSERT INTO tool_calls
            (id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,arguments,
             status,is_error,sandbox_id,secret_window_id,secret_window_title,secret_origin)
            VALUES($1,$2,$3,$4,$5,$6,'computer.ask_secret',$7::jsonb,
             'pending_approval',false,$8,'window-1','Sign in','https://example.test')""",
            call,
            space,
            owner.user_id,
            run,
            thread,
            tool,
            '{"label":"API key","x":20,"y":30,"submit":true}',
            sandbox_id,
        )
        card = await owner_client.post(path + "/secret-input/card", json={"toolCallId": str(call)})
        assert card.status_code == 200, card.text
        assert card.json()["label"] == "API key"
        assert card.json()["windowTitle"] == "Sign in"
        assert card.json()["screenshot"]
        provider.block_secret = True
        provider.run_started.clear()
        submission = asyncio.create_task(
            owner_client.post(
                path + "/secret-input",
                json={
                    "toolCallId": str(call),
                    "value": "one-time-value",
                    "x": 21,
                    "y": 31,
                },
            )
        )
        await asyncio.wait_for(provider.secret_started.wait(), timeout=2)
        try:
            assert not await database.fetchval(
                "SELECT true FROM sys.claim_runs('competing-worker',1)"
            )
            command_during_secret = asyncio.create_task(
                owner_client.post(path + "/commands", json={"command": "printf focused"})
            )
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(asyncio.shield(provider.run_started.wait()), timeout=0.05)
        finally:
            provider.secret_release.set()
        submitted = await submission
        assert (await command_during_secret).status_code == 200
        assert submitted.status_code == 204, submitted.text
        assert provider.secret_submissions == [(21, 31, True)]
        saved_call = await database.fetchrow(
            "SELECT status,result::text result FROM tool_calls WHERE id=$1", call
        )
        assert saved_call is not None and saved_call["status"] == "completed"
        assert saved_call["result"] == '{"typed": true}'
        # SecretInputService.Finish: ToolCompleted(id, "completed", false, the result's raw JSON, 0).
        finished = await database.fetch(
            "SELECT type,data::text data FROM run_events WHERE run_id=$1 ORDER BY seq", run
        )
        assert [row["type"] for row in finished][-2:] == ["tool.approved", "tool.completed"]
        assert json.loads(finished[-1]["data"]) == {
            "toolCallId": str(call),
            "outcome": "completed",
            "isError": False,
            "preview": '{"typed":true}',
            "durationMs": 0,
        }
        assert (
            await owner_client.post(
                path + "/secret-input",
                json={"toolCallId": str(call), "value": "one-time-value", "x": 21, "y": 31},
            )
        ).status_code == 409

        paused = await owner_client.post(path + "/pause")
        assert paused.json()["state"] == "paused"
        asleep = await owner_client.post(path + "/screen?wake=false")
        assert asleep.status_code == 409
        assert (await member_client.post(path + "/resume")).status_code == 403
        resumed = await owner_client.post(path + "/resume")
        assert resumed.status_code == 200 and resumed.json()["state"] == "running"
        assert provider.resumed_handles[-1].stored_key == sandbox_id
        recovery = provider.resumed_handles[-1].recovery_spec
        assert recovery is not None and recovery.idempotency_key == sandbox_id
        assert recovery.network == "allowlist" and recovery.allowed_hosts == ("example.test",)
        assert (await owner_client.post(path + "/pause")).status_code == 200
        screen = await owner_client.post(path + "/screen")
        assert screen.status_code == 200 and screen.headers["content-type"] == "image/png"
        assert screen.headers["cache-control"] == "no-store"

        # The provider stopped independently while the database still says running.
        provider_id = "provider-" + sandbox_id.hex
        provider.paused.add(provider_id)
        assert (await owner_client.post(path + "/screen?wake=false")).status_code == 409
        assert provider_id in provider.paused
        assert (await owner_client.post(path + "/screen")).status_code == 200
        assert provider_id not in provider.paused
        provider.paused.add(provider_id)
        recovered = await owner_client.post(path + "/commands", json={"command": "printf awake"})
        assert recovered.status_code == 200 and recovered.json()["newSandbox"] is False
        assert provider_id not in provider.paused and len(provider.created) == 1

        clicked = await owner_client.post(path + "/input", json={"kind": "click", "x": 2, "y": 3})
        assert clicked.status_code == 204
        assert provider.inputs == [{"kind": "click", "x": 2, "y": 3, "twice": False}]
        assert (await owner_client.post(path + "/restart")).status_code == 200
        assert (await member_client.post(path + "/rebuild")).status_code == 403
        rebuilt = await owner_client.post(path + "/rebuild")
        assert rebuilt.status_code == 200 and rebuilt.json()["state"] == "running"
        assert len(provider.created) == 2 and len(provider.destroyed) == 1
        off = await owner_client.post(path + "/turn-off")
        assert off.status_code == 200 and off.json()["state"] == "none"
        assert len(provider.destroyed) == 2

    sandbox = await database.fetchrow(
        "SELECT state,access_secret_id,provider_sandbox_id FROM sandboxes WHERE owner_bot_id=$1",
        bot,
    )
    assert sandbox is not None and sandbox["state"] == "destroyed"
    assert sandbox["access_secret_id"] is None
    audit = await database.fetchval(
        "SELECT string_agg(data::text,'') FROM audit_log WHERE target_kind='sandbox'"
    )
    assert "printf hello" not in audit
    assert provider.token not in audit
    assert "one-time-value" not in audit
    assert not await database.fetchval(
        "SELECT EXISTS(SELECT 1 FROM run_events WHERE data::text LIKE '%one-time-value%')"
    )


async def _secret_request(
    database: asyncpg.Connection[Any], owner: Identity, space: UUID, bot: UUID
) -> tuple[UUID, UUID]:
    """A run waiting on one secret input in the bot's running sandbox."""
    sandbox_id = await database.fetchval(
        "SELECT id FROM sandboxes WHERE owner_bot_id=$1 AND state='running'", bot
    )
    thread, run, tool, call = uuid4(), uuid4(), uuid4(), uuid4()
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
         depth,status,status_reason,tainted,attempt,last_event_seq)
        VALUES($1,$2,$3,$4,$5,'message',$1,0,'waiting','awaiting_takeover',false,0,0)""",
        run,
        space,
        thread,
        bot,
        owner.user_id,
    )
    tool = await database.fetchval(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
         definition_hash,sensitivity,state,first_seen_at,last_seen_at)
        VALUES($1,$2,'builtin','computer.ask_secret','Secret','Secret','{}','ask-secret',
         'write','available',now(),now())
        ON CONFLICT (space_id,tool_connection_id,name) DO UPDATE SET name=EXCLUDED.name
        RETURNING id""",
        tool,
        space,
    )
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
         arguments,status,is_error,sandbox_id,secret_window_id,secret_window_title,secret_origin)
        VALUES($1,$2,$3,$4,$5,$6,'computer.ask_secret',$7::jsonb,'pending_approval',false,$8,
         'window-1','Sign in','https://example.test')""",
        call,
        space,
        owner.user_id,
        run,
        thread,
        tool,
        '{"label":"API key","x":20,"y":30,"submit":true}',
        sandbox_id,
    )
    return run, call


async def test_a_refused_or_cancelled_secret_input_finishes_the_call_as_not_typed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """SecretInputService.TypeSecret: a refusal or a cancelled request finishes the call as
    {typed:false, note} and writes tool.approved and tool.completed, as a typed value does."""
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    provider = SyntheticProvider()
    app = _app(app_pool, tickets, Vault([os.urandom(32)]), provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with _client(app, tickets, owner) as client:
        assert (await client.post(path + "/commands", json={"command": "true"})).status_code == 200
        body = {"value": "one-time-value", "x": 21, "y": 31}

        async def finished(run: UUID, call: UUID, note: str) -> None:
            saved = await database.fetchrow(
                "SELECT status,result::text result FROM tool_calls WHERE id=$1", call
            )
            assert saved is not None and saved["status"] == "completed"
            assert json.loads(saved["result"]) == {"typed": False, "note": note}
            found = await database.fetch(
                "SELECT type,data::text data FROM run_events WHERE run_id=$1 ORDER BY seq", run
            )
            assert [row["type"] for row in found] == ["tool.approved", "tool.completed"]
            assert json.loads(found[1]["data"]) == {
                "toolCallId": str(call),
                "outcome": "completed",
                "isError": False,
                "preview": '{"typed":false,"note":"' + note + '"}',
                "durationMs": 0,
            }

        run, call = await _secret_request(database, owner, space, bot)
        provider.secret_failure = RuntimeError("the screen went away")
        refused = await client.post(path + "/secret-input", json={"toolCallId": str(call), **body})
        assert refused.status_code == 204, refused.text
        await finished(run, call, "The sandbox provider could not complete the request.")

        run, call = await _secret_request(database, owner, space, bot)
        provider.secret_failure = None
        provider.block_secret = True
        provider.secret_started.clear()
        provider.secret_release.clear()
        typing = asyncio.create_task(
            client.post(path + "/secret-input", json={"toolCallId": str(call), **body})
        )
        await asyncio.wait_for(provider.secret_started.wait(), timeout=5)
        typing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await typing
        await finished(run, call, "The value was not confirmed typed.")


async def test_successful_provider_create_is_compensated_when_vault_store_fails(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, space, bot = await _seed(database, app_pool)
    provider = SyntheticProvider()
    runtime = SandboxRuntime(
        app_pool,
        FailingStoreVault([os.urandom(32)]),
        provider,
        DEFAULT,
        space,
        owner.user_id,
    )

    with pytest.raises(RuntimeError, match="synthetic vault failure"):
        await runtime.run(bot, "printf hello")

    assert provider.destroyed == ["provider-" + provider.created[0].idempotency_key.hex]
    assert (
        await database.fetchval("SELECT state FROM sandboxes WHERE owner_bot_id=$1", bot)
        == "destroyed"
    )


@pytest.mark.parametrize("shared", [False, True])
async def test_handback_drains_screen_and_rejects_queued_input(
    database: asyncpg.Connection, app_pool: DatabasePool, shared: bool
) -> None:
    from fixed_authentication import FixedAuthentication
    from test_connectors_postgres import _seed as seed_handover

    from drover.connectors.routes import connector_routes
    from drover.sandboxes import SandboxBroker
    from drover.sandboxes.contracts import SandboxInput
    from drover.sandboxes.holds import HOLDS
    from drover.sandboxes.runtime import SandboxRefusal

    releasing, resume, checked = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class BlockingProvider(SyntheticProvider):
        fail = True

        async def input(self, handle: Handle, action: Mapping[str, object]) -> None:
            if action["kind"] == "release_held":
                if self.fail:
                    raise OSError("Synthetic release failure")
                releasing.set()
                await resume.wait()
            await super().input(handle, action)

    class ObservedRuntime(SandboxRuntime):
        async def _control_state(self, bot_id: UUID) -> ControlState:
            state = await super()._control_state(bot_id)
            checked.set()
            return state

    seed = await seed_handover(database)
    await database.execute(
        """UPDATE bots SET sandbox_policy='private',
             sandbox_settings='{"network":"off","desktop":true}'::jsonb WHERE id=$1""",
        seed.bot,
    )
    operator_bot = seed.bot
    if shared:
        operator_bot = uuid4()
        await database.execute("UPDATE bots SET sandbox_policy='subtree' WHERE id=$1", seed.bot)
        await database.execute(
            """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
                model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
               SELECT $1,space_id,'Child','child','','',model_connection_id,model,
                sandbox_policy,sandbox_settings,status,1,created_by_user_id FROM bots WHERE id=$2""",
            operator_bot,
            seed.bot,
        )
        await database.execute(
            """INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance)
               VALUES($1,$2,$2,0),($1,$2,$3,1)""",
            seed.space,
            operator_bot,
            seed.bot,
        )
    provider = BlockingProvider()
    vault = Vault([os.urandom(32)])
    runtime = ObservedRuntime(app_pool, vault, provider, DEFAULT, seed.space, seed.owner)
    await runtime.run(seed.bot, "echo synthetic")
    await runtime.input(seed.bot, SandboxInput(kind="down", x=10, y=20), operator=True)
    held_on = await database.fetchval(
        "SELECT id FROM sandboxes WHERE owner_bot_id=$1 AND state='running'", seed.bot
    )
    assert HOLDS.is_held_on(seed.space, held_on)
    holds = "SELECT count(*) FROM sandbox_pointer_holds WHERE sandbox_id=$1"
    assert await database.fetchval(holds, held_on) == 1
    checked.clear()
    app = FastAPI()
    app.add_exception_handler(Problem, problem_reply)
    app.include_router(
        connector_routes(
            FixedAuthentication(Identity(seed.owner, uuid4(), "owner"), app_pool),
            app_pool,
            Tickets([Fernet.generate_key()]),
            screens=SandboxBroker(app_pool, vault, provider, DEFAULT),
        )
    )
    path = f"/api/spaces/{seed.space}/tool-calls/{seed.call}/handback"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        failure = await client.post(path, json={"done": True})
        assert failure.status_code == 409 and "mouse button" in failure.json()["title"]
        assert (
            await database.fetchval("SELECT status FROM tool_calls WHERE id=$1", seed.call)
            == "pending_approval"
        )
        provider.fail = False
        async with asyncio.timeout(10):
            returning = asyncio.create_task(client.post(path, json={"done": True}))
            await releasing.wait()
            pending = asyncio.create_task(
                runtime.input(operator_bot, SandboxInput(kind="click", x=2, y=4), operator=True)
            )
            await checked.wait()
            resume.set()
            assert (await returning).status_code == 200
            with pytest.raises(SandboxRefusal, match="screen changed"):
                await pending
        assert [action["kind"] for action in provider.inputs] == ["down", "release_held"]
        assert not HOLDS.is_held_on(seed.space, held_on)
        # The hand-back let go of every button, and the server's record of them went with it.
        assert await database.fetchval(holds, held_on) == 0
        assert (await client.post(path, json={"done": True})).status_code == 409
        assert len(provider.inputs) == 2


async def test_operator_input_reserves_release_capacity_and_recovers_after_cancellation(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from drover.sandboxes.contracts import SandboxInput

    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, Vault([os.urandom(32)]), SyntheticProvider())
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/input"
    entered: asyncio.Queue[str] = asyncio.Queue()
    resume = asyncio.Event()

    async def block(
        self: SandboxRuntime,
        bot_id: UUID,
        body: SandboxInput,
        *,
        operator: bool = False,
        session: UUID | None = None,
    ) -> None:
        assert operator and session
        entered.put_nowait(body.kind)
        await resume.wait()

    monkeypatch.setattr(SandboxRuntime, "input", block)
    async with (
        _client(app, tickets, owner) as client,
        asyncio.timeout(15),
        asyncio.TaskGroup() as tg,
    ):
        for kind in ("move", "up"):
            body = {"kind": kind, "x": 4, "y": 5}
            tasks = [tg.create_task(client.post(path, json=body)) for _ in range(4)]
            for _ in tasks:
                assert await entered.get() == kind
            refused = await client.post(path, json=body)
            assert refused.status_code == 409
            assert refused.json()["title"].startswith("Too much input")
            tasks[0].cancel()
            await asyncio.gather(tasks[0], return_exceptions=True)
            tg.create_task(client.post(path, json=body))
            assert await entered.get() == kind
        resume.set()


@pytest.mark.parametrize("operation", ["pause", "restart"])
async def test_power_change_invalidates_operator_input(
    database: asyncpg.Connection, app_pool: DatabasePool, operation: str
) -> None:
    from drover.sandboxes.contracts import SandboxInput
    from drover.sandboxes.runtime import SandboxRefusal

    owner, _, space, bot = await _seed(database, app_pool)
    provider = SyntheticProvider()
    checked, release = asyncio.Event(), asyncio.Event()

    class DelayedRuntime(SandboxRuntime):
        async def _acquire(
            self, bot_id: UUID, *, create: bool, wake: bool = False, end_action: str | None = None
        ) -> tuple[asyncpg.Record | None, Handle | None]:
            acquired = await super()._acquire(
                bot_id, create=create, wake=wake, end_action=end_action
            )
            if not create:
                checked.set()
                await release.wait()
            return acquired

    vault = Vault([os.urandom(32)])
    power = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    operator = DelayedRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await power.run(bot, "echo synthetic")
    async with asyncio.timeout(10):
        pending = asyncio.create_task(
            operator.input(bot, SandboxInput(kind="click", x=2, y=4), operator=True)
        )
        await checked.wait()
        try:
            if operation == "pause":
                await power.pause(bot)
            else:
                await power.restart(bot)
        finally:
            release.set()
        with pytest.raises(SandboxRefusal, match="screen changed"):
            await pending
    assert not provider.inputs


async def test_a_resume_records_when_the_sandbox_pauses_again(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    # SandboxBroker.AdvanceAfterApply: a resume anchors the row's pause time to the moment the
    # provider was asked plus the idle time, so the sweeper pauses a sandbox nobody then uses.
    owner, _, space, bot = await _seed(database, app_pool)
    provider = SyntheticProvider()
    runtime = SandboxRuntime(
        app_pool, Vault([os.urandom(32)]), provider, DEFAULT, space, owner.user_id
    )
    await runtime.run(bot, "true")
    # As the sweeper leaves a sandbox it paused: no pause time.
    await database.execute(
        "UPDATE sandboxes SET state='paused',expires_at=NULL WHERE owner_bot_id=$1", bot
    )
    provider.paused.add(
        await database.fetchval(
            "SELECT provider_sandbox_id FROM sandboxes WHERE owner_bot_id=$1", bot
        )
    )
    assert (await runtime.resume(bot))["state"] == "running"
    left = await database.fetchval(
        "SELECT extract(epoch FROM expires_at-now()) FROM sandboxes WHERE owner_bot_id=$1", bot
    )
    # The seeded bot's idle time is five minutes.
    assert left is not None and 295 < float(left) <= 300

    # A row whose pause time has passed (a person's pause) moves to the new deadline too, and
    # one that already says later keeps it.
    await database.execute(
        "UPDATE sandboxes SET expires_at=now()-interval '1 hour' WHERE owner_bot_id=$1", bot
    )
    await runtime.resume(bot)
    left = await database.fetchval(
        "SELECT extract(epoch FROM expires_at-now()) FROM sandboxes WHERE owner_bot_id=$1", bot
    )
    assert left is not None and 295 < float(left) <= 300
    await database.execute(
        "UPDATE sandboxes SET expires_at=now()+interval '1 hour' WHERE owner_bot_id=$1", bot
    )
    await runtime.restart(bot)
    left = await database.fetchval(
        "SELECT extract(epoch FROM expires_at-now()) FROM sandboxes WHERE owner_bot_id=$1", bot
    )
    assert left is not None and float(left) > 3500


@pytest.mark.parametrize("action", ["run", "resume", "screen", "turn_off"])
async def test_changed_provider_reserves_fresh_sandbox_only_on_use(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, action: str
) -> None:
    from drover.sandboxes.runtime import SandboxRefusal

    owner, _, space, bot = await _seed(database, app_pool)
    provider = SyntheticProvider()
    vault = Vault([os.urandom(32)])
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.run(bot, "true")
    original = provider.created[0].idempotency_key
    await database.execute(
        """UPDATE sandboxes SET provider='previous',state='paused',applied_network=NULL
           WHERE id=$1""",
        original,
    )
    with pytest.raises(SandboxRefusal):
        await runtime.screen(bot, wake=False)
    assert len(provider.created) == 1
    if action == "turn_off":
        await runtime.turn_off(bot)
        assert len(provider.created) == 1
        assert not provider.destroyed
        assert (
            await database.fetchval("SELECT state FROM sandboxes WHERE id=$1", original)
            == "retiring"
        )
        return
    if action == "run":
        await runtime.run(bot, "true")
    elif action == "resume":
        await runtime.resume(bot)
    else:
        await runtime.screen(bot, wake=True)
    assert len(provider.created) == 2
    assert not provider.destroyed
    assert not provider.network_policies
    assert all(h.provider_id != "provider-" + original.hex for h in provider.resumed_handles)
    assert await database.fetchval(
        """SELECT state='retiring' AND retire_after>now() AND access_secret_id IS NOT NULL
           FROM sandboxes WHERE id=$1""",
        original,
    )
    await runtime.run(bot, "true")
    assert len(provider.created) == 2
