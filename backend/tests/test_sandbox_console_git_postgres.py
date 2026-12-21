"""A person's sandbox console command is given the bot's git credentials, and never shows them."""

from __future__ import annotations

import logging
import secrets
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any, Literal
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.git.command import GitCommands, GitCredential
from drover.policy import DEFAULT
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


class _Host:
    kind = "github"
    git_host = "github.com"
    setup_problem: str | None = None

    def __init__(self) -> None:
        self.asked: list[tuple[str, tuple[str, ...], str]] = []
        self.value = "installation-" + secrets.token_hex(12)

    async def issue_credential(
        self, account_id: str, repositories: Sequence[str], access: Literal["read", "write"]
    ) -> GitCredential:
        self.asked.append((account_id, tuple(repositories), access))
        return GitCredential("x-access-token", self.value, 4102444800.0)


class _Provider:
    kind = "console-git"
    capabilities = Capabilities(desktop=True, networks=frozenset({"off"}))

    def __init__(self) -> None:
        self.commands: list[Command] = []
        self.stdout = b"worked"
        self.stderr = b""
        self.token = "sandbox-" + secrets.token_hex(12)

    async def create(self, spec: Spec) -> Handle:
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
        del handle
        self.commands.append(command)
        yield Output("stdout", self.stdout)
        if self.stderr:
            yield Output("stderr", self.stderr)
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
) -> tuple[Identity, Identity, Identity, Identity, UUID, UUID]:
    accounts = Accounts(pool)
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    admin = await accounts.register(
        f"{uuid4()}@example.test", "Admin", secrets.token_urlsafe(24), None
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
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'admin')",
        uuid4(),
        space,
        admin.user_id,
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
    return owner, admin, member, outsider, space, bot


async def _account(
    database: asyncpg.Connection[Any],
    vault: Vault,
    space: UUID,
    bot: UUID,
    login: str,
    *,
    by: UUID,
    token: str | None = None,
    personal: bool = False,
    access: str = "write",
    repositories: Sequence[str] = (),
    external: str = "42",
) -> UUID:
    identifier = uuid4()
    secret: UUID | None = None
    if token is not None:
        secret, audience = uuid4(), by if personal else UUID(int=0)
        await database.execute(
            """INSERT INTO secrets(id,space_id,audience_user_id,kind,ciphertext,
                 created_by_user_id) VALUES($1,$2,$3,'git_token',$4,$5)""",
            secret,
            space,
            audience,
            vault.seal(space, secret, audience, "git_token", token),
            by,
        )
    await database.execute(
        """INSERT INTO git_accounts(id,space_id,host,external_id,login,kind,
             connected_by_user_id,token_secret_id,token_is_personal)
           VALUES($1,$2,'github',$3,$4,'organization',$5,$6,$7)""",
        identifier,
        space,
        external if token is None else f"token:{login}",
        login,
        by,
        secret,
        personal,
    )
    await database.execute(
        """INSERT INTO git_access(space_id,git_account_id,bot_id,access,repositories,
             granted_by_user_id) VALUES($1,$2,$3,$4,$5,$6)""",
        space,
        identifier,
        bot,
        access,
        list(repositories),
        by,
    )
    return identifier


def _app(
    pool: DatabasePool,
    tickets: Tickets,
    vault: Vault,
    provider: _Provider,
    git: GitCommands | None = None,
) -> FastAPI:
    return create_app(
        pool,
        tickets,
        vault=vault,
        sandbox_provider=provider,
        policy=DEFAULT,
        git_commands=git,
    )


def _client(app: FastAPI, tickets: Tickets, identity: Identity) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", identity)},
    )


def _environment(provider: _Provider) -> dict[str, str]:
    return dict(provider.commands[-1].environment)


async def _grants(database: asyncpg.Connection[Any], bot: UUID) -> list[tuple[object, ...]]:
    rows = await database.fetch(
        """SELECT git_account_id,access,repositories,granted_by_user_id
             FROM git_access WHERE bot_id=$1 ORDER BY git_account_id""",
        bot,
    )
    return [tuple(row) for row in rows]


async def _audit(database: asyncpg.Connection[Any]) -> str:
    text = await database.fetchval("SELECT coalesce(string_agg(data::text,''),'') FROM audit_log")
    return str(text)


