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
    applied: str | None
    newest: str | None

    @property
    def verdict(self) -> MigrationVerdict:
        if self.applied is None:
            return MigrationVerdict.NONE_APPLIED
        if self.applied == self.newest:
            return MigrationVerdict.UP_TO_DATE
        if self.newest is None or self.applied > self.newest:
            return MigrationVerdict.AHEAD
        return MigrationVerdict.BEHIND


async def read_migration_state(
    connection: asyncpg.Connection[asyncpg.Record]
    | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    newest: str | None,
) -> MigrationState:
    applied = await connection.fetchval("SELECT sys.applied_migration()")
    if applied is not None and not isinstance(applied, str):
        raise TypeError("The applied migration identifier must be text or null.")
    return MigrationState(applied=applied, newest=newest)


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
