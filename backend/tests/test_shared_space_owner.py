"""Owner preservation for direct membership writes and parent account cascades."""

from __future__ import annotations

import asyncio
from typing import Any, Literal
from uuid import UUID, uuid4

import asyncpg
import pytest
from conftest import connect_test_database

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.schema import migrate

MIGRATION = "20261231110000_SharedSpaceOwner"
CONSTRAINT = "shared_space_requires_owner"
DELETE_USER = "DELETE FROM users WHERE id=$1"
DEMOTE_OWNER = "UPDATE memberships SET role='admin' WHERE user_id=$1 AND space_id=$2"


async def account(db: asyncpg.Connection[Any]) -> UUID:
    user = uuid4()
    await db.execute(
        """INSERT INTO users(id,email_confirmed,phone_number_confirmed,two_factor_enabled,
           lockout_enabled,access_failed_count) VALUES($1,false,false,false,false,0)""",
        user,
    )
    await db.execute("INSERT INTO user_profiles(user_id,display_name) VALUES($1,'Test')", user)
    return user


async def space(
    db: asyncpg.Connection[Any], members: dict[UUID, str], *, kind: str = "shared"
) -> UUID:
    id_ = uuid4()
    await db.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,$2,'Test',$3)", id_, kind, id_.hex
    )
    await db.executemany(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,$4)",
        [(uuid4(), id_, user, role) for user, role in members.items()],
    )
    return id_


async def roles(db: asyncpg.Connection[Any], id_: UUID) -> dict[UUID, str]:
    return {
        row["user_id"]: row["role"]
        for row in await db.fetch("SELECT user_id,role FROM memberships WHERE space_id=$1", id_)
    }


async def test_account_cascade_and_whole_space_delete(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    db = database
    owner, successor, member = [await account(db) for _ in range(3)]
    target_members = {owner: "owner", successor: "member", member: "member"}
    other_members = {owner: "owner", successor: "owner", member: "member"}
    target = await space(db, target_members)
    other = await space(db, other_members)
    personal = await space(db, {owner: "owner"}, kind="personal")

    with pytest.raises(asyncpg.CheckViolationError) as violation:
        await db.execute(DELETE_USER, owner)
    assert violation.value.constraint_name == CONSTRAINT
    assert await roles(db, target) == target_members
    assert await roles(db, other) == other_members
    assert await roles(db, personal) == {owner: "owner"}
    assert await db.fetchval("SELECT user_id FROM user_profiles WHERE user_id=$1", owner) == owner

    assert await db.execute(DELETE_USER, member) == "DELETE 1"
    assert await roles(db, target) == {owner: "owner", successor: "member"}
    assert await roles(db, other) == {owner: "owner", successor: "owner"}

    await db.execute(
        "UPDATE memberships SET role='owner' WHERE space_id=$1 AND user_id=$2", target, successor
    )
    await db.execute("INSERT INTO server_owner(user_id) VALUES($1)", successor)
    # PostgreSQL 18 distinguishes ON DELETE RESTRICT from other foreign key violations.
    restriction = (
        asyncpg.RestrictViolationError
        if db.get_server_version().major >= 18
        else asyncpg.ForeignKeyViolationError
    )
    with pytest.raises(restriction) as restricted:
        await db.execute(DELETE_USER, successor)
    assert restricted.value.constraint_name == "fk_server_owner_users_user_id"

    assert await db.execute(DELETE_USER, owner) == "DELETE 1"
    assert await db.fetchval("SELECT user_id FROM user_profiles WHERE user_id=$1", owner) is None
    assert await roles(db, personal) == {}
    assert await roles(db, target) == await roles(db, other) == {successor: "owner"}

    async with TenantScope(app_pool.raw_pool, TenantContext(target, successor)).begin() as work:
        assert await work.connection.execute("DELETE FROM spaces WHERE id=$1", target) == "DELETE 1"
        await work.commit()
    assert await db.fetchval("SELECT id FROM spaces WHERE id=$1", target) is None
    assert await db.fetchval("SELECT id FROM users WHERE id=$1", successor) == successor
    assert await roles(db, target) == {}
    assert await roles(db, other) == {successor: "owner"}


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM memberships WHERE space_id=$2 AND user_id=$1",
        DEMOTE_OWNER,
    ],
)
async def test_scoped_direct_loss_is_refused(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, statement: str
) -> None:
    user = await account(database)
    id_ = await space(database, {user: "owner"})
    async with TenantScope(app_pool.raw_pool, TenantContext(id_, user)).begin() as work:
        with pytest.raises(asyncpg.CheckViolationError) as violation:
            await work.connection.execute(statement, user, id_)
        assert violation.value.constraint_name == CONSTRAINT
    assert await roles(database, id_) == {user: "owner"}


