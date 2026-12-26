"""The memory service's own login and database (docs/adr/0072), beside DroverHand's.

Neither side can connect to the other's database, so a fault in one cannot read what the other
keeps. The login owns its database and nothing else, and its server makes its own tables there.
"""

import os
import sys
from dataclasses import replace

import asyncpg

from drover.config import Database, secret

NAME = "mem0"
PASSWORD_SETTING = "Database__Mem0Password"  # noqa: S105 (a setting's name)
# The memory server holds five connections. A few more let an old and a new one overlap.
_CONNECTIONS = 12


async def provide(admin_config: Database) -> bool:
    """Create or repair both, where the operator set a password for the login. Safe to repeat.

    Run by one process at a time, with the superuser's connection, after DroverHand's own roles.
    False where there is nothing to do, or the server lacks the vector extension.
    """
    if not any((os.getenv(PASSWORD_SETTING + suffix) or "").strip() for suffix in ("", "File")):
        return False
    password = secret(PASSWORD_SETTING)
    if admin_config.name == NAME:
        raise ValueError(f"Database__Database must not be {NAME}, which is the memory service's")
    admin = await asyncpg.connect(admin_config.dsn(), timeout=admin_config.timeout)
    try:
        if not await admin.fetchval(
            "SELECT EXISTS(SELECT FROM pg_available_extensions WHERE name='vector')"
        ):
            # Memory is off on such a server. Everything else works.
            sys.stderr.write(
                "This PostgreSQL has no vector extension, so the memory service got no database.\n"
            )
            return False
        owner = await admin.fetchval(
            "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname=$1", NAME
        )
        if owner not in (None, NAME):
            raise ValueError(f"A database named {NAME} exists and belongs to another login")
        if not await admin.fetchval("SELECT EXISTS(SELECT FROM pg_roles WHERE rolname=$1)", NAME):
            await admin.execute(f"CREATE ROLE {NAME}")
        await admin.execute(
            f"ALTER ROLE {NAME} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE "
            f"NOREPLICATION CONNECTION LIMIT {_CONNECTIONS}"
        )
        await admin.execute(
            await admin.fetchval(
                "SELECT format('ALTER ROLE %I PASSWORD %L', $1::text, $2::text)", NAME, password
            )
        )
        if owner is None:
            await admin.execute(f"CREATE DATABASE {NAME} OWNER {NAME}")
        await admin.execute(f"REVOKE ALL ON DATABASE {NAME} FROM PUBLIC")
    finally:
        await admin.close()
    inside = await asyncpg.connect(
        replace(admin_config, name=NAME).dsn(), timeout=admin_config.timeout
    )
    try:
        # Only a superuser may create it.
        await inside.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    finally:
        await inside.close()
    return True
