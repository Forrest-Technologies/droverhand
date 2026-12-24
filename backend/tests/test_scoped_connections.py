"""A tenant transaction opens with its identity in one round trip, and ends and resets its session
in another. It never runs without the identity and never skips the reset."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import asyncpg
import pytest
import pytest_asyncio
from isolation_harness import server_dsn, shared_database
from test_run_stream import until

from drover.data import (
    DatabasePool,
    TenantContext,
    TenantScope,
    connections,
    tenancy,
    tenant_scope_is_open,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

_RESET = "SELECT pg_advisory_unlock_all();"
_STATE = """SELECT coalesce(current_setting('drover.space_id', true), '') AS space,
                   current_setting('statement_timeout') AS timeout,
                   (SELECT count(*) FROM pg_locks
                     WHERE locktype='advisory' AND pid=pg_backend_pid()) AS locks,
                   (SELECT count(*) FROM pg_cursors WHERE is_holdable) AS cursors,
                   (SELECT count(*) FROM pg_listening_channels()) AS channels"""
_CLEAN = ("", "0", 0, 0, 0)


@pytest_asyncio.fixture(loop_scope="module")
async def pool() -> AsyncIterator[DatabasePool]:
    pool = await DatabasePool.open(server_dsn(shared_database()), max_size=1)
    try:
        yield pool
    finally:
        await pool.close()


def _scope(pool: DatabasePool) -> TenantScope:
    return TenantScope(pool.raw_pool, TenantContext(uuid4(), uuid4()))


async def _log(pool: DatabasePool) -> list[str]:
    """Every statement the pool's one connection sends from here on."""
    sent: list[str] = []
    async with pool.acquire() as connection:
        connection.add_query_logger(lambda query: sent.append(query.query))
    sent.clear()
    return sent


async def _state(pool: DatabasePool) -> tuple[object, ...]:
    async with pool.acquire() as connection:
        row = await connection.fetchrow(_STATE)
    assert row is not None
    return tuple(row)


async def _leave_session_state(
    connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
) -> None:
    """State that outlives a transaction: nothing in the server does this inside a scope."""
    await connection.execute("SELECT set_config('drover.space_id', $1, false)", str(uuid4()))
    await connection.execute("SET statement_timeout = '7s'")
    await connection.execute("SELECT pg_advisory_lock(77)")
    await connection.execute("LISTEN left_behind")
    await connection.execute("DECLARE held CURSOR WITH HOLD FOR SELECT 1")


async def _backend(pool: DatabasePool) -> int:
    async with pool.acquire() as connection:
        return int(await connection.fetchval("SELECT pg_backend_pid()"))


async def _identity(
    connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
) -> tuple[str, str]:
    row = await connection.fetchrow(
        """SELECT current_setting('drover.space_id', true) AS space,
                  current_setting('drover.user_id', true) AS person"""
    )
    assert row is not None
    return row["space"], row["person"]


async def _enter(scope: TenantScope) -> None:
    async with scope.begin():
        pass


async def _next_scope_has_only_its_own_identity(pool: DatabasePool) -> None:
    space, person = uuid4(), uuid4()
    async with TenantScope(pool.raw_pool, TenantContext(space, person)).begin() as work:
        assert await _identity(work.connection) == (str(space), str(person))
    async with TenantScope(pool.raw_pool, TenantContext()).begin() as work:
        assert await _identity(work.connection) == ("", "")


@pytest.mark.parametrize("commits", [True, False])
async def test_a_scope_opens_in_one_message_and_ends_and_resets_in_another(
    pool: DatabasePool, commits: bool
) -> None:
    sent = await _log(pool)
    async with _scope(pool).begin() as work:
        await work.connection.fetchval("SELECT 1")
        if commits:
            await work.commit()

    assert [query.split()[0] for query in sent] == [
        "BEGIN;",
        "SELECT",
        "COMMIT;" if commits else "ROLLBACK;",
    ]
    assert "set_config('drover.space_id'" in sent[0]
    assert "set_config('drover.user_id'" in sent[0]
    assert _RESET in sent[-1]


