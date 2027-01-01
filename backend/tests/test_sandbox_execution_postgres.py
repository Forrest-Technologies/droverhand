from __future__ import annotations

import json
import os
import secrets
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest

from drover.accounts.service import Accounts
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files.service import Files, StoredFile
from drover.files.settings import FileSettings
from drover.policy import DEFAULT, Policy
from drover.redaction import Secrets
from drover.sandboxes import (
    GovernedSandbox,
    SandboxAuthorizationError,
    SandboxBroker,
    SandboxCallStamp,
    SandboxRunContext,
    SandboxSharedFile,
    ensure_sandbox_tools,
    sandbox_tools,
    stage_sandbox_output,
)
from drover.sandboxes import runtime as runtime_module
from drover.sandboxes.contracts import SandboxInput
from drover.sandboxes.execution import PreparedSandboxInvocation, SandboxInvocationResult
from drover.sandboxes.locks import CommandLimits, CommandLocks
from drover.sandboxes.protocol import (
    Capabilities,
    Command,
    Entry,
    Handle,
    HeldButtonsError,
    Output,
    Picture,
    SandboxInfo,
    SandboxPathMissingError,
    SecretPayload,
    Spec,
)
from drover.sandboxes.runtime import SandboxRefusal
from drover.vault import Vault
from drover.worker.ledger import Claim
from drover.worker.publication import PendingFile
from drover.worker.tool_output import LiveToolOutput


class ScriptedProvider:
    kind = "scripted"
    capabilities = Capabilities(desktop=True, networks=frozenset({"off"}))

    def __init__(self) -> None:
        self.commands: list[Command] = []
        self.inputs: list[Mapping[str, object]] = []
        self.stdout = b"worked"
        self.stderr = b""
        self.exit_code = 0
        self.files: dict[str, bytes] = {}
        self.entries: list[Entry] = []

    async def create(self, spec: Spec) -> Handle:
        return Handle("sandbox-one", spec.space_id, spec.group_id, "inert-token")

    async def describe(self, handle: Handle) -> SandboxInfo:
        del handle
        return SandboxInfo("running")

    async def pause(self, handle: Handle) -> None:
        del handle

    async def resume(self, handle: Handle, idle_seconds: int) -> Handle:
        assert idle_seconds > 0
        return handle

    async def restart(self, handle: Handle, idle_seconds: int) -> Handle:
        assert idle_seconds > 0
        return handle

    async def destroy(self, handle: Handle) -> None:
        del handle

    async def set_network_policy(
        self, handle: Handle, network: str, allowed_hosts: tuple[str, ...]
    ) -> Handle:
        del network, allowed_hosts
        return handle

    async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        assert handle.provider_id == "sandbox-one"
        self.commands.append(command)
        yield Output("stdout", self.stdout)
        if self.stderr:
            yield Output("stderr", self.stderr)
        yield Output("exit", exit_code=self.exit_code)

    async def screen(self, handle: Handle) -> Picture:
        assert handle.provider_id == "sandbox-one"
        png = b"\x89PNG\r\n\x1a\n" + b"\0" * 8 + (2).to_bytes(4, "big") + (3).to_bytes(4, "big")
        return Picture(png, 2, 3)

    async def input(self, handle: Handle, action: Mapping[str, object]) -> None:
        assert handle.provider_id == "sandbox-one"
        self.inputs.append(action)

    async def secret_input(self, handle: Handle, payload: SecretPayload) -> None:
        del handle, payload

    async def keep_alive(self, handle: Handle, idle_seconds: int) -> None:
        del handle, idle_seconds

    async def read_file(self, handle: Handle, path: str) -> AsyncIterator[bytes]:
        assert handle.provider_id == "sandbox-one"
        if path not in self.files:
            raise SandboxPathMissingError
        content = self.files[path]
        for start in range(0, len(content), 1000):
            yield content[start : start + 1000]

    async def write_file(self, handle: Handle, path: str, content: bytes) -> None:
        assert handle.provider_id == "sandbox-one"
        self.files[path] = content

    async def list_files(self, handle: Handle, path: str) -> list[Entry]:
        assert handle.provider_id == "sandbox-one"
        if path not in {"", ".", "/home/user"} and not path.startswith("/"):
            raise SandboxPathMissingError
        return list(self.entries)


