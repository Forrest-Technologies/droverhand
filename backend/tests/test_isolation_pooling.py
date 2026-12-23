"""One physical connection serves many transactions for alternating tenants, some committed,
some rolled back, some failed, some refused, some cancelled: no transaction may see another
tenant's rows, and the identity must be gone from the connection when each transaction ends.
Concurrent transactions for different tenants on a shared pool never see each other's rows.

Ported from PoolingTests.cs, TenantIsolationTests.cs and TenantWorkTests.cs, on the real schema
through drover.data.TenantScope.
"""

from __future__ import annotations

import asyncio
import enum
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

import asyncpg
import pytest
import pytest_asyncio
from isolation_harness import Harness, World, module_harness, server_dsn, shared_database

from drover.data import TenantContext, TenantScope, TenantScopeError, tenant_scope_is_open
from drover.data.connections import ScopedConnection
from drover.ids import uuid7

pytestmark = pytest.mark.asyncio(loop_scope="module")

TRANSACTIONS = 1000


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def harness() -> AsyncIterator[Harness]:
    async with module_harness() as found:
        yield found


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def world(harness: Harness) -> World:
    return await harness.new_world()


async def _no_reset(connection: asyncpg.Connection[asyncpg.Record]) -> None:
    """Hand the connection back exactly as the transaction left it: the strictest pool."""
    del connection


@asynccontextmanager
async def pool_of_one(
    *, reset: bool, scoped: bool = False
) -> AsyncIterator[asyncpg.Pool[asyncpg.Record]]:
    """``scoped`` hands out the connections DatabasePool does, which reset as a scope ends."""

    async def as_app(connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record]) -> None:
        await connection.execute("SET ROLE drover_app")

    pool = await asyncpg.create_pool(
        server_dsn(shared_database()),
        min_size=1,
        max_size=1,
        setup=as_app,
        reset=None if reset else _no_reset,
        connection_class=ScopedConnection if scoped else asyncpg.Connection,
    )
    try:
        yield pool
    finally:
        await pool.close()


@dataclass(frozen=True, slots=True)
class Observation:
    pid: int
    spaces: list[UUID]
    membership_spaces: list[UUID]
    users: int


async def observe(
    pool: asyncpg.Pool[asyncpg.Record], space_id: UUID | None, user_id: UUID | None
) -> Observation:
    async with TenantScope(pool, TenantContext(space_id, user_id)).begin() as work:
        connection = work.connection
        pid = await connection.fetchval("SELECT pg_backend_pid()")
        spaces = [row["id"] for row in await connection.fetch("SELECT id FROM spaces ORDER BY id")]
        memberships = [
            row["space_id"] for row in await connection.fetch("SELECT space_id FROM memberships")
        ]
        users = await connection.fetchval("SELECT count(*) FROM users")
        await work.commit()
    assert isinstance(pid, int) and isinstance(users, int)
    return Observation(pid, spaces, memberships, users)


async def identity_left_on_the_connection(pool: asyncpg.Pool[asyncpg.Record]) -> tuple[str, str]:
    """The settings on the one physical connection after a transaction ended, outside any."""
    async with pool.acquire() as connection:
        assert not connection.is_in_transaction()
        row = await connection.fetchrow(
            "SELECT coalesce(current_setting('drover.space_id', true), '') AS space, "
            "coalesce(current_setting('drover.user_id', true), '') AS user"
        )
    assert row is not None
    return row["space"], row["user"]


@pytest.mark.parametrize(
    ("reset", "scoped"),
    [(False, False), (True, False), (True, True)],
    ids=["no-reset", "reset", "scoped"],
)
async def test_with_a_pool_of_one_each_space_sees_only_its_own_rows(
    world: World, reset: bool, scoped: bool
) -> None:
    async with pool_of_one(reset=reset, scoped=scoped) as pool:
        seen_by_a = await observe(pool, world.space_a, world.user_a1)
        seen_by_b = await observe(pool, world.space_b, world.user_b1)
        seen_by_nobody = await observe(pool, None, None)
        seen_by_a_again = await observe(pool, world.space_a, world.user_a1)

    assert seen_by_a.spaces == [world.space_a]
    assert seen_by_a.membership_spaces == [world.space_a] * 3
    assert seen_by_b.spaces == [world.space_b]
    assert seen_by_b.membership_spaces == [world.space_b] * 2
    assert (seen_by_nobody.spaces, seen_by_nobody.membership_spaces, seen_by_nobody.users) == (
        [],
        [],
        0,
    )
    assert (seen_by_a_again.spaces, seen_by_a_again.membership_spaces) == (
        seen_by_a.spaces,
        seen_by_a.membership_spaces,
    )
    pids = {seen.pid for seen in (seen_by_a, seen_by_b, seen_by_nobody, seen_by_a_again)}
    assert len(pids) == 1, "a pool of one hands every scope the same physical connection"


