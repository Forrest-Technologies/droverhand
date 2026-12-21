"""UI-facing sandbox management contracts: console, status, size, Git links, secrets."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator, Mapping
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.policy import DEFAULT, Policy
from drover.sandboxes.protocol import (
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
from drover.vault import Vault

_STATUS_KEYS = {
    "available",
    "hasSandbox",
    "state",
    "lastUsedAt",
    "desktop",
    "botWorking",
    "desktopOffered",
    "startFailed",
    "hold",
    "pauseKeepsProcesses",
    "pausedByPersonAt",
    "terminal",
}
_COMMAND_KEYS = {
    "exitStatus",
    "stdout",
    "stderr",
    "truncated",
    "timedOut",
    "newSandbox",
}
_SECRET_KEYS = {
    "id",
    "name",
    "description",
    "mode",
    "hosts",
    "allowInQuery",
    "allowInBody",
    "scope",
    "bots",
    "projectId",
    "projectName",
    "createdByUserId",
    "createdAt",
    "rotatedAt",
    "lastUsedAt",
}
_NAME_KEYS = {"name", "description", "mode", "hosts", "from", "projectName"}
_GIT_KEYS = {"host", "hostName", "login", "access", "repositories"}
_HISTORY_KEYS = {"action", "actorKind", "actorId", "actorName", "at"}


class ConsoleProvider:
    kind = "console"
    capabilities = Capabilities(
        desktop=True,
        networks=frozenset({"off", "allowlist", "open"}),
        cpu_at_create=True,
        memory_at_create=True,
        can_lock_egress=True,
    )

    def __init__(self) -> None:
        self.created: list[Spec] = []
        self.commands: list[Command] = []
        self.paused: set[str] = set()
        self.destroyed: list[str] = []
        self.token = "sandbox-" + secrets.token_hex(12)

    async def create(self, spec: Spec) -> Handle:
        self.created.append(spec)
        return Handle(
            "provider-" + spec.idempotency_key.hex, spec.space_id, spec.group_id, self.token
        )

    async def describe(self, handle: Handle) -> SandboxInfo:
        if handle.provider_id in self.destroyed:
            return SandboxInfo("gone")
        return SandboxInfo("stopped" if handle.provider_id in self.paused else "running")

    async def pause(self, handle: Handle) -> None:
        self.paused.add(handle.provider_id)

    async def resume(self, handle: Handle, idle_seconds: int) -> Handle:
        del idle_seconds
        self.paused.discard(handle.provider_id)
        return handle

    async def restart(self, handle: Handle, idle_seconds: int) -> Handle:
        del idle_seconds
        return handle

    async def destroy(self, handle: Handle) -> None:
        self.destroyed.append(handle.provider_id)

    async def set_network_policy(
        self, handle: Handle, network: str, allowed_hosts: tuple[str, ...]
    ) -> Handle:
        del network, allowed_hosts
        return handle

    async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        del handle
        self.commands.append(command)
        yield Output("stdout", b"console " + self.token.encode())
        yield Output("stderr", b"")
        yield Output("exit", exit_code=0)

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

    async def screen(self, handle: Handle) -> Picture:
        del handle
        raise AssertionError("not used")

    async def input(self, handle: Handle, action: Mapping[str, object]) -> LetGo | None:
        del handle, action
        raise AssertionError("not used")

    async def secret_input(self, handle: Handle, payload: SecretPayload) -> None:
        del handle, payload
        raise AssertionError("not used")


async def _seed(
    database: asyncpg.Connection[Any], pool: DatabasePool
) -> tuple[Identity, Identity, Identity, UUID, UUID]:
    accounts = Accounts(pool)
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await accounts.register(
        f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), None
    )
    outsider = await accounts.register(
        f"{uuid4()}@example.test", "Outsider", secrets.token_urlsafe(24), None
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
        VALUES($1,$2,'Console','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
        model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
        VALUES($1,$2,'Console','console','','',$3,'model','private',
        '{"network":"off","desktop":true,"idleTimeoutMinutes":5}'::jsonb,'active',0,$4)""",
        bot,
        space,
        connection,
        owner.user_id,
    )
    return owner, member, outsider, space, bot


def _app(
    pool: DatabasePool,
    tickets: Tickets,
    vault: Vault,
    provider: ConsoleProvider | None,
    policy: Policy = DEFAULT,
) -> FastAPI:
    return create_app(pool, tickets, vault=vault, sandbox_provider=provider, policy=policy)


def _client(app: FastAPI, tickets: Tickets, identity: Identity) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", identity)},
    )


