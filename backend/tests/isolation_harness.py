"""The generated isolation checks: tenants to act as, rows to act on, and plain SQL to run.

Ported from tests/Drover.Data.Tests/Isolation (IsolationHarness, SpaceChecks, UserChecks,
AudienceChecks). It works from the catalog and the seeders, never from repository code, and every
statement runs as drover_app inside the application's own TenantScope (drover.data.tenancy), so
the database is what refuses.

Each check makes its own rows (and its own tenants), so checks do not depend on each other.
Python's TenantScope does not nest in one task, so where the .NET checks held two sessions open
at once these open them one after another; nothing relied on uncommitted state across sessions.
"""

from __future__ import annotations

import asyncio
import atexit
import contextvars
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import asyncpg
from isolation_catalog import (
    AUDIENCE_USER_ID,
    SPACE_ID,
    USER_ID,
    Catalog,
    GrantContract,
    Ownership,
    Shape,
    grant_contract,
    quote,
)
from isolation_seeders import (
    EVERYONE_ID,
    SEEDERS,
    Key,
    Placement,
    Row,
    SeededRow,
    Seeder,
    SeedRow,
)

from drover.data import TenantContext, TenantScope
from drover.data.tenancy import TenantWork
from drover.ids import uuid7

POLICY_REFUSED = "42501"
FOREIGN_KEY_REFUSED = "23503"


class IsolationViolation(AssertionError):
    """The database allowed what tenancy requires it to refuse, or a control row was missing."""


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise IsolationViolation(message)


async def expect_refused(
    what: str, sqlstate: str, statement: Callable[[], Awaitable[object]]
) -> None:
    """The statement must fail with ``sqlstate``: 42501 is a policy or privilege, 23503 a key."""
    try:
        await statement()
    except asyncpg.PostgresError as error:
        if error.sqlstate != sqlstate:
            raise IsolationViolation(
                f"{what}: expected SQLSTATE {sqlstate}, got {error.sqlstate}: {error}"
            ) from error
        return
    raise IsolationViolation(f"{what}: expected SQLSTATE {sqlstate}, but the database accepted it.")


# --- Database for the run ---


def server_dsn(database: str) -> str:
    raw = os.environ.get("DROVER_TEST_POSTGRES")
    if not raw:
        raise RuntimeError("DROVER_TEST_POSTGRES is required for database tests")
    if not raw.startswith(("postgres://", "postgresql://")):
        raise RuntimeError("The isolation suite needs DROVER_TEST_POSTGRES as a postgresql:// URL")
    parsed = urlsplit(raw)
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{database}", parsed.query, ""))


async def open_app_pool(database: str, max_size: int = 4) -> asyncpg.Pool[asyncpg.Record]:
    """A pool whose every connection acts as drover_app, as the serving process does.

    The development cluster gives drover_app no password, so the pool logs in as the test
    superuser and sets the role on each acquire, as the shared app_pool fixture does.
    """

    async def as_app(connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record]) -> None:
        await connection.execute("SET ROLE drover_app")

    return await asyncpg.create_pool(
        server_dsn(database), min_size=1, max_size=max_size, setup=as_app
    )


# --- Tenants ---


@dataclass(frozen=True, slots=True)
class World:
    """A1 and A2 are in space A, B1 is in space B, and the traveler is a member of both."""

    space_a: UUID
    space_b: UUID
    user_a1: UUID
    user_a2: UUID
    user_b1: UUID
    traveler: UUID


def user_row(user_id: UUID) -> Row:
    """A user row the way Identity stores one, with names that cannot collide."""
    return {
        "id": user_id,
        "user_name": f"user-{user_id.hex}",
        "normalized_user_name": f"USER-{user_id.hex}".upper(),
        "email": f"{user_id.hex}@example.test",
        "normalized_email": f"{user_id.hex}@EXAMPLE.TEST".upper(),
        "email_confirmed": False,
        "phone_number_confirmed": False,
        "two_factor_enabled": False,
        "lockout_enabled": False,
        "access_failed_count": 0,
    }


# --- Sessions ---


class Session:
    """One TenantScope transaction, with plain SQL helpers. It rolls back unless committed."""

    def __init__(self, work: TenantWork) -> None:
        self._work = work

    @property
    def connection(self) -> asyncpg.pool.PoolConnectionProxy[asyncpg.Record]:
        return self._work.connection

    async def execute(self, sql: str, *args: object) -> int:
        status = await self._work.connection.execute(sql, *args)
        last = status.rsplit(" ", 1)[-1]
        return int(last) if last.isdigit() else 0

    async def count(self, sql: str, *args: object) -> int:
        value = await self._work.connection.fetchval(sql, *args)
        assert isinstance(value, int)
        return value

    async def returning(self, sql: str, *args: object) -> Key:
        row = await self._work.connection.fetchrow(sql, *args)
        return dict(row) if row is not None else {}

    async def commit(self) -> None:
        await self._work.commit()


