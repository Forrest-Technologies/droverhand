"""What the serving process does before it serves: migrations, the setup code, the guard.

Ports tests/Drover.Server.Tests/StartupMigrationTests.cs (the mode decision and the owner-only
path), StatusApiTests.The_setup_address_is_the_public_one_or_each_listening_address_as_this_machine
and the setup code rules of FirstRunTests.
"""

from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from conftest import connect_test_database

from drover import schema
from drover.config import Database
from drover.data import migration_readiness_problem, read_migration_state
from drover.schema import (
    MIGRATION_IDS,
    PYTHON_MIGRATIONS,
    StartupMigration,
    migrate_at_start,
    startup_migration,
)
from drover.startup import (
    SetupCode,
    migration_failure,
    setup_addresses,
    setup_announcement,
    unused_migration_settings,
)

_OWNER = {"Database__OwnerPassword": "generated-owner"}
_BOTH = {**_OWNER, "Database__PasswordFile": "/run/secrets/admin"}


@pytest.mark.parametrize(
    ("env", "allowed", "mode"),
    [
        (_BOTH, True, StartupMigration.FULL),
        (
            {"DATABASE__OWNERPASSWORDFILE": "/x", "database__password": "p"},
            True,
            StartupMigration.FULL,
        ),
        (_OWNER, True, StartupMigration.OWNER_ONLY),
        ({}, True, StartupMigration.OFF),
        ({}, False, StartupMigration.OFF),
        # The superuser password alone migrates nothing: the owner applies migrations.
        ({"Database__Password": "p"}, True, StartupMigration.OFF),
        ({"Database__OwnerPassword": "  "}, True, StartupMigration.OFF),
        # Where the rule is off nothing is applied, whatever the process was given.
        (_BOTH, False, StartupMigration.OFF),
        # An explicit connection is a custom deployment, which initializes its database separately.
        ({**_BOTH, "ConnectionStrings__Drover": "Host=db"}, True, StartupMigration.OFF),
    ],
)
def test_what_the_server_does_about_migrations_at_start(
    env: dict[str, str], allowed: bool, mode: StartupMigration
) -> None:
    assert startup_migration(env, allowed=allowed) is mode


def test_a_held_credential_the_server_does_not_use_is_reported_by_name() -> None:
    held = {**_BOTH, "ConnectionStrings__DroverOwner": "Host=db;Password=never-shown"}

    # While the server applies its own migrations only the unused owner connection is an error.
    assert unused_migration_settings(held, StartupMigration.FULL) == [
        "ConnectionStrings__DroverOwner"
    ]
    assert unused_migration_settings(_BOTH, StartupMigration.OWNER_ONLY) == []
    assert unused_migration_settings({"Database__Password": "p"}, StartupMigration.OFF) == [
        "Database__Password"
    ]
    assert unused_migration_settings({}, StartupMigration.OFF) == []


async def test_with_only_the_owner_password_a_database_behind_is_migrated_and_the_superuser_is_never_needed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = "drover_py_start_" + uuid4().hex
    admin = await connect_test_database("postgres")
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            behind = await connect_test_database(name)
            try:
                await schema.configure_database(behind)
                await behind.execute("SET ROLE drover_owner")
                with monkeypatch.context() as earlier:
                    earlier.setattr(schema, "_STEPS", schema._STEPS[:-1])
                    # This snapshot predates the Expo table and the Python migration that alters it.
                    cutoff = PYTHON_MIGRATIONS.index("20261223120000_NotificationPreviews")
                    earlier.setattr(schema, "_PYTHON_STEPS", schema._PYTHON_STEPS[:cutoff])
                    await schema.migrate(behind)
                await behind.execute("RESET ROLE")
                state = await read_migration_state(
                    behind, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS
                )
                assert state.applied == MIGRATION_IDS[-2]
                assert migration_readiness_problem(state) is not None
            finally:
                await behind.close()

            asked: list[str] = []

            real = asyncpg.connect

            async def as_owner(dsn: str | None = None, **options: Any) -> asyncpg.Connection:
                # The shared test server's role passwords are not this test's to know or change.
                if dsn is None:
                    return await real(**options)
                if not dsn.startswith("postgresql://drover_owner:generated-owner@db.internal:"):
                    return await real(dsn, **options)
                asked.append(dsn)
                connection = await connect_test_database(name)
                await connection.execute("SET ROLE drover_owner")
                return connection

            monkeypatch.setattr(asyncpg, "connect", as_owner)
            monkeypatch.setenv("Database__Host", "db.internal")
            monkeypatch.setenv("Database__Database", name)
            monkeypatch.setenv("Database__OwnerPassword", "generated-owner")
            monkeypatch.delenv("Database__Password", raising=False)
            monkeypatch.delenv("Database__PasswordFile", raising=False)

            await migrate_at_start(StartupMigration.OWNER_ONLY)
            # A database that is up to date starts the same way.
            await migrate_at_start(StartupMigration.OWNER_ONLY)

            assert len(asked) == 2
            check = await connect_test_database(name)
            try:
                state = await read_migration_state(
                    check, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS
                )
                assert state.applied == MIGRATION_IDS[-1]
                assert (
                    await check.fetchval(
                        """SELECT count(*) FROM information_schema.columns
                       WHERE table_name='expo_push_registrations'
                       AND column_name IN ('preview_session', 'preview_digest')"""
                    )
                    == 2
                )
                assert migration_readiness_problem(state) is None
            finally:
                await check.close()
        finally:
            await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    finally:
        await admin.close()