@dataclass(frozen=True, slots=True)
class Seed:
    space: UUID
    user: UUID
    bot: UUID
    thread: UUID
    run: UUID
    tool: UUID
    call: UUID
    owner: str
    definition: str


async def _seed(
    database: asyncpg.Connection[Any], pool: DatabasePool, broker: SandboxBroker
) -> Seed:
    identity = await Accounts(pool).create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    user = identity.user_id
    space = await database.fetchval("SELECT space_id FROM memberships WHERE user_id=$1", user)
    connection, bot, thread, run, call = (uuid4() for _ in range(5))
    await database.execute(
        """INSERT INTO model_connections
           (id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES($1,$2,'Model','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
           model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
           VALUES($1,$2,'Sandbox','sandbox','','',$3,'model','private',
           '{"network":"off","desktop":true,"idleTimeoutMinutes":5}'::jsonb,
           'active',0,$4)""",
        bot,
        space,
        connection,
        user,
    )
    await database.execute(
        "INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance) VALUES($1,$2,$2,0)",
        space,
        bot,
    )
    async with TenantScope(pool.raw_pool, TenantContext(space, user)).begin() as work:
        definitions = await ensure_sandbox_tools(work, space, broker.provider, broker.policy)
        await work.commit()
    definition = next(item for item in definitions if item.name == "sandbox.run")
    tool = await database.fetchval(
        "SELECT id FROM tools WHERE space_id=$1 AND name='sandbox.run'", space
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
           VALUES($1,$2,$3,'allow','current')""",
        space,
        bot,
        tool,
    )
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin)
           VALUES($1,$2,$3,$4,$3,'chat')""",
        thread,
        space,
        user,
        bot,
    )
    owner = "sandbox-worker"
    await database.execute(
        """INSERT INTO runs
           (id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,depth,status,
            tainted,attempt,last_event_seq,lease_owner,lease_expires_at)
           VALUES($1,$2,$3,$4,$5,'message',$1,0,'running',false,1,0,$6,now()+interval '5 minutes')""",
        run,
        space,
        thread,
        bot,
        user,
        owner,
    )
    await database.execute(
        """INSERT INTO tool_calls
           (id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,arguments,status,
            is_error,model_call_id,tool_definition_hash)
           VALUES($1,$2,$3,$4,$5,$6,'sandbox.run','{"command":"printf worked"}'::jsonb,
            'running',false,'model-call',$7)""",
        call,
        space,
        user,
        run,
        thread,
        tool,
        definition.definitionHash,
    )
    return Seed(space, user, bot, thread, run, tool, call, owner, definition.definitionHash)


def test_dynamic_tools_follow_provider_capabilities() -> None:
    assert sandbox_tools(None, DEFAULT) == ()
    provider = ScriptedProvider()
    definitions = sandbox_tools(provider, DEFAULT)
    names = {item.name for item in definitions}
    assert "sandbox.run" in names
    assert "computer.screenshot" in names
    holds = {item.name: item for item in definitions}
    assert holds["computer.handover"].alwaysAsks is True
    assert holds["computer.handover"].holdsForAPerson is True
    assert holds["computer.ask_secret"].holdsForAPerson is True


