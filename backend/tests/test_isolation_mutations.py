"""The checks find what they are for. A scratch database is migrated, then broken one rule at a
time, and each check must report the break, naming the table. Without this a check that could
never fail would pass for every table. Ported in spirit from ScratchTableTests.cs.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable

import asyncpg
import isolation_catalog as audit
import isolation_checks as checks
import pytest
import pytest_asyncio
from isolation_harness import (
    Harness,
    IsolationViolation,
    create_migrated_database,
    drop_database,
    open_app_pool,
    server_dsn,
)
from isolation_seeders import SEEDERS, Seeder

pytestmark = pytest.mark.asyncio(loop_scope="module")

BREAKS = """
-- projects: a policy that lets every space through.
DROP POLICY space_isolation ON projects;
CREATE POLICY space_isolation ON projects USING (true) WITH CHECK (true);
-- threads: the audience policy is permissive, so it widens instead of narrowing.
DROP POLICY audience ON threads;
CREATE POLICY audience ON threads AS PERMISSIVE
    USING (audience_user_id = sys.everyone() OR audience_user_id = sys.current_user_id())
    WITH CHECK (audience_user_id = sys.everyone() OR audience_user_id = sys.current_user_id());
-- user_claims: the user policy matches everyone.
DROP POLICY user_isolation ON user_claims;
CREATE POLICY user_isolation ON user_claims USING (true) WITH CHECK (true);
-- space_instructions: row-level security is no longer forced.
ALTER TABLE space_instructions NO FORCE ROW LEVEL SECURITY;
-- A table nobody classed, with a key to bots that leaves out the space.
CREATE TABLE scratch_unclassed (id uuid PRIMARY KEY, space_id uuid NOT NULL, bot_id uuid);
ALTER TABLE scratch_unclassed ADD CONSTRAINT fk_scratch_unclassed_bot
    FOREIGN KEY (bot_id) REFERENCES bots (id);
-- A sys function the manifest does not list, running as its caller.
CREATE FUNCTION sys.scratch_leak() RETURNS int LANGUAGE sql AS 'SELECT 1';
GRANT EXECUTE ON FUNCTION sys.scratch_leak() TO drover_app;
-- The app role may create in schema public.
GRANT CREATE ON SCHEMA public TO drover_app;
"""

POLICY_NAMES = """
SELECT c.relname, p.polname FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid
 WHERE c.relname IN ('projects', 'threads', 'user_claims')
