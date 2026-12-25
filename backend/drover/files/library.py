"""The files a person may reopen: one entry per series, newest version first."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal
from uuid import UUID

import asyncpg

from drover.http import Problem

if TYPE_CHECKING:
    from drover.files.service import StoredFile

PAGE_DEFAULT = 50
PAGE_MAX = 100
QUERY_MAX = 200


@dataclass(frozen=True, slots=True)
class LibraryQuery:
    bot: UUID | None = None
    source: Literal["bot", "person"] | None = None
    words: str | None = None
    after: str | None = None
    limit: int = PAGE_DEFAULT


@dataclass(frozen=True, slots=True)
class LibraryEntry:
    file: StoredFile
    version_count: int
    thread_id: UUID
    message_id: UUID
    in_main_conversation: bool
    bot_id: UUID
    bot_name: str
    from_bot: bool
    shared_at: datetime


@dataclass(frozen=True, slots=True)
class LibraryPage:
    entries: list[LibraryEntry]
    next: str | None


@dataclass(frozen=True, slots=True)
class FileVersion:
    file_id: UUID
    version: int
    size: int
    sha256: str
    shared_at: datetime
    message_id: UUID | None


def parse_limit(limit: int | None) -> int:
    if limit is None:
        return PAGE_DEFAULT
    if limit < 1 or limit > PAGE_MAX:
        raise Problem(400, "A file page holds 1 to 100 entries.")
    return limit


def parse_words(words: str | None) -> str | None:
    if words is None:
        return None
    text = words.strip()
    if not text:
        return None
    if len(text) > QUERY_MAX:
        raise Problem(400, "Keep the file search under 200 characters.")
    return text


def parse_source(source: str | None) -> Literal["bot", "person"] | None:
    if source is None or source == "":
        return None
    if source == "bot":
        return "bot"
    if source == "person":
        return "person"
    raise Problem(400, "Source is bot, person, or left out for both.")


def encode_cursor(created_at: datetime, file_id: UUID) -> str:
    raw = f"{created_at.isoformat()}|{file_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(after: str | None) -> tuple[datetime, UUID] | None:
    if after is None or after == "":
        return None
    pad = "=" * (-len(after) % 4)
    try:
        raw = base64.urlsafe_b64decode(after + pad).decode()
        stamp, file_id = raw.split("|", 1)
        created = datetime.fromisoformat(stamp)
        identifier = UUID(file_id)
    except (ValueError, UnicodeDecodeError) as error:
        raise Problem(400, "That file page cursor is not valid.") from error
    if created.tzinfo is None:
        raise Problem(400, "That file page cursor is not valid.")
    return created, identifier


def like_literal(words: str) -> str:
    return words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_NEWEST = """
WITH visible AS (
    SELECT f.*, t.is_main, t.bot_id AS thread_bot_id, CASE WHEN b.is_chat_host THEN coalesce(nullif(t.title,''),'New chat') ELSE b.name END AS bot_name,
           count(*) OVER (PARTITION BY f.series_id) AS version_count,
           row_number() OVER (PARTITION BY f.series_id ORDER BY f.version DESC, f.created_at DESC, f.id DESC) AS place
      FROM files f
      JOIN threads t ON t.space_id=f.space_id AND t.id=f.thread_id
      JOIN bots b ON b.space_id=t.space_id AND b.id=t.bot_id
     WHERE f.message_id IS NOT NULL AND f.thread_id IS NOT NULL
       AND ($1::uuid IS NULL OR t.bot_id=$1)
       AND ($2::text IS NULL
            OR ($2='bot' AND f.created_by_bot_id IS NOT NULL)
            OR ($2='person' AND f.created_by_user_id IS NOT NULL))
       AND ($3::text IS NULL OR f.name ILIKE '%' || $3 || '%' ESCAPE '\\')
)
SELECT * FROM visible
 WHERE place=1
   AND ($4::timestamptz IS NULL OR (created_at, id) < ($4, $5))
 ORDER BY created_at DESC, id DESC
 LIMIT $6
"""


async def list_library(
    db: asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    query: LibraryQuery,
) -> LibraryPage:
    cursor = decode_cursor(query.after)
    words = like_literal(query.words) if query.words else None
    rows = await db.fetch(
        _NEWEST,
        query.bot,
        query.source,
        words,
        cursor[0] if cursor else None,
        cursor[1] if cursor else None,
        query.limit + 1,
    )
    page = rows[: query.limit]
    entries = [_entry(row) for row in page]
    nxt = None
    if len(rows) > query.limit:
        last = page[-1]
        nxt = encode_cursor(last["created_at"], last["id"])
    return LibraryPage(entries, nxt)


async def list_bot_files(
    db: asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    bot_id: UUID,
    query: LibraryQuery,
) -> LibraryPage | None:
    if not await db.fetchval("SELECT true FROM bots WHERE NOT is_chat_host AND id=$1", bot_id):
        return None
    return await list_library(
        db,
        LibraryQuery(
            bot=bot_id,
            source=query.source,
            words=query.words,
            after=query.after,
            limit=query.limit,
        ),
    )


async def list_versions(
    db: asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    file_id: UUID,
) -> list[FileVersion] | None:
    row = await db.fetchrow(
        "SELECT series_id FROM files WHERE id=$1 AND message_id IS NOT NULL AND thread_id IS NOT NULL",
        file_id,
    )
    if row is None:
        return None
    versions = await db.fetch(
        """SELECT id, version, size, sha256, created_at, message_id
             FROM files WHERE series_id=$1 AND message_id IS NOT NULL
             ORDER BY version DESC, created_at DESC, id DESC""",
        row["series_id"],
    )
    return [
        FileVersion(
            file_id=item["id"],
            version=item["version"],
            size=item["size"],
            sha256=item["sha256"],
            shared_at=item["created_at"],
            message_id=item["message_id"],
        )
        for item in versions
    ]


def _entry(row: asyncpg.Record) -> LibraryEntry:
    from drover.files.service import StoredFile

    return LibraryEntry(
        file=StoredFile.read(row),
        version_count=int(row["version_count"]),
        thread_id=row["thread_id"],
        message_id=row["message_id"],
        in_main_conversation=bool(row["is_main"]),
        bot_id=row["thread_bot_id"],
        bot_name=row["bot_name"],
        from_bot=row["created_by_bot_id"] is not None,
        shared_at=row["created_at"],
    )
