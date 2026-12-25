"""Tenant search over visible conversation text, project names, and file names.

A space whose messages are all in search_entries is searched through the full-text index, best
match first. Until then a search ranks one window of its newest messages at a time. The words a
person looks for are never logged and never part of an error.
"""

import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

import asyncpg
from pydantic import AwareDatetime, BaseModel, Field, StrictBool

from drover.data import TenantWork
from drover.data.pool import PoolBusyError
from drover.http import Problem
from drover.policy import Policy
from drover.threads import conversation_file_search, project_search
from drover.threads.search_limits import SearchLimiter, SearchLimits
from drover.threads.service import Threads

_PAGE = 30
_ROLES = {"Person": "user", "Bot": "assistant"}
_NEWEST = (datetime.max.replace(tzinfo=UTC), UUID(int=2**128 - 1))


class Cursor(BaseModel):
    sentAt: AwareDatetime
    messageId: UUID
    rank: float | None = Field(None, ge=0, le=1000, allow_inf_nan=False)


class Search(BaseModel):
    query: str | None = None
    before: Cursor | None = None
    mineOnly: StrictBool = False
    botIds: list[UUID] | None = None
    projectId: UUID | None = None
    threadId: UUID | None = None
    since: AwareDatetime | None = None
    until: AwareDatetime | None = None
    sender: Literal["Person", "Bot"] | None = Field(None, alias="from")
    more: Literal["projects", "project-files", "conversation-files"] | None = None
    skip: int = Field(0, ge=0, le=2147483647)

    def filters(self) -> tuple[object, ...]:
        """In the order both message queries, and sys.search_entry_ids, take them."""
        return (
            self.mineOnly,
            self.botIds or None,
            self.projectId,
            self.threadId,
            self.since,
            self.until,
            _ROLES.get(self.sender or ""),
        )

    def finds_projects(self) -> bool:
        """Only the first page has them, and only when nothing asked for is about messages."""
        return self.before is None and not any(
            (self.mineOnly, self.botIds, self.threadId, self.since, self.until, self.sender)
        )

    def finds_conversation_files(self) -> bool:
        """Conversation files belong to chats, so the first page keeps them under chat filters."""
        return self.before is None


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


# The last word of a query as PostgreSQL writes it: quoted, with a quote or backslash doubled.
_LAST_LEXEME = re.compile(r"'((?:[^'\\]|''|\\\\)+)'\Z")


def last_word(words: str) -> str:
    """The word a query ends in, or nothing when it ends in something else. Read from the end,
    because a pattern would start again at each letter of a long word."""
    start = len(words)
    while start and (words[start - 1].isalnum() or words[start - 1] == "_"):
        start -= 1
    return words[start:]


def text_query(words: str, english: str, simple: str, last_is_common: bool) -> str:
    """The query both paths match with, put together only from what PostgreSQL parsed.

    English finds other forms of each word, and is empty when it leaves every word out ("who
    is"), so then the words are looked for as they are. A person may still be typing the last word,
    so it also matches the start of a longer one; not when it is very short, which would match most
    messages, and not beside a word to leave out, which would let that word back in.
    """
    query = english or simple
    last = _LAST_LEXEME.search(simple)
    if last is None or "!" in simple or not words[-1].isalnum():
        return query
    if len(last[1]) < 3 and last[1].isascii():
        return query
    start = last[0] + ":*"
    if not english:
        started = _LAST_LEXEME.sub(lambda _: start, simple)
    elif last_is_common:
        started = f"( {english} ) & {start}"
    else:
        started = _LAST_LEXEME.sub(lambda _: start, english)
    return f"( {query} ) | ( {started} )"


async def search(
    threads: Threads, body: Search, policy: Policy, limiter: SearchLimiter
) -> dict[str, object]:
    # Refused before anything parses them: a space can only narrow the deployment's limit.
    words = SearchLimits.resolve(policy).accept(body.query)
    if body.since and body.until and body.since > body.until:
        raise Problem(400, "Start date must be before end date.")
    try:
        async with threads.scope.begin() as work:
            space = await work.connection.fetchrow(_SPACE, words, last_word(words))
            if space is None:
                raise Problem(404)
            limits = SearchLimits.resolve(policy, space["settings"])
            limits.accept(words)
            with limiter.lease(threads.space, threads.user, limits):
                await work.connection.execute(
                    "SELECT set_config('statement_timeout', $1, true)", str(limits.milliseconds)
                )
                query = text_query(
                    words, space["english"], space["simple"], space["last_is_common"]
                )
                result = await _find(work, body, words, query, limits, indexed=space["indexed"])
                await work.commit()
                return result
    except PoolBusyError:
        raise  # A TimeoutError too, but no search ran: the server is busy, not the words.
    except (asyncpg.QueryCanceledError, TimeoutError):
        raise Problem(
            503, "The search took too long. Try again with more words, or narrow it down."
        ) from None
    except (asyncpg.ProgramLimitExceededError, asyncpg.PostgresSyntaxError):
        # PostgreSQL repeats the query in what it says, so nothing of it goes on.
        raise Problem(400, "Search for fewer words.") from None