class Ending(enum.Enum):
    COMMIT = "commit"
    ROLL_BACK = "roll back"
    FAIL_ON_THE_SERVER = "fail on the server"
    REFUSED_BY_POLICY = "refused by policy"


@dataclass(frozen=True, slots=True)
class Tenant:
    space_id: UUID | None
    user_id: UUID | None
    expected_spaces: list[UUID]


async def run_one(
    pool: asyncpg.Pool[asyncpg.Record], tenant: Tenant, ending: Ending, seen: list[str]
) -> int:
    scope = TenantScope(pool, TenantContext(tenant.space_id, tenant.user_id))
    pid = -1
    try:
        async with scope.begin() as work:
            connection = work.connection
            visible = sorted(row["id"] for row in await connection.fetch("SELECT id FROM spaces"))
            if visible != sorted(tenant.expected_spaces):
                seen.append(f"Tenant {tenant.space_id}/{tenant.user_id} saw spaces {visible}.")
            found = await connection.fetchval("SELECT pg_backend_pid()")
            assert isinstance(found, int)
            pid = found
            if ending is Ending.COMMIT:
                await work.commit()
            elif ending is Ending.FAIL_ON_THE_SERVER:
                await connection.execute("SELECT 1 / 0")
            elif ending is Ending.REFUSED_BY_POLICY:
                await connection.execute(
                    "INSERT INTO memberships (id, space_id, user_id, role) "
                    "VALUES ($1, $2, $3, 'member')",
                    uuid7(),
                    uuid7(),
                    tenant.user_id or uuid7(),
                )
                seen.append(f"Tenant {tenant.space_id}/{tenant.user_id} wrote another space.")
            else:
                await connection.execute("UPDATE spaces SET name = name")
    except asyncpg.PostgresError as error:
        expected = {Ending.FAIL_ON_THE_SERVER: "22012", Ending.REFUSED_BY_POLICY: "42501"}
        if expected.get(ending) != error.sqlstate:
            raise
    return pid


