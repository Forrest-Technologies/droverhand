"""Private test databases use existing cluster roles without changing their credentials."""

import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio

from drover.data import DatabasePool
from drover.schema import configure_database, migrate


def pytest_configure(config: pytest.Config) -> None:
    """Gives each parallel worker a server of its own: roles, locks and sessions are shared by every
    database of a server, and some tests change or count them."""
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if worker is None:
        return
    servers = os.environ.get("DROVER_TEST_POSTGRES", "").split()
    number = int(worker.removeprefix("gw"))
    if number >= len(servers):
        raise pytest.UsageError(
            "DROVER_TEST_POSTGRES must name one server for each worker, separated by spaces"
        )
    os.environ["DROVER_TEST_POSTGRES"] = servers[number]


async def connect_test_database(
    name: str, *, command_timeout: float | None = None
) -> asyncpg.Connection:
    raw = os.environ.get("DROVER_TEST_POSTGRES")
    if not raw:
        pytest.fail("DROVER_TEST_POSTGRES is required for database tests")
    if raw.startswith(("postgres://", "postgresql://")):
        return await asyncpg.connect(raw, database=name, timeout=8, command_timeout=command_timeout)
    options = {
        k.strip().lower(): v for key in raw.split(";") for k, sep, v in [key.partition("=")] if sep
    }
    return await asyncpg.connect(
        host=options["host"],
        port=int(options.get("port", "5432")),
        user=options["username"],
        password=options["password"],
        database=name,
        timeout=8,
        command_timeout=command_timeout,
    )


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def migrated() -> AsyncIterator[str]:
    """The name of a migrated database that nothing connects to, so that it can be copied."""
    name = "drover_template_" + uuid4().hex
    admin = await connect_test_database("postgres")
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            connection = await connect_test_database(name)
            try:
                await configure_database(connection)
                await connection.execute("SET ROLE drover_owner")
                await migrate(connection)
            finally:
                await connection.close()
            yield name
        finally:
            await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
    finally:
        await admin.close()


@pytest.fixture
async def database(migrated: str) -> AsyncIterator[asyncpg.Connection]:
    name = "drover_py_" + uuid4().hex
    admin = await connect_test_database("postgres")
    try:
        await admin.execute(f"CREATE DATABASE {name} TEMPLATE {migrated}")
        try:
            connection = await connect_test_database(name)
            try:
                # A copy does not take the privileges on the database itself.
                await configure_database(connection)
                yield connection
            finally:
                await connection.close()
        finally:
            await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
    finally:
        await admin.close()


@pytest.fixture
async def app_pool(database: asyncpg.Connection) -> AsyncIterator[DatabasePool]:
    name = str(await database.fetchval("SELECT current_database()"))

    async def connect(*args: object, **kwargs: object) -> asyncpg.Connection:
        return await connect_test_database(name)

    async def setup(connection: asyncpg.pool.PoolConnectionProxy) -> None:
        await connection.execute("SET ROLE drover_app")

    class SidedPool(DatabasePool):
        # The fixture's pool connects through a function, not a connection string, so the
        # side pools the sandbox command locks ask for are opened the same way here.
        async def side_pool(self, max_size: int) -> "asyncpg.Pool[asyncpg.Record]":
            side = await asyncpg.create_pool(
                connect=connect, setup=setup, min_size=0, max_size=max_size
            )
            self._side_pools.append(side)
            return side

    pool = await asyncpg.create_pool(connect=connect, setup=setup, min_size=1, max_size=4)
    owner = SidedPool(pool)
    try:
        yield owner
    finally:
        await owner.close()


@pytest.fixture(autouse=True)
def check_wire(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    from wire import verify

    original = httpx.AsyncClient.send

    async def checked(
        self: httpx.AsyncClient, request: httpx.Request, **options: Any
    ) -> httpx.Response:
        response = await original(self, request, **options)
        if isinstance(self._transport, httpx.ASGITransport) and not options.get("stream"):
            # Middleware probes deliberately use a catch-all handler with a synthetic 204.
            state = getattr(self._transport.app, "state", None)
            if not getattr(state, "boundary_probe", False):
                verify(response)
        return response

    monkeypatch.setattr(httpx.AsyncClient, "send", checked)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    import wire

    worker_output = getattr(session.config, "workeroutput", None)
    if worker_output is not None:
        worker_output["wire"] = [
            [method, path, sorted(statuses)] for (method, path), statuses in wire.OBSERVED.items()
        ]
    elif output := os.environ.get("DROVER_WIRE_REPORT"):
        wire.write_report(Path(output))


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: Any, error: object) -> None:
    """Adds what a parallel worker observed to the one report."""
    import wire

    for method, path, statuses in getattr(node, "workeroutput", {}).get("wire", []):
        wire.OBSERVED.setdefault((method, path), set()).update(statuses)
