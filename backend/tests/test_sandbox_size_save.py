"""Bot definition save refuses sandbox sizes the server does not offer."""

from __future__ import annotations

import json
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

_CEILING = "This server allows a sandbox of at most 2 cores and 2048 MB of memory."
_NOT_OFFERED = "This server does not offer that sandbox size. Choose one from the list."
_CUSTOM_ONLY = "Cores and memory are only for a custom size. Choose Custom, or clear them."
_NO_SIZE = "This server's sandbox provider cannot set a sandbox's size. Set Size to Default."
_LEAST_CPU = "A custom size needs at least 1 core."
_LEAST_MEMORY = "A custom size needs at least 256 MB of memory."
_NO_MEMORY = "This server's sandbox provider cannot set a sandbox's memory. Leave memory empty."


class SizeProvider:
    def __init__(self, capabilities: Capabilities) -> None:
        self.kind = "size"
        self.capabilities = capabilities
        self.created: list[Spec] = []
        self.token = "sandbox-" + secrets.token_hex(12)

    async def create(self, spec: Spec) -> Handle:
        self.created.append(spec)
        return Handle(
            "provider-" + spec.idempotency_key.hex, spec.space_id, spec.group_id, self.token
        )

    async def describe(self, handle: Handle) -> SandboxInfo:
        del handle
        return SandboxInfo("running")

    async def pause(self, handle: Handle) -> None:
        del handle

    async def resume(self, handle: Handle, idle_seconds: int) -> Handle:
        del idle_seconds
        return handle

    async def restart(self, handle: Handle, idle_seconds: int) -> Handle:
        del idle_seconds
        return handle

    async def destroy(self, handle: Handle) -> None:
        del handle

    async def set_network_policy(
        self, handle: Handle, network: str, allowed_hosts: tuple[str, ...]
    ) -> Handle:
        del network, allowed_hosts
        return handle

    async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        del handle, command
        yield Output("stdout", b"ok")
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


_FULL = Capabilities(
    can_lock_egress=True,
    desktop=False,
    networks=frozenset({"off", "allowlist", "open"}),
    cpu_at_create=True,
    memory_at_create=True,
)
_CPU_ONLY = Capabilities(
    desktop=False,
    networks=frozenset({"off", "allowlist", "open"}),
    cpu_at_create=True,
    memory_at_create=False,
)
_FIXED = Capabilities(
    desktop=False,
    networks=frozenset({"off"}),
    cpu_at_create=False,
    memory_at_create=False,
)


