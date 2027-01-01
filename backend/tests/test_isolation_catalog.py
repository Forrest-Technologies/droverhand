"""The rules every table and every sys function must keep, read from pg_catalog of a freshly
migrated database. A table added without a seeder, a manifest line, a policy or a composite key
fails here whether or not anyone wrote a test for it.

Ported from CatalogTests.cs, SeederCoverageTests.cs, AppRoleTests.cs, the rules part of
SystemFunctionTests.cs and the partition rules of CoreSchemaTests.cs.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import asyncpg
import isolation_catalog as audit
import pytest
import pytest_asyncio
from isolation_catalog import Ownership
from isolation_harness import (
    AUDIENCE_TABLES_WITH_AUDIENCE_PARENT,
    SPACE_TABLES_WITH_SPACE_PARENT,
    Harness,
    module_harness,
    server_dsn,
    shared_database,
)
from isolation_seeders import SEEDERS

from drover.ids import uuid7
from drover.schema import configure_database

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def harness() -> AsyncIterator[Harness]:
    async with module_harness() as found:
        yield found


# --- Ownership and the seeder coverage gate ---


async def test_every_table_is_global_or_has_exactly_one_seeder(harness: Harness) -> None:
    assert audit.tables_without_class(harness.catalog) == []


async def test_every_declared_class_agrees_with_the_tables_discriminator_columns(
    harness: Harness,
) -> None:
    assert audit.declared_class_mismatches(harness.catalog) == []


async def test_the_suite_covers_every_tenant_table_in_the_database(harness: Harness) -> None:
    tenant = harness.catalog.in_class(Ownership.SPACE, Ownership.AUDIENCE, Ownership.USER)
    assert sorted(SEEDERS) == tenant
    assert sorted(set(harness.catalog.shapes) - set(tenant)) == sorted(harness.catalog.globals)


async def test_the_tables_of_the_first_migration_are_classed_as_the_data_model_says() -> None:
    globals_ = audit.read_global_tables()
    assert SEEDERS["memberships"].ownership is Ownership.SPACE
    for table in ("user_claims", "user_logins", "user_tokens"):
        assert SEEDERS[table].ownership is Ownership.USER
    for table in ("spaces", "users", "user_profiles", "__EFMigrationsHistory"):
        assert table in globals_
        assert table not in SEEDERS


async def test_the_parent_checks_run_on_every_table_with_a_parent_of_that_kind(
    harness: Harness,
) -> None:
    """The parent checks are listed from the seeders, so tests can be named without a database.
    The lists must match the foreign keys the catalog holds."""
    catalog = harness.catalog
    space = sorted(
        set(catalog.with_parent_in(Ownership.SPACE, Ownership.SPACE, Ownership.AUDIENCE))
        | set(catalog.with_parent_in(Ownership.AUDIENCE, Ownership.SPACE, Ownership.AUDIENCE))
    )
    audience = catalog.with_parent_in(Ownership.AUDIENCE, Ownership.AUDIENCE)
    assert SPACE_TABLES_WITH_SPACE_PARENT == space
    assert AUDIENCE_TABLES_WITH_AUDIENCE_PARENT == audience


# --- Row-level security ---


async def test_row_level_security_is_enabled_and_forced_on_every_tenant_table(
    harness: Harness,
) -> None:
    async with harness.pool.acquire() as connection:
        assert await audit.row_security_not_forced(connection, harness.catalog) == []


async def test_every_tenant_table_has_policies_for_all_commands_with_using_and_with_check(
    harness: Harness,
) -> None:
    async with harness.pool.acquire() as connection:
        assert await audit.incomplete_policies(connection, harness.catalog) == []


async def test_the_discriminator_columns_are_uuid_and_not_nullable(harness: Harness) -> None:
    assert audit.nullable_discriminators(harness.catalog) == []


async def test_every_partition_has_row_security_forced_no_policy_and_no_app_privilege(
    harness: Harness,
) -> None:
    async with harness.pool.acquire() as connection:
        rows = await connection.fetch(
            """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                   EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid) AS has_policy,
                   has_table_privilege('drover_app', c.oid,
                       'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER') AS app
              FROM pg_class c
             WHERE c.relnamespace = 'public'::regnamespace AND c.relispartition
               AND c.relkind IN ('r', 'p')
            """
        )
    assert {row["relname"] for row in rows} >= {
        "run_events_2026_11",
        "run_events_2027_12",
        "run_events_default",
    }
    broken = [
        row["relname"]
        for row in rows
        if not row["relrowsecurity"]
        or not row["relforcerowsecurity"]
        or row["has_policy"]
        or row["app"]
    ]
    assert broken == []


# --- Foreign keys ---


async def test_every_foreign_key_between_space_owned_tables_includes_space_id(
    harness: Harness,
) -> None:
    assert audit.foreign_keys_outside_the_space(harness.catalog) == []


async def test_every_foreign_key_to_a_table_with_an_audience_includes_the_audience(
    harness: Harness,
) -> None:
    assert audit.foreign_keys_without_audience(harness.catalog) == []


# --- Application grants ---


@pytest.mark.parametrize(
    ("privilege", "allowed"),
    [
        ("SELECT", True),
        ("INSERT", True),
        ("UPDATE", True),
        ("DELETE", False),
        ("TRUNCATE", False),
        ("REFERENCES", False),
        ("TRIGGER", False),
    ],
)
async def test_profile_grants_allow_only_read_insert_and_update(
    privilege: str, allowed: bool
) -> None:
    assert audit.grant_contract("user_profiles").allows_table_privilege(privilege) is allowed


async def test_tenant_table_grants_match_the_declared_contract(harness: Harness) -> None:
    async with harness.pool.acquire() as connection:
        assert await audit.app_grant_drift(connection, harness.catalog) == []


async def test_a_global_table_with_no_entity_is_out_of_the_app_roles_reach(
    harness: Harness,
) -> None:
    async with harness.pool.acquire() as connection:
        assert (
            await audit.global_tables_without_entity_the_app_can_reach(connection, harness.catalog)
            == []
        )


# --- Roles ---


async def test_the_app_role_is_weak(harness: Harness) -> None:
    async with harness.pool.acquire() as connection:
        assert await audit.app_role_weaknesses(connection) == []


async def test_the_runtime_connection_acts_as_the_app_role_without_bypass(harness: Harness) -> None:
    async with harness.pool.acquire() as connection:
        row = await connection.fetchrow(
            "SELECT current_user::text AS name, rolsuper, rolbypassrls, rolcanlogin "
            "FROM pg_roles WHERE rolname = current_user"
        )
    assert row is not None
    assert (row["name"], row["rolsuper"], row["rolbypassrls"], row["rolcanlogin"]) == (
        "drover_app",
        False,
        False,
        True,
    )


async def test_the_system_role_bypasses_row_level_security_but_cannot_log_in(
    harness: Harness,
) -> None:
    async with harness.pool.acquire() as connection:
        row = await connection.fetchrow(
            "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, rolcanlogin "
            "FROM pg_roles WHERE rolname = 'drover_system'"
        )
    assert row is not None
    assert tuple(row.values()) == (False, True, False, False, False)


# The .NET suite also refuses SET ROLE drover_system / drover_owner and SET SESSION AUTHORIZATION.
# Those depend on the session user, and the development cluster gives drover_app no password, so
# these connections log in as the test superuser and SET ROLE drover_app: Postgres would allow a
# role switch here that a real drover_app login is refused. They are left to the .NET suite.
FORBIDDEN = [
    "ALTER TABLE public.memberships DISABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.memberships NO FORCE ROW LEVEL SECURITY",
    "DROP POLICY space_isolation ON public.memberships",
    "ALTER ROLE drover_app BYPASSRLS",
    "CREATE TABLE public.leak (id int)",
    "CREATE TEMPORARY TABLE leak (id int)",
    "CREATE SCHEMA leak",
    "CREATE FUNCTION sys.leak() RETURNS int LANGUAGE sql AS 'SELECT 1'",
    "CREATE FUNCTION public.leak() RETURNS int LANGUAGE sql AS 'SELECT 1'",
    "DROP FUNCTION sys.current_space()",
]


@pytest.mark.parametrize("statement", FORBIDDEN)
async def test_the_app_role_is_refused(harness: Harness, statement: str) -> None:
    async with harness.pool.acquire() as connection:
        with pytest.raises(asyncpg.PostgresError) as refused:
            await connection.execute(statement)
    assert refused.value.sqlstate == "42501", statement


async def test_turning_row_security_off_makes_a_query_fail_instead_of_skipping_the_policy(
    harness: Harness,
) -> None:
    async with harness.pool.acquire() as connection, connection.transaction():
        await connection.execute("SET LOCAL row_security = off")
        with pytest.raises(asyncpg.PostgresError) as refused:
            await connection.fetchval("SELECT count(*) FROM public.memberships")
    assert refused.value.sqlstate == "42501"


async def test_the_app_role_cannot_read_the_migration_history(harness: Harness) -> None:
    async with harness.pool.acquire() as connection:
        with pytest.raises(asyncpg.PostgresError) as refused:
            await connection.fetchval('SELECT count(*) FROM public."__EFMigrationsHistory"')
    assert refused.value.sqlstate == "42501"


# --- sys functions ---


async def test_the_functions_in_sys_are_exactly_the_manifest(harness: Harness) -> None:
    async with harness.pool.acquire() as connection:
        actual = await audit.read_sys_signatures(connection)
    assert audit.system_function_drift(actual, audit.read_system_functions()) == []


async def test_each_sys_function_is_owned_by_the_system_role_runs_as_owner_pins_its_search_path_and_is_not_public(
    harness: Harness,
) -> None:
    async with harness.pool.acquire() as connection:
        assert await audit.system_function_rule_breaks(connection) == []


async def test_the_application_role_can_neither_read_nor_write_the_audit_table(
    harness: Harness,
) -> None:
    async with harness.pool.acquire() as connection:
        with pytest.raises(asyncpg.PostgresError) as read:
            await connection.fetchval("SELECT count(*) FROM sys.audit")
        with pytest.raises(asyncpg.PostgresError) as write:
            await connection.execute(
                "INSERT INTO sys.audit (function_name, caller, row_count) VALUES ('x', 'x', 0)"
            )
    assert (read.value.sqlstate, write.value.sqlstate) == ("42501", "42501")


def _columns(table: str, privilege: str, names: str) -> set[str]:
    return {f"{table}.{column} {privilege}" for column in names.split()}


SYSTEM_ROLE_TABLE_PRIVILEGES = {
    "sys.audit INSERT",
    "public.expo_push_registrations DELETE",
    "public.memory_vectors DELETE",
    "public.oauth_flows DELETE",
    "public.sandboxes DELETE",
    "public.tool_connection_credentials DELETE",
    "public.secrets DELETE",
    "public.pending_upload_deletions INSERT",
}

SYSTEM_ROLE_COLUMN_PRIVILEGES = (
    _columns(
        "runs",
        "SELECT",
        "id space_id parent_run_id root_run_id principal_user_id status attempt lease_expires_at started_at cancel_requested_at",
    )
    | _columns(
        "runs", "UPDATE", "status status_reason attempt lease_owner lease_expires_at started_at"
    )
    | _columns("tool_calls", "SELECT", "space_id run_id status sandbox_id")
    | _columns("users", "SELECT", "id normalized_email")
    | _columns("memberships", "SELECT", "space_id user_id role")
    | _columns("spaces", "SELECT", "id kind name slug search_backfilled_at usage_priced_at")
    | _columns("spaces", "UPDATE", "kind")
    | _columns(
        "oauth_flows",
        "SELECT",
        "state_hash space_id audience_user_id tool_connection_id expires_at",
    )
    | _columns(
        "connectors",
        "SELECT",
        "id space_id audience_user_id pairing_code_hash pairing_expires_at paired_at",
    )
    | _columns("sandboxes", "SELECT", "id space_id state retire_after expires_at")
    | _columns(
        "files",
        "SELECT",
        "id space_id audience_user_id thread_id project_id message_id created_by_user_id created_by_bot_id created_at",
    )
    | _columns(
        "pending_upload_deletions",
        "SELECT",
        "id space_id audience_user_id cleanup_claim_until created_at",
    )
    | _columns("pending_upload_deletions", "UPDATE", "cleanup_claim_until")
    | _columns("file_locations", "SELECT", "space_id id cleanup_after")
    | _columns("file_locations", "UPDATE", "cleanup_after claimed")
    | _columns(
        "tool_connection_credentials",
        "SELECT",
        "id space_id audience_user_id tool_connection_id secret_id status expires_at renew_attempted_at renewed_at",
    )
    | _columns(
        "model_connection_credentials",
        "SELECT",
        "id space_id audience_user_id model_connection_id status expires_at renewed_at renew_attempted_at",
    )
    | _columns("memory_forget_requests", "SELECT", "id space_id attempted_at created_at")
    | _columns("memory_indexes", "SELECT", "space_id due_at filled_at")
    | _columns("memory_indexes", "UPDATE", "due_at")
    # Never the vector: its numbers say what a message is about.
    | _columns(
        "memory_vectors",
        "SELECT",
        "space_id audience_user_id message_id said_at passage model",
    )
    | _columns("secrets", "SELECT", "id space_id")
    | _columns("tool_connections", "SELECT", "id space_id auth_kind status")
    | _columns(
        "expo_push_registrations",
        "SELECT",
        "id user_id token pending_ticket_id ticketed_at",
    )
    | _columns("expo_push_registrations", "UPDATE", "ticketed_at")
    | _columns(
        "threads",
        "SELECT",
        "id space_id project_id audience_user_id bot_id owner_user_id archived_at",
    )
    | _columns("threads", "UPDATE", "project_id")
    | _columns(
        "search_entries",
        "SELECT",
        "space_id id audience_user_id thread_id kind message_id file_id created_at document",
    )
    # Never messages.parts: the search function ranks from search_entries and returns ids.
    | _columns("messages", "SELECT", "id space_id role position shelved_at")
    | _columns("bots", "SELECT", "id space_id status")
    | _columns(
        "bot_schedules", "SELECT", "id space_id owner_user_id enabled next_run_at call_key trigger"
    )
    | _columns("bot_schedules", "UPDATE", "next_run_at")
    | _columns(
        "person_initiative",
        "SELECT",
        "space_id audience_user_id lead_bot_id level paused_until next_check_at next_brief_at next_outreach_at",
    )
    | _columns("person_initiative", "UPDATE", "next_check_at next_brief_at next_outreach_at")
    | _columns("__EFMigrationsHistory", "SELECT", "migration_id")
    | _columns("server_owner", "SELECT", "user_id")
    | _columns("model_price_cache", "SELECT", "changed_at")
    # Never the model or its connection: the relay reads those under the space's policy.
    | _columns("board_sources", "SELECT", "space_id id host installation repository next_poll")
    | _columns("board_sources", "UPDATE", "next_poll")
    | _columns("memory_models", "SELECT", "space_id use chosen_by_user_id chosen_at")
)


async def test_the_system_role_holds_exactly_the_privileges_its_functions_need_and_reads_by_column(
    harness: Harness,
) -> None:
    async with harness.pool.acquire() as connection:
        tables = await connection.fetch(
            """
            SELECT n.nspname || '.' || c.relname || ' ' || p.privilege AS grant
              FROM pg_class c
              JOIN pg_namespace n ON n.oid = c.relnamespace
             CROSS JOIN (VALUES ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE'), ('TRUNCATE'),
                                ('REFERENCES'), ('TRIGGER')) p(privilege)
             WHERE n.nspname IN ('public', 'sys') AND c.relkind IN ('r', 'p')
               AND has_table_privilege('drover_system', c.oid, p.privilege)
            """
        )
        columns = await connection.fetch(
            """
            SELECT c.relname || '.' || a.attname || ' ' || p.privilege AS grant
              FROM pg_attribute a
              JOIN pg_class c ON c.oid = a.attrelid
             CROSS JOIN (VALUES ('SELECT'), ('UPDATE')) p(privilege)
             WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
               AND a.attnum > 0 AND NOT a.attisdropped
               AND has_column_privilege('drover_system', c.oid, a.attnum, p.privilege)
            """
        )
    assert {row["grant"] for row in tables} == SYSTEM_ROLE_TABLE_PRIVILEGES
    assert {row["grant"] for row in columns} == SYSTEM_ROLE_COLUMN_PRIVILEGES


async def test_nobody_can_log_in_as_the_system_role() -> None:
    dsn = server_dsn(shared_database())
    guess = uuid7().hex
    with pytest.raises(asyncpg.PostgresError) as refused:
        connection = await asyncpg.connect(dsn, user="drover_system", password=guess, timeout=8)
        await connection.close()
    assert refused.value.sqlstate in ("28000", "28P01")


async def test_the_database_setup_can_run_again_and_at_once_from_several_servers(
    harness: Harness,
) -> None:
    dsn = server_dsn(shared_database())
    admins = [await asyncpg.connect(dsn, timeout=8) for _ in range(3)]
    try:
        await asyncio.gather(*(configure_database(admin) for admin in admins))
    finally:
        for admin in admins:
            await admin.close()
    async with harness.pool.acquire() as connection:
        assert await audit.app_role_weaknesses(connection) == []