async def test_the_whole_initialization_runs_only_with_the_superuser_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[tuple[str, ...]] = []

    async def initialize(*configs: Database) -> None:
        ran.append(tuple(config.role for config in configs))

    monkeypatch.setattr(schema, "initialize", initialize)
    monkeypatch.setenv("Database__Host", "db.internal")
    for setting in ("Password", "OwnerPassword", "AppPassword"):
        monkeypatch.setenv(f"Database__{setting}", "generated-for-this-test")

    await migrate_at_start(StartupMigration.FULL)

    assert ran == [("postgres", "drover_owner", "drover_app")]
    with pytest.raises(ValueError, match="nothing to apply"):
        await migrate_at_start(StartupMigration.OFF)


def test_a_failed_migration_says_what_kind_and_what_to_check_and_repeats_no_secret() -> None:
    refused = asyncpg.InvalidPasswordError("password authentication failed for user drover_owner")

    owner = migration_failure(StartupMigration.OWNER_ONLY, refused)
    full = migration_failure(StartupMigration.FULL, OSError("db.internal: generated-owner"))

    assert "InvalidPasswordError" in owner
    assert "SQL state 28P01" in owner
    assert "Database__OwnerPassword" in owner
    assert "The server did not start" in owner
    assert "drover_owner" not in owner
    assert "SQL state none" in full
    assert "--initialize-database" in full
    assert "generated-owner" not in full
    assert "db.internal" not in full


def test_the_setup_code_is_twelve_unambiguous_characters_shown_in_three_groups() -> None:
    codes = [SetupCode.load({}) for _ in range(50)]

    assert len({code.value for code in codes}) == 50
    for code in codes:
        assert code.generated
        assert len(code.value) == 12
        assert set(code.value) <= set("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")
        assert code.display == f"{code.value[:4]}-{code.value[4:8]}-{code.value[8:]}"


def test_an_operator_may_still_supply_the_setup_code() -> None:
    supplied = SetupCode.load({"DROVER_SETUP_CODE": "abcd-efgh-2345 "})

    assert supplied.value == "ABCDEFGH2345"
    assert not supplied.generated
    for bad in ("short", "ABCD-EFGH-234é", "ABCD EFGH 2345", " "):
        with pytest.raises(ValueError, match="DROVER_SETUP_CODE"):
            SetupCode.load({"DROVER_SETUP_CODE": bad})
    with pytest.raises(ValueError, match="DROVER_SETUP_CODE"):
        SetupCode.load({"DROVER_SETUP_CODE": "ABCDEFGH2345", "DROVER_SETUP_CODEFile": "/x"})


def test_the_setup_address_is_the_public_one_or_each_listening_address_as_this_machine() -> None:
    assert setup_addresses("https://drover.example.test/any", [("::", 8080)]) == [
        "https://drover.example.test/setup"
    ]
    assert setup_addresses(
        None,
        [("::", 8080), ("0.0.0.0", 8080), ("127.0.0.1", 5000)],  # noqa: S104
    ) == ["http://localhost:8080/setup", "http://127.0.0.1:5000/setup"]
    assert setup_addresses("ftp://drover.example.test", [("::1", 8080)]) == [
        "http://[::1]:8080/setup"
    ]
    assert setup_addresses("not an address", []) == []


def test_the_announcement_names_where_to_go_and_shows_only_a_generated_code() -> None:
    generated = SetupCode.load({})
    supplied = SetupCode.load({"DROVER_SETUP_CODE": "ABCDEFGH2345"})

    said = setup_announcement(
        generated, ["http://localhost:8080/setup", "http://10.0.0.5:8080/setup"]
    )
    assert said == (
        "First-run setup is open. Open http://localhost:8080/setup or http://10.0.0.5:8080/setup "
        f"and enter the setup code {generated.display}\n"
    )
    assert "/setup on this server" in setup_announcement(generated, [])
    quiet = setup_announcement(supplied, ["http://localhost:8080/setup"])
    assert "ABCD" not in quiet
    assert "DROVER_SETUP_CODE" in quiet
