import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from conftest import connect_test_database

from drover import schema
from drover.data import MigrationVerdict, read_migration_state
from drover.schema import MIGRATION_IDS, PYTHON_MIGRATIONS, configure_database, migrate

_SOURCE = Path(__file__).resolve().parents[2] / "src/Drover.Data/Migrations"


def test_history_matches_reference() -> None:
    ids = sorted(
        name
        for path in _SOURCE.glob("*.cs")
        for name in re.findall(r'Migration\("([^"]+)"', path.read_text(encoding="utf-8"))
    )
    assert len(ids) == 105
    # Exactly the other server's history, in order; the Python server's own are kept apart.
    assert tuple(ids) == MIGRATION_IDS
    assert not set(PYTHON_MIGRATIONS) & set(ids)


async def test_reapply_and_reject_unknown_history(database: asyncpg.Connection) -> None:
    with pytest.raises(PermissionError):
        await migrate(database)
    await database.execute("SET ROLE drover_owner")
    try:
        await migrate(database)
        assert await database.fetchval('SELECT count(*) FROM "__EFMigrationsHistory"') == len(
            MIGRATION_IDS
        )
        await database.execute(
            """INSERT INTO "__EFMigrationsHistory" VALUES ('20990101000000_Future', 'test')"""
        )
        with pytest.raises(RuntimeError, match="Unknown"):
            await migrate(database)
    finally:
        await database.execute("RESET ROLE")


async def test_the_runs_of_a_thread_are_read_through_an_index(
    database: asyncpg.Connection,
) -> None:
    # The thread list reads runs by thread three times per thread. Without this index each read
    # scanned the space's runs (37 s for 2,000 threads among 260k runs; 150 ms with it).
    definition = await database.fetchval(
        "SELECT pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "WHERE i.indexrelid='ix_runs_space_id_thread_id'::regclass AND i.indisvalid"
    )
    assert definition is not None
    assert definition.endswith("USING btree (space_id, thread_id)")


async def test_the_newest_message_of_a_conversation_is_read_through_an_index(
    database: asyncpg.Connection,
) -> None:
    # A planning pass's change check (NEWEST_MESSAGE); 20.8 ms to 0.25 ms at 42,000 messages.
    definition = await database.fetchval(
        "SELECT pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "WHERE i.indexrelid='ix_messages_space_id_thread_id_created_at'::regclass AND i.indisvalid"
    )
    assert definition is not None
    assert definition.endswith(
        "USING btree (space_id, thread_id, created_at DESC) "
        'WHERE (("position" IS NOT NULL) AND (deleted_at IS NULL))'
    )


async def _shape(connection: asyncpg.Connection) -> dict[str, Any]:
    row = await connection.fetchrow(_SHAPE)
    assert row is not None
    return dict(row)


def _dotnet_verdict(applied: str | None, newest: str) -> str:
    """MigrationState.Verdict (src/Drover.Engine/Status/MigrationState.cs), word for word."""
    if applied is None:
        return "NoneApplied"
    if applied == newest:
        return "UpToDate"
    # string.CompareOrdinal: the ids are ASCII, so Python's comparison is the same.
    return "Ahead" if applied > newest else "Behind"


@asynccontextmanager
async def _empty_database() -> AsyncIterator[asyncpg.Connection]:
    name = "drover_py_schema_" + uuid4().hex
    admin = await connect_test_database("postgres")
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            connection = await connect_test_database(name)
            try:
                await configure_database(connection)
                await connection.execute("SET ROLE drover_owner")
                yield connection
            finally:
                await connection.close()
        finally:
            await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    finally:
        await admin.close()


_SHAPE = """
SELECT (SELECT array_agg(migration_id ORDER BY migration_id) FROM "__EFMigrationsHistory") ef,
       (SELECT array_agg(migration_id ORDER BY migration_id) FROM sys.python_migrations) python,
       (SELECT array_agg(indexrelid::regclass::text || ' ' || indisvalid ORDER BY 1)
          FROM pg_index WHERE indrelid IN ('runs'::regclass, 'sandbox_pointer_holds'::regclass)) indexes,
       (SELECT array_agg(policyname ORDER BY 1) FROM pg_policies
         WHERE tablename = 'sandbox_pointer_holds') policies
"""


