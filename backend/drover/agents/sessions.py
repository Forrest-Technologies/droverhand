"""Opaque framework session persistence boundary."""

import json
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass
from importlib.metadata import version
from typing import Protocol
from uuid import UUID, uuid4

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork


@dataclass(frozen=True, slots=True)
class SessionKey:
    space_id: str
    user_id: str
    thread_id: str
    bot_id: str


class SessionStore(Protocol):
    async def load(self, key: SessionKey) -> dict[str, object] | None: ...

    async def save(self, key: SessionKey, value: dict[str, object]) -> None: ...

    async def delete(self, key: SessionKey) -> None: ...


class MemorySessionStore:
    """Test store with the same copy boundary required of durable stores."""

    def __init__(self) -> None:
        self._sessions: dict[SessionKey, dict[str, object]] = {}

    async def load(self, key: SessionKey) -> dict[str, object] | None:
        found = self._sessions.get(key)
        return None if found is None else deepcopy(found)

    async def save(self, key: SessionKey, value: dict[str, object]) -> None:
        self._sessions[key] = deepcopy(value)

    async def delete(self, key: SessionKey) -> None:
        self._sessions.pop(key, None)


class PostgresSessionStore:
    """Store opaque framework state under PostgreSQL tenant and audience policies."""

    FRAMEWORK_VERSION = f"python:{version('agent-framework-core')}"

    def __init__(
        self, pool: DatabasePool, *, fence: Callable[[TenantWork], Awaitable[object]] | None = None
    ) -> None:
        self._fence = fence
        self._pool = pool

    async def load(self, key: SessionKey) -> dict[str, object] | None:
        async with self._scope(key).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT state::text AS state, framework_version
                     FROM agent_sessions
                    WHERE thread_id=$1 AND bot_id=$2""",
                UUID(key.thread_id),
                UUID(key.bot_id),
            )
            if row is None:
                return None
            if row["framework_version"] != self.FRAMEWORK_VERSION:
                return None
            try:
                state = json.loads(row["state"])
            except (json.JSONDecodeError, TypeError):
                return None
            if not isinstance(state, dict):
                return None
            return state

    async def save(self, key: SessionKey, value: dict[str, object]) -> None:
        async with self._scope(key).begin() as work:
            await self.save_in(work, key, value)
            await work.commit()

    async def save_in(self, work: TenantWork, key: SessionKey, value: dict[str, object]) -> None:
        """Share a transaction with the worker's terminal state and visible output."""
        encoded = json.dumps(value, separators=(",", ":"))
        thread = await work.connection.fetchrow(
            "SELECT audience_user_id FROM threads WHERE id=$1 AND bot_id=$2 FOR NO KEY UPDATE",
            UUID(key.thread_id),
            UUID(key.bot_id),
        )
        if thread is None:
            raise PermissionError("The session's thread and bot are not visible.")
        if self._fence:
            await self._fence(work)
        existing = await work.connection.fetchval(
            "SELECT id FROM agent_sessions WHERE thread_id=$1 AND bot_id=$2 FOR UPDATE",
            UUID(key.thread_id),
            UUID(key.bot_id),
        )
        if existing is None:
            await work.connection.execute(
                """INSERT INTO agent_sessions
                   (id,space_id,audience_user_id,thread_id,bot_id,state,framework_version)
                   VALUES($1,$2,$3,$4,$5,$6::json,$7)""",
                uuid4(),
                UUID(key.space_id),
                thread["audience_user_id"],
                UUID(key.thread_id),
                UUID(key.bot_id),
                encoded,
                self.FRAMEWORK_VERSION,
            )
        else:
            await work.connection.execute(
                """UPDATE agent_sessions
                      SET state=$3::json,framework_version=$4,updated_at=now()
                    WHERE thread_id=$1 AND bot_id=$2""",
                UUID(key.thread_id),
                UUID(key.bot_id),
                encoded,
                self.FRAMEWORK_VERSION,
            )

    async def delete(self, key: SessionKey) -> None:
        async with self._scope(key).begin() as work:
            if self._fence:
                await self._fence(work)
            await work.connection.execute(
                "DELETE FROM agent_sessions WHERE thread_id=$1 AND bot_id=$2",
                UUID(key.thread_id),
                UUID(key.bot_id),
            )
            await work.commit()

    def _scope(self, key: SessionKey) -> TenantScope:
        return TenantScope(
            self._pool.raw_pool,
            TenantContext(UUID(key.space_id), UUID(key.user_id)),
        )
