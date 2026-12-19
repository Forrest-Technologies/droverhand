"""Readiness checks for the existing EF migration history."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

import asyncpg


class MigrationVerdict(StrEnum):
    UP_TO_DATE = "up_to_date"
    NONE_APPLIED = "none_applied"
    BEHIND = "behind"
    AHEAD = "ahead"


@dataclass(frozen=True, slots=True)
class MigrationState:
    """The Drover.Data history (newest applied against newest known, the other server's rule),
    then the Python server's own migrations, which are kept in a table of their own."""

    applied: str | None
    newest: str | None
    python_applied: frozenset[str] = frozenset()
    python_known: tuple[str, ...] = ()

    @property
    def verdict(self) -> MigrationVerdict:
        if self.applied is None:
            return MigrationVerdict.NONE_APPLIED
        if self.newest is None or self.applied > self.newest:
            return MigrationVerdict.AHEAD
        if self.applied != self.newest:
            return MigrationVerdict.BEHIND
        if not self.python_applied <= set(self.python_known):
            return MigrationVerdict.AHEAD
        if self.python_applied != set(self.python_known):
            return MigrationVerdict.BEHIND
        return MigrationVerdict.UP_TO_DATE


async def read_migration_state(
    connection: asyncpg.Connection[asyncpg.Record]
    | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    newest: str | None,
    *,
    python: tuple[str, ...],
) -> MigrationState:
    applied = await connection.fetchval("SELECT sys.applied_migration()")
    if applied is not None and not isinstance(applied, str):
        raise TypeError("The applied migration identifier must be text or null.")
    # A database only the other server has migrated has no Python history yet.
    rows = (
        await connection.fetch("SELECT migration_id FROM sys.python_migrations")
        if await connection.fetchval("SELECT to_regclass('sys.python_migrations') IS NOT NULL")
        else []
    )
    return MigrationState(
        applied=applied,
        newest=newest,
        python_applied=frozenset(str(row["migration_id"]) for row in rows),
        python_known=python,
    )


def migration_readiness_problem(state: MigrationState) -> str | None:
    if state.verdict is MigrationVerdict.UP_TO_DATE:
        return None
    if state.verdict is MigrationVerdict.AHEAD:
        return (
            "The database's migrations are newer than this build knows. Deploy the build "
            "that carries them, or a newer one; initialization cannot undo a migration."
        )
    return (
        "The database's migrations are behind this build. Run the one-off database "
        "initialization; this server is ready once it has finished."
    )