@pytest.mark.parametrize(
    "context",
    [
        TenantContext(uuid4(), uuid4()),
        TenantContext(space_id=uuid4()),
        TenantContext(user_id=uuid4()),
        TenantContext(),
    ],
    ids=["space and person", "space", "person", "nobody"],
)
async def test_the_first_statement_of_a_scope_already_has_its_identity(
    pool: DatabasePool, context: TenantContext
) -> None:
    async with TenantScope(pool.raw_pool, context).begin() as work:
        assert work.connection.is_in_transaction()
        assert await _identity(work.connection) == (
            str(context.space_id or ""),
            str(context.user_id or ""),
        )
    assert await _state(pool) == _CLEAN


async def test_a_transaction_inside_a_scope_is_a_savepoint_that_keeps_the_identity(
    pool: DatabasePool,
) -> None:
    sent = await _log(pool)
    space, person = uuid4(), uuid4()
    async with TenantScope(pool.raw_pool, TenantContext(space, person)).begin() as work:
        await work.connection.execute("CREATE TEMP TABLE kept (id int) ON COMMIT DROP")
        await work.connection.execute("INSERT INTO kept VALUES (1)")
        with pytest.raises(asyncpg.DivisionByZeroError):
            async with work.connection.transaction():
                await work.connection.execute("INSERT INTO kept VALUES (2)")
                await work.connection.fetchval("SELECT 1 / 0")
        assert work.connection.is_in_transaction()
        assert await work.connection.fetchval("SELECT array_agg(id) FROM kept") == [1]
        assert await _identity(work.connection) == (str(space), str(person))
        await work.commit()

    assert sum(query.startswith("BEGIN;") for query in sent) == 1
    assert sum(query.startswith("SAVEPOINT ") for query in sent) == 1
    assert sum(query.startswith("ROLLBACK TO ") for query in sent) == 1
    assert await _state(pool) == _CLEAN


async def test_the_identity_ends_with_the_transaction_and_not_with_the_reset(
    pool: DatabasePool,
) -> None:
    statement = tenancy._identity(TenantContext(uuid4(), uuid4()))
    async with pool.acquire() as connection:
        for ending in ("COMMIT", "ROLLBACK"):
            await connection.execute(f"BEGIN; {statement}")
            assert all(await _identity(connection))
            await connection.execute(ending)
            assert await _identity(connection) == ("", "")


async def test_a_later_transaction_never_opens_with_the_identity_of_a_scope(
    pool: DatabasePool,
) -> None:
    await _enter(_scope(pool))
    sent = await _log(pool)
    async with pool.acquire() as connection, connection.transaction():
        assert (await _identity(connection))[0] in (None, "")

    assert sent[0] == "BEGIN;"


async def test_a_scope_has_its_identity_however_asyncpg_words_its_begin(
    pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connections, "_BEGINNING", "START TRANSACTION;")
    sent = await _log(pool)
    await _next_scope_has_only_its_own_identity(pool)

    assert sent[0] == "BEGIN;"
    assert sent[1].startswith("SELECT set_config('drover.space_id'")


@pytest.mark.parametrize(
    "value",
    ["'; DROP TABLE users; --", str(uuid4()), 7, b"x" * 16],
    ids=["words", "a uuid as words", "number", "bytes"],
)
async def test_an_identifier_that_is_not_a_uuid_is_refused_before_a_connection_is_taken(
    pool: DatabasePool, value: object
) -> None:
    context = TenantContext()
    # The type says UUID and mypy holds callers to it; this is what stands behind that.
    object.__setattr__(context, "space_id", value)
    sent = await _log(pool)

    with pytest.raises(TypeError, match="must be a UUID"):
        await _enter(TenantScope(pool.raw_pool, context))

    assert sent == []
    assert not tenant_scope_is_open()