def _assert_no_secret(response: httpx.Response, *values: str) -> None:
    for value in values:
        assert value not in response.text


async def test_console_status_and_command_lifecycle_match_v1(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, outsider, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = ConsoleProvider()
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with (
        _client(app, tickets, owner) as owner_client,
        _client(app, tickets, member) as member_client,
        _client(app, tickets, outsider) as outsider_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as anonymous,
    ):
        initial = await owner_client.get(path)
        assert initial.status_code == 200
        assert set(initial.json()) == _STATUS_KEYS
        assert initial.json()["state"] == "none"
        assert initial.json()["pausedByPersonAt"] is None
        assert initial.json()["lastUsedAt"] is None
        assert initial.json()["available"] is True
        assert initial.json()["desktop"] is True
        assert provider.token not in initial.text
        assert "provider-" not in initial.text

        assert (await anonymous.get(path)).status_code == 401
        refused = await member_client.get(path)
        assert refused.status_code == 403
        missing = await owner_client.get(path.replace(str(bot), str(uuid4())))
        assert (missing.status_code, missing.content) == (404, b"")
        hidden = await outsider_client.get(path)
        assert (hidden.status_code, hidden.content) == (404, b"")

        empty = await owner_client.post(path + "/commands", json={"command": "  "})
        assert empty.status_code == 400
        assert empty.json()["title"] == "Type a command to run."
        too_long = await owner_client.post(path + "/commands", json={"command": "x" * 4001})
        assert too_long.status_code == 400
        assert too_long.json()["title"] == "A command is at most 4000 characters."
        assert (
            await member_client.post(path + "/commands", json={"command": "true"})
        ).status_code == 403

        first = await owner_client.post(path + "/commands", json={"command": "printf console"})
        assert first.status_code == 200, first.text
        assert set(first.json()) == _COMMAND_KEYS
        assert first.json()["newSandbox"] is True
        assert first.json()["stdout"] == "console [secret]"
        assert first.json()["exitStatus"] == 0
        assert provider.token not in first.text
        assert provider.commands[0].program == "/bin/bash"
        assert provider.commands[0].arguments == ("-l", "-c", "printf console")

        second = await owner_client.post(path + "/commands", json={"command": "printf again"})
        assert second.status_code == 200
        assert second.json()["newSandbox"] is False
        running = await owner_client.get(path)
        assert running.json()["state"] == "running"
        assert running.json()["lastUsedAt"] is not None
        assert running.json()["pausedByPersonAt"] is None

        paused = await owner_client.post(path + "/pause")
        assert paused.status_code == 200
        assert set(paused.json()) == _STATUS_KEYS
        assert paused.json()["state"] == "paused"
        assert paused.json()["pausedByPersonAt"] is not None
        woke = await owner_client.post(path + "/commands", json={"command": "printf woke"})
        assert woke.status_code == 200
        after = await owner_client.get(path)
        assert after.json()["state"] == "running"
        assert after.json()["pausedByPersonAt"] is None

        restarted = await owner_client.post(path + "/restart")
        assert restarted.status_code == 200 and restarted.json()["state"] == "running"
        rebuilt = await owner_client.post(path + "/rebuild")
        assert rebuilt.status_code == 200 and rebuilt.json()["state"] == "running"
        off = await owner_client.post(path + "/turn-off")
        assert off.status_code == 200 and off.json()["state"] == "none"
        assert provider.token not in off.text

    audit = await database.fetchval(
        "SELECT string_agg(data::text,'') FROM audit_log WHERE target_kind='sandbox'"
    )
    assert audit is not None
    assert "printf console" not in audit
    assert provider.token not in audit


async def test_sandbox_size_options_save_and_next_create(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = ConsoleProvider()
    app = _app(app_pool, tickets, vault, provider)
    hosted = _app(
        app_pool,
        tickets,
        vault,
        provider,
        Policy.resolve("hosted", protected_keys=True),
    )
    path = f"/api/spaces/{space}/bots/{bot}"
    async with (
        _client(app, tickets, owner) as owner_client,
        _client(app, tickets, member) as member_client,
        _client(hosted, tickets, owner) as hosted_client,
    ):
        options = await owner_client.get(path + "/sandbox/options")
        assert options.status_code == 200
        body = options.json()
        assert body["available"] is True
        assert body["customSize"] is True
        assert [item["name"] for item in body["sizes"]] == ["small", "standard", "large"]
        assert body["sizes"][0] == {
            "name": "small",
            "label": "Small (1 core, 1 GB)",
            "cpu": 1,
            "memoryMb": 1024,
        }
        assert "console" not in options.text
        assert (await member_client.get(path + "/sandbox/options")).status_code == 403
        assert (await member_client.get(path + "/definition")).status_code == 403

        hosted_options = await hosted_client.get(path + "/sandbox/options")
        assert hosted_options.status_code == 200
        assert hosted_options.json()["maxCpu"] == 2
        assert hosted_options.json()["maxMemoryMb"] == 2048
        assert [item["name"] for item in hosted_options.json()["sizes"]] == ["small", "standard"]

        saved = await owner_client.put(
            path + "/definition",
            json={"sandboxSettings": {"network": "off", "desktop": True, "size": "small"}},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["sandboxSettings"]["size"] == "small"
        started = await owner_client.post(path + "/sandbox/commands", json={"command": "true"})
        assert started.status_code == 200
        assert provider.created[-1].cpu == 1
        assert provider.created[-1].memory_mb == 1024
        created = len(provider.created)

        resized = await owner_client.put(
            path + "/definition",
            json={"sandboxSettings": {"network": "off", "desktop": True, "size": "standard"}},
        )
        assert resized.status_code == 200
        assert resized.json()["sandboxSettings"]["size"] == "standard"
        still = await owner_client.get(path + "/sandbox")
        assert still.json()["state"] == "running"
        again = await owner_client.post(path + "/sandbox/commands", json={"command": "true"})
        assert again.status_code == 200
        assert len(provider.created) == created
        assert provider.created[-1].cpu == 1


async def test_bot_git_links_are_member_readable_and_never_credentials(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, outsider, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    app = _app(app_pool, tickets, vault, ConsoleProvider())
    shared = "git-shared-" + secrets.token_hex(12)
    personal = "git-personal-" + secrets.token_hex(12)
    shared_secret, personal_secret = uuid4(), uuid4()
    shared_account, personal_account = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO secrets(id,space_id,audience_user_id,kind,ciphertext,created_by_user_id)
           VALUES($1,$2,$3,'git_token',$4,$5),($6,$2,$7,'git_token',$8,$5)""",
        shared_secret,
        space,
        UUID(int=0),
        vault.seal(space, shared_secret, UUID(int=0), "git_token", shared),
        owner.user_id,
        personal_secret,
        owner.user_id,
        vault.seal(space, personal_secret, owner.user_id, "git_token", personal),
    )
    await database.execute(
        """INSERT INTO git_accounts(id,space_id,host,external_id,login,kind,
             connected_by_user_id,token_secret_id,token_is_personal)
           VALUES($1,$2,'github','token:acme','acme','organization',$3,$4,false),
                  ($5,$2,'github','token:owner','owner','user',$3,$6,true)""",
        shared_account,
        space,
        owner.user_id,
        shared_secret,
        personal_account,
        personal_secret,
    )
    await database.execute(
        """INSERT INTO git_access(space_id,git_account_id,bot_id,access,repositories,
             granted_by_user_id)
           VALUES($1,$2,$3,'write','{}',$4),($1,$5,$3,'write','{}',$4)""",
        space,
        shared_account,
        bot,
        owner.user_id,
        personal_account,
    )
    path = f"/api/spaces/{space}/bots/{bot}/git"
    async with (
        _client(app, tickets, owner) as owner_client,
        _client(app, tickets, member) as member_client,
        _client(app, tickets, outsider) as outsider_client,
    ):
        owner_links = await owner_client.get(path)
        member_links = await member_client.get(path)
        assert owner_links.status_code == 200
        assert member_links.status_code == 200
        assert {frozenset(item) for item in owner_links.json()} == {frozenset(_GIT_KEYS)}
        logins = {item["login"] for item in owner_links.json()}
        assert logins == {"acme", "owner"}
        assert [item["login"] for item in member_links.json()] == ["acme"]
        for response in (owner_links, member_links):
            _assert_no_secret(response, shared, personal)
        missing = await owner_client.get(path.replace(str(bot), str(uuid4())))
        assert missing.status_code == 404
        hidden = await outsider_client.get(path)
        assert (hidden.status_code, hidden.content) == (404, b"")
        assert (await member_client.get(f"/api/spaces/{space}/git")).status_code == 403


async def test_sandbox_secret_metadata_scope_and_rotation_never_reflect_values(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, outsider, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    app = _app(app_pool, tickets, vault, ConsoleProvider())
    prefix = f"/api/spaces/{space}"
    first = "first-" + secrets.token_urlsafe(18)
    second = "second-" + secrets.token_urlsafe(18)
    space_value = "space-" + secrets.token_urlsafe(18)
    async with (
        _client(app, tickets, owner) as owner_client,
        _client(app, tickets, member) as member_client,
        _client(app, tickets, outsider) as outsider_client,
    ):
        created = await owner_client.post(
            prefix + "/sandbox-secrets",
            json={
                "name": "DEPLOY_TOKEN",
                "description": "Deploys builds",
                "value": first,
                "mode": "brokered",
                "hosts": ["api.example.com"],
                "scope": "bots",
                "botIds": [str(bot)],
            },
        )
        assert created.status_code == 201, created.text
        assert set(created.json()) == _SECRET_KEYS
        _assert_no_secret(created, first)
        secret_id = created.json()["id"]
        listed = await owner_client.get(prefix + "/sandbox-secrets")
        assert listed.status_code == 200
        assert set(listed.json()[0]) == _SECRET_KEYS
        _assert_no_secret(listed, first)
        assert (await member_client.get(prefix + "/sandbox-secrets")).status_code == 403
        hidden = await outsider_client.get(prefix + "/sandbox-secrets")
        assert (hidden.status_code, hidden.content) == (404, b"")

        names = await member_client.get(prefix + f"/bots/{bot}/sandbox/secrets")
        assert names.status_code == 200
        assert set(names.json()[0]) == _NAME_KEYS
        assert names.json()[0]["from"] == "bot"
        _assert_no_secret(names, first)
        missing_names = await member_client.get(prefix + f"/bots/{uuid4()}/sandbox/secrets")
        assert (missing_names.status_code, missing_names.content) == (404, b"")

        rotated = await owner_client.put(
            prefix + f"/sandbox-secrets/{secret_id}/value", json={"value": second}
        )
        assert rotated.status_code == 200
        assert rotated.json()["rotatedAt"] is not None
        assert set(rotated.json()) == _SECRET_KEYS
        _assert_no_secret(rotated, first, second)
        empty = await owner_client.put(
            prefix + f"/sandbox-secrets/{secret_id}/value", json={"value": ""}
        )
        assert empty.status_code == 400
        _assert_no_secret(empty, first, second)
        assert (
            await member_client.put(
                prefix + f"/sandbox-secrets/{secret_id}/value", json={"value": second}
            )
        ).status_code == 403

        scoped = await owner_client.put(
            prefix + f"/sandbox-secrets/{secret_id}/scope", json={"scope": "space"}
        )
        assert scoped.status_code == 200
        assert scoped.json()["scope"] == "space"
        assert scoped.json()["bots"] == []
        _assert_no_secret(scoped, first, second)
        assert (
            await member_client.put(
                prefix + f"/sandbox-secrets/{secret_id}/scope", json={"scope": "bots"}
            )
        ).status_code == 403

        space_secret = await owner_client.post(
            prefix + "/sandbox-secrets",
            json={
                "name": "SPACE_TOKEN",
                "value": space_value,
                "mode": "brokered",
                "hosts": ["space.example.com"],
                "scope": "space",
            },
        )
        assert space_secret.status_code == 201
        _assert_no_secret(space_secret, space_value)
        names = await member_client.get(prefix + f"/bots/{bot}/sandbox/secrets")
        assert [entry["name"] for entry in names.json()] == ["DEPLOY_TOKEN", "SPACE_TOKEN"]
        assert names.json()[0]["from"] == "space"
        _assert_no_secret(names, first, second, space_value)

        history = await owner_client.get(prefix + f"/sandbox-secrets/{secret_id}/history")
        assert history.status_code == 200
        assert set(history.json()[0]) == _HISTORY_KEYS
        assert [entry["action"] for entry in history.json()] == [
            "sandbox_secret.scope_changed",
            "sandbox_secret.rotated",
            "sandbox_secret.created",
        ]
        _assert_no_secret(history, first, second)
        assert (
            await member_client.get(prefix + f"/sandbox-secrets/{secret_id}/history")
        ).status_code == 403

        stored = await database.fetchrow(
            "SELECT secret_id FROM sandbox_secrets WHERE id=$1", UUID(secret_id)
        )
        assert stored is not None
        opened = vault.open(
            space,
            stored["secret_id"],
            UUID(int=0),
            "sandbox_environment",
            await database.fetchval(
                "SELECT ciphertext FROM secrets WHERE id=$1", stored["secret_id"]
            ),
        )
        assert opened == second
        audit = await database.fetchval(
            "SELECT string_agg(data::text,'') FROM audit_log WHERE target_id=$1", UUID(secret_id)
        )
        assert audit is not None
        assert first not in audit and second not in audit