@pytest.mark.parametrize("scoped", [False, True], ids=["no-reset", "scoped"])
async def test_a_thousand_alternating_transactions_on_one_connection_never_cross_tenants(
    world: World, scoped: bool
) -> None:
    tenants = [
        Tenant(world.space_a, world.user_a1, [world.space_a]),
        Tenant(world.space_b, world.user_b1, [world.space_b]),
        Tenant(None, None, []),
        Tenant(world.space_a, world.user_a2, [world.space_a]),
        Tenant(world.space_b, world.traveler, [world.space_b]),
        Tenant(None, world.traveler, []),
        Tenant(world.space_a, world.traveler, [world.space_a]),
    ]
    endings = list(Ending)
    seen: list[str] = []
    backends: set[int] = set()
    async with pool_of_one(reset=scoped, scoped=scoped) as pool:
        for index in range(TRANSACTIONS):
            tenant = tenants[index % len(tenants)]
            ending = endings[index // len(tenants) % len(endings)]
            backends.add(await run_one(pool, tenant, ending, seen))
            space, user = await identity_left_on_the_connection(pool)
            if space or user:
                seen.append(f"Transaction {index} left space '{space}' and user '{user}'.")
    assert seen == []
    assert len(backends) == 1, "a pool of one hands every transaction the same connection"


async def test_a_rolled_back_or_faulted_transaction_leaves_nothing_for_the_next_tenant(
    world: World,
) -> None:
    async with pool_of_one(reset=False) as pool:
        for _ in range(25):
            with pytest.raises(asyncpg.DivisionByZeroError):
                async with TenantScope(
                    pool, TenantContext(world.space_a, world.user_a1)
                ).begin() as work:
                    await work.connection.fetch("SELECT id FROM spaces")
                    await work.connection.execute("SELECT 1 / 0")
            assert (await observe(pool, world.space_b, world.user_b1)).spaces == [world.space_b]
            assert (await observe(pool, None, None)).spaces == []
            assert (await observe(pool, world.space_a, world.user_a1)).spaces == [world.space_a]


async def test_a_cancelled_transaction_rolls_back_and_leaves_no_identity(world: World) -> None:
    started = asyncio.Event()
    marker = f"cancelled-{uuid7().hex}"

    async def cancelled_work(pool: asyncpg.Pool[asyncpg.Record]) -> None:
        async with TenantScope(pool, TenantContext(world.space_a, world.user_a1)).begin() as work:
            await work.connection.execute(
                "UPDATE spaces SET name = $1 WHERE id = $2", marker, world.space_a
            )
            started.set()
            await work.connection.execute("SELECT pg_sleep(30)")

    async with pool_of_one(reset=False) as pool:
        task = asyncio.create_task(cancelled_work(pool))
        await started.wait()
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not tenant_scope_is_open()
        assert await identity_left_on_the_connection(pool) == ("", "")
        async with TenantScope(pool, TenantContext(world.space_a, world.user_a1)).begin() as work:
            name = await work.connection.fetchval(
                "SELECT name FROM spaces WHERE id = $1", world.space_a
            )
            await work.commit()
        assert name != marker
        assert (await observe(pool, world.space_b, world.user_b1)).spaces == [world.space_b]


async def test_scopes_do_not_nest(harness: Harness, world: World) -> None:
    scope = TenantScope(harness.pool, TenantContext(world.space_a, world.user_a1))
    async with scope.begin() as work:
        with pytest.raises(TenantScopeError):
            scope.begin()
        await work.commit()


async def test_closing_a_scope_without_committing_rolls_back(
    harness: Harness, world: World
) -> None:
    async with harness.session(world.space_a, world.user_a1) as session:
        deleted = await session.execute("DELETE FROM memberships WHERE user_id = $1", world.user_a2)
        assert deleted == 1
    async with harness.session(world.space_a, world.user_a1) as check:
        assert await check.count("SELECT count(*) FROM memberships") == 3


async def test_a_new_row_gets_only_the_space_of_the_tenant(harness: Harness) -> None:
    world = await harness.new_world()
    newcomer = uuid7()
    async with harness.session(world.space_b, newcomer) as session:
        await harness.insert_user(session, newcomer)
        await session.execute(
            "INSERT INTO memberships (id, space_id, user_id, role) "
            "VALUES ($1, sys.current_space(), $2, 'member')",
            uuid7(),
            newcomer,
        )
        await session.commit()
    async with harness.session(world.space_b, newcomer) as check:
        row = await check.connection.fetchrow(
            "SELECT space_id FROM memberships WHERE user_id = $1", newcomer
        )
    assert row is not None and row["space_id"] == world.space_b
    async with harness.session(world.space_a, world.user_a1) as other:
        assert (
            await other.count("SELECT count(*) FROM memberships WHERE user_id = $1", newcomer) == 0
        )


async def test_a_finished_scope_leaves_no_transaction_open_on_the_connection(
    world: World,
) -> None:
    async with pool_of_one(reset=False) as pool:
        pid = (await observe(pool, world.space_a, world.user_a1)).pid
        admin = await asyncpg.connect(server_dsn(shared_database()))
        try:
            state = await admin.fetchval("SELECT state FROM pg_stat_activity WHERE pid = $1", pid)
        finally:
            await admin.close()
    assert state == "idle"


async def test_concurrent_transactions_for_different_tenants_never_see_each_other(
    harness: Harness, world: World
) -> None:
    """Many tasks at once on a shared pool of four, each yielding between statements, so their
    transactions interleave on the same connections in turn."""
    tenants = [
        (world.space_a, world.user_a1),
        (world.space_b, world.user_b1),
        (world.space_a, world.traveler),
        (world.space_b, world.traveler),
        (None, world.user_a2),
    ]
    problems: list[str] = []

    async def work(index: int) -> None:
        space_id, user_id = tenants[index % len(tenants)]
        async with harness.session(space_id, user_id) as session:
            for _ in range(5):
                spaces = [
                    row["id"] for row in await session.connection.fetch("SELECT id FROM spaces")
                ]
                if spaces != ([space_id] if space_id else []):
                    problems.append(f"{space_id}/{user_id} saw spaces {spaces}.")
                setting = await session.connection.fetchval(
                    "SELECT current_setting('drover.space_id', true)"
                )
                if setting != (str(space_id) if space_id else ""):
                    problems.append(f"{space_id}/{user_id} ran with space setting '{setting}'.")
                if space_id is not None:
                    await session.execute(
                        "INSERT INTO space_instructions (id, space_id, name, text, position) "
                        "VALUES ($1, $2, $3, 'Concurrent rule.', 0)",
                        uuid7(),
                        space_id,
                        f"concurrent-{uuid7().hex}",
                    )
                    others = await session.count(
                        "SELECT count(*) FROM space_instructions WHERE space_id <> $1", space_id
                    )
                    if others:
                        problems.append(f"{space_id}/{user_id} saw {others} rows of another space.")
                await asyncio.sleep(0)
            await session.commit()

    await asyncio.gather(*(asyncio.create_task(work(index)) for index in range(60)))
    assert problems == []
    for space_id, user_id in ((world.space_a, world.user_a1), (world.space_b, world.user_b1)):
        async with harness.session(space_id, user_id) as check:
            foreign = await check.count(
                "SELECT count(*) FROM space_instructions WHERE space_id <> $1", space_id
            )
            own = await check.count(
                "SELECT count(*) FROM space_instructions WHERE name LIKE 'concurrent-%'"
            )
        assert foreign == 0
        assert own > 0


async def test_a_scope_that_is_never_entered_takes_no_connection(world: World) -> None:
    async with pool_of_one(reset=False) as pool:
        idle = pool.get_idle_size()
        work = TenantScope(pool, TenantContext(world.space_a, world.user_a1)).begin()
        assert pool.get_idle_size() == idle
        await work.close()
        assert not tenant_scope_is_open()
        assert pool.get_idle_size() == idle