async def test_governed_sandbox_checks_lease_and_invokes_outside_scope(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = ScriptedProvider()
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), provider, DEFAULT)
    seed = await _seed(database, app_pool, broker)
    bridge = GovernedSandbox(broker)
    context = SandboxRunContext(
        seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1
    )
    stamp = SandboxCallStamp(
        seed.call,
        seed.tool,
        "sandbox.run",
        seed.definition,
        {"command": "printf worked"},
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        prepared = await bridge.prepare(work, context, stamp)
        await work.commit()
    result = await bridge.invoke(prepared)
    assert result.result["stdout"] == "worked"
    assert result.is_error is False
    assert provider.commands[-1].arguments == ("-l", "-c", "printf worked")

    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        with pytest.raises(SandboxAuthorizationError):
            await bridge.prepare(
                work,
                context,
                SandboxCallStamp(
                    seed.call,
                    seed.tool,
                    "sandbox.run",
                    "changed",
                    {"command": "printf worked"},
                ),
            )

    await database.execute("UPDATE runs SET tainted=true WHERE id=$1", seed.run)
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        await bridge.prepare(work, context, stamp)

    await database.execute("UPDATE runs SET requires_call_approval=true WHERE id=$1", seed.run)
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        with pytest.raises(SandboxAuthorizationError):
            await bridge.prepare(work, context, stamp)


async def test_sandbox_file_commands_use_deployment_byte_limit(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    policy = Policy.resolve("self_hosted", {"MaxSandboxFileBytes": "1234"})
    provider = ScriptedProvider()
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), provider, policy)
    seed = await _seed(database, app_pool, broker)
    bridge = GovernedSandbox(broker)
    context = SandboxRunContext(
        seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1
    )
    read = {item.name: item for item in sandbox_tools(provider, policy)}["sandbox.read_file"]
    read_tool = await database.fetchval(
        "SELECT id FROM tools WHERE space_id=$1 AND name=$2", seed.space, read.name
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
           VALUES($1,$2,$3,'allow','current')""",
        seed.space,
        seed.bot,
        read_tool,
    )
    await database.execute(
        """UPDATE tool_calls SET tool_id=$2,tool_name=$3,tool_definition_hash=$4,
           arguments='{"path":"report.txt"}'::jsonb WHERE id=$1""",
        seed.call,
        read_tool,
        read.name,
        read.definitionHash,
    )
    stamp = SandboxCallStamp(
        seed.call,
        read_tool,
        read.name,
        read.definitionHash,
        {"path": "report.txt"},
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        prepared = await bridge.prepare(work, context, stamp)
        await work.commit()
    # The file is read through the provider's own file call, never a command, and only as
    # far as the deployment's limit and one byte more.
    provider.files["report.txt"] = b"x" * 1234
    answer = await bridge.invoke(prepared)
    assert answer.is_error is False and answer.result["size"] == 1234
    assert provider.commands == [] or all(
        "report.txt" not in c.arguments for c in provider.commands
    )
    provider.files["report.txt"] = b"x" * 1235
    too_large = await bridge.invoke(prepared)
    assert too_large.is_error is True
    assert too_large.result == {
        "error": "report.txt is larger than 1234 bytes, the most this server reads from a "
        "sandbox file."
    }
    # Bytes that are not text are reported by size, as the reference server does.
    provider.files["report.txt"] = b"a\0b"
    binary = await bridge.invoke(prepared)
    assert binary.result == {"path": "report.txt", "size": 3, "binary": True}

    # A missing file is said in this server's own words: it taints nothing, even in a
    # sandbox that reaches the network.
    networked = replace(prepared, taints_reads=True)
    del provider.files["report.txt"]
    missing = await bridge.invoke(networked)
    assert missing.is_error and missing.taints_run is False
    assert missing.result == {"error": "There is no file or folder at report.txt in the sandbox."}

    # A read takes no command lock, as on the reference server: one another process holds
    # does not hold it up.
    provider.files["report.txt"] = b"worked"
    sandbox = await database.fetchval("SELECT id FROM sandboxes WHERE space_id=$1", seed.space)
    lock = "SELECT pg_advisory{}(hashtextextended($1::text,$2))"
    await database.execute(lock.format("_lock"), str(sandbox), 0x44524F564552000B)
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(
                runtime_module, "COMMANDS", CommandLocks(CommandLimits(wait_for_turn=0.2))
            )
            read_while_busy = await bridge.invoke(networked)
    finally:
        await database.execute(lock.format("_unlock"), str(sandbox), 0x44524F564552000B)
    assert read_while_busy.result == {"path": "report.txt", "content": "worked", "size": 6}

    write = {item.name: item for item in sandbox_tools(provider, policy)}["sandbox.write_file"]
    write_tool = await database.fetchval(
        "SELECT id FROM tools WHERE space_id=$1 AND name=$2", seed.space, write.name
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
           VALUES($1,$2,$3,'allow','current')""",
        seed.space,
        seed.bot,
        write_tool,
    )
    arguments: dict[str, object] = {"path": "large.txt", "content": "x" * 1235}
    await database.execute(
        """UPDATE tool_calls SET tool_id=$2,tool_name=$3,tool_definition_hash=$4,
           arguments=$5::jsonb WHERE id=$1""",
        seed.call,
        write_tool,
        write.name,
        write.definitionHash,
        json_dumps(arguments),
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        with pytest.raises(SandboxAuthorizationError):
            await bridge.prepare(
                work,
                context,
                SandboxCallStamp(
                    seed.call,
                    write_tool,
                    write.name,
                    write.definitionHash,
                    arguments,
                ),
            )


async def test_secret_hold_binds_live_sandbox_and_blocks_other_screen_calls(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = ScriptedProvider()
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), provider, DEFAULT)
    seed = await _seed(database, app_pool, broker)
    bridge = GovernedSandbox(broker)
    context = SandboxRunContext(
        seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1
    )
    runtime = broker.for_user(seed.space, seed.user)
    await runtime.run(seed.bot, "true")
    definitions = {item.name: item for item in sandbox_tools(provider, DEFAULT)}
    secret = definitions["computer.ask_secret"]
    call = uuid4()
    tool = await database.fetchval(
        "SELECT id FROM tools WHERE space_id=$1 AND name=$2",
        seed.space,
        secret.name,
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
           VALUES($1,$2,$3,'allow','current')""",
        seed.space,
        seed.bot,
        tool,
    )
    arguments = {"label": "API key", "x": 12, "y": 34, "submit": True}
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
        json_dumps(arguments),
        secret.definitionHash,
    )
    stamp = SandboxCallStamp(call, tool, secret.name, secret.definitionHash, arguments)
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        await bridge.bind_pending_hold(work, context, stamp)
        await work.commit()
    saved = await database.fetchrow(
        "SELECT sandbox_id,secret_window_id,secret_window_title,secret_origin FROM tool_calls WHERE id=$1",
        call,
    )
    assert saved is not None and saved["sandbox_id"] is not None
    assert saved["secret_window_id"] == "sandbox-screen"  # noqa: S105 - metadata, not a secret
    assert saved["secret_window_title"] == "Sandbox screen"  # noqa: S105
    assert saved["secret_origin"] == "sandbox"  # noqa: S105


# The reference writes the model's name into the row and reads either (RunContext.NewToolCallRow).
@pytest.mark.parametrize("model", [False, True])
@pytest.mark.parametrize("cleared", [False, True])
async def test_sandbox_publication_stays_private_until_governed_attachment(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cleared: bool,
    model: bool,
) -> None:
    """A running call publishes its file whether a person approved it or a rule check cleared it
    (ToolCall.ClearedAt): the publication reads that the call is running, nothing more."""
    monkeypatch.setenv("Files__Root", str(tmp_path))
    provider = ScriptedProvider()
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), provider, DEFAULT)
    seed = await _seed(database, app_pool, broker)
    share = {item.name: item for item in sandbox_tools(provider, DEFAULT)}["sandbox.share_file"]
    tool = await database.fetchval(
        "SELECT id FROM tools WHERE space_id=$1 AND name=$2", seed.space, share.name
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
           VALUES($1,$2,$3,'allow','current')""",
        seed.space,
        seed.bot,
        tool,
    )
    await database.execute(
        """UPDATE tool_calls SET tool_id=$2,tool_name=$3,tool_definition_hash=$4,
           arguments='{"path":"report.txt"}'::jsonb,cleared_at=CASE WHEN $5 THEN now() END
           WHERE id=$1""",
        seed.call,
        tool,
        share.name.replace(".", "_") if model else share.name,
        share.definitionHash,
        cleared,
    )
    source = uuid4()
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
           author_bot_id,run_id,parts)
           VALUES($1,$2,$3,$4,1,'assistant',$5,$6,$7::jsonb)""",
        source,
        seed.space,
        seed.user,
        seed.thread,
        seed.bot,
        seed.run,
        json_dumps([{"type": "tool_call", "tool_call_id": str(seed.call)}]),
    )
    claim = Claim(
        seed.run,
        seed.space,
        seed.user,
        seed.owner,
        1,
        seed.thread,
        seed.bot,
        seed.user,
    )
    answer = SandboxInvocationResult(
        {"path": "report.txt", "shared": "report.txt", "size": 12},
        file=SandboxSharedFile("report.txt", "report.txt", b"hello report", "Report"),
    )
    pending = await stage_sandbox_output(app_pool, DEFAULT, claim, seed.call, source, answer)
    assert isinstance(pending, PendingFile)
    raw = pending.outcome.result
    assert isinstance(raw, dict)
    raw_file_id = raw.get("file_id")
    assert isinstance(raw_file_id, str)
    file_id = UUID(raw_file_id)
    settings = FileSettings.from_environment()
    assert await Files(app_pool, settings, seed.space, seed.user).find(file_id) is None
    async with claim.begin(app_pool) as work:
        assert await pending.attach(work)
        await work.commit()
    await pending.cleanup()
    attached = await Files(app_pool, settings, seed.space, seed.user).find(file_id)
    assert attached is not None and attached.message_id == source
    saved_call = await database.fetchrow(
        "SELECT result_file_id FROM tool_calls WHERE id=$1", seed.call
    )
    assert saved_call is not None and saved_call["result_file_id"] == file_id
    parts = json_dumps(await database.fetchval("SELECT parts FROM messages WHERE id=$1", source))
    assert str(file_id) in parts

    # A sent attachment can be brought into this conversation's authorized sandbox.
    bridge = GovernedSandbox(broker)
    context = SandboxRunContext(
        seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1
    )
    run = next(tool for tool in sandbox_tools(provider, DEFAULT) if tool.name == "sandbox.run")
    arguments: dict[str, object] = {"command": "printf worked", "attachment_id": str(file_id)}
    prepared = PreparedSandboxInvocation(seed.call, run, context, arguments)
    assert (
        await bridge.invoke(replace(prepared, context=replace(context, thread_id=uuid4())))
    ).is_error
    assert not provider.files and not provider.commands
    assert not (await bridge.invoke(prepared)).is_error
    assert provider.files == {f"data/{file_id}": b"hello report"}
    provider.files.clear()
    read = Files.read_bounded

    async def withhold_during_read(files: Files, file: StoredFile, limit: int) -> bytes | None:
        data = await read(files, file, limit)
        await database.execute("UPDATE messages SET withheld=true WHERE id=$1", source)
        return data

    with monkeypatch.context() as patch:
        patch.setattr(Files, "read_bounded", withhold_during_read)
        assert (await bridge.invoke(prepared)).is_error
        assert not provider.files and len(provider.commands) == 1
    assert (await bridge.invoke(prepared)).is_error
    await database.execute(
        "UPDATE messages SET withheld=false,shelved_at=now() WHERE id=$1", source
    )
    assert (await bridge.invoke(prepared)).is_error
    await database.execute("UPDATE messages SET deleted_at=now() WHERE id=$1", source)
    assert (await bridge.invoke(prepared)).is_error
    await database.execute(
        "UPDATE messages SET deleted_at=NULL,shelved_at=NULL WHERE id=$1", source
    )
    await database.execute("UPDATE threads SET context_from_position=1 WHERE id=$1", seed.thread)
    assert (await bridge.invoke(prepared)).is_error
    assert not provider.files and len(provider.commands) == 1


def json_dumps(value: object) -> str:
    import json

    return json.dumps(value, separators=(",", ":"))


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("sandbox.run", {"command": "printf worked"}),
        ("computer.screenshot", {}),
        ("computer.click", {"x": 3, "y": 4}),
    ],
)
async def test_a_runs_sandbox_calls_are_the_bots_and_say_when_a_button_stays_down(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    tool: str,
    arguments: dict[str, object],
) -> None:
    class HeldProvider(ScriptedProvider):
        def __init__(self) -> None:
            super().__init__()
            self.for_bot: list[bool] = []
            self.stuck = False

        def _enter(self, handle: Handle) -> None:
            self.for_bot.append(handle.for_bot)
            if self.stuck and handle.for_bot:
                raise HeldButtonsError

        async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
            self._enter(handle)
            async for output in super().run(handle, command):
                yield output

        async def screen(self, handle: Handle) -> Picture:
            self._enter(handle)
            return await super().screen(handle)

        async def input(self, handle: Handle, action: Mapping[str, object]) -> None:
            self._enter(handle)
            await super().input(handle, action)

    provider = HeldProvider()
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), provider, DEFAULT)
    seed = await _seed(database, app_pool, broker)
    bridge = GovernedSandbox(broker)
    prepared = PreparedSandboxInvocation(
        seed.call,
        next(item for item in sandbox_tools(provider, DEFAULT) if item.name == tool),
        SandboxRunContext(seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1),
        arguments,
    )
    # A person's own command starts the sandbox, and is not marked.
    await broker.for_user(seed.space, seed.user).run(seed.bot, "true")
    assert provider.for_bot == [False]
    provider.for_bot.clear()
    # Every call a run makes is marked as the bot's own, so the sandbox lets go first.
    done = await bridge.invoke(prepared)
    assert done.is_error is False and provider.for_bot == [True]
    provider.stuck = True
    refused = await bridge.invoke(prepared)
    assert refused.is_error is True
    assert refused.result == {
        "error": "A mouse button a person pressed on this sandbox's screen could not be let "
        "go of, so nothing was done. Try again in a moment; an owner or admin can let go of "
        "it or rebuild the sandbox from the bot's sandbox page."
    }


async def test_file_calls_go_through_the_providers_own_file_calls(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    from datetime import UTC, datetime

    provider = ScriptedProvider()
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), provider, DEFAULT)
    seed = await _seed(database, app_pool, broker)
    runtime = broker.for_run(seed.space, seed.user)
    new = await runtime.write_file(seed.bot, "notes/a.txt", b"hello", 10)
    assert new is True and provider.files["notes/a.txt"] == b"hello"
    # A write runs no command, and nothing a run writes is let go of first: it is no screen call.
    assert provider.commands == [] and provider.inputs == []
    with pytest.raises(SandboxRefusal) as large:
        await runtime.write_file(seed.bot, "notes/b.txt", b"x" * 11, 10)
    assert str(large.value) == (
        "The content is 11 bytes; this server writes at most 10 bytes to a sandbox file."
    )
    provider.files["key.txt"] = b"inert-token"
    text, size, _ = await runtime.read_text(seed.bot, "key.txt", 100)
    assert (text, size) == ("[redacted]", 11)
    with pytest.raises(SandboxRefusal) as kept:
        await runtime.copy_out(seed.bot, "key.txt", 100)
    assert str(kept.value) == "The file holds this sandbox's access key, so it was not shared."
    when = datetime(2026, 12, 1, tzinfo=UTC)
    provider.entries = [
        Entry(f"f{index}", f"/home/user/f{index}", "symlink" if index == 0 else "file", 1, when)
        for index in range(1001)
    ]
    found, _ = await runtime.list_files(seed.bot, "/home/user")
    assert len(found) == 1001 and found[0].kind == "symlink"


@pytest.mark.parametrize("pauses_on_own", [False, True])
async def test_every_use_keeps_the_sandbox_for_its_idle_time(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    pauses_on_own: bool,
) -> None:
    class Kept(ScriptedProvider):
        def __init__(self) -> None:
            super().__init__()
            self.kept: list[int] = []
            self.capabilities = Capabilities(
                desktop=True, networks=frozenset({"off"}), pauses_on_own=pauses_on_own
            )

        async def keep_alive(self, handle: Handle, idle_seconds: int) -> None:
            assert handle.provider_id == "sandbox-one"
            self.kept.append(idle_seconds)

    provider = Kept()
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), provider, DEFAULT)
    seed = await _seed(database, app_pool, broker)
    runtime = broker.for_run(seed.space, seed.user)
    await runtime.execute(seed.bot, Command("/bin/true", (), 5))
    # Made a moment ago, the sandbox already has its deadline: nothing more is asked.
    await runtime.screen(seed.bot, wake=True)
    assert provider.kept == []
    sandbox = await database.fetchval("SELECT id FROM sandboxes WHERE space_id=$1", seed.space)
    await database.execute(
        "UPDATE sandboxes SET expires_at=now()+interval '1 second' WHERE id=$1", sandbox
    )
    monkeypatch.setattr(runtime_module, "_EXTENSION_WINDOW", 0.0)
    await runtime.input(seed.bot, SandboxInput(kind="click", x=1, y=2))
    left = await database.fetchval("SELECT expires_at-now() FROM sandboxes WHERE id=$1", sandbox)
    # The row is kept for the idle time from this use (5 minutes), so the sweep leaves it be.
    assert 290 < left.total_seconds() <= 300
    # A long command asks for its whole time and a minute more, then gives the rest back.
    await runtime.execute(seed.bot, Command("/bin/sleep", ("1",), 300))
    left = await database.fetchval("SELECT expires_at-now() FROM sandboxes WHERE id=$1", sandbox)
    if pauses_on_own:
        assert provider.kept == [300, 360, 300]
        assert 290 < left.total_seconds() <= 300
    else:
        assert provider.kept == []


async def test_a_commands_output_reaches_the_run_log_as_it_comes_scrubbed(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    class Chunked(ScriptedProvider):
        async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
            self.commands.append(command)
            for data in (b"one inert-", b"token \xe2\x98", b"\x83 two\n"):
                yield Output("stdout", data)
            yield Output("stderr", b"warned\n")
            yield Output("exit", exit_code=0)

    provider = Chunked()
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), provider, DEFAULT)
    seed = await _seed(database, app_pool, broker)
    bridge = GovernedSandbox(broker)
    context = SandboxRunContext(
        seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1
    )
    stamp = SandboxCallStamp(
        seed.call, seed.tool, "sandbox.run", seed.definition, {"command": "printf worked"}
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        prepared = await bridge.prepare(work, context, stamp)
        await work.commit()
    claim = Claim(seed.run, seed.space, seed.user, seed.owner, 1, seed.thread, seed.bot, seed.user)
    live = LiveToolOutput(app_pool, claim, seed.call)
    result = await bridge.invoke(prepared, live.take)
    await live.close()
    assert result.result["stdout"] == "one [secret] ☃ two\n"
    events = await database.fetch(
        "SELECT data FROM run_events WHERE run_id=$1 AND type='tool.output' ORDER BY seq",
        seed.run,
    )
    shown = [json.loads(row["data"]) for row in events]
    assert all(item["toolCallId"] == str(seed.call) for item in shown)
    assert (
        "".join(item["text"] for item in shown if item["stream"] == "stdout")
        == (result.result["stdout"])
    )
    assert "".join(item["text"] for item in shown if item["stream"] == "stderr") == "warned\n"
    assert all("inert-token" not in item["text"] for item in shown)


async def test_a_streamed_command_is_not_written_to_the_run_log_again_when_it_completes(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    # RunSession.ToolOutput writes a command's output as it comes and nothing at the end: the
    # completion of a streamed sandbox.run adds no tool.output, one not streamed adds its own.
    from drover.agents.governance import ToolCallRequest, ToolOutcome
    from drover.worker.tools import Governor

    provider = ScriptedProvider()
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), provider, DEFAULT)
    seed = await _seed(database, app_pool, broker)
    claim = Claim(seed.run, seed.space, seed.user, seed.owner, 1, seed.thread, seed.bot, seed.user)
    live = LiveToolOutput(app_pool, claim, seed.call)
    await live.take("stdout", "streamed once\n")
    await live.close()
    governor = Governor(app_pool, claim, sandbox=broker)
    governor.streamed.add(seed.call)
    request = ToolCallRequest(
        str(seed.run), "model-call", str(seed.tool), "sandbox_run", {"command": "x"}, False
    )
    result = ToolOutcome({"exit_code": 0, "stdout": "streamed once\n", "stderr": ""})
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user))
    async with scope.begin() as work:
        await governor._complete(work, seed.call, request, result)
    unstreamed = uuid4()
    await database.execute(
        """INSERT INTO tool_calls
           (id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,arguments,status,
            is_error,model_call_id)
           SELECT $1,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,arguments,
            'running',false,'model-call-2' FROM tool_calls WHERE id=$2""",
        unstreamed,
        seed.call,
    )
    async with scope.begin() as work:
        await governor._complete(work, unstreamed, request, result)

    events = await database.fetch(
        "SELECT type,data FROM run_events WHERE run_id=$1 ORDER BY seq", seed.run
    )
    shown = [
        (json.loads(row["data"])["toolCallId"], json.loads(row["data"])["text"])
        for row in events
        if row["type"] == "tool.output"
    ]
    assert shown == [(str(seed.call), "streamed once\n"), (str(unstreamed), "streamed once\n")]
    completed = [
        json.loads(row["data"])["toolCallId"] for row in events if row["type"] == "tool.completed"
    ]
    assert completed == [str(seed.call), str(unstreamed)]


def _model_key() -> str:
    # A key of no known shape, made up here: only its exact value can find it.
    return "AIza" + secrets.token_urlsafe(26)


async def test_the_runs_model_key_split_across_pieces_never_reaches_the_run_log(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    # RunExecutor builds the session's Redactor with the run's own key, and RunSession.ToolOutput
    # applies it to every piece of a command's output.
    key = _model_key()
    data = f"MODEL_KEY={key}\n".encode()

    class Split(ScriptedProvider):
        async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
            self.commands.append(command)
            # Every break falls inside the key.
            for start, end in ((0, 14), (14, 20), (20, 31), (31, len(data))):
                yield Output("stdout", data[start:end])
            yield Output("exit", exit_code=0)

    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), Split(), DEFAULT)
    seed = await _seed(database, app_pool, broker)
    bridge = GovernedSandbox(broker)
    context = SandboxRunContext(
        seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1
    )
    stamp = SandboxCallStamp(
        seed.call, seed.tool, "sandbox.run", seed.definition, {"command": "printf worked"}
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        prepared = await bridge.prepare(work, context, stamp)
        await work.commit()
    claim = Claim(seed.run, seed.space, seed.user, seed.owner, 1, seed.thread, seed.bot, seed.user)
    live = LiveToolOutput(app_pool, claim, seed.call)
    await bridge.invoke(prepared, live.take, (key,))
    await live.close()
    events = await database.fetch(
        "SELECT data FROM run_events WHERE run_id=$1 AND type='tool.output' ORDER BY seq",
        seed.run,
    )
    shown = "".join(json.loads(row["data"])["text"] for row in events)
    assert shown == "MODEL_KEY=[redacted]\n"


async def test_a_token_renewed_while_a_command_runs_is_removed_from_its_live_output(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    # Redactor.Remember: RunSession.ToolOutput redacts each piece with the session's one Redactor,
    # so a sign-in token renewed mid-command is removed from the pieces that come after it.
    key, renewed = _model_key(), _model_key()
    run_secrets = Secrets([key])

    class Renewing(ScriptedProvider):
        async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
            self.commands.append(command)
            yield Output("stdout", f"first {key}\n".encode())
            run_secrets.remember(renewed)
            yield Output("stdout", f"then {renewed}\n".encode())
            yield Output("exit", exit_code=0)

    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), Renewing(), DEFAULT)
    seed = await _seed(database, app_pool, broker)
    bridge = GovernedSandbox(broker)
    context = SandboxRunContext(
        seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1
    )
    stamp = SandboxCallStamp(
        seed.call, seed.tool, "sandbox.run", seed.definition, {"command": "printf worked"}
    )
    async with TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user)).begin() as work:
        prepared = await bridge.prepare(work, context, stamp)
        await work.commit()
    claim = Claim(seed.run, seed.space, seed.user, seed.owner, 1, seed.thread, seed.bot, seed.user)
    live = LiveToolOutput(app_pool, claim, seed.call)
    await bridge.invoke(prepared, live.take, run_secrets)
    await live.close()
    events = await database.fetch(
        "SELECT data FROM run_events WHERE run_id=$1 AND type='tool.output' ORDER BY seq",
        seed.run,
    )
    shown = "".join(json.loads(row["data"])["text"] for row in events)
    assert shown == "first [redacted]\nthen [redacted]\n"


async def test_a_result_is_redacted_of_shapes_and_the_runs_key_before_it_is_stored(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    # RunGovernor.Run and CallServer redact a result (session.Redactor) before it is stored,
    # shown in the run's log or handed to the model.
    from drover.agents.governance import ToolCallRequest, ToolOutcome
    from drover.worker.tools import Governor

    key = _model_key()
    token = "ghp_" + secrets.token_hex(18)
    broker = SandboxBroker(app_pool, Vault([os.urandom(32)]), ScriptedProvider(), DEFAULT)
    seed = await _seed(database, app_pool, broker)
    claim = Claim(seed.run, seed.space, seed.user, seed.owner, 1, seed.thread, seed.bot, seed.user)
    governor = Governor(app_pool, claim, sandbox=broker)
    governor.secrets = (key,)
    request = ToolCallRequest(
        str(seed.run), "model-call", str(seed.tool), "sandbox_run", {"command": "x"}, False
    )
    printed = f"key {key}\ntoken {token}\n"
    scope = TenantScope(app_pool.raw_pool, TenantContext(seed.space, seed.user))
    async with scope.begin() as work:
        returned = await governor._complete(
            work, seed.call, request, ToolOutcome({"exit_code": 0, "stdout": printed, "stderr": ""})
        )
    assert returned.result == {
        "exit_code": 0,
        "stdout": "key [redacted]\ntoken [redacted]\n",
        "stderr": "",
    }
    stored = [
        # The thread keeps the row's result, stored with the next reply (ToolCallLedger.PreferRows).
        await database.fetchval("SELECT result::text FROM tool_calls WHERE id=$1", seed.call),
        *[
            row["data"]
            for row in await database.fetch(
                "SELECT data::text FROM run_events WHERE run_id=$1", seed.run
            )
        ],
    ]
    assert all(key not in text and token not in text for text in stored)
    assert any("token [redacted]" in text for text in stored)
