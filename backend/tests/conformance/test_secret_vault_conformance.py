"""Every Python secret vault through the one vault suite (secret_vault_suite.py), over real
PostgreSQL.

Ports DataProtectionSecretVaultTests.cs: the AES-GCM vault in drover/vault.py, the only Python
vault, as the application role under row-level security, each session one tenant transaction.
Spaces and people are made by the database owner, as the .NET rig makes them through its context.
A new vault joins by adding a rig.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest

pytest.register_assert_rewrite("secret_vault_suite")

from secret_vault_suite import CHECKS, DOTNET_SCENARIOS, VaultRig, VaultSession

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.vault import SecretNotFound, SecretUnreadable, Vault


class _Session:
    def __init__(self, vault: Vault, work: TenantWork, space: UUID, user: UUID) -> None:
        self.vault = vault
        self.work = work
        self.space = space
        self.user = user

    async def commit(self) -> None:
        await self.work.commit()

    async def read_stored(self, secret: UUID) -> bytes:
        stored = await self.work.connection.fetchval(
            "SELECT ciphertext FROM secrets WHERE id=$1", secret
        )
        assert isinstance(stored, bytes)
        return stored

    async def write_stored(self, secret: UUID, stored: bytes) -> None:
        changed = await self.work.connection.execute(
            "UPDATE secrets SET ciphertext=$2 WHERE id=$1", secret, stored
        )
        assert changed == "UPDATE 1"

    async def rewrite(self, secret: UUID, *, kind: str, audience: UUID) -> None:
        changed = await self.work.connection.execute(
            "UPDATE secrets SET kind=$2,audience_user_id=$3 WHERE id=$1", secret, kind, audience
        )
        assert changed == "UPDATE 1"


def aes_gcm(database: asyncpg.Connection[Any], pool: DatabasePool, vault: Vault) -> VaultRig:
    async def create_space() -> UUID:
        space = uuid4()
        await database.execute(
            "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Conformance',$2)",
            space,
            f"conformance-{space.hex}",
        )
        return space

    async def create_member(space: UUID) -> UUID:
        user = uuid4()
        name = f"{user.hex}@example.test"
        await database.execute(
            """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,
               email_confirmed,security_stamp,concurrency_stamp,phone_number_confirmed,
               two_factor_enabled,lockout_enabled,access_failed_count)
               VALUES($1,$2::varchar,upper($2::varchar),$2::varchar,upper($2::varchar),true,$3,$4,
               false,false,false,0)""",
            user,
            name,
            uuid4().hex,
            uuid4().hex,
        )
        await database.execute(
            "INSERT INTO user_profiles(user_id,display_name) VALUES($1,'Member')", user
        )
        await database.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
            uuid4(),
            space,
            user,
        )
        return user

    @asynccontextmanager
    async def open_session(space: UUID, user: UUID) -> AsyncIterator[VaultSession]:
        scope = TenantScope(pool.raw_pool, TenantContext(space, user))
        async with scope.begin() as work:
            yield _Session(vault, work, space, user)

    return VaultRig(create_space, create_member, open_session)


ADAPTERS: dict[str, Callable[[asyncpg.Connection[Any], DatabasePool, Vault], VaultRig]] = {
    "aes_gcm": aes_gcm,
}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_secret_vault_suite(
    adapter: str, check: str, database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    vault = Vault([os.urandom(32)])
    await CHECKS[check](ADAPTERS[adapter](database, app_pool, vault))


def test_every_adapter_is_asked_every_scenario() -> None:
    """SecretVaultConformance has no claims: each adapter is asked all nine .NET scenarios, and the
    Python ones, by the names the parametrized test above runs."""
    assert len(DOTNET_SCENARIOS) == 9
    assert DOTNET_SCENARIOS <= set(CHECKS)
    assert DOTNET_SCENARIOS == {
        "Reveal_returns_what_was_stored",
        "What_is_stored_does_not_contain_the_value",
        "Replace_changes_the_value_and_keeps_the_id",
        "Delete_removes_the_secret",
        "Reveal_of_an_unknown_id_throws",
        "A_private_secret_is_invisible_to_another_member_of_the_space",
        "A_ciphertext_copied_to_another_secret_does_not_decrypt",
        "A_ciphertext_copied_to_another_spaces_row_does_not_decrypt",
        "A_space_cannot_reveal_another_spaces_secret_by_id",
    }


# The AES-GCM vault's own checks: the key ring (Vault.load's rotation) and the old error contract.


async def test_a_rotated_ring_reads_old_secrets_and_seals_new_ones_with_the_first_key(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    old, new = os.urandom(32), os.urandom(32)
    rig = aes_gcm(database, app_pool, Vault([old]))
    space = await rig.create_space()
    user = await rig.create_member(space)
    async with rig.open_session(space, user) as session:
        secret = await session.vault.store(session.work, space, user, "model_key", "before")
        await session.commit()

    rotated = aes_gcm(database, app_pool, Vault([new, old]))
    async with rotated.open_session(space, user) as session:
        assert await session.vault.reveal(session.work, space, secret, "model_key") == "before"
        await session.vault.replace(session.work, space, secret, "model_key", "after")
        await session.commit()

    retired = aes_gcm(database, app_pool, Vault([new]))
    async with retired.open_session(space, user) as session:
        assert await session.vault.reveal(session.work, space, secret, "model_key") == "after"
    stale = aes_gcm(database, app_pool, Vault([old]))
    async with stale.open_session(space, user) as session:
        with pytest.raises(SecretUnreadable):
            await session.vault.reveal(session.work, space, secret, "model_key")


def test_both_refusals_stay_value_errors_with_their_earlier_words() -> None:
    # Callers turn a vault ValueError into their own refusal (a run's error, a tool's, a failed
    # listing); both kinds stay one, and neither is a LookupError a route reads as a 404.
    for refusal, words in (
        (SecretNotFound(), "Secret unavailable"),
        (SecretUnreadable(), "Secret unavailable or requires conversion"),
    ):
        assert isinstance(refusal, ValueError)
        assert not isinstance(refusal, LookupError)
        assert str(refusal) == words
