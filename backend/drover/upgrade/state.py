"""Where a database stands in the upgrade from the .NET server, and what the server refuses."""

from __future__ import annotations

from pathlib import Path
from typing import Final

import asyncpg

MARKER_SQL: Final = (Path(__file__).with_name("marker.sql")).read_text(encoding="utf-8")
DONE: Final = frozenset({"fresh", "python", "converted"})

Connection = asyncpg.Connection | asyncpg.pool.PoolConnectionProxy

REFUSAL: Final = (
    "This database holds data from the .NET server that has not been converted yet, so this "
    "server will not serve it: the stored secrets would not open. With Docker Compose, run "
    "`docker compose up --build` from the repository; its upgrade services back the data up and "
    "convert it before the server starts, and their logs say what stopped them "
    "(`docker compose logs upgrade-backup upgrade`). On a platform that builds the root "
    "Dockerfile, such as CapRover, give the app Database__Password (the PostgreSQL superuser) and "
    "a persistent directory at /var/lib/drover/upgrade-backup once, or run its "
    "--initialize-database step with them; it backs the data up and converts it first. "
    "docs/python-backend/upgrade.md has both. Nothing has been changed."
)


class UpgradeRequired(RuntimeError):
    """The database holds .NET data that is not backed up and converted, so nothing may change it."""


async def classify(connection: Connection) -> str | None:
    """The state a database starts in, read before this server's migrations first touch it:
    None if it already has a row, else fresh, python or pending."""
    if (
        await connection.fetchval("SELECT to_regclass('sys.dotnet_upgrade') IS NOT NULL")
        and await connection.fetchval("SELECT state FROM sys.dotnet_upgrade") is not None
    ):
        return None
    if not await connection.fetchval(
        "SELECT to_regclass('public.\"__EFMigrationsHistory\"') IS NOT NULL"
    ) or not await connection.fetchval('SELECT EXISTS (SELECT 1 FROM "__EFMigrationsHistory")'):
        return "fresh"
    if await connection.fetchval("SELECT to_regclass('sys.python_migrations') IS NOT NULL"):
        return "python"
    return "pending"


async def unconverted(connection: Connection) -> bool:
    """Whether the database holds .NET data that the upgrade has not converted yet. Read as the
    superuser or the migration owner."""
    if await classify(connection) == "pending":
        return True
    if not await connection.fetchval("SELECT to_regclass('sys.dotnet_upgrade') IS NOT NULL"):
        return False
    state = await connection.fetchval("SELECT state FROM sys.dotnet_upgrade")
    return state is not None and state not in DONE


async def record(connection: Connection, state: str, backup: str | None = None) -> None:
    await connection.execute(
        """INSERT INTO sys.dotnet_upgrade (id, state, backup) VALUES (true, $1, $2)
        ON CONFLICT (id) DO UPDATE SET state = EXCLUDED.state, backup = EXCLUDED.backup,
        changed_at = now()""",
        state,
        backup,
    )


async def problem(connection: Connection) -> str | None:
    """Why the serving processes must not start, or None. Read as the application role."""
    state = None
    if await connection.fetchval("SELECT to_regclass('sys.dotnet_upgrade') IS NOT NULL"):
        state = await connection.fetchval("SELECT state FROM sys.dotnet_upgrade")
    if state is not None:
        return None if state in DONE else REFUSAL
    # No row: a database the .NET server made that this server's migrations never touched. The
    # application role reads the history through sys.applied_migration(), as readiness does.
    if (
        not await connection.fetchval("SELECT to_regclass('sys.python_migrations') IS NOT NULL")
        and await connection.fetchval("SELECT to_regproc('sys.applied_migration') IS NOT NULL")
        and await connection.fetchval("SELECT sys.applied_migration()") is not None
    ):
        return REFUSAL
    return None
