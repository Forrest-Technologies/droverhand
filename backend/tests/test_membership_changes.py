"""Membership decisions must be made after waiting for the previous space writer."""

from __future__ import annotations

import asyncio
import secrets
from contextvars import copy_context
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest

from drover.accounts.service import Accounts
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.spaces import lock_membership_change


async def owners(pool: DatabasePool) -> tuple[UUID, UUID, UUID]:
    accounts = Accounts(pool)
    founder = await accounts.create_first(
        f"{uuid4()}@example.test", "First", secrets.token_urlsafe(24)
    )
    other = await accounts.register(
        f"{uuid4()}@example.test", "Next", secrets.token_urlsafe(24), None
    )
    spaces = (await accounts.session(founder))["spaces"]
    assert isinstance(spaces, list)
    [original] = spaces
    space = UUID(str(original["id"]))
    async with TenantScope(pool.raw_pool, TenantContext(space, founder.user_id)).begin() as work:
        await work.connection.execute("UPDATE spaces SET kind='shared' WHERE id=$1", space)
        await work.connection.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
            uuid4(),
            space,
            other.user_id,
        )
        await work.commit()
    return space, founder.user_id, other.user_id


@pytest.mark.parametrize("leave", [True, False])
async def test_waiting_owner_rechecks_membership(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, leave: bool
) -> None:
    space, first, second = await owners(app_pool)
    # The second request starts outside the first request's TenantScope.
    second_request = copy_context()
    waiting = asyncio.Event()
    pids: list[int] = []

    async def change() -> None:
        async with TenantScope(app_pool.raw_pool, TenantContext(space, second)).begin() as work:
            pids.append(await work.connection.fetchval("SELECT pg_backend_pid()"))
            waiting.set()
            with pytest.raises(Problem) as error:
                if leave:
                    await lock_membership_change(work, space, second, None)
                else:
                    await lock_membership_change(work, space, first, "member")
            assert error.value.status == (409 if leave else 403)

    async with (
        asyncio.timeout(15),
        asyncio.TaskGroup() as group,
        TenantScope(app_pool.raw_pool, TenantContext(space, first)).begin() as work,
    ):
        db = work.connection
        pid = await db.fetchval("SELECT pg_backend_pid()")
        if leave:
            assert await lock_membership_change(work, space, first, None) == "owner"
            await db.execute(
                "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", space, first
            )
        else:
            assert await lock_membership_change(work, space, second, "member") == "owner"
            await db.execute(
                "UPDATE memberships SET role='member' WHERE space_id=$1 AND user_id=$2",
                space,
                second,
            )
        task = group.create_task(change(), context=second_request)
        await waiting.wait()
        while not await database.fetchval(
            "SELECT $1::int = ANY(pg_blocking_pids($2::int))", pid, pids[0]
        ):
            assert not task.done()
            await asyncio.sleep(0.01)
        await work.commit()
    assert (
        await database.fetchval(
            "SELECT count(*) FROM memberships WHERE space_id=$1 AND role='owner'", space
        )
        == 1
    )


async def test_admin_cannot_change_ownership(app_pool: DatabasePool) -> None:
    space, owner, admin = await owners(app_pool)
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner)).begin() as work:
        assert await lock_membership_change(work, space, admin, "admin") == "owner"
        await work.connection.execute(
            "UPDATE memberships SET role='admin' WHERE space_id=$1 AND user_id=$2", space, admin
        )
        await work.commit()
    async with TenantScope(app_pool.raw_pool, TenantContext(space, admin)).begin() as work:
        with pytest.raises(Problem) as error:
            await lock_membership_change(work, space, owner, None)
        assert error.value.status == 403
        with pytest.raises(Problem) as error:
            await lock_membership_change(work, space, admin, "owner")
        assert error.value.status == 403
        assert await lock_membership_change(work, space, admin, None) == "admin"


async def test_personal_space_cannot_be_left(app_pool: DatabasePool) -> None:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "First", secrets.token_urlsafe(24)
    )
    spaces = (await accounts.session(owner))["spaces"]
    assert isinstance(spaces, list)
    space = UUID(str(spaces[0]["id"]))
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        with pytest.raises(Problem) as error:
            await lock_membership_change(work, space, owner.user_id, None)
        assert error.value.status == 409
        with pytest.raises(Problem) as error:
            await lock_membership_change(work, uuid4(), owner.user_id, None)
        assert error.value.status == 404


async def test_admin_manages_members_only_while_authorized(app_pool: DatabasePool) -> None:
    space, owner, admin = await owners(app_pool)
    account = await Accounts(app_pool).register(
        f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), None
    )
    member = account.user_id
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner)).begin() as work:
        await work.connection.execute(
            "UPDATE memberships SET role='admin' WHERE space_id=$1 AND user_id=$2", space, admin
        )
        await work.connection.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
            uuid4(),
            space,
            member,
        )
        await work.commit()

    async with TenantScope(app_pool.raw_pool, TenantContext(space, member)).begin() as work:
        with pytest.raises(Problem) as error:
            await lock_membership_change(work, space, admin, None)
        assert error.value.status == 403
        assert await lock_membership_change(work, space, member, None) == "member"

    async with TenantScope(app_pool.raw_pool, TenantContext(space, admin)).begin() as work:
        with pytest.raises(Problem) as error:
            await lock_membership_change(work, space, member, "owner")
        assert error.value.status == 403
        assert await lock_membership_change(work, space, member, "admin") == "member"

    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner)).begin() as work:
        assert await lock_membership_change(work, space, admin, None) == "admin"
        await work.connection.execute(
            "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", space, admin
        )
        await work.commit()

    async with TenantScope(app_pool.raw_pool, TenantContext(space, admin)).begin() as work:
        with pytest.raises(Problem) as error:
            await lock_membership_change(work, space, member, "admin")
        assert error.value.status == 404