# --- Tables under test ---


@dataclass(frozen=True, slots=True)
class Table:
    name: str
    shape: Shape
    ownership: Ownership
    seeder: Seeder

    @property
    def quoted(self) -> str:
        return quote(self.name)

    @property
    def grants(self) -> GrantContract:
        return grant_contract(self.name)


class Harness:
    def __init__(
        self,
        pool: asyncpg.Pool[asyncpg.Record],
        catalog: Catalog,
        seeders: Mapping[str, Seeder] = SEEDERS,
    ) -> None:
        self.pool = pool
        self.catalog = catalog
        self.seeders = seeders

    @asynccontextmanager
    async def session(self, space_id: UUID | None, user_id: UUID | None) -> AsyncIterator[Session]:
        """Sets the tenant, as a request or a job would, and opens the transaction."""
        scope = TenantScope(self.pool, TenantContext(space_id=space_id, user_id=user_id))
        async with scope.begin() as work:
            yield Session(work)

    async def new_world(self) -> World:
        world = World(uuid7(), uuid7(), uuid7(), uuid7(), uuid7(), uuid7())
        await self._join(world.space_a, world.user_a1, "owner", create_space=True, create_user=True)
        await self._join(
            world.space_a, world.user_a2, "member", create_space=False, create_user=True
        )
        await self._join(world.space_b, world.user_b1, "owner", create_space=True, create_user=True)
        await self._join(
            world.space_a, world.traveler, "member", create_space=False, create_user=True
        )
        await self._join(
            world.space_b, world.traveler, "member", create_space=False, create_user=False
        )
        return world

    async def _join(
        self, space_id: UUID, user_id: UUID, role: str, *, create_space: bool, create_user: bool
    ) -> None:
        async with self.session(space_id, user_id) as session:
            if create_user:
                await self.insert_user(session, user_id)
            if create_space:
                await session.execute(
                    "INSERT INTO spaces (id, kind, name, slug) VALUES ($1, 'shared', $2, $3)",
                    space_id,
                    f"Space {space_id.hex}",
                    f"space-{space_id.hex}",
                )
            await session.execute(
                "INSERT INTO memberships (id, space_id, user_id, role) VALUES ($1, $2, $3, $4)",
                uuid7(),
                space_id,
                user_id,
                role,
            )
            await session.commit()

    @staticmethod
    async def insert_user(session: Session, user_id: UUID) -> None:
        """A user row and its profile, as Identity stores a new user, in the user's own scope."""
        row = user_row(user_id)
        columns = ", ".join(quote(name) for name in row)
        values = ", ".join(f"${index}" for index in range(1, len(row) + 1))
        await session.execute(
            f"INSERT INTO users ({columns}) VALUES ({values})",  # noqa: S608 - fixed identifiers
            *row.values(),
        )
        await session.execute(
            "INSERT INTO user_profiles (user_id, display_name) VALUES ($1, $2)",
            user_id,
            f"User {user_id.hex}",
        )

    async def create_user(self) -> UUID:
        """A new user, made in a scope of its own even while another scope is open in this task."""

        async def make() -> UUID:
            user_id = uuid7()
            async with self.session(None, user_id) as session:
                await self.insert_user(session, user_id)
                await session.commit()
            return user_id

        return await asyncio.create_task(make(), context=contextvars.Context())

    def table(self, name: str) -> Table:
        shape = self.catalog.shapes.get(name)
        if shape is None:
            raise LookupError(f"Table '{name}' is not in the database.")
        seeder = self.seeders.get(name)
        if seeder is None:
            raise LookupError(f"Table '{name}' has no seeder.")
        return Table(name, shape, self.catalog.ownership(name), seeder)

    def tenant_parents(self, table: Table, *classes: Ownership) -> list[Table]:
        return [self.table(parent) for parent in self.catalog.tenant_parents(table.name, *classes)]

    # --- Rows ---

    async def seed(self, table: Table, placement: Placement) -> SeededRow:
        """Inserts a row, and first a row in each tenant-owned parent table, all placed the same
        way, in one transaction as the placement's user; then commits."""
        async with self.session(placement.space_id, placement.user) as session:
            row = await self.seed_in(session, table, placement)
            await session.commit()
        return row

    async def seed_in(self, session: Session, table: Table, placement: Placement) -> SeededRow:
        parents: dict[str, SeededRow] = {}
        for parent in self.tenant_parents(
            table, Ownership.SPACE, Ownership.AUDIENCE, Ownership.USER
        ):
            parents[parent.name] = await self.seed_in(session, parent, placement)
        seed = await self._seed_row(table, placement, parents)
        values = self._place(table, placement, table.seeder.row(seed))
        extras = [self._place(table, placement, extra) for extra in table.seeder.extra_rows(seed)]
        insert = table.seeder.insert
        key = (
            await insert(self, session, table, placement, values)
            if insert is not None
            else await self.insert(session, table, values)
        )
        more = []
        for extra in extras:
            extra_key = (
                await insert(self, session, table, placement, extra)
                if insert is not None
                else await self.insert(session, table, extra)
            )
            more.append(SeededRow(table.name, extra_key, placement, parents))
        return SeededRow(table.name, key, placement, parents, tuple(more))

    async def compose(
        self, table: Table, placement: Placement, parents: Mapping[str, SeededRow]
    ) -> Row:
        """The columns of a new row from its seeder, with the discriminators set from the placement."""
        seed = await self._seed_row(table, placement, parents)
        return self._place(table, placement, table.seeder.row(seed))

    async def _seed_row(
        self, table: Table, placement: Placement, parents: Mapping[str, SeededRow]
    ) -> SeedRow:
        fresh = await self.create_user() if table.seeder.needs_user else None
        return SeedRow(table.name, placement, parents, fresh)

    @staticmethod
    def _place(table: Table, placement: Placement, row: Row) -> Row:
        placed = dict(row)
        if table.ownership.is_space_owned:
            placed[SPACE_ID] = placement.space_id
        if table.ownership is Ownership.AUDIENCE:
            shared = placement.audience == EVERYONE_ID
            placed[AUDIENCE_USER_ID] = (
                placement.user if table.seeder.one_person and shared else placement.audience
            )
        if table.ownership is Ownership.USER:
            placed[USER_ID] = placement.user
        return placed

    async def insert(self, session: Session, table: Table, values: Mapping[str, Any]) -> Key:
        unknown = [column for column in values if table.shape.column(column) is None]
        if unknown:
            raise LookupError(f"The seeder for '{table.name}' set unknown column(s): {unknown}.")
        columns = list(values)
        names = ", ".join(quote(column) for column in columns)
        placeholders = ", ".join(
            f"${index}::{table.shape.columns[column].type}"
            for index, column in enumerate(columns, start=1)
        )
        returning = ", ".join(quote(column) for column in table.shape.primary_key)
        return await session.returning(
            f"INSERT INTO {table.quoted} ({names}) VALUES ({placeholders}) "  # noqa: S608 - names from pg_catalog, values bound
            f"RETURNING {returning}",
            *values.values(),
        )

    @staticmethod
    def _key_predicate(table: Table, row: SeededRow, first: int = 1) -> tuple[str, list[Any]]:
        columns = table.shape.primary_key
        predicate = " AND ".join(
            f"{quote(column)} = ${index}" for index, column in enumerate(columns, start=first)
        )
        return predicate, [row.key[column] for column in columns]

    async def count_row(self, session: Session, table: Table, row: SeededRow) -> int:
        predicate, args = self._key_predicate(table, row)
        return await session.count(
            f"SELECT count(*) FROM {table.quoted} WHERE {predicate}",  # noqa: S608 - names from pg_catalog, values bound
            *args,
        )

    async def snapshot(self, session: Session, table: Table, row: SeededRow) -> str | None:
        predicate, args = self._key_predicate(table, row)
        value = await session.connection.fetchval(
            f"SELECT row_to_json(t)::text FROM {table.quoted} t WHERE {predicate}",  # noqa: S608 - names from pg_catalog, values bound
            *args,
        )
        assert value is None or isinstance(value, str)
        return value

    async def touch_row(self, session: Session, table: Table, row: SeededRow) -> int:
        """Updates the row to its own key: changes nothing, but needs the right to update it."""
        first = quote(table.shape.primary_key[0])
        predicate, args = self._key_predicate(table, row)
        return await session.execute(
            f"UPDATE {table.quoted} SET {first} = {first} WHERE {predicate}",  # noqa: S608 - names from pg_catalog, values bound
            *args,
        )

    async def delete_row(self, session: Session, table: Table, row: SeededRow) -> int:
        predicate, args = self._key_predicate(table, row)
        return await session.execute(
            f"DELETE FROM {table.quoted} WHERE {predicate}",  # noqa: S608 - names from pg_catalog, values bound
            *args,
        )

    async def set_column(
        self, session: Session, table: Table, row: SeededRow, column: str, value: object
    ) -> int:
        predicate, args = self._key_predicate(table, row, first=2)
        return await session.execute(
            f"UPDATE {table.quoted} SET {quote(column)} = $1 WHERE {predicate}",  # noqa: S608 - names from pg_catalog, values bound
            value,
            *args,
        )


