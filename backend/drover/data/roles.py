"""Runtime database-role inspection."""

from __future__ import annotations

from dataclasses import dataclass

import asyncpg

APPLICATION_ROLE = "drover_app"


@dataclass(frozen=True, slots=True)
class DatabaseRole:
    name: str
    is_superuser: bool
    bypasses_row_level_security: bool

    @property
    def is_application_role(self) -> bool:
        return (
            self.name == APPLICATION_ROLE
            and not self.is_superuser
            and not self.bypasses_row_level_security
        )


class UnsafeDatabaseRoleError(RuntimeError):
    """Raised when a serving process could bypass tenant isolation."""


async def inspect_database_role(
    connection: asyncpg.Connection[asyncpg.Record]
    | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
) -> DatabaseRole:
    row = await connection.fetchrow(
        """
        SELECT current_user::text AS name,
               rolsuper AS is_superuser,
               rolbypassrls AS bypasses_row_level_security
          FROM pg_roles
         WHERE rolname = current_user
        """
    )
    if row is None:
        return DatabaseRole("", is_superuser=True, bypasses_row_level_security=True)
    return DatabaseRole(
        name=row["name"],
        is_superuser=row["is_superuser"],
        bypasses_row_level_security=row["bypasses_row_level_security"],
    )


def require_safe_runtime_role(role: DatabaseRole) -> None:
    if not role.is_application_role:
        raise UnsafeDatabaseRoleError(
            "The backend database role must be drover_app without superuser or row-level "
            "security bypass privileges."
        )
