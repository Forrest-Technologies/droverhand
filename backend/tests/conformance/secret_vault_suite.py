"""What every secret vault must do, ported from
tests/Drover.Adapters.Conformance/Secrets/SecretVaultConformance.cs.

A vault runs inside a tenant scope the caller opened, acting as one person in one space, and the
caller commits. A rig supplies what the .NET adapter hooks do: a new space, a new member of it, and
a session (``VaultSession``) with the stored bytes reachable, as an attacker with database access
could read and write them.

The .NET vault suite has no claims: every adapter is asked every scenario (``CHECKS``).

Differences from the .NET protocol, so a reader can map one to the other:

- ``reveal``, ``replace`` and ``delete`` take the kind and audience the caller expects, where .NET
  takes the id alone. Kept on purpose: the kind in the lookup stops a secret id of one kind being
  revealed where another is read (a model key sent as a tool header), and both are bound into the
  ciphertext's associated data (drover/vault.py ``_context``), so a row whose kind or audience was
  rewritten does not open. The scenarios pass the kind and audience the secret was stored with,
  and the two Python-only scenarios at the end check both guards.
- Not found is ``SecretNotFound`` (.NET ``KeyNotFoundException``); a ciphertext that does not open
  is ``SecretUnreadable`` (.NET ``CryptographicException``). Each is checked to be exactly that
  error and not the other.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID, uuid4

import pytest

from drover.data import TenantWork
from drover.vault import SecretNotFound, SecretUnreadable, Vault

VALUE = "conformance-value-7f3a91c2"

EVERYONE = UUID(int=0)


class VaultSession(Protocol):
    """One unit of work against a vault, as a service runs it (IVaultSession)."""

    vault: Vault
    work: TenantWork
    space: UUID
    user: UUID

    async def commit(self) -> None:
        """Ends the unit of work. Nothing the vault did is visible to another session before this."""

    async def read_stored(self, secret: UUID) -> bytes:
        """The bytes the adapter keeps for the secret, exactly as stored."""

    async def write_stored(self, secret: UUID, stored: bytes) -> None:
        """Replaces the bytes kept for the secret, as an attacker with database access could."""

    async def rewrite(self, secret: UUID, *, kind: str, audience: UUID) -> None:
        """Rewrites the secret's kind and audience columns, as an attacker with database access
        could. Python-only: the .NET vault binds neither."""


@dataclass(frozen=True, slots=True)
class VaultRig:
    create_space: Callable[[], Awaitable[UUID]]
    create_member: Callable[[UUID], Awaitable[UUID]]
    open_session: Callable[[UUID, UUID], AbstractAsyncContextManager[VaultSession]]


async def _new_space_with_member(rig: VaultRig) -> tuple[UUID, UUID]:
    space = await rig.create_space()
    return space, await rig.create_member(space)


async def _run[T](
    rig: VaultRig, space: UUID, user: UUID, work: Callable[[VaultSession], Awaitable[T]]
) -> T:
    async with rig.open_session(space, user) as session:
        result = await work(session)
        await session.commit()
        return result


def _store(
    kind: str, value: str = VALUE, *, private: bool = False
) -> Callable[[VaultSession], Awaitable[UUID]]:
    async def store(session: VaultSession) -> UUID:
        return await session.vault.store(
            session.work, session.space, session.user, kind, value, private=private
        )

    return store


def _reveal(
    secret: UUID, kind: str, audience: UUID = EVERYONE
) -> Callable[[VaultSession], Awaitable[str]]:
    async def reveal(session: VaultSession) -> str:
        return await session.vault.reveal(
            session.work, session.space, secret, kind, audience=audience
        )

    return reveal


async def _refused[E: BaseException](
    expected: type[E], other: type[BaseException], attempt: Awaitable[object]
) -> E:
    with pytest.raises(expected) as caught:
        await attempt
    assert not isinstance(caught.value, other)
    # What the vault raises never carries a value, the stored bytes, or an error that does.
    assert VALUE not in repr(caught.value)
    assert caught.value.__cause__ is None
    return caught.value


async def reveal_returns_what_was_stored(rig: VaultRig) -> None:
    space, user = await _new_space_with_member(rig)
    secret = await _run(rig, space, user, _store("model_key"))

    revealed = await _run(rig, space, user, _reveal(secret, "model_key"))

    assert revealed == VALUE


async def what_is_stored_does_not_contain_the_value(rig: VaultRig) -> None:
    space, user = await _new_space_with_member(rig)
    secret = await _run(rig, space, user, _store("model_key"))

    stored = await _run(rig, space, user, lambda session: session.read_stored(secret))

    assert VALUE.encode() not in stored
    assert VALUE not in stored.decode("utf-8", "replace")


async def replace_changes_the_value_and_keeps_the_id(rig: VaultRig) -> None:
    space, user = await _new_space_with_member(rig)
    secret = await _run(rig, space, user, _store("tool_header"))

    async def replace(session: VaultSession) -> None:
        await session.vault.replace(
            session.work, session.space, secret, "tool_header", "replacement-value-5d1e"
        )

    await _run(rig, space, user, replace)

    assert await _run(rig, space, user, _reveal(secret, "tool_header")) == "replacement-value-5d1e"


async def delete_removes_the_secret(rig: VaultRig) -> None:
    space, user = await _new_space_with_member(rig)
    secret = await _run(rig, space, user, _store("push_key"))

    async def delete(session: VaultSession) -> None:
        await session.vault.delete(session.work, session.space, secret, "push_key")

    await _run(rig, space, user, delete)

    await _refused(
        SecretNotFound, SecretUnreadable, _run(rig, space, user, _reveal(secret, "push_key"))
    )


async def reveal_of_an_unknown_id_throws(rig: VaultRig) -> None:
    space, user = await _new_space_with_member(rig)

    await _refused(
        SecretNotFound, SecretUnreadable, _run(rig, space, user, _reveal(uuid4(), "model_key"))
    )


async def a_private_secret_is_invisible_to_another_member_of_the_space(rig: VaultRig) -> None:
    space, owner = await _new_space_with_member(rig)
    other = await rig.create_member(space)
    secret = await _run(rig, space, owner, _store("model_key", private=True))

    assert await _run(rig, space, owner, _reveal(secret, "model_key", owner)) == VALUE
    # The other member is refused whether they name the owner as the audience or everyone.
    for audience in (owner, EVERYONE, other):
        await _refused(
            SecretNotFound,
            SecretUnreadable,
            _run(rig, space, other, _reveal(secret, "model_key", audience)),
        )


async def a_ciphertext_copied_to_another_secret_does_not_decrypt(rig: VaultRig) -> None:
    space, user = await _new_space_with_member(rig)
    original = await _run(rig, space, user, _store("model_key"))
    target = await _run(rig, space, user, _store("model_key", "other-value"))
    stolen = await _run(rig, space, user, lambda session: session.read_stored(original))

    await _run(rig, space, user, lambda session: session.write_stored(target, stolen))

    await _refused(
        SecretUnreadable, SecretNotFound, _run(rig, space, user, _reveal(target, "model_key"))
    )


async def a_ciphertext_copied_to_another_spaces_row_does_not_decrypt(rig: VaultRig) -> None:
    space_a, user_a = await _new_space_with_member(rig)
    space_b, user_b = await _new_space_with_member(rig)
    original = await _run(rig, space_a, user_a, _store("model_key"))
    target = await _run(rig, space_b, user_b, _store("model_key", "other-value"))
    stolen = await _run(rig, space_a, user_a, lambda session: session.read_stored(original))

    await _run(rig, space_b, user_b, lambda session: session.write_stored(target, stolen))

    await _refused(
        SecretUnreadable, SecretNotFound, _run(rig, space_b, user_b, _reveal(target, "model_key"))
    )


async def a_space_cannot_reveal_another_spaces_secret_by_id(rig: VaultRig) -> None:
    space_a, user_a = await _new_space_with_member(rig)
    space_b, user_b = await _new_space_with_member(rig)
    secret = await _run(rig, space_a, user_a, _store("model_key"))

    await _refused(
        SecretNotFound, SecretUnreadable, _run(rig, space_b, user_b, _reveal(secret, "model_key"))
    )

    # Naming the other space outright reaches nothing either: the tenant scope decides.
    async def named(session: VaultSession) -> str:
        return await session.vault.reveal(session.work, space_a, secret, "model_key")

    await _refused(SecretNotFound, SecretUnreadable, _run(rig, space_b, user_b, named))


# Python-only: the guards the Python vault adds on top of the .NET one (see the module docstring).


async def a_secret_is_not_found_as_another_kind_and_cannot_be_changed_as_one(
    rig: VaultRig,
) -> None:
    space, user = await _new_space_with_member(rig)
    secret = await _run(rig, space, user, _store("model_key"))

    async def replace(session: VaultSession) -> None:
        await session.vault.replace(session.work, session.space, secret, "tool_header", "x")

    async def delete(session: VaultSession) -> None:
        await session.vault.delete(session.work, session.space, secret, "tool_header")

    for attempt in (_reveal(secret, "tool_header"), replace, delete):
        await _refused(SecretNotFound, SecretUnreadable, _run(rig, space, user, attempt))
    # Replace and Delete of an id that is not there are refused as Reveal is (.NET FindSecret).
    unknown = uuid4()

    async def replace_unknown(session: VaultSession) -> None:
        await session.vault.replace(session.work, session.space, unknown, "model_key", "x")

    async def delete_unknown(session: VaultSession) -> None:
        await session.vault.delete(session.work, session.space, unknown, "model_key")

    for attempt in (replace_unknown, delete_unknown):
        await _refused(SecretNotFound, SecretUnreadable, _run(rig, space, user, attempt))
    assert await _run(rig, space, user, _reveal(secret, "model_key")) == VALUE


async def a_row_whose_kind_or_audience_was_rewritten_does_not_decrypt(rig: VaultRig) -> None:
    space, user = await _new_space_with_member(rig)
    other = await rig.create_member(space)
    kind_changed = await _run(rig, space, user, _store("model_key"))
    made_shared = await _run(rig, space, user, _store("model_key", private=True))

    async def rewrite(session: VaultSession) -> None:
        await session.rewrite(kind_changed, kind="tool_header", audience=EVERYONE)
        await session.rewrite(made_shared, kind="model_key", audience=EVERYONE)

    await _run(rig, space, user, rewrite)

    await _refused(
        SecretUnreadable,
        SecretNotFound,
        _run(rig, space, user, _reveal(kind_changed, "tool_header")),
    )
    # A private secret turned shared by rewriting its row is not readable by the rest of the space.
    await _refused(
        SecretUnreadable,
        SecretNotFound,
        _run(rig, space, other, _reveal(made_shared, "model_key")),
    )


CHECKS: dict[str, Callable[[VaultRig], Awaitable[None]]] = {
    "Reveal_returns_what_was_stored": reveal_returns_what_was_stored,
    "What_is_stored_does_not_contain_the_value": what_is_stored_does_not_contain_the_value,
    "Replace_changes_the_value_and_keeps_the_id": replace_changes_the_value_and_keeps_the_id,
    "Delete_removes_the_secret": delete_removes_the_secret,
    "Reveal_of_an_unknown_id_throws": reveal_of_an_unknown_id_throws,
    "A_private_secret_is_invisible_to_another_member_of_the_space": (
        a_private_secret_is_invisible_to_another_member_of_the_space
    ),
    "A_ciphertext_copied_to_another_secret_does_not_decrypt": (
        a_ciphertext_copied_to_another_secret_does_not_decrypt
    ),
    "A_ciphertext_copied_to_another_spaces_row_does_not_decrypt": (
        a_ciphertext_copied_to_another_spaces_row_does_not_decrypt
    ),
    "A_space_cannot_reveal_another_spaces_secret_by_id": (
        a_space_cannot_reveal_another_spaces_secret_by_id
    ),
    "A_secret_is_not_found_as_another_kind_and_cannot_be_changed_as_one": (
        a_secret_is_not_found_as_another_kind_and_cannot_be_changed_as_one
    ),
    "A_row_whose_kind_or_audience_was_rewritten_does_not_decrypt": (
        a_row_whose_kind_or_audience_was_rewritten_does_not_decrypt
    ),
}

DOTNET_SCENARIOS = frozenset(list(CHECKS)[:9])
"""The scenarios of SecretVaultConformance.cs, one for each [Fact], by its .NET name."""

__all__ = ["CHECKS", "DOTNET_SCENARIOS", "VaultRig", "VaultSession"]