async def test_a_persons_console_command_is_given_the_bots_git_credentials(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, _, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = _Provider()
    host = _Host()
    shared = "shared-" + secrets.token_hex(12)
    await _account(database, vault, space, bot, "acme", by=owner.user_id, repositories=["website"])
    await _account(database, vault, space, bot, "beta", by=owner.user_id, token=shared)
    before = await _grants(database, bot)
    app = _app(app_pool, tickets, vault, provider, GitCommands([host]))
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/commands"
    async with _client(app, tickets, owner) as client:
        answer = await client.post(path, json={"command": "git clone https://github.com/acme/x"})

    assert answer.status_code == 200, answer.text
    sent = provider.commands[-1]
    assert sent.arguments == ("-l", "-c", "git clone https://github.com/acme/x")
    assert host.asked == [("42", ("website",), "write")]
    environment = _environment(provider)
    assert environment["GIT_TERMINAL_PROMPT"] == "0"
    assert environment["DROVER_GIT_USER_1"] == "x-access-token"
    assert environment["DROVER_GIT_TOKEN_1"] == host.value
    assert environment["DROVER_GIT_USER_2"] == "beta"
    assert environment["DROVER_GIT_TOKEN_2"] == shared
    for value in (host.value, shared, provider.token):
        assert value not in answer.text
        assert value not in repr(sent)
        assert not [key for key, text in environment.items() if "CONFIG" in key and value in text]
    assert await _grants(database, bot) == before
    audit = await _audit(database)
    assert host.value not in audit
    assert shared not in audit
    assert "git clone" not in audit


async def test_the_composed_app_gives_a_console_command_a_space_token(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, _, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = _Provider()
    shared = "shared-" + secrets.token_hex(12)
    await _account(database, vault, space, bot, "beta", by=owner.user_id, token=shared)
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/commands"
    async with _client(app, tickets, owner) as client:
        answer = await client.post(path, json={"command": "git fetch"})

    assert answer.status_code == 200, answer.text
    environment = _environment(provider)
    assert environment["DROVER_GIT_USER_1"] == "beta"
    assert environment["DROVER_GIT_TOKEN_1"] == shared
    assert shared not in answer.text


async def test_read_access_asks_the_host_only_for_the_granted_repositories(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, _, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = _Provider()
    host = _Host()
    await _account(
        database,
        vault,
        space,
        bot,
        "acme",
        by=owner.user_id,
        access="read",
        repositories=["website"],
    )
    app = _app(app_pool, tickets, vault, provider, GitCommands([host]))
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/commands"
    async with _client(app, tickets, owner) as client:
        answer = await client.post(path, json={"command": "git fetch"})

    assert answer.status_code == 200, answer.text
    assert host.asked == [("42", ("website",), "read")]
    assert _environment(provider)["DROVER_GIT_TOKEN_1"] == host.value


async def test_a_bot_with_no_git_access_gets_no_environment(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, _, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = _Provider()
    host = _Host()
    app = _app(app_pool, tickets, vault, provider, GitCommands([host]))
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/commands"
    async with _client(app, tickets, owner) as client:
        answer = await client.post(path, json={"command": "env"})

    assert answer.status_code == 200, answer.text
    assert _environment(provider) == {}
    assert host.asked == []


async def test_what_a_console_command_prints_never_shows_a_credential(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    owner, _, _, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = _Provider()
    host = _Host()
    shared = "shared-" + secrets.token_hex(12)
    await _account(database, vault, space, bot, "acme", by=owner.user_id)
    await _account(database, vault, space, bot, "beta", by=owner.user_id, token=shared)
    provider.stdout = f"DROVER_GIT_TOKEN_1={host.value}\nagain {shared}\n".encode()
    provider.stderr = f"fatal: bad {shared}".encode()
    app = _app(app_pool, tickets, vault, provider, GitCommands([host]))
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/commands"
    with caplog.at_level(logging.DEBUG):
        async with _client(app, tickets, owner) as client:
            answer = await client.post(path, json={"command": "env"})

    assert answer.status_code == 200, answer.text
    assert answer.json()["stdout"] == "DROVER_GIT_TOKEN_1=[redacted]\nagain [redacted]\n"
    assert answer.json()["stderr"] == "fatal: bad [redacted]"
    for value in (host.value, shared, provider.token):
        assert value not in answer.text
        assert value not in caplog.text
        assert value not in await _audit(database)


async def test_a_token_private_to_another_person_is_not_given_to_their_console_command(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    owner, admin, _, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = _Provider()
    theirs = "theirs-" + secrets.token_hex(12)
    mine = "mine-" + secrets.token_hex(12)
    shared = "shared-" + secrets.token_hex(12)
    await _account(
        database, vault, space, bot, "their-org", by=owner.user_id, token=theirs, personal=True
    )
    await _account(
        database, vault, space, bot, "admin-org", by=admin.user_id, token=mine, personal=True
    )
    await _account(database, vault, space, bot, "space-org", by=owner.user_id, token=shared)
    app = _app(app_pool, tickets, vault, provider, GitCommands([_Host()]))
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/commands"
    with caplog.at_level(logging.DEBUG):
        async with _client(app, tickets, admin) as client:
            answer = await client.post(path, json={"command": "git fetch"})

    assert answer.status_code == 200, answer.text
    environment = _environment(provider)
    values = set(environment.values())
    assert theirs not in values
    assert mine in values
    assert shared in values
    assert environment["DROVER_GIT_USER_1"] == "admin-org"
    assert environment["DROVER_GIT_TOKEN_1"] == mine
    assert environment["DROVER_GIT_USER_2"] == "space-org"
    assert environment["DROVER_GIT_TOKEN_2"] == shared
    assert "DROVER_GIT_TOKEN_3" not in environment
    for value in (theirs, mine, shared):
        assert value not in answer.text
        assert value not in caplog.text
        assert value not in await _audit(database)


async def test_the_owner_still_gets_their_own_personal_token(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, _, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = _Provider()
    mine = "mine-" + secrets.token_hex(12)
    await _account(
        database, vault, space, bot, "my-org", by=owner.user_id, token=mine, personal=True
    )
    app = _app(app_pool, tickets, vault, provider, GitCommands([_Host()]))
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/commands"
    async with _client(app, tickets, owner) as client:
        answer = await client.post(path, json={"command": "git fetch"})

    assert answer.status_code == 200, answer.text
    environment = _environment(provider)
    assert environment["DROVER_GIT_USER_1"] == "my-org"
    assert environment["DROVER_GIT_TOKEN_1"] == mine
    assert mine not in answer.text


async def test_console_git_access_keeps_the_sandbox_permission_gates(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, member, outsider, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = _Provider()
    host = _Host()
    shared = "shared-" + secrets.token_hex(12)
    await _account(database, vault, space, bot, "acme", by=owner.user_id)
    await _account(database, vault, space, bot, "beta", by=owner.user_id, token=shared)
    app = _app(app_pool, tickets, vault, provider, GitCommands([host]))
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/commands"
    async with (
        _client(app, tickets, member) as member_client,
        _client(app, tickets, outsider) as outsider_client,
        _client(app, tickets, owner) as owner_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as anonymous,
    ):
        refused = await member_client.post(path, json={"command": "git fetch"})
        hidden = await outsider_client.post(path, json={"command": "git fetch"})
        unauth = await anonymous.post(path, json={"command": "git fetch"})
        empty = await owner_client.post(path, json={"command": "  "})
        missing = await owner_client.post(
            path.replace(str(bot), str(uuid4())), json={"command": "git fetch"}
        )

    assert refused.status_code == 403
    assert (hidden.status_code, hidden.content) == (404, b"")
    assert unauth.status_code == 401
    assert empty.status_code == 400
    assert (missing.status_code, missing.content) == (404, b"")
    assert provider.commands == []
    assert host.asked == []
    for answer in (refused, hidden, unauth, empty, missing):
        assert shared not in answer.text
        assert host.value not in answer.text


async def test_a_bot_with_no_sandbox_is_refused_before_a_credential_is_issued(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, _, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = _Provider()
    host = _Host()
    await _account(database, vault, space, bot, "acme", by=owner.user_id)
    await database.execute("UPDATE bots SET sandbox_policy='none' WHERE id=$1", bot)
    app = _app(app_pool, tickets, vault, provider, GitCommands([host]))
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/commands"
    async with _client(app, tickets, owner) as client:
        answer = await client.post(path, json={"command": "git fetch"})

    assert answer.status_code == 409
    assert provider.commands == []
    assert host.asked == []
    assert host.value not in answer.text
