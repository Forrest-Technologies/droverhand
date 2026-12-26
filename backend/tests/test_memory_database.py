"""The memory service's own login and database: made on new and old servers, closed to each side."""

import os
from collections.abc import AsyncIterator
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import asyncpg
import pytest
from conftest import connect_test_database

from drover.config import Database
from drover.schema import configure_database, memory_database

PASSWORD = "generated-" + uuid4().hex


def _config(name: str, *, role: str = "postgres", password: str | None = None) -> Database:
    raw = os.environ["DROVER_TEST_POSTGRES"]
    if raw.startswith(("postgres://", "postgresql://")):
        address = urlsplit(raw)
        host, port = address.hostname or "", address.port or 5432
        own = unquote(address.password or "")
    else:
        given = {k.lower(): v for item in raw.split(";") for k, _, v in [item.partition("=")]}
        host, port, own = given["host"], int(given["port"]), given.get("password", "")
    return Database(host, port, name, "prefer", 5, password or own, role)


@pytest.fixture
async def drover(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    """A database set up as DroverHand's own, on a server without the memory service's."""
    monkeypatch.setenv("Database__Mem0Password", PASSWORD)
    name = "drover_py_" + uuid4().hex
    admin = await connect_test_database("postgres")

    async def drop() -> None:
        await admin.execute("DROP DATABASE IF EXISTS mem0 WITH (FORCE)")
        await admin.execute("DROP ROLE IF EXISTS mem0")

    try:
        await drop()
        await admin.execute(f"CREATE DATABASE {name}")
        inside = await connect_test_database(name)
        await configure_database(inside)
        await inside.close()
        yield name
        await drop()
        await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
    finally:
        await admin.close()


async def test_the_login_can_use_its_own_database_and_no_other(drover: str) -> None:
    assert await memory_database.provide(_config(drover))
    # A later start finds everything there and changes nothing.
    assert await memory_database.provide(_config(drover))
    memory = await asyncpg.connect(_config("mem0", role="mem0", password=PASSWORD).dsn())
    try:
        await memory.execute("CREATE TABLE kept (v vector)")
        rights = await memory.fetchrow(
            "SELECT rolsuper,rolcreatedb,rolcreaterole,rolbypassrls,rolreplication,rolconnlimit"
            " FROM pg_roles WHERE rolname='mem0'"
        )
        assert rights is not None
        assert tuple(rights) == (False, False, False, False, False, 12)
        assert not await memory.fetchval("SELECT pg_has_role('mem0','drover_owner','member')")
    finally:
        await memory.close()
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await asyncpg.connect(_config(drover, role="mem0", password=PASSWORD).dsn())


async def test_droverhands_logins_cannot_use_the_memory_database(drover: str) -> None:
    await memory_database.provide(_config(drover))
    admin = await connect_test_database("mem0")
    try:
        for role in ("drover_app", "drover_owner", "drover_system"):
            assert not await admin.fetchval(
                "SELECT has_database_privilege($1,'mem0','CONNECT')", role
            )
    finally:
        await admin.close()


async def test_a_new_password_replaces_the_old_one_and_keeps_the_data(
    drover: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await memory_database.provide(_config(drover))
    memory = await asyncpg.connect(_config("mem0", role="mem0", password=PASSWORD).dsn())
    await memory.execute("CREATE TABLE kept AS SELECT 1 AS one")
    await memory.close()
    changed = "changed-" + uuid4().hex
    monkeypatch.setenv("Database__Mem0Password", changed)
    await memory_database.provide(_config(drover))
    memory = await asyncpg.connect(_config("mem0", role="mem0", password=changed).dsn())
    try:
        assert await memory.fetchval("SELECT one FROM kept") == 1
    finally:
        await memory.close()


async def test_nothing_is_made_without_a_password(
    drover: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("Database__Mem0Password", " ")
    assert not await memory_database.provide(_config(drover))
    admin = await connect_test_database("postgres")
    try:
        assert not await admin.fetchval("SELECT count(*) FROM pg_roles WHERE rolname='mem0'")
    finally:
        await admin.close()


async def test_a_database_of_somebody_else_is_left_alone(drover: str) -> None:
    admin = await connect_test_database("postgres")
    try:
        await admin.execute("CREATE DATABASE mem0")
        with pytest.raises(ValueError, match="belongs to another login"):
            await memory_database.provide(_config(drover))
        assert not await admin.fetchval("SELECT count(*) FROM pg_roles WHERE rolname='mem0'")
    finally:
        await admin.close()
    with pytest.raises(ValueError, match="must not be mem0"):
        await memory_database.provide(_config("mem0"))