async def _find(
    work: TenantWork, body: Search, words: str, query: str, limits: SearchLimits, *, indexed: bool
) -> dict[str, object]:
    wait = limits.seconds + 5.0
    if body.more:
        if body.more == "conversation-files":
            section = await conversation_file_search.more(
                work.connection, words, body.filters(), body.skip, wait
            )
        else:
            section = await project_search.more(
                work.connection, body.more, words, body.projectId, body.skip, wait
            )
        return {"hits": [], "window": 0, "older": None, "indexed": indexed} | section
    result = None
    if indexed:
        result = await _search_index(work, body, query, wait)
    if result is None:
        result = await _search_window(work, body, query, limits.candidates, wait)
    if body.finds_projects():
        result |= await project_search.first(work.connection, words, body.projectId, wait)
    if body.finds_conversation_files():
        result |= await conversation_file_search.first(work.connection, words, body.filters(), wait)
    return result


async def _search_index(
    work: TenantWork, body: Search, query: str, wait: float
) -> dict[str, object] | None:
    """One page of the ranked matches, or None for a cursor that came from the window."""
    before = body.before
    rank = before.rank if before else None
    if before and rank is None:
        # An earlier client sends a cursor back without its rank.
        rank = await work.connection.fetchval(_RANK, before.messageId, query)
        if rank is None:
            return None
    rows = await work.connection.fetch(
        _INDEXED,
        query,
        *body.filters(),
        rank,
        before.sentAt if before else None,
        before.messageId if before else None,
        _PAGE + 1,
        timeout=wait,
    )
    # Row-level security has the last word: an id the caller cannot read has no message here.
    shown = [row for row in rows[:_PAGE] if row["message_id"] is not None]
    older = None
    if len(rows) > _PAGE and shown:
        last = shown[-1]
        older = {
            "sentAt": last["created_at"],
            "messageId": last["message_id"],
            "rank": last["rank"],
        }
    return {"hits": [_hit(row) for row in shown], "window": 0, "older": older, "indexed": True}


async def _search_window(
    work: TenantWork, body: Search, query: str, candidates: int, wait: float
) -> dict[str, object]:
    before = (body.before.sentAt, body.before.messageId) if body.before else _NEWEST
    rows = await work.connection.fetch(
        _WINDOW, query, *body.filters(), *before, candidates, timeout=wait
    )
    older = None
    hits = []
    for row in rows:
        if row["message_id"] is None:
            older = {"sentAt": row["edge_sent_at"], "messageId": row["edge_id"], "rank": None}
        else:
            hits.append(_hit(row))
    return {"hits": hits, "window": candidates, "older": older, "indexed": False}


def _hit(row: asyncpg.Record) -> dict[str, object]:
    text, matches = unmark(row["snippet"])
    return {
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
        "projectId": row["project_id"],
        "origin": row["origin"],
        "rootBotId": row["root_bot_id"],
    }


_SPACE = """
SELECT s.settings, s.search_backfilled_at IS NOT NULL AS indexed,
       websearch_to_tsquery('english', $1)::text AS english,
       websearch_to_tsquery('simple', $1)::text AS simple,
       numnode(plainto_tsquery('english', $2)) = 0 AS last_is_common
FROM spaces s
WHERE s.id = sys.current_space()
"""

_RANK = """
SELECT ts_rank(e.document, $2::tsquery)
FROM search_entries e
WHERE e.space_id = sys.current_space() AND e.id = $1 AND e.document @@ $2::tsquery
"""

# A word English spells differently is marked by its plain form when English marks nothing.
# A delegated conversation is opened below the conversation its work started in.
_SNIPPET = r"""
    CROSS JOIN LATERAL (
        SELECT translate(message_search_text(shown.parts), E'\u0001\u0002', '') AS text,
               'StartSel=' || E'\u0001' || ', StopSel=' || E'\u0002'
                   || ', MaxFragments=1, MaxWords=24, MinWords=10' AS marks
        OFFSET 0
    ) AS said
    CROSS JOIN LATERAL (
        SELECT ts_headline('english', said.text, $1::tsquery, said.marks) AS text OFFSET 0
    ) AS english
    CROSS JOIN LATERAL (
        SELECT CASE WHEN strpos(english.text, E'\u0001') > 0 THEN english.text
                    ELSE ts_headline('simple', said.text, $1::tsquery, said.marks) END AS snippet
    ) AS headline
    LEFT JOIN LATERAL (
        SELECT home.bot_id AS root_bot_id
        FROM runs r
        JOIN runs root ON root.id = r.root_run_id
        JOIN threads home ON home.id = root.thread_id
        WHERE shown.origin = 'delegation' AND r.thread_id = shown.thread_id
        ORDER BY r.id DESC
        LIMIT 1
    ) AS root ON true
"""