async def test_a_database_the_python_server_migrated_shows_the_other_server_exactly_its_own_history(
    database: asyncpg.Connection,
) -> None:
    newest = max(
        name
        for path in _SOURCE.glob("*.cs")
        for name in re.findall(r'Migration\("([^"]+)"', path.read_text(encoding="utf-8"))
    )
    applied = await database.fetchval("SELECT sys.applied_migration()")
    history = await database.fetch('SELECT migration_id FROM "__EFMigrationsHistory"')

    assert applied == newest
    assert _dotnet_verdict(applied, newest) == "UpToDate"
    assert sorted(row["migration_id"] for row in history) == list(MIGRATION_IDS)
    assert {
        row["migration_id"]
        for row in await database.fetch("SELECT migration_id FROM sys.python_migrations")
    } == set(PYTHON_MIGRATIONS)
    state = await read_migration_state(database, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS)
    assert state.verdict is MigrationVerdict.UP_TO_DATE


async def test_running_the_migrations_again_changes_nothing_and_each_python_step_can_rerun(
    database: asyncpg.Connection,
) -> None:
    await database.execute("SET ROLE drover_owner")
    try:
        before = await _shape(database)
        await migrate(database)
        # Every Python statement again, as a later Drover.Data migration that made the same
        # objects would leave the database: nothing fails and nothing changes.
        for step in schema._PYTHON_STEPS:
            for sql in step.statements:
                await database.execute(sql)
        after = await _shape(database)
    finally:
        await database.execute("RESET ROLE")

    assert after == before
    assert "ix_runs_space_id_thread_id true" in before["indexes"]
    assert before["policies"] == ["space_isolation"]


async def test_a_database_only_the_other_server_migrated_upgrades_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _empty_database() as connection:
        with monkeypatch.context() as other_server:
            other_server.setattr(schema, "_PYTHON_STEPS", ())
            await migrate(connection)
        await connection.execute("DROP TABLE sys.python_migrations")
        # The other server built the same index itself, before this server ever ran.
        await connection.execute(
            "CREATE INDEX ix_runs_space_id_thread_id ON runs (space_id, thread_id)"
        )
        await connection.execute("RESET ROLE")
        state = await read_migration_state(connection, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS)
        assert state.verdict is MigrationVerdict.BEHIND
        await connection.execute("SET ROLE drover_owner")

        await migrate(connection)
        shape = await _shape(connection)
        await connection.execute("RESET ROLE")
        state = await read_migration_state(connection, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS)

    assert shape["ef"] == list(MIGRATION_IDS)
    assert shape["python"] == sorted(PYTHON_MIGRATIONS)
    assert "ix_runs_space_id_thread_id true" in shape["indexes"]
    assert state.verdict is MigrationVerdict.UP_TO_DATE


async def test_python_ids_an_earlier_build_wrote_to_the_ef_history_move_to_their_own_table(
    database: asyncpg.Connection,
) -> None:
    await database.execute("SET ROLE drover_owner")
    try:
        await database.execute("DELETE FROM sys.python_migrations")
        await database.executemany(
            """INSERT INTO "__EFMigrationsHistory" VALUES ($1, '11.0.1')""",
            [(name,) for name in PYTHON_MIGRATIONS],
        )
        # As an earlier build left it: the other server found itself behind a newer build.
        stale = await database.fetchval("SELECT sys.applied_migration()")
        assert _dotnet_verdict(stale, MIGRATION_IDS[-1]) == "Ahead"
        await migrate(database)
        shape = await _shape(database)
    finally:
        await database.execute("RESET ROLE")

    assert shape["ef"] == list(MIGRATION_IDS)
    assert shape["python"] == sorted(PYTHON_MIGRATIONS)
    assert (
        _dotnet_verdict(
            await database.fetchval("SELECT sys.applied_migration()"), MIGRATION_IDS[-1]
        )
        == "UpToDate"
    )


@pytest.mark.parametrize(
    ("python", "verdict"),
    [
        (frozenset(PYTHON_MIGRATIONS), MigrationVerdict.UP_TO_DATE),
        (frozenset(PYTHON_MIGRATIONS[:1]), MigrationVerdict.BEHIND),
        (frozenset({*PYTHON_MIGRATIONS, "20990101000000_Future"}), MigrationVerdict.AHEAD),
    ],
)
def test_the_python_history_is_compared_on_its_own(
    python: frozenset[str], verdict: MigrationVerdict
) -> None:
    from drover.data.migrations import MigrationState

    state = MigrationState(MIGRATION_IDS[-1], MIGRATION_IDS[-1], python, PYTHON_MIGRATIONS)
    assert state.verdict is verdict
    behind = MigrationState(MIGRATION_IDS[-2], MIGRATION_IDS[-1], python, PYTHON_MIGRATIONS)
    assert behind.verdict is MigrationVerdict.BEHIND
