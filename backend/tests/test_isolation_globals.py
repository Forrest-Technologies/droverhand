"""The global tables sit outside the generated checks; their hand-written policies are covered
here, as GlobalTables.manifest names: spaces, users and user_profiles, and the memberships rules
a person relies on before choosing a space. Ported from SpecialPolicyTests.cs and the policy
cases of UserProfileTests.cs. __EFMigrationsHistory is covered by the catalog module (the app
role can neither read it nor reach it).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

import asyncpg
import pytest
import pytest_asyncio
from isolation_harness import Harness, World, module_harness, user_row
from isolation_seeders import seed_public_prices

from drover.ids import uuid7

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def harness() -> AsyncIterator[Harness]:
    async with module_harness() as found:
        yield found


@pytest_asyncio.fixture(loop_scope="module")
async def world(harness: Harness) -> World:
    return await harness.new_world()


async def ids(harness: Harness, space: UUID | None, user: UUID | None, sql: str) -> list[UUID]:
    async with harness.session(space, user) as session:
        rows = await session.connection.fetch(sql)
    return sorted(row[0] for row in rows)


async def test_public_price_cache_has_one_shared_row_and_no_tenant_fields(
    harness: Harness, world: World
) -> None:
    async with harness.session(None, None) as worker:
        rates = await seed_public_prices(worker)
        await worker.commit()
    for space in (world.space_a, world.space_b):
        async with harness.session(space, None) as session:
            row = await session.connection.fetchrow(
                "SELECT * FROM model_price_cache WHERE prices=$1::jsonb", rates
            )
            assert row and set(row.keys()) == {"only_row", "prices", "changed_at", "next_fetch"}
            assert not await session.connection.fetchval(
                "SELECT has_table_privilege(current_user,'model_price_cache','DELETE,INSERT,TRUNCATE')"
            )


# --- users ---


async def test_identity_rows_are_visible_only_to_their_owner(
    harness: Harness, world: World
) -> None:
    assert await ids(harness, world.space_a, world.user_a1, "SELECT id FROM users") == [
        world.user_a1
    ]
    assert await ids(harness, world.space_b, world.user_b1, "SELECT id FROM users") == [
        world.user_b1
    ]
    assert await ids(harness, None, world.user_a1, "SELECT id FROM users") == [world.user_a1]
    assert await ids(harness, world.space_a, None, "SELECT id FROM users") == []


async def test_a_fellow_member_cannot_read_identity_credentials(
    harness: Harness, world: World
) -> None:
    async with harness.session(world.space_a, world.user_a2) as owner:
        changed = await owner.execute(
            "UPDATE users SET password_hash = $1, security_stamp = $1, phone_number = $1 "
            "WHERE id = $2",
            uuid7().hex,
            world.user_a2,
        )
        assert changed == 1
        await owner.commit()
    async with harness.session(world.space_a, world.user_a1) as other:
        seen = await other.count(
            "SELECT count(*) FROM users WHERE id = $1 AND password_hash IS NOT NULL",
            world.user_a2,
        )
    assert seen == 0


async def test_a_user_cannot_change_another_users_row(harness: Harness, world: World) -> None:
    async with harness.session(world.space_a, world.user_a1) as session:
        other = await session.execute(
            "UPDATE users SET email = 'taken over' WHERE id = $1", world.user_a2
        )
        own = await session.execute(
            "UPDATE users SET email = 'renamed' WHERE id = $1", world.user_a1
        )
    assert (other, own) == (0, 1)


async def test_a_user_cannot_create_a_row_for_someone_else(harness: Harness, world: World) -> None:
    row = user_row(uuid7())
    async with harness.session(world.space_a, world.user_a1) as session:
        with pytest.raises(asyncpg.PostgresError) as refused:
            await session.execute(
                "INSERT INTO users (id, user_name, normalized_user_name, email_confirmed, "
                "phone_number_confirmed, two_factor_enabled, lockout_enabled, "
                "access_failed_count) VALUES ($1, $2, $3, false, false, false, false, 0)",
                row["id"],
                row["user_name"],
                row["normalized_user_name"],
            )
    assert refused.value.sqlstate == "42501"


async def test_nobody_can_delete_a_user_row(harness: Harness, world: World) -> None:
    async with harness.session(world.space_a, world.user_a1) as session:
        with pytest.raises(asyncpg.PostgresError) as refused:
            await session.execute("DELETE FROM users WHERE id = $1", world.user_a1)
    assert refused.value.sqlstate == "42501"


# --- memberships ---


async def test_before_a_space_is_chosen_a_user_lists_their_own_memberships_in_every_space(
    harness: Harness, world: World
) -> None:
    assert await ids(harness, None, world.traveler, "SELECT space_id FROM memberships") == sorted(
        [world.space_a, world.space_b]
    )
    assert await ids(harness, None, world.user_a1, "SELECT space_id FROM memberships") == [
        world.space_a
    ]


async def test_a_user_cannot_add_a_membership_in_a_space_they_are_not_working_in(
    harness: Harness, world: World
) -> None:
    for space in (None, world.space_a):
        async with harness.session(space, world.user_a1) as session:
            with pytest.raises(asyncpg.PostgresError) as refused:
                await session.execute(
                    "INSERT INTO memberships (id, space_id, user_id, role) "
                    "VALUES ($1, $2, $3, 'owner')",
                    uuid7(),
                    world.space_b,
                    world.user_a1,
                )
        assert refused.value.sqlstate == "42501"


# --- spaces ---


async def test_a_space_row_is_visible_and_writable_only_as_that_space(
    harness: Harness, world: World
) -> None:
    async with harness.session(world.space_a, world.user_a1) as session:
        other = await session.execute(
            "UPDATE spaces SET name = 'taken over' WHERE id = $1", world.space_b
        )
        own = await session.execute(
            "UPDATE spaces SET name = 'renamed' WHERE id = $1", world.space_a
        )
        deleted = await session.execute("DELETE FROM spaces WHERE id = $1", world.space_b)
        visible = await session.count("SELECT count(*) FROM spaces WHERE id = $1", world.space_b)
    assert (other, own, deleted, visible) == (0, 1, 0, 0)
    async with harness.session(world.space_a, world.user_a1) as session:
        with pytest.raises(asyncpg.PostgresError) as refused:
            await session.execute(
                "INSERT INTO spaces (id, kind, name, slug) VALUES ($1, 'shared', 'x', $2)",
                uuid7(),
                f"x-{uuid7().hex}",
            )
    assert refused.value.sqlstate == "42501"
    assert await ids(harness, None, world.user_a1, "SELECT id FROM spaces") == []


# --- user_profiles ---


async def test_members_see_only_the_profiles_of_the_selected_space(
    harness: Harness, world: World
) -> None:
    profiles = "SELECT user_id FROM user_profiles"
    assert await ids(harness, world.space_a, world.user_a1, profiles) == sorted(
        [world.user_a1, world.user_a2, world.traveler]
    )
    assert await ids(harness, world.space_b, world.user_b1, profiles) == sorted(
        [world.user_b1, world.traveler]
    )


@pytest.mark.parametrize("set_user", [False, True])
async def test_missing_context_does_not_reveal_fellow_profiles(
    harness: Harness, world: World, set_user: bool
) -> None:
    user = world.user_a1 if set_user else None
    assert await ids(harness, None, user, "SELECT user_id FROM user_profiles") == (
        [world.user_a1] if set_user else []
    )
    assert await ids(harness, world.space_a, None, "SELECT user_id FROM user_profiles") == []


async def test_a_nonmember_cannot_discover_profiles_by_selecting_another_space(
    harness: Harness, world: World
) -> None:
    assert await ids(
        harness, world.space_b, world.user_a1, "SELECT user_id FROM user_profiles"
    ) == [world.user_a1]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE user_profiles SET display_name = 'taken over' WHERE user_id = $1",
        "DELETE FROM user_profiles WHERE user_id = $1",
    ],
)
async def test_foreign_profile_writes_change_nothing_or_are_refused(
    harness: Harness, world: World, statement: str
) -> None:
    async with harness.session(world.space_a, world.user_a1) as session:
        try:
            changed = await session.execute(statement, world.user_a2)
        except asyncpg.PostgresError as error:
            assert error.sqlstate == "42501"
            changed = 0
    assert changed == 0
    async with harness.session(world.space_a, world.user_a2) as owner:
        name = await owner.connection.fetchval(
            "SELECT display_name FROM user_profiles WHERE user_id = $1", world.user_a2
        )
    assert name == f"User {world.user_a2.hex}"


async def test_a_profile_cannot_be_created_for_someone_else_or_deleted(
    harness: Harness, world: World
) -> None:
    stranger = await harness.create_user()
    async with harness.session(world.space_a, world.user_a1) as session:
        with pytest.raises(asyncpg.PostgresError) as inserted:
            await session.execute(
                "INSERT INTO user_profiles (user_id, display_name) VALUES ($1, 'x') "
                "ON CONFLICT (user_id) DO NOTHING",
                stranger,
            )
    async with harness.session(world.space_a, world.user_a1) as session:
        with pytest.raises(asyncpg.PostgresError) as deleted:
            await session.execute("DELETE FROM user_profiles WHERE user_id = $1", world.user_a1)
    assert (inserted.value.sqlstate, deleted.value.sqlstate) == ("42501", "42501")
