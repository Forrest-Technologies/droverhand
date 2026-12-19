from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import uuid4

import asyncpg
import pytest
from test_run_stream import until

from drover.data import (
    APPLICATION_ROLE,
    MigrationVerdict,
    TenantContext,
    TenantScope,
    TenantScopeError,
    inspect_database_role,
    read_migration_state,
    require_safe_runtime_role,
    tenant_scope_is_open,
)
from drover.schema import MIGRATION_IDS, PYTHON_MIGRATIONS


def _database_url(database_name: str) -> str:
    raw = os.environ.get("DROVER_TEST_POSTGRES")
    if raw is None:
        pytest.fail("DROVER_TEST_POSTGRES is required for database tests")
    if raw.startswith(("postgres://", "postgresql://")):
        parsed = urlsplit(raw)
        return urlunsplit((parsed.scheme, parsed.netloc, f"/{database_name}", "", ""))

    options = {
        key.strip().lower(): value
        for part in raw.split(";")
        for key, separator, value in [part.partition("=")]
        if separator
    }
    username = quote(options["username"], safe="")
    password = quote(options["password"], safe="")
    host = options["host"]
    port = options.get("port", "5432")
    return f"postgresql://{username}:{password}@{host}:{port}/{database_name}"


async def _use_application_role(connection: asyncpg.Connection[asyncpg.Record]) -> None:
    await connection.execute(f"SET ROLE {APPLICATION_ROLE}")


@asynccontextmanager
async def _application_pool(
    database: asyncpg.Connection[asyncpg.Record],
) -> AsyncIterator[asyncpg.Pool[asyncpg.Record]]:
    database_name = await database.fetchval("SELECT current_database()")
    assert isinstance(database_name, str)
    pool = await asyncpg.create_pool(
        _database_url(database_name),
        min_size=1,
        max_size=1,
        init=_use_application_role,
    )
    try:
        yield pool
    finally:
        await pool.close()


@pytest.fixture
async def isolated_table(
    database: asyncpg.Connection[asyncpg.Record],
) -> AsyncIterator[None]:
    await database.execute(
        """
        CREATE TABLE py_tenant_items (
            id uuid PRIMARY KEY,
            space_id uuid NOT NULL,
            user_id uuid NOT NULL,
            value text NOT NULL
        );
        ALTER TABLE py_tenant_items ENABLE ROW LEVEL SECURITY;
        ALTER TABLE py_tenant_items FORCE ROW LEVEL SECURITY;
        CREATE POLICY isolate ON py_tenant_items
            USING (
                space_id::text = current_setting('drover.space_id', true)
                AND user_id::text = current_setting('drover.user_id', true)
            )
            WITH CHECK (
                space_id::text = current_setting('drover.space_id', true)
                AND user_id::text = current_setting('drover.user_id', true)
            );
        GRANT SELECT, INSERT, DELETE ON py_tenant_items TO drover_app;
        """
    )
    try:
        yield
    finally:
        await database.execute("DROP TABLE py_tenant_items")


async def test_role_and_migration_readiness_use_the_application_role(
    database: asyncpg.Connection[asyncpg.Record],
) -> None:
    async with _application_pool(database) as pool, pool.acquire() as connection:
        role = await inspect_database_role(connection)
        require_safe_runtime_role(role)
        state = await read_migration_state(connection, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS)

    assert role.name == APPLICATION_ROLE
    assert state.verdict is MigrationVerdict.UP_TO_DATE


async def test_pool_of_one_does_not_carry_identity_between_tenants(
    database: asyncpg.Connection[asyncpg.Record],
    isolated_table: None,
) -> None:
    del isolated_table
    space_a, user_a, space_b, user_b = uuid4(), uuid4(), uuid4(), uuid4()
    async with _application_pool(database) as pool:
        pid: int | None = None
        for space_id, user_id, expected in (
            (space_a, user_a, "a"),
            (space_b, user_b, "b"),
            (space_a, user_a, "a"),
        ):
            scope = TenantScope(pool, TenantContext(space_id, user_id))
            async with scope.begin() as work:
                current_pid = await work.connection.fetchval("SELECT pg_backend_pid()")
                assert isinstance(current_pid, int)
                pid = current_pid if pid is None else pid
                assert current_pid == pid
                visible = await work.connection.fetch(
                    "SELECT value FROM py_tenant_items ORDER BY value"
                )
                if not visible:
                    await work.connection.execute(
                        "INSERT INTO py_tenant_items VALUES ($1, $2, $3, $4)",
                        uuid4(),
                        space_id,
                        user_id,
                        expected,
                    )
                else:
                    assert [row["value"] for row in visible] == [expected]
                await work.commit()

        async with TenantScope(pool, TenantContext()).begin() as work:
            assert await work.connection.fetchval("SELECT count(*) FROM py_tenant_items") == 0
            await work.commit()


async def test_cross_tenant_write_is_denied_and_rollback_cleans_the_pool(
    database: asyncpg.Connection[asyncpg.Record],
    isolated_table: None,
) -> None:
    del isolated_table
    space_a, user_a, space_b = uuid4(), uuid4(), uuid4()
    async with _application_pool(database) as pool:
        scope = TenantScope(pool, TenantContext(space_a, user_a))
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with scope.begin() as work:
                await work.connection.execute(
                    "INSERT INTO py_tenant_items VALUES ($1, $2, $3, 'wrong')",
                    uuid4(),
                    space_b,
                    user_a,
                )

        async with scope.begin() as work:
            assert await work.connection.fetchval("SELECT count(*) FROM py_tenant_items") == 0
            await work.commit()


