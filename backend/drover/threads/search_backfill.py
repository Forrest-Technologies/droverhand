"""Index the messages written before search_entries existed, once for each space.

A trigger indexes every message as it is written, so only a space that was here before the table
has work to do. The policies hide a private conversation from everyone but its person, so a space
takes one pass for each person who has one; every pass sees the shared conversations too.
"""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from itertools import groupby
from operator import itemgetter
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope

_LOG = logging.getLogger(__name__)
_SPACES = 10
NEWEST = (datetime.max.replace(tzinfo=UTC), UUID(int=2**128 - 1))

# The messages a conversation shows come first and are read through their own index. The rest are
# versions a person can still go back to and messages that still wait for their place.
_IS_SHOWN = "m.position IS NOT NULL AND m.shelved_at IS NULL"


def _batch(which: str) -> str:
    # The lock keeps a message that is deleted at the same moment from leaving its words behind.
    return f"""
WITH batch AS MATERIALIZED (
    SELECT m.id, m.created_at
    FROM messages m
    WHERE m.space_id = sys.current_space()
      AND m.role IN ('user', 'assistant')
      AND {which}
      AND (m.created_at, m.id) < ($1, $2)
    ORDER BY m.created_at DESC, m.id DESC
    LIMIT $3
),
missing AS MATERIALIZED (
    SELECT m.space_id, m.id, m.audience_user_id, m.thread_id, m.created_at, m.parts
    FROM batch b
    JOIN messages m ON m.id = b.id
    WHERE NOT EXISTS (
        SELECT 1 FROM search_entries e WHERE e.space_id = sys.current_space() AND e.id = b.id)
    FOR KEY SHARE OF m
),
added AS (
    INSERT INTO search_entries
        (space_id, id, audience_user_id, thread_id, kind, message_id, created_at, document)
    SELECT s.space_id, s.id, s.audience_user_id, s.thread_id, 'message', s.id, s.created_at,
           message_search_document(said.text)
    FROM missing s
    CROSS JOIN LATERAL (SELECT message_search_text(s.parts) AS text) AS said
    WHERE said.text IS NOT NULL
    ON CONFLICT (space_id, id) DO NOTHING
)
SELECT b.created_at, b.id, count(*) OVER () AS read
FROM batch b
ORDER BY b.created_at, b.id
LIMIT 1
"""  # noqa: S608 - only this module's own text goes in.


SHOWN = _batch(_IS_SHOWN)
SET_ASIDE = _batch(f"NOT ({_IS_SHOWN})")


class SearchBackfill:
    def __init__(self, pool: DatabasePool, batch: int = 1000) -> None:
        self.pool = pool
        self.batch = batch

    async def sweep(self) -> None:
        """Index every space that still waits. One that fails waits for the next sweep."""
        after = None
        while due := await self._due(after):
            for space, rows in groupby(due, itemgetter("space_id")):
                after = space
                try:
                    await self.index(space, [row["user_id"] for row in rows])
                except Exception as error:  # noqa: BLE001 - one space must not hold up the others.
                    _LOG.warning(
                        "Indexing the messages of space %s stopped (%s); it goes on next time",
                        space,
                        type(error).__name__,
                    )

    async def index(self, space: UUID, users: Sequence[UUID | None]) -> None:
        for user in users:
            scope = TenantScope(self.pool.raw_pool, TenantContext(space, user))
            for statement in (SHOWN, SET_ASIDE):
                before: tuple[datetime, UUID] | None = NEWEST
                while before:
                    before = await self.step(scope, statement, before)
        async with TenantScope(self.pool.raw_pool, TenantContext(space)).begin() as work:
            await work.connection.execute(
                "UPDATE spaces SET search_backfilled_at = now() WHERE id = $1", space
            )
            await work.commit()

    async def step(
        self, scope: TenantScope, statement: str, before: tuple[datetime, UUID]
    ) -> tuple[datetime, UUID] | None:
        """Index the batch before a message, and say where the next one starts if there is one."""
        async with scope.begin() as work:
            # Kept waiting for a row, it gives up, so nobody else waits long behind the rows it holds.
            await work.connection.execute("SET LOCAL lock_timeout = '200ms'")
            last = await work.connection.fetchrow(statement, *before, self.batch)
            await work.commit()
        if last is None or last["read"] < self.batch:
            return None
        return last["created_at"], last["id"]

    async def _due(self, after: UUID | None) -> list[asyncpg.Record]:
        async with self.pool.acquire() as connection:
            return list(
                await connection.fetch(
                    "SELECT space_id, user_id FROM sys.search_backfill_due($1, $2)", after, _SPACES
                )
            )