# --- Which tables each check runs on, known before the database is (so tests can be listed) ---


class _RecordingParents(Mapping[str, SeededRow]):
    """Parent rows that record which tables a seeder reads, for listing tests without a database."""

    def __init__(self, table: str) -> None:
        self.table = table
        self.read: set[str] = set()

    def __getitem__(self, key: str) -> SeededRow:
        self.read.add(key)
        placeholder = Placement(UUID(int=1), EVERYONE_ID, UUID(int=1))
        return SeededRow(key, _AnyKey(), placeholder, _RecordingParents(key))

    def __contains__(self, key: object) -> bool:
        return True

    def __iter__(self) -> Iterator[str]:
        return iter(())

    def __len__(self) -> int:
        return 0


class _AnyKey(dict[str, Any]):
    def __missing__(self, key: str) -> UUID:
        return UUID(int=1)


def seeder_parent_tables(name: str, seeders: Mapping[str, Seeder] = SEEDERS) -> set[str]:
    """The tables a seeder points its row at, found by running it against recording parents."""
    seeder = seeders[name]
    parents = _RecordingParents(name)
    placement = Placement(UUID(int=1), EVERYONE_ID, UUID(int=1))
    seed = SeedRow(name, placement, parents, UUID(int=2))
    seeder.row(seed)
    seeder.extra_rows(seed)
    return parents.read | set(seeder.key_parents)


