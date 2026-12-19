"""A bot's sandbox command is given the git credentials it was granted, and never shows them."""

from __future__ import annotations

import json
import logging
import os
import secrets
from collections.abc import Sequence
from typing import Any, Literal
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_sandbox_execution_postgres import ScriptedProvider, Seed, _seed

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.git.command import GitCommands, GitCredential
from drover.policy import DEFAULT
from drover.sandboxes import GovernedSandbox, SandboxBroker, SandboxCallStamp, SandboxRunContext
from drover.sandboxes.execution import SandboxInvocationResult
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


class _World:
    def __init__(self, database: asyncpg.Connection[Any], pool: DatabasePool) -> None:
        self.database = database
        self.pool = pool
        self.provider = ScriptedProvider()
        self.host = _Host()
        self.broker = SandboxBroker(
            pool, Vault([os.urandom(32)]), self.provider, DEFAULT, GitCommands([self.host])
        )
        self.bridge = GovernedSandbox(self.broker)
        self.seed: Seed

    async def start(self) -> _World:
        self.seed = await _seed(self.database, self.pool, self.broker)
        return self

    async def member(self) -> UUID:
        user, name = uuid4(), f"member-{uuid4().hex}"
        await self.database.execute(
            """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,
                 email_confirmed,security_stamp,concurrency_stamp,phone_number_confirmed,
                 two_factor_enabled,lockout_enabled,access_failed_count)
               VALUES($1,$2::varchar,upper($2::varchar),$3::varchar,upper($3::varchar),true,$4,$5,
                 false,false,false,0)""",
            user,
            name,
            f"{name}@git.test",
            uuid4().hex,
            uuid4().hex,
        )
        return user

    async def account(
        self,
        login: str,
        *,
        token: str | None = None,
        personal: bool = False,
        by: UUID | None = None,
        access: str = "write",
        repositories: Sequence[str] = (),
        external: str = "42",
    ) -> UUID:
        seed, identifier = self.seed, uuid4()
        secret: UUID | None = None
        owner = by or seed.user
        if token is not None:
            secret, audience = uuid4(), owner if personal else UUID(int=0)
            await self.database.execute(
                """INSERT INTO secrets(id,space_id,audience_user_id,kind,ciphertext,
                     created_by_user_id) VALUES($1,$2,$3,'git_token',$4,$5)""",
                secret,
                seed.space,
                audience,
                self.broker.vault.seal(seed.space, secret, audience, "git_token", token),
                owner,
            )
        await self.database.execute(
            """INSERT INTO git_accounts(id,space_id,host,external_id,login,kind,
                 connected_by_user_id,token_secret_id,token_is_personal)
               VALUES($1,$2,'github',$3,$4,'organization',$5,$6,$7)""",
            identifier,
            seed.space,
            external if token is None else f"token:{login}",
            login,
            owner,
            secret,
            personal,
        )
        await self.database.execute(
            """INSERT INTO git_access(space_id,git_account_id,bot_id,access,repositories,
                 granted_by_user_id) VALUES($1,$2,$3,$4,$5,$6)""",
            seed.space,
            identifier,
            seed.bot,
            access,
            list(repositories),
            seed.user,
        )
        return identifier

    async def call(self, name: str, arguments: dict[str, object]) -> SandboxInvocationResult:
        seed = self.seed
        tool, definition = seed.tool, seed.definition
        if name != "sandbox.run":
            row = await self.database.fetchrow(
                "SELECT id,definition_hash FROM tools WHERE space_id=$1 AND name=$2",
                seed.space,
                name,
            )
            assert row is not None
            tool, definition = row["id"], row["definition_hash"]
            await self.database.execute(
                """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
                   VALUES($1,$2,$3,'allow','current') ON CONFLICT DO NOTHING""",
                seed.space,
                seed.bot,
                tool,
            )
        call = uuid4()
        await self.database.execute(
            """INSERT INTO tool_calls
               (id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,arguments,status,
                is_error,model_call_id,tool_definition_hash)
               SELECT $1,space_id,audience_user_id,run_id,thread_id,$2,$3,$4::jsonb,'running',
                false,$5,$6 FROM tool_calls WHERE id=$7""",
            call,
            tool,
            name,
            json.dumps(arguments, separators=(",", ":")),
            f"model-{call.hex}",
            definition,
            seed.call,
        )
        context = SandboxRunContext(
            seed.run, seed.bot, seed.thread, seed.space, seed.user, seed.owner, 1
        )
        async with TenantScope(
            self.pool.raw_pool, TenantContext(seed.space, seed.user)
        ).begin() as work:
            prepared = await self.bridge.prepare(
                work, context, SandboxCallStamp(call, tool, name, definition, arguments)
            )
            await work.commit()
        self.prepared = prepared
        return await self.bridge.invoke(prepared)


@pytest.fixture
async def world(database: asyncpg.Connection[Any], app_pool: DatabasePool) -> _World:
    return await _World(database, app_pool).start()