# OFFSET 0 keeps the read-back to one lookup for each id. Joined freely, PostgreSQL may read every
# message of the space to find the thirty.
_INDEXED = f"""
SELECT found.rank, shown.message_id, shown.created_at, shown.thread_id, shown.bot_id,
       shown.bot_name, shown.thread_title, shown.project_id, shown.origin,
       shown.in_main_conversation, shown.from_bot, headline.snippet, root.root_bot_id
FROM sys.search_entry_ids($1::tsquery, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
     WITH ORDINALITY AS found(entry_id, kind, message_id, file_id, rank, created_at, place)
LEFT JOIN LATERAL (
    SELECT m.id AS message_id, m.created_at, m.parts, m.role = 'assistant' AS from_bot,
           t.id AS thread_id, t.title AS thread_title, t.project_id, t.origin,
           (t.is_main AND t.owner_user_id = sys.current_user_id()) AS in_main_conversation,
           b.id AS bot_id, CASE WHEN b.is_chat_host THEN coalesce(nullif(t.title,''),'New chat') ELSE b.name END AS bot_name
    FROM messages m
    JOIN threads t ON t.space_id = m.space_id AND t.id = m.thread_id
    JOIN bots b ON b.space_id = t.space_id AND b.id = t.bot_id
    WHERE m.id = found.message_id
    OFFSET 0
) AS shown ON true
{_SNIPPET}
ORDER BY found.place
"""  # noqa: S608 - only this module's own text goes in.

# Rank only the current window. Preserve an older cursor even if nothing matches.
_WINDOW = f"""
WITH ranked AS MATERIALIZED (
    SELECT pool.*, row_number() OVER (ORDER BY pool.created_at DESC, pool.id DESC) AS rn
    FROM (
        SELECT m.id, m.thread_id, m.role, m.created_at, m.parts,
               t.bot_id, CASE WHEN b.is_chat_host THEN coalesce(nullif(t.title,''),'New chat') ELSE b.name END AS bot_name, t.title AS thread_title, t.project_id, t.origin,
               (t.is_main AND t.owner_user_id = sys.current_user_id()) AS in_main_conversation
        FROM messages m
        JOIN threads t ON t.space_id = m.space_id AND t.id = m.thread_id
        JOIN bots b ON b.space_id = t.space_id AND b.id = t.bot_id
        WHERE m.position IS NOT NULL
          AND m.shelved_at IS NULL
          AND m.role IN ('user', 'assistant')
          AND t.archived_at IS NULL
          AND b.status <> 'removed'
          AND (NOT $2 OR t.owner_user_id = sys.current_user_id())
          AND ($3::uuid[] IS NULL OR t.bot_id = ANY ($3::uuid[]))
          AND ($4::uuid IS NULL OR t.project_id = $4::uuid)
          AND ($5::uuid IS NULL OR m.thread_id = $5::uuid)
          AND ($6::timestamptz IS NULL OR m.created_at >= $6::timestamptz)
          AND ($7::timestamptz IS NULL OR m.created_at <= $7::timestamptz)
          AND ($8::text IS NULL OR m.role = $8::text)
          AND (m.created_at, m.id) < ($9, $10)
        ORDER BY m.created_at DESC, m.id DESC
        LIMIT $11::bigint + 1
    ) AS pool
),
matched AS (
    SELECT c.id AS message_id, c.thread_id, c.bot_id, c.bot_name, c.thread_title, c.project_id,
           c.origin, c.in_main_conversation, c.role = 'assistant' AS from_bot, c.created_at,
           c.parts,
           row_number() OVER (
               ORDER BY ts_rank(doc.document, $1::tsquery) DESC, c.created_at DESC, c.id DESC
           ) AS place
    FROM ranked c
    CROSS JOIN LATERAL (
        SELECT message_search_document(message_search_text(c.parts)) AS document OFFSET 0
    ) AS doc
    WHERE c.rn <= $11::bigint
      AND doc.document @@ $1::tsquery
    ORDER BY place
    LIMIT {_PAGE}
),
edge AS (
    SELECT last.created_at AS edge_sent_at, last.id AS edge_id
    FROM ranked last
    WHERE last.rn = $11::bigint
      AND EXISTS (SELECT 1 FROM ranked next WHERE next.rn = $11::bigint + 1)
)
SELECT shown.message_id, shown.thread_id, shown.bot_id, shown.bot_name, shown.thread_title,
       shown.project_id, shown.origin, shown.in_main_conversation, shown.from_bot,
       shown.created_at, headline.snippet, root.root_bot_id,
       NULL::timestamptz AS edge_sent_at, NULL::uuid AS edge_id, shown.place::bigint AS place
FROM matched shown
{_SNIPPET}
UNION ALL
SELECT NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
       e.edge_sent_at, e.edge_id, 9223372036854775807
FROM edge e
ORDER BY place
"""  # noqa: S608 - only this module's own text goes in.