def declared(*classes: Ownership, seeders: Mapping[str, Seeder] = SEEDERS) -> list[str]:
    return sorted(name for name, seeder in seeders.items() if seeder.ownership in classes)


def declared_one_person(seeders: Mapping[str, Seeder] = SEEDERS) -> list[str]:
    return sorted(name for name, seeder in seeders.items() if seeder.one_person)


def declared_with_parent_in(
    table_class: Ownership, *parent_classes: Ownership, seeders: Mapping[str, Seeder] = SEEDERS
) -> list[str]:
    return [
        name
        for name in declared(table_class, seeders=seeders)
        if any(
            parent in seeders and parent != name and seeders[parent].ownership in parent_classes
            for parent in seeder_parent_tables(name, seeders)
        )
    ]


SPACE_TABLES = declared(Ownership.SPACE, Ownership.AUDIENCE)
AUDIENCE_TABLES = declared(Ownership.AUDIENCE)
USER_TABLES = declared(Ownership.USER)
ONE_PERSON_TABLES = declared_one_person()
SPACE_TABLES_WITH_SPACE_PARENT = sorted(
    set(declared_with_parent_in(Ownership.SPACE, Ownership.SPACE, Ownership.AUDIENCE))
    | set(declared_with_parent_in(Ownership.AUDIENCE, Ownership.SPACE, Ownership.AUDIENCE))
)
AUDIENCE_TABLES_WITH_AUDIENCE_PARENT = declared_with_parent_in(
    Ownership.AUDIENCE, Ownership.AUDIENCE
)


# --- One migrated database for the whole run ---


async def create_migrated_database() -> str:
    """Creates and migrates a private database exactly as the shared ``database`` fixture does."""
    from drover.schema import configure_database, migrate

    name = "drover_iso_" + uuid7().hex
    admin = await asyncpg.connect(server_dsn("postgres"), timeout=8)
    try:
        await admin.execute(f"CREATE DATABASE {name}")
    finally:
        await admin.close()
    connection = await asyncpg.connect(server_dsn(name), timeout=8)
    try:
        await configure_database(connection)
        await connection.execute("SET ROLE drover_owner")
        await migrate(connection)
        await connection.execute("RESET ROLE")
    finally:
        await connection.close()
    return name


async def drop_database(name: str) -> None:
    admin = await asyncpg.connect(server_dsn("postgres"), timeout=8)
    try:
        await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    finally:
        await admin.close()


_shared_database: list[str] = []


def shared_database() -> str:
    """The run's one migrated database, made on first use and dropped when the process exits.

    The isolation modules share it: every check makes its own tenants and rows with new ids,
    so checks cannot see each other's data, and migrating once keeps the suite fast. It is
    made on a thread of its own so no test's event loop is involved.
    """
    if not _shared_database:
        with ThreadPoolExecutor(max_workers=1) as executor:
            name = executor.submit(lambda: asyncio.run(create_migrated_database())).result()
        _shared_database.append(name)
        # At exit no loop runs and no new thread may start, so the drop runs on this thread.
        atexit.register(lambda: asyncio.run(drop_database(name)))
    return _shared_database[0]


@asynccontextmanager
async def module_harness() -> AsyncIterator[Harness]:
    """A harness over the shared database, with a pool of drover_app connections for one module."""
    from isolation_catalog import read_catalog, read_global_tables

    pool = await open_app_pool(shared_database())
    try:
        async with pool.acquire() as connection:
            catalog = await read_catalog(
                connection,
                read_global_tables(),
                {name: seeder.ownership for name, seeder in SEEDERS.items()},
            )
        yield Harness(pool, catalog)
    finally:
        await pool.close()