@pytest.mark.parametrize("isolation", ["read_committed", "repeatable_read", "serializable"])
@pytest.mark.parametrize("second_statement", [DELETE_USER, DEMOTE_OWNER], ids=["delete", "demote"])
async def test_competing_account_delete_and_owner_loss(
    database: asyncpg.Connection[Any],
    isolation: Literal["read_committed", "repeatable_read", "serializable"],
    second_statement: str,
) -> None:
    db = database
    first, second = await account(db), await account(db)
    id_ = await space(db, {first: "owner", second: "owner"})
    name = str(await db.fetchval("SELECT current_database()"))
    winner = await connect_test_database(name)
    loser = await connect_test_database(name)

    async def lose() -> None:
        args = (second,) if second_statement == DELETE_USER else (second, id_)
        expected = (
            asyncpg.CheckViolationError
            if isolation == "read_committed"
            else asyncpg.SerializationError
        )
        with pytest.raises(expected) as violation:
            async with loser.transaction(isolation=isolation):
                assert (
                    await loser.fetchval("SELECT count(*) FROM memberships WHERE space_id=$1", id_)
                    == 2
                )
                await loser.execute(second_statement, *args)
        if isolation == "read_committed":
            assert violation.value.constraint_name == CONSTRAINT

    try:
        async with asyncio.timeout(15), asyncio.TaskGroup() as group:
            async with winner.transaction(isolation=isolation):
                await winner.execute(DELETE_USER, first)
                task = group.create_task(lose())
                while not await db.fetchval(
                    "SELECT $1::int = ANY(pg_blocking_pids($2::int))",
                    winner.get_server_pid(),
                    loser.get_server_pid(),
                ):
                    assert not task.done()
                    await asyncio.sleep(0.01)
            await task
    finally:
        await loser.close()
        await winner.close()
    assert await roles(db, id_) == {second: "owner"}
    assert await db.fetchval("SELECT id FROM users WHERE id=$1", first) is None
    assert await db.fetchval("SELECT id FROM users WHERE id=$1", second) == second


async def test_populated_upgrade_and_rollback(database: asyncpg.Connection[Any]) -> None:
    db = database
    down = """
        DROP TRIGGER preserve_shared_space_owner_delete ON public.memberships;
        DROP TRIGGER preserve_shared_space_owner_update ON public.memberships;
        DROP FUNCTION sys.preserve_shared_space_owner();
        REVOKE UPDATE (kind) ON public.spaces FROM drover_system;
        DELETE FROM sys.python_migrations WHERE migration_id='20261231110000_SharedSpaceOwner';
    """
    # Recreate the immediately prior schema, as the migration tests do for other additions.
    async with db.transaction():
        await db.execute(down)
    owner, member = await account(db), await account(db)
    id_ = await space(db, {owner: "owner", member: "member"})
    orphan = await space(db, {member: "member"})

    await db.execute("SET ROLE drover_owner")
    try:
        with pytest.raises(asyncpg.CheckViolationError) as violation:
            await migrate(db)
        assert violation.value.constraint_name == CONSTRAINT
    finally:
        await db.execute("RESET ROLE")
    assert await roles(db, orphan) == {member: "member"}
    assert not await db.fetchval(
        "SELECT EXISTS(SELECT FROM sys.python_migrations WHERE migration_id=$1)", MIGRATION
    )
    assert await db.fetchval("SELECT to_regprocedure('sys.preserve_shared_space_owner()')") is None

    await db.execute("UPDATE memberships SET role='owner' WHERE space_id=$1", orphan)
    await db.execute("SET ROLE drover_owner")
    try:
        await migrate(db)
        await migrate(db)
    finally:
        await db.execute("RESET ROLE")
    assert await roles(db, id_) == {owner: "owner", member: "member"}
    assert await roles(db, orphan) == {member: "owner"}
    assert await db.fetchval(
        "SELECT EXISTS(SELECT FROM sys.python_migrations WHERE migration_id=$1)", MIGRATION
    )
    with pytest.raises(asyncpg.CheckViolationError):
        await db.execute(DELETE_USER, owner)

    async with db.transaction():
        await db.execute(down)
    assert await roles(db, id_) == {owner: "owner", member: "member"}
    assert await db.execute(DELETE_USER, owner) == "DELETE 1"
    assert await roles(db, id_) == {member: "member"}