"""


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def broken() -> AsyncIterator[Harness]:
    name = await create_migrated_database()
    try:
        admin = await asyncpg.connect(server_dsn(name))
        try:
            policies = {(row["relname"], row["polname"]) for row in await admin.fetch(POLICY_NAMES)}
            assert {
                ("projects", "space_isolation"),
                ("threads", "audience"),
                ("user_claims", "user_isolation"),
            } <= policies, policies
            await admin.execute(BREAKS)
        finally:
            await admin.close()
        pool = await open_app_pool(name)
        try:
            async with pool.acquire() as connection:
                catalog = await audit.read_catalog(
                    connection,
                    audit.read_global_tables(),
                    {table: seeder.ownership for table, seeder in SEEDERS.items()},
                )
            yield Harness(pool, catalog)
        finally:
            await pool.close()
    finally:
        await drop_database(name)


async def expect_violation(check: Callable[[], Awaitable[None]], table: str) -> None:
    with pytest.raises(IsolationViolation) as found:
        await check()
    assert table in str(found.value)


async def test_a_space_policy_that_lets_every_space_through_fails_the_space_checks(
    broken: Harness,
) -> None:
    await expect_violation(
        lambda: checks.space_cannot_select_other_space(broken, "projects"), "projects"
    )
    await expect_violation(
        lambda: checks.space_cannot_update_other_space(broken, "projects"), "projects"
    )
    await expect_violation(
        lambda: checks.space_cannot_delete_other_space(broken, "projects"), "projects"
    )
    await expect_violation(
        lambda: checks.space_cannot_insert_with_other_space_id(broken, "projects"), "projects"
    )
    await expect_violation(
        lambda: checks.space_cannot_move_row_into_other_space(broken, "projects"), "projects"
    )
    await expect_violation(
        lambda: checks.space_sees_nothing_with_no_tenant(broken, "projects"), "projects"
    )
    async with broken.pool.acquire() as connection:
        problems = await audit.incomplete_policies(connection, broken.catalog)
    assert any("'projects'" in problem for problem in problems)


async def test_a_permissive_audience_policy_fails_the_audience_checks(broken: Harness) -> None:
    await expect_violation(
        lambda: checks.audience_cannot_select_private_rows(broken, "threads"), "threads"
    )
    await expect_violation(
        lambda: checks.audience_cannot_update_private_rows(broken, "threads"), "threads"
    )
    await expect_violation(
        lambda: checks.audience_cannot_delete_private_rows(broken, "threads"), "threads"
    )
    async with broken.pool.acquire() as connection:
        problems = await audit.incomplete_policies(connection, broken.catalog)
    assert any("'threads'" in problem and "restrictive" in problem for problem in problems)


async def test_a_user_policy_that_matches_everyone_fails_the_user_checks(broken: Harness) -> None:
    await expect_violation(
        lambda: checks.user_cannot_select_other_user(broken, "user_claims"), "user_claims"
    )
    await expect_violation(
        lambda: checks.user_cannot_update_other_user(broken, "user_claims"), "user_claims"
    )
    await expect_violation(
        lambda: checks.user_cannot_insert_for_other_user(broken, "user_claims"), "user_claims"
    )
    await expect_violation(
        lambda: checks.user_sees_nothing_with_no_tenant(broken, "user_claims"), "user_claims"
    )


async def test_row_security_that_is_not_forced_is_found(broken: Harness) -> None:
    async with broken.pool.acquire() as connection:
        problems = await audit.row_security_not_forced(connection, broken.catalog)
    assert problems == [
        (
            "Table 'space_instructions' must have row-level security enabled and forced "
            "(enabled: True, forced: False)."
        )
    ]


async def test_a_table_with_no_seeder_and_a_key_outside_the_space_is_found(
    broken: Harness,
) -> None:
    unclassed = audit.tables_without_class(broken.catalog)
    assert len(unclassed) == 1 and "'scratch_unclassed'" in unclassed[0]
    declared = dict(broken.catalog.declared)
    declared["scratch_unclassed"] = audit.Ownership.SPACE
    classed = audit.Catalog(broken.catalog.shapes, broken.catalog.globals, declared)
    assert audit.foreign_keys_outside_the_space(classed) == [
        (
            "Foreign key 'fk_scratch_unclassed_bot' from 'scratch_unclassed' to 'bots' does not "
            "include space_id."
        )
    ]


async def test_a_sys_function_missing_from_the_manifest_and_not_a_definer_is_found(
    broken: Harness,
) -> None:
    async with broken.pool.acquire() as connection:
        actual = await audit.read_sys_signatures(connection)
        rules = await audit.system_function_rule_breaks(connection)
    assert audit.system_function_drift(actual, audit.read_system_functions()) == [
        "Function sys.scratch_leak() is in schema sys but not in SystemFunctions.manifest."
    ]
    assert "sys.scratch_leak is not SECURITY DEFINER." in rules
    assert "sys.scratch_leak is executable by PUBLIC." in rules


async def test_an_app_role_that_can_create_in_a_schema_is_found(broken: Harness) -> None:
    async with broken.pool.acquire() as connection:
        problems = await audit.app_role_weaknesses(connection)
    assert problems == ["Role drover_app can create in schema public."]


async def test_a_space_table_that_carries_an_audience_it_does_not_pin_is_found() -> None:
    shape = audit.Shape(
        "scratch",
        {name: audit.Column(name, "uuid", True) for name in ("id", "space_id", "audience_user_id")},
        ("id",),
        (),
    )
    catalog = audit.Catalog({"scratch": shape}, {}, {"scratch": audit.Ownership.SPACE})
    assert audit.declared_class_mismatches(catalog) == [
        (
            "Table 'scratch' carries audience_user_id but is declared space-only and does not "
            "pin it to everyone. Declare it an audience table."
        )
    ]


async def test_a_seeder_for_a_missing_table_is_found() -> None:
    catalog = audit.Catalog({}, {}, {"gone": SEEDERS["projects"].ownership})
    assert audit.tables_without_class(catalog) == [
        "Table 'gone' has a seeder but is not in the database."
    ]
    assert isinstance(SEEDERS["projects"], Seeder)