async def test_scope_rollback_nesting_and_state_tracking(
    database: asyncpg.Connection[asyncpg.Record],
    isolated_table: None,
) -> None:
    del isolated_table
    space_id, user_id = uuid4(), uuid4()
    async with _application_pool(database) as pool:
        scope = TenantScope(pool, TenantContext(space_id, user_id))
        assert not tenant_scope_is_open()
        async with scope.begin() as work:
            assert tenant_scope_is_open()
            with pytest.raises(TenantScopeError, match="do not nest"):
                scope.begin()
            await work.connection.execute(
                "INSERT INTO py_tenant_items VALUES ($1, $2, $3, 'rolled back')",
                uuid4(),
                space_id,
                user_id,
            )
        assert not tenant_scope_is_open()

        async with scope.begin() as work:
            assert await work.connection.fetchval("SELECT count(*) FROM py_tenant_items") == 0
            await work.commit()
            with pytest.raises(TenantScopeError, match="Enter the TenantScope"):
                _ = work.connection
        assert not tenant_scope_is_open()
        with pytest.raises(TenantScopeError, match="Enter the TenantScope"):
            _ = work.connection


async def test_cancelled_scope_rolls_back_and_releases_its_identity(
    database: asyncpg.Connection[asyncpg.Record],
    isolated_table: None,
) -> None:
    del isolated_table
    space_id, user_id = uuid4(), uuid4()
    async with _application_pool(database) as pool:
        scope = TenantScope(pool, TenantContext(space_id, user_id))
        with pytest.raises(asyncio.CancelledError):
            async with scope.begin() as work:
                await work.connection.execute(
                    "INSERT INTO py_tenant_items VALUES ($1, $2, $3, 'cancelled')",
                    uuid4(),
                    space_id,
                    user_id,
                )
                raise asyncio.CancelledError

        assert not tenant_scope_is_open()
        async with TenantScope(pool, TenantContext()).begin() as work:
            assert await work.connection.fetchval("SELECT count(*) FROM py_tenant_items") == 0
            assert (
                await work.connection.fetchval("SELECT current_setting('drover.space_id', true)")
                == ""
            )
            await work.commit()


async def test_a_cancel_that_lands_during_commit_still_cancels_and_keeps_nothing(
    database: asyncpg.Connection[asyncpg.Record],
    isolated_table: None,
) -> None:
    # A cancel during COMMIT leaves asyncpg's transaction failed, so its rollback raises.
    # That error once replaced the cancel: a stopping worker caught it as a failed claim and
    # kept running. The commit is held at a deferred trigger so the cancel lands inside it.
    del isolated_table
    await database.execute(
        """
        CREATE FUNCTION py_hold_commit() RETURNS trigger LANGUAGE plpgsql AS
        $$BEGIN PERFORM pg_advisory_xact_lock(4242); RETURN NULL; END$$;
        CREATE CONSTRAINT TRIGGER hold_commit AFTER INSERT ON py_tenant_items
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION py_hold_commit();
        GRANT EXECUTE ON FUNCTION py_hold_commit() TO drover_app;
        """
    )
    space_id, user_id = uuid4(), uuid4()
    async with _application_pool(database) as pool:

        async def insert_and_commit() -> None:
            async with TenantScope(pool, TenantContext(space_id, user_id)).begin() as work:
                await work.connection.execute(
                    "INSERT INTO py_tenant_items VALUES ($1, $2, $3, 'held')",
                    uuid4(),
                    space_id,
                    user_id,
                )
                await work.commit()

        async with database.transaction():
            await database.execute("SELECT pg_advisory_xact_lock(4242)")
            committing = asyncio.create_task(insert_and_commit())

            async def held_at_commit() -> bool:
                # The activity view is read once per transaction unless its snapshot is cleared.
                return bool(
                    await database.fetchval(
                        "SELECT count(*) FROM pg_stat_clear_snapshot(),pg_stat_activity "
                        "WHERE wait_event='advisory' AND query LIKE 'COMMIT%'"
                    )
                )

            async with asyncio.timeout(30):
                await until(held_at_commit)
            committing.cancel()
            async with asyncio.timeout(30):
                with pytest.raises(asyncio.CancelledError):
                    await committing

        assert not tenant_scope_is_open()
        async with TenantScope(pool, TenantContext(space_id, user_id)).begin() as work:
            assert await work.connection.fetchval("SELECT count(*) FROM py_tenant_items") == 0
            await work.commit()


async def test_user_only_scope_sets_no_space(
    database: asyncpg.Connection[asyncpg.Record],
) -> None:
    user_id = uuid4()
    async with (
        _application_pool(database) as pool,
        TenantScope(pool, TenantContext(user_id=user_id)).begin() as work,
    ):
        assert (
            await work.connection.fetchval("SELECT current_setting('drover.space_id', true)") == ""
        )
        assert await work.connection.fetchval(
            "SELECT current_setting('drover.user_id', true)"
        ) == str(user_id)
        await work.commit()