async def test_a_command_is_given_the_bots_git_credentials_in_its_environment_only(
    world: _World,
) -> None:
    shared = "shared-" + secrets.token_hex(12)
    await world.account("acme", repositories=["website"])
    await world.account("beta", token=shared)

    result = await world.call("sandbox.run", {"command": "git clone https://github.com/acme/x"})

    sent = world.provider.commands[-1]
    assert sent.arguments == ("-l", "-c", "git clone https://github.com/acme/x")
    assert world.host.asked == [("42", ("website",), "write")]
    environment = dict(sent.environment)
    assert environment["GIT_TERMINAL_PROMPT"] == "0"
    assert environment["GIT_CONFIG_COUNT"] == "3"
    assert environment["DROVER_GIT_USER_1"] == "x-access-token"
    assert environment["DROVER_GIT_TOKEN_1"] == world.host.value
    assert environment["DROVER_GIT_USER_2"] == "beta"
    assert environment["DROVER_GIT_TOKEN_2"] == shared
    for value in (world.host.value, shared):
        assert value not in repr(sent)
        assert value not in repr(world.prepared)
        assert value not in repr(result)
        assert not [key for key, text in environment.items() if "CONFIG" in key and value in text]


async def test_a_bot_with_no_git_access_gets_no_environment(world: _World) -> None:
    await world.call("sandbox.run", {"command": "env"})

    assert dict(world.provider.commands[-1].environment) == {}
    assert world.host.asked == []


async def test_what_a_command_prints_never_shows_a_credential(world: _World) -> None:
    shared = "shared-" + secrets.token_hex(12)
    await world.account("acme")
    await world.account("beta", token=shared)
    world.provider.stdout = f"DROVER_GIT_TOKEN_1={world.host.value}\nagain {shared}\n".encode()
    world.provider.stderr = f"fatal: bad {shared}".encode()

    result = await world.call("sandbox.run", {"command": "env"})

    assert result.result["stdout"] == "DROVER_GIT_TOKEN_1=[redacted]\nagain [redacted]\n"
    assert result.result["stderr"] == "fatal: bad [redacted]"
    assert world.host.value not in repr(result.result)
    assert shared not in repr(result.result)


async def test_a_credential_a_command_wrote_to_a_file_is_not_read_back(world: _World) -> None:
    shared = "shared-" + secrets.token_hex(12)
    await world.account("beta", token=shared)
    await world.call("sandbox.run", {"command": "env > /work/kept"})
    world.provider.files["/work/kept"] = f"TOKEN={shared}\n".encode()

    read = await world.call("sandbox.read_file", {"path": "/work/kept"})
    shared_file = await world.call("sandbox.share_file", {"path": "/work/kept"})
    commands = len(world.provider.commands)
    failed = await world.call("sandbox.read_file", {"path": "/work/gone"})

    assert read.result["content"] == "TOKEN=[redacted]\n"
    assert shared_file.file is not None
    assert shared_file.file.content == b"TOKEN=[redacted]\n"
    # A failed read says only this server's sentence, so no sandbox text can carry it, and a
    # file call runs no command that could be given the credential.
    assert failed.result == {"error": "There is no file or folder at /work/gone in the sandbox."}
    assert len(world.provider.commands) == commands


async def test_a_token_private_to_another_person_is_not_given_and_is_not_logged(
    world: _World, caplog: pytest.LogCaptureFixture
) -> None:
    other = await world.member()
    theirs, mine = "theirs-" + secrets.token_hex(12), "mine-" + secrets.token_hex(12)
    await world.account("their-org", token=theirs, personal=True, by=other)
    await world.account("my-org", token=mine, personal=True)

    with caplog.at_level(logging.DEBUG):
        await world.call("sandbox.run", {"command": "git fetch"})

    environment = dict(world.provider.commands[-1].environment)
    assert theirs not in environment.values()
    assert environment["DROVER_GIT_USER_1"] == "my-org"
    assert environment["DROVER_GIT_TOKEN_1"] == mine
    assert "DROVER_GIT_TOKEN_2" not in environment
    assert theirs not in caplog.text
    assert mine not in caplog.text


async def test_a_token_the_vault_cannot_open_leaves_its_account_out(
    world: _World, caplog: pytest.LogCaptureFixture
) -> None:
    kept = "kept-" + secrets.token_hex(12)
    broken = await world.account("acme", token="lost-" + secrets.token_hex(12))
    await world.account("beta", token=kept)
    await world.database.execute(
        """UPDATE secrets SET ciphertext=ciphertext||'\\x00'::bytea
           WHERE id=(SELECT token_secret_id FROM git_accounts WHERE id=$1)""",
        broken,
    )

    with caplog.at_level(logging.WARNING):
        result = await world.call("sandbox.run", {"command": "git fetch"})

    environment = dict(world.provider.commands[-1].environment)
    assert result.is_error is False
    assert environment["DROVER_GIT_USER_1"] == "beta"
    assert environment["DROVER_GIT_TOKEN_1"] == kept
    assert f"git account {broken} cannot be read" in caplog.text
