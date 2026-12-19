"""Bounded PostgreSQL notifications used only as non-durable wakeups."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from uuid import UUID

import asyncpg
from anyio import CancelScope

from drover.accounts.service import SESSIONS_ENDED_CHANNEL
from drover.data import DatabasePool, TenantWork
from drover.runs.contracts import UserSignal

RUN_CHANNEL = "drover_run_events"
USER_CHANNEL = "drover_user_signals"
SIGNAL_KINDS = frozenset(
    {"thread.changed", "message.changed", "run.finished", "approval.waiting", "thread.seen"}
)


class Notifications:
    """Fan out one PostgreSQL listener connection to every active SSE reader."""

    def __init__(self, pool: DatabasePool) -> None:
        self._pool = pool
        self._lock = asyncio.Lock()
        self._connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record] | None = None
        self._context: (
            AbstractAsyncContextManager[asyncpg.pool.PoolConnectionProxy[asyncpg.Record]] | None
        ) = None
        self._readers = 0
        self._runs: dict[UUID, set[asyncio.Event]] = {}
        self._users: dict[tuple[UUID, UUID], set[asyncio.Queue[UserSignal]]] = {}
        self._sessions: dict[UUID, set[Callable[[], None]]] = {}

    @asynccontextmanager
    async def run(self, root_run_id: UUID) -> AsyncIterator[asyncio.Event]:
        wake = asyncio.Event()
        async with self._lock:
            await self._add_reader()
            self._runs.setdefault(root_run_id, set()).add(wake)
        try:
            yield wake
        finally:
            # A disconnected ASGI request remains cancelled at every await.
            with CancelScope(shield=True):
                async with self._lock:
                    waiters = self._runs.get(root_run_id)
                    if waiters is not None:
                        waiters.discard(wake)
                        if not waiters:
                            self._runs.pop(root_run_id)
                    await self._remove_reader()

    @asynccontextmanager
    async def user(self, space_id: UUID, user_id: UUID) -> AsyncIterator[asyncio.Queue[UserSignal]]:
        queue: asyncio.Queue[UserSignal] = asyncio.Queue(maxsize=64)
        key = (space_id, user_id)
        async with self._lock:
            await self._add_reader()
            self._users.setdefault(key, set()).add(queue)
        try:
            yield queue
        finally:
            # A disconnected ASGI request remains cancelled at every await.
            with CancelScope(shield=True):
                async with self._lock:
                    readers = self._users.get(key)
                    if readers is not None:
                        readers.discard(queue)
                        if not readers:
                            self._users.pop(key)
                    await self._remove_reader()

    @asynccontextmanager
    async def sessions_ended(self, user_id: UUID, heard: Callable[[], None]) -> AsyncIterator[None]:
        """Call ``heard`` each time sessions of the person end, on any server, until exited.

        It carries no decision: whoever hears it still asks the database about its session.
        """
        async with self._lock:
            await self._add_reader()
            self._sessions.setdefault(user_id, set()).add(heard)
        try:
            yield
        finally:
            # A disconnected ASGI request remains cancelled at every await.
            with CancelScope(shield=True):
                async with self._lock:
                    listeners = self._sessions.get(user_id)
                    if listeners is not None:
                        listeners.discard(heard)
                        if not listeners:
                            self._sessions.pop(user_id)
                    await self._remove_reader()

    async def _add_reader(self) -> None:
        if self._readers == 0:
            await self._start()
        self._readers += 1

    async def _remove_reader(self) -> None:
        self._readers -= 1
        if self._readers == 0:
            await self._stop()

    async def _start(self) -> None:
        context = self._pool.acquire()
        connection = await context.__aenter__()
        try:
            with CancelScope(shield=True):
                await connection.add_listener(RUN_CHANNEL, self._on_run)
                await connection.add_listener(USER_CHANNEL, self._on_user)
                await connection.add_listener(SESSIONS_ENDED_CHANNEL, self._on_sessions_ended)
        except BaseException:
            # A partially registered listener must never return to the pool.
            connection.terminate()
            with CancelScope(shield=True):
                await context.__aexit__(None, None, None)
            raise
        self._context = context
        self._connection = connection

    async def _stop(self) -> None:
        connection, context = self._connection, self._context
        self._connection = None
        self._context = None
        if connection is None or context is None:
            return
        try:
            await connection.remove_listener(RUN_CHANNEL, self._on_run)
            await connection.remove_listener(USER_CHANNEL, self._on_user)
            await connection.remove_listener(SESSIONS_ENDED_CHANNEL, self._on_sessions_ended)
        except BaseException:
            connection.terminate()
            raise
        finally:
            await context.__aexit__(None, None, None)

    def _on_run(
        self,
        connection: asyncpg.Connection[asyncpg.Record]
        | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        process_id: int,
        channel: str,
        payload: object,
    ) -> None:
        del connection, process_id, channel
        if not isinstance(payload, str):
            return
        try:
            root_run_id = UUID(hex=payload)
        except ValueError:
            return
        for wake in tuple(self._runs.get(root_run_id, ())):
            wake.set()

    def _on_sessions_ended(
        self,
        connection: asyncpg.Connection[asyncpg.Record]
        | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        process_id: int,
        channel: str,
        payload: object,
    ) -> None:
        del connection, process_id, channel
        if not isinstance(payload, str):
            return
        try:
            user_id = UUID(hex=payload)
        except ValueError:
            return
        for heard in tuple(self._sessions.get(user_id, ())):
            heard()

    def _on_user(
        self,
        connection: asyncpg.Connection[asyncpg.Record]
        | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        process_id: int,
        channel: str,
        payload: object,
    ) -> None:
        del connection, process_id, channel
        if not isinstance(payload, str):
            return
        try:
            envelope = json.loads(payload)
            if not isinstance(envelope, dict):
                return
            space_id = UUID(hex=envelope["spaceId"])
            user_id = UUID(hex=envelope["userId"])
            # Strict UUID fields accept strings on the JSON boundary only.
            signal = UserSignal.model_validate_json(payload)
            if signal.kind not in SIGNAL_KINDS:
                return
        except (KeyError, TypeError, ValueError):
            return
        for queue in tuple(self._users.get((space_id, user_id), ())):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(signal)


async def publish_run_changed(pool: DatabasePool, root_run_id: UUID) -> None:
    async with pool.acquire() as connection:
        await connection.execute("SELECT pg_notify($1, $2)", RUN_CHANNEL, root_run_id.hex)


async def publish_user_signal(
    pool: DatabasePool,
    space_id: UUID,
    user_id: UUID,
    signal: UserSignal,
) -> None:
    payload = _payload(space_id, user_id, signal)
    async with pool.acquire() as connection:
        await connection.execute("SELECT pg_notify($1, $2)", USER_CHANNEL, payload)


def _payload(space_id: UUID, user_id: UUID, signal: UserSignal) -> str:
    if signal.kind not in SIGNAL_KINDS:
        raise ValueError("The user signal kind is unknown.")
    return json.dumps(
        {
            "spaceId": space_id.hex,
            "userId": user_id.hex,
            **signal.model_dump(mode="json", exclude_none=True),
        },
        separators=(",", ":"),
    )


async def notify_decision(work: TenantWork, root: asyncpg.Record) -> None:
    """Wake the worker and notify the principal only if the answer commits."""
    db = work.connection
    space, user = root["space_id"], root["principal_user_id"]
    signal = UserSignal(kind="thread.changed", threadId=root["thread_id"], runId=root["id"])
    await db.execute(
        """SELECT pg_notify($1,$2), pg_notify('drover_runs',''), pg_notify($3,$4)""",
        RUN_CHANNEL,
        root["id"].hex,
        USER_CHANNEL,
        _payload(space, user, signal),
    )
    if root["trigger"] == "initiative":
        main = await db.fetchval(
            "SELECT id FROM threads WHERE bot_id=$1 AND owner_user_id=$2 AND is_main",
            root["bot_id"],
            user,
        )
        if main and main != root["thread_id"]:
            await db.execute(
                "SELECT pg_notify($1,$2)",
                USER_CHANNEL,
                _payload(space, user, UserSignal(kind="thread.changed", threadId=main)),
            )