async def _seed(
    database: asyncpg.Connection[Any], pool: DatabasePool, settings: str = '{"network":"off"}'
) -> tuple[Identity, UUID, UUID]:
    accounts = Accounts(pool)
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id
    )
    connection, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections
        (id,space_id,name,kind,auth_kind,credential_scope,status)
        VALUES($1,$2,'Size','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
        model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
        VALUES($1,$2,'Size','size','','',$3,'model','private',$4::jsonb,'active',0,$5)""",
        bot,
        space,
        connection,
        settings,
        owner.user_id,
    )
    return owner, space, bot


def _app(
    pool: DatabasePool,
    tickets: Tickets,
    vault: Vault,
    provider: SizeProvider | None,
    policy: Policy = DEFAULT,
) -> FastAPI:
    return create_app(pool, tickets, vault=vault, sandbox_provider=provider, policy=policy)


def _client(app: FastAPI, tickets: Tickets, identity: Identity) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", identity)},
    )


def _settings(**fields: object) -> dict[str, object]:
    body: dict[str, object] = {"network": "off", "desktop": False}
    body.update(fields)
    return body


async def _put(
    client: httpx.AsyncClient, path: str, settings: Mapping[str, object]
) -> httpx.Response:
    return await client.put(path + "/definition", json={"sandboxSettings": dict(settings)})


async def _saved(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    found = await client.get(path + "/definition")
    assert found.status_code == 200, found.text
    settings = found.json()["sandboxSettings"]
    assert isinstance(settings, dict)
    return settings


def _refused(response: httpx.Response, title: str) -> None:
    assert response.status_code == 400, response.text
    assert response.json()["title"] == title


async def test_put_refuses_invalid_custom_cpu_without_custom_hosted_large_and_over_ceiling(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = SizeProvider(_FULL)
    hosted = Policy.resolve("hosted", protected_keys=True)
    path = f"/api/spaces/{space}/bots/{bot}"
    async with (
        _client(_app(app_pool, tickets, vault, provider), tickets, owner) as client,
        _client(_app(app_pool, tickets, vault, provider, hosted), tickets, owner) as hosted_client,
    ):
        before = await _saved(client, path)
        _refused(
            await _put(client, path, _settings(size="custom", cpu=0, memoryMb=512)), _LEAST_CPU
        )
        _refused(
            await _put(client, path, _settings(size="custom", cpu=1, memoryMb=255)), _LEAST_MEMORY
        )
        _refused(await _put(client, path, _settings(size="small", cpu=1)), _CUSTOM_ONLY)
        _refused(await _put(client, path, _settings(cpu=2, memoryMb=512)), _CUSTOM_ONLY)
        _refused(await _put(hosted_client, path, _settings(size="large")), _NOT_OFFERED)
        over = await _put(hosted_client, path, _settings(size="custom", cpu=4, memoryMb=1024))
        _refused(over, _CEILING)
        over_memory = await _put(
            hosted_client, path, _settings(size="custom", cpu=2, memoryMb=4096)
        )
        _refused(over_memory, _CEILING)
        after = await _saved(client, path)
        assert after["size"] == before["size"]
        assert after["cpu"] == before["cpu"]
        assert after["memoryMb"] == before["memoryMb"]


async def test_put_refuses_malformed_named_and_custom_sizes(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    path = f"/api/spaces/{space}/bots/{bot}"
    async with _client(
        _app(app_pool, tickets, vault, SizeProvider(_FULL)), tickets, owner
    ) as client:
        for body in (
            _settings(size="huge"),
            _settings(size=1),
            _settings(size="custom", cpu="two", memoryMb=512),
            _settings(size="custom", cpu=1.5, memoryMb=512),
            _settings(size="custom", cpu=True, memoryMb=512),
            _settings(size="custom", cpu=1, memoryMb="512"),
        ):
            refused = await _put(client, path, body)
            assert refused.status_code == 400, refused.text
        _refused(
            await _put(client, path, _settings(size="custom", cpu=-1, memoryMb=512)), _LEAST_CPU
        )
        _refused(
            await _put(client, path, _settings(size="custom", memoryMb=512)),
            _LEAST_CPU,
        )
        _refused(
            await _put(client, path, _settings(size="standard", memoryMb=2048)),
            _CUSTOM_ONLY,
        )
        saved = await _saved(client, path)
        assert saved["size"] is None


async def test_named_custom_and_default_sizes_roundtrip_and_apply_on_next_create(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = SizeProvider(_FULL)
    path = f"/api/spaces/{space}/bots/{bot}"
    sandbox = path + "/sandbox"
    async with _client(_app(app_pool, tickets, vault, provider), tickets, owner) as client:
        options = await client.get(sandbox + "/options")
        assert [item["name"] for item in options.json()["sizes"]] == ["small", "standard", "large"]
        for name, cpu, memory in (
            ("small", 1, 1024),
            ("standard", 2, 2048),
            ("large", 4, 8192),
        ):
            saved = await _put(client, path, _settings(size=name))
            assert saved.status_code == 200, saved.text
            body = saved.json()["sandboxSettings"]
            assert body["size"] == name
            assert body["cpu"] is None
            assert body["memoryMb"] is None
            if provider.created:
                await client.post(sandbox + "/turn-off")
            started = await client.post(sandbox + "/commands", json={"command": "true"})
            assert started.status_code == 200, started.text
            assert provider.created[-1].cpu == cpu
            assert provider.created[-1].memory_mb == memory

        custom = await _put(
            client,
            path,
            _settings(
                size="custom",
                cpu=3,
                memoryMb=768,
                idleTimeoutMinutes=21,
            ),
        )
        assert custom.status_code == 200, custom.text
        assert custom.json()["sandboxSettings"]["size"] == "custom"
        assert custom.json()["sandboxSettings"]["cpu"] == 3
        assert custom.json()["sandboxSettings"]["memoryMb"] == 768
        running = await client.get(sandbox)
        assert running.json()["state"] == "running"
        created = len(provider.created)
        again = await client.post(sandbox + "/commands", json={"command": "true"})
        assert again.status_code == 200
        assert len(provider.created) == created
        assert provider.created[-1].cpu == 4
        await client.post(sandbox + "/turn-off")
        nxt = await client.post(sandbox + "/commands", json={"command": "true"})
        assert nxt.status_code == 200
        assert provider.created[-1].cpu == 3
        assert provider.created[-1].memory_mb == 768
        assert provider.created[-1].idle_seconds == 21 * 60

        cleared = await _put(
            client, path, _settings(size=None, network="allowlist", allowedHosts=["example.test"])
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["sandboxSettings"]["size"] is None
        await client.post(sandbox + "/turn-off")
        defaulted = await client.post(sandbox + "/commands", json={"command": "true"})
        assert defaulted.status_code == 200, defaulted.text
        assert provider.created[-1].allowed_hosts == ("example.test",)
        assert provider.created[-1].cpu is None
        assert provider.created[-1].memory_mb is None


async def test_hosted_offers_and_saves_only_sizes_within_the_ceiling(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = SizeProvider(_FULL)
    hosted = Policy.resolve("hosted", protected_keys=True)
    path = f"/api/spaces/{space}/bots/{bot}"
    async with _client(_app(app_pool, tickets, vault, provider, hosted), tickets, owner) as client:
        options = await client.get(path + "/sandbox/options")
        assert options.json()["maxCpu"] == 2
        assert options.json()["maxMemoryMb"] == 2048
        assert [item["name"] for item in options.json()["sizes"]] == ["small", "standard"]
        for minutes in (0, 16):
            _refused(
                await _put(client, path, _settings(idleTimeoutMinutes=minutes)),
                "Choose an idle time from 1 to 15 minutes.",
            )
        small = await _put(client, path, _settings(size="small"))
        assert small.status_code == 200, small.text
        standard = await _put(client, path, _settings(size="standard"))
        assert standard.status_code == 200, standard.text
        custom = await _put(client, path, _settings(size="custom", cpu=2, memoryMb=2048))
        assert custom.status_code == 200, custom.text
        assert custom.json()["sandboxSettings"]["cpu"] == 2
        started = await client.post(path + "/sandbox/commands", json={"command": "true"})
        assert started.status_code == 200, started.text
        assert provider.created[-1].cpu == 2
        assert provider.created[-1].memory_mb == 2048


async def test_fixed_size_and_cpu_only_providers_match_get_options(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    path = f"/api/spaces/{space}/bots/{bot}"
    async with (
        _client(_app(app_pool, tickets, vault, SizeProvider(_FIXED)), tickets, owner) as fixed,
        _client(
            _app(app_pool, tickets, vault, SizeProvider(_CPU_ONLY)), tickets, owner
        ) as cpu_only,
        _client(_app(app_pool, tickets, vault, None), tickets, owner) as none,
    ):
        fixed_options = await fixed.get(path + "/sandbox/options")
        assert fixed_options.json()["sizes"] == []
        assert fixed_options.json()["customSize"] is False
        _refused(await _put(fixed, path, _settings(size="small")), _NOT_OFFERED)
        _refused(await _put(fixed, path, _settings(size="custom", cpu=1, memoryMb=512)), _NO_SIZE)
        allowed = await _put(fixed, path, _settings(size=None))
        assert allowed.status_code == 200, allowed.text

        cpu_options = await cpu_only.get(path + "/sandbox/options")
        assert cpu_options.json()["customSize"] is True
        assert cpu_options.json()["sizes"][0]["memoryMb"] is None
        assert cpu_options.json()["sizes"][0]["label"] == "Small (1 core)"
        named = await _put(cpu_only, path, _settings(size="small"))
        assert named.status_code == 200, named.text
        custom = await _put(cpu_only, path, _settings(size="custom", cpu=2))
        assert custom.status_code == 200, custom.text
        _refused(
            await _put(cpu_only, path, _settings(size="custom", cpu=2, memoryMb=1024)),
            _NO_MEMORY,
        )

        none_options = await none.get(path + "/sandbox/options")
        assert none_options.json()["available"] is False
        assert none_options.json()["sizes"] == []
        _refused(await _put(none, path, _settings(size="small")), _NOT_OFFERED)


async def test_previously_saved_over_ceiling_size_falls_back_when_the_sandbox_is_made(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, space, bot = await _seed(
        database,
        app_pool,
        json.dumps({"network": "off", "desktop": False, "size": "large"}),
    )
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = SizeProvider(_FULL)
    hosted = Policy.resolve("hosted", protected_keys=True)
    path = f"/api/spaces/{space}/bots/{bot}"
    async with _client(_app(app_pool, tickets, vault, provider, hosted), tickets, owner) as client:
        stored = await _saved(client, path)
        assert stored["size"] == "large"
        started = await client.post(path + "/sandbox/commands", json={"command": "true"})
        assert started.status_code == 200, started.text
        assert provider.created[-1].cpu is None
        assert provider.created[-1].memory_mb is None
        running = await client.get(path + "/sandbox")
        assert running.json()["state"] == "running"
        renamed = await client.put(path + "/definition", json={"name": "Kept"})
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["sandboxSettings"]["size"] == "large"
        still = await client.get(path + "/sandbox")
        assert still.json()["state"] == "running"
        assert len(provider.created) == 1

        custom_bot = uuid4()
        await database.execute(
            """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
            model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,
            created_by_user_id)
            SELECT $1,space_id,'Custom','custom','','',model_connection_id,model,sandbox_policy,
            '{"network":"off","size":"custom","cpu":8,"memoryMb":8192}'::jsonb,'active',0,
            created_by_user_id FROM bots WHERE id=$2""",
            custom_bot,
            bot,
        )
        custom_path = f"/api/spaces/{space}/bots/{custom_bot}"
        custom_started = await client.post(
            custom_path + "/sandbox/commands", json={"command": "true"}
        )
        assert custom_started.status_code == 200, custom_started.text
        assert provider.created[-1].cpu is None
        assert provider.created[-1].memory_mb is None