async def test_a_uuid_is_written_from_its_number_and_never_from_its_own_words(
    pool: DatabasePool,
) -> None:
    class Wordy(UUID):
        def __str__(self) -> str:
            return "', true); DROP TABLE users; --"

    space = uuid4()
    async with TenantScope(pool.raw_pool, TenantContext(Wordy(int=space.int))).begin() as work:
        assert await _identity(work.connection) == (str(space), "")
        # asyncpg hands out a UUID class of its own, which every id read from a row has.
        read = await work.connection.fetchval("SELECT $1::uuid", space)
    assert type(read) is not UUID
    assert tenancy._identity(TenantContext(read)) == tenancy._identity(TenantContext(space))


async def test_an_opening_that_fails_after_begin_leaves_no_transaction(
    pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend, sent = await _backend(pool), await _log(pool)
    with monkeypatch.context() as patch:
        identity = tenancy._identity
        patch.setattr(tenancy, "_identity", lambda context: f"{identity(context)}; SELECT 1 / 0")
        with pytest.raises(asyncpg.DivisionByZeroError):
            await _enter(_scope(pool))

    assert not tenant_scope_is_open()
    assert sent[0].startswith("BEGIN;") and sent[1] == "ROLLBACK"
    assert await _state(pool) == _CLEAN
    await _next_scope_has_only_its_own_identity(pool)
    assert await _backend(pool) == backend


async def test_a_cancel_while_the_server_runs_the_opening_leaves_no_transaction(
    pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend, sent = await _backend(pool), await _log(pool)
    async with asyncio.timeout(30):
        with monkeypatch.context() as patch:
            identity = tenancy._identity
            # BEGIN and the identity have run on the server when the message is held here.
            patch.setattr(
                tenancy, "_identity", lambda context: f"{identity(context)}; SELECT pg_sleep(30)"
            )
            entering = asyncio.create_task(_enter(_scope(pool)))
            admin = await asyncpg.connect(server_dsn(shared_database()))

            async def held() -> bool:
                return bool(
                    await admin.fetchval(
                        "SELECT wait_event='PgSleep' FROM pg_stat_activity WHERE pid=$1", backend
                    )
                )

            try:
                await until(held)
            finally:
                await admin.close()
            entering.cancel()
            with pytest.raises(asyncio.CancelledError):
                await entering

        assert sent[0].startswith("BEGIN;") and sent[1] == "ROLLBACK"
        assert await _state(pool) == _CLEAN
        await _next_scope_has_only_its_own_identity(pool)
        assert await _backend(pool) == backend


class _Relay:
    """Carries bytes to the test server and back, and can hold a reply on its way."""

    def __init__(self) -> None:
        self.waiting = asyncio.Event()
        self._open = asyncio.Event()
        self._open.set()
        self._tasks: set[asyncio.Task[None]] = set()

    def hold(self) -> None:
        self._open.clear()

    def let_go(self) -> None:
        self._open.set()

    async def _carry(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *, replies: bool
    ) -> None:
        try:
            while data := await reader.read(65536):
                if replies and not self._open.is_set():
                    self.waiting.set()
                    await self._open.wait()
                writer.write(data)
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        server = urlsplit(server_dsn(shared_database()))
        back, forth = await asyncio.open_connection(server.hostname, server.port or 5432)
        for task in (
            asyncio.create_task(self._carry(reader, forth, replies=False)),
            asyncio.create_task(self._carry(back, writer, replies=True)),
        ):
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    @asynccontextmanager
    async def pool(self) -> AsyncIterator[DatabasePool]:
        """A pool of one connection to the test server that goes through this relay."""
        listener = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        port = listener.sockets[0].getsockname()[1]
        dsn = urlsplit(server_dsn(shared_database()))
        account = dsn.netloc.rpartition("@")[0]
        through = dsn._replace(netloc=f"{account}@127.0.0.1:{port}", query="sslmode=disable")
        try:
            pool = await DatabasePool.open(through.geturl(), max_size=1)
            try:
                yield pool
            finally:
                await pool.close()
        finally:
            listener.close()
            for task in tuple(self._tasks):
                task.cancel()


async def test_a_cancel_after_the_opening_ran_and_before_its_reply_leaves_no_transaction() -> None:
    relay = _Relay()
    async with asyncio.timeout(30), relay.pool() as pool:
        backend, sent = await _backend(pool), await _log(pool)
        relay.hold()
        entering = asyncio.create_task(_enter(_scope(pool)))
        # The server answered, so its transaction is open with the identity set.
        await relay.waiting.wait()
        entering.cancel()
        relay.let_go()
        with pytest.raises(asyncio.CancelledError):
            await entering

        assert sent[0].startswith("BEGIN;") and sent[1] == "ROLLBACK"
        assert await _state(pool) == _CLEAN
        await _next_scope_has_only_its_own_identity(pool)
        assert await _backend(pool) == backend


@pytest.mark.parametrize("commits", [True, False])
async def test_session_state_left_in_a_scope_never_reaches_the_next_use(
    pool: DatabasePool, commits: bool
) -> None:
    async with _scope(pool).begin() as work:
        await _leave_session_state(work.connection)
        if commits:
            await work.commit()

    assert await _state(pool) == _CLEAN


async def test_a_statement_after_the_end_still_gets_the_reset_on_release(
    pool: DatabasePool,
) -> None:
    sent = await _log(pool)
    async with _scope(pool).begin() as work:
        kept = work.connection
        await work.commit()
        await kept.execute("SET statement_timeout = '7s'")

    assert sent[-1].startswith(_RESET)
    assert await _state(pool) == _CLEAN


async def test_a_statement_beside_the_end_still_gets_the_reset_on_release(
    pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = await _log(pool)
    execute = asyncpg.Connection.execute

    async def beside(
        connection: asyncpg.Connection[asyncpg.Record],
        query: str,
        *args: object,
        timeout: float | None = None,  # noqa: ASYNC109 - asyncpg's own signature.
    ) -> str:
        status = await execute(connection, query, *args, timeout=timeout)
        if query.startswith("COMMIT;"):
            await execute(connection, "SET statement_timeout = '7s'")
        return status

    monkeypatch.setattr(asyncpg.Connection, "execute", beside)
    async with _scope(pool).begin() as work:
        await work.commit()

    assert sent[-1].startswith(_RESET)
    assert await _state(pool) == _CLEAN


async def test_a_commit_the_database_refuses_raises_and_leaves_nothing(
    pool: DatabasePool,
) -> None:
    async with pool.acquire() as connection:
        await connection.execute(
            """CREATE TEMP TABLE deferred (id int UNIQUE DEFERRABLE INITIALLY DEFERRED);
               GRANT ALL ON deferred TO PUBLIC"""
        )
    with pytest.raises(asyncpg.UniqueViolationError):
        async with _scope(pool).begin() as work:
            await _leave_session_state(work.connection)
            await work.connection.execute("INSERT INTO deferred VALUES (1), (1)")
            await work.commit()

    async with pool.acquire() as connection:
        assert await connection.fetchval("SELECT count(*) FROM deferred") == 0
    assert await _state(pool) == _CLEAN


async def test_a_cancel_inside_a_scope_leaves_a_clean_connection(pool: DatabasePool) -> None:
    async def held() -> None:
        async with _scope(pool).begin() as work:
            await _leave_session_state(work.connection)
            started.set()
            await work.connection.execute("SELECT pg_sleep(30)")

    started = asyncio.Event()
    task = asyncio.create_task(held())
    async with asyncio.timeout(10):
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await _state(pool) == _CLEAN


async def test_a_plain_connection_keeps_its_session_lock_across_transactions(
    pool: DatabasePool,
) -> None:
    async with pool.acquire() as connection:
        await connection.execute("SELECT pg_advisory_lock(78)")
        async with connection.transaction():
            await connection.fetchval("SELECT 1")
        assert await connection.fetchval(
            "SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND pid=pg_backend_pid()"
        )

    assert await _state(pool) == _CLEAN
