"""What a person searched for lately in one space, kept for that person alone.

Row-level security refuses every other person, an owner included. The words travel only in a
request or response body and are never logged.
"""

import json
from datetime import datetime
from uuid import UUID

import asyncpg
from pydantic import BaseModel

from drover.http import Problem
from drover.ids import uuid7
from drover.limits import _lower
from drover.policy import UNLIMITED, Policy
from drover.threads.search_limits import SearchLimits
from drover.threads.service import Threads

RECENT_SHOWN = 8
_SETTINGS = "SELECT settings FROM spaces WHERE id = sys.current_space()"


class RecordRecentSearch(BaseModel):
    query: str


class RecentSearch(BaseModel):
    id: UUID
    query: str
    searchedAt: datetime


def _kept(policy: Policy, space: str) -> int:
    return _lower(
        policy.values["MaxRecentSearchesPerPerson"],
        json.loads(space).get("max_recent_searches_per_person"),
    )


async def list_recent(threads: Threads, policy: Policy, limit: int) -> list[dict[str, object]]:
    async with threads.scope.begin() as work:
        kept = _kept(policy, await work.connection.fetchval(_SETTINGS))
        rows = await work.connection.fetch(
            """SELECT id, query, searched_at FROM recent_searches
            WHERE audience_user_id = $1 ORDER BY searched_at DESC, id DESC LIMIT $2""",
            threads.user,
            max(1, min(limit, kept)),
        )
    return [_item(row) for row in rows]


async def record(threads: Threads, policy: Policy, body: RecordRecentSearch) -> dict[str, object]:
    """Keep a search, or move the same words to the top, and drop what is past the limit."""
    async with threads.scope.begin() as work:
        settings = await work.connection.fetchval(_SETTINGS)
        words = SearchLimits.resolve(policy, settings).accept(body.query)
        (row,) = await work.connection.fetch(
            """INSERT INTO recent_searches
                (id, space_id, audience_user_id, query, normalized_query, searched_at)
            VALUES ($1, $2, $3, $4, lower($4), clock_timestamp())
            ON CONFLICT (space_id, audience_user_id, md5(normalized_query))
            DO UPDATE SET query = excluded.query, searched_at = excluded.searched_at
            RETURNING id, query, searched_at""",
            uuid7(),
            threads.space,
            threads.user,
            words,
        )
        kept = _kept(policy, settings)
        if kept != UNLIMITED:
            await work.connection.execute(
                """DELETE FROM recent_searches WHERE id IN (
                    SELECT id FROM recent_searches WHERE audience_user_id = $1
                    ORDER BY searched_at DESC, id DESC OFFSET $2)""",
                threads.user,
                kept,
            )
        await work.commit()
    return _item(row)


async def delete_one(threads: Threads, search: UUID) -> None:
    async with threads.scope.begin() as work:
        if not await work.connection.fetchval(
            "DELETE FROM recent_searches WHERE id = $1 RETURNING true", search
        ):
            raise Problem(404)
        await work.commit()


async def clear(threads: Threads) -> None:
    async with threads.scope.begin() as work:
        await work.connection.execute(
            "DELETE FROM recent_searches WHERE audience_user_id = $1", threads.user
        )
        await work.commit()


def _item(row: asyncpg.Record) -> dict[str, object]:
    return {"id": row["id"], "query": row["query"], "searchedAt": row["searched_at"]}
