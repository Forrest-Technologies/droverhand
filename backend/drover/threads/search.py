"""Bounded tenant search over visible conversation text."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Lock
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, StrictBool

from drover.http import Problem
from drover.threads.service import Threads


class Cursor(BaseModel):
    sentAt: AwareDatetime
    messageId: UUID


class Search(BaseModel):
    query: str | None = None
    before: Cursor | None = None
    mineOnly: StrictBool = False


class SearchLimiter:
    def __init__(self) -> None:
        self.users: Counter[UUID] = Counter()
        self.spaces: Counter[UUID] = Counter()
        self.lock = Lock()

    @contextmanager
    def lease(self, space: UUID, user: UUID) -> Iterator[None]:
        with self.lock:
            if self.users.total() >= 16 or self.spaces[space] >= 4 or self.users[user] >= 2:
                raise Problem(
                    429,
                    "Too many conversation searches are running right now. Try again in a moment.",
                )
            self.spaces[space] += 1
            self.users[user] += 1
        try:
            yield
        finally:
            with self.lock:
                for counts, key in ((self.users, user), (self.spaces, space)):
                    counts[key] -= 1
                    if not counts[key]:
                        del counts[key]


def unmark(marked: str) -> tuple[str, list[dict[str, int]]]:
    text = []
    matches = []
    start = None
    offset = 0
    for char in marked:
        if char == "\x01":
            start = offset
        elif char == "\x02":
            if start is not None:
                matches.append({"start": start, "length": offset - start})
                start = None
        else:
            text.append(char)
            offset += 2 if ord(char) > 0xFFFF else 1
    return "".join(text), matches


async def search(threads: Threads, body: Search, limiter: SearchLimiter) -> dict[str, object]:
    words = (body.query or "").strip()
    if not words:
        raise Problem(400, "Say what to look for.")
    if len(words.encode("utf-16-le")) > 400:
        raise Problem(400, "Search for up to 200 characters.")
    before = body.before
    with limiter.lease(threads.space, threads.user):
        async with threads.scope.begin() as work:
            await work.connection.execute("SET LOCAL statement_timeout = '5000'")
            rows = await work.connection.fetch(
                _SEARCH,
                body.mineOnly,
                before.sentAt if before else datetime.max.replace(tzinfo=UTC),
                before.messageId if before else UUID(int=2**128 - 1),
                words,
            )
    older = None
    hits = []
    for row in rows:
        if row["message_id"] is None:
            older = {"sentAt": row["edge_sent_at"], "messageId": row["edge_id"]}
            continue
        text, matches = unmark(row["snippet"])
        hits.append(
            {
                "messageId": row["message_id"],
                "threadId": row["thread_id"],
                "botId": row["bot_id"],
                "botName": row["bot_name"],
                "threadTitle": row["thread_title"],
                "inMainConversation": row["in_main_conversation"],
                "fromBot": row["from_bot"],
                "sentAt": row["created_at"],
                "snippet": text,
                "matches": matches,
            }
        )
    return {"hits": hits, "window": 2000, "older": older}


# Rank only the current window. Preserve an older cursor even if nothing matches.
_SEARCH = r"""
WITH ranked AS MATERIALIZED (
    SELECT pool.*, row_number() OVER (ORDER BY pool.created_at DESC, pool.id DESC) AS rn
    FROM (
        SELECT m.id, m.space_id, m.thread_id, m.role, m.created_at, m.parts,
               t.bot_id, b.name AS bot_name, t.title AS thread_title,
               (t.is_main AND t.owner_user_id = sys.current_user_id()) AS in_main_conversation
        FROM messages m
        JOIN threads t ON t.space_id = m.space_id AND t.id = m.thread_id
        JOIN bots b ON b.space_id = t.space_id AND b.id = t.bot_id
        WHERE m.position IS NOT NULL
          AND m.shelved_at IS NULL
          AND m.role IN ('user', 'assistant')
          AND t.archived_at IS NULL
          AND b.status <> 'removed'
          AND (NOT $1 OR t.owner_user_id = sys.current_user_id())
          AND (m.created_at, m.id) < ($2, $3)
        ORDER BY m.created_at DESC, m.id DESC
        LIMIT 2001
    ) AS pool
),
found AS (
    SELECT c.id AS message_id, c.thread_id, c.bot_id, c.bot_name, c.thread_title,
           c.in_main_conversation,
           c.role = 'assistant' AS from_bot, c.created_at,
           ts_headline('english', said.text, q.query, said.marks) AS snippet,
           row_number() OVER (ORDER BY ts_rank(doc.document, q.query) DESC, c.created_at DESC, c.id DESC) AS place
    FROM ranked c
    CROSS JOIN websearch_to_tsquery('english', $4) AS q(query)
    CROSS JOIN LATERAL (
        SELECT string_agg(translate(part.text, E'\u0001\u0002', ''), E'\n') AS text,
               'StartSel=' || E'\u0001' || ', StopSel=' || E'\u0002' || ', MaxFragments=1, MaxWords=24, MinWords=10' AS marks
        FROM jsonb_array_elements_text(jsonb_path_query_array(c.parts, '$[*] ? (@.type == "text").text')) AS part(text)
    ) AS said
    CROSS JOIN LATERAL (
        SELECT to_tsvector('english', said.text) AS document
    ) AS doc
    WHERE c.rn <= 2000
      AND said.text IS NOT NULL
      AND doc.document @@ q.query
    ORDER BY place
    LIMIT 30
),
edge AS (
    SELECT last.created_at AS edge_sent_at, last.id AS edge_id
    FROM ranked last
    WHERE last.rn = 2000
      AND EXISTS (SELECT 1 FROM ranked next WHERE next.rn = 2001)
)
SELECT f.message_id, f.thread_id, f.bot_id, f.bot_name, f.thread_title, f.in_main_conversation,
       f.from_bot, f.created_at, f.snippet, NULL::timestamptz AS edge_sent_at, NULL::uuid AS edge_id, f.place::bigint AS place
FROM found f
UNION ALL
SELECT NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, e.edge_sent_at, e.edge_id, 9223372036854775807
FROM edge e
ORDER BY place
"""
