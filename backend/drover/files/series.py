"""Join a bot's shared file to the series of the same name in the same conversation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

import asyncpg

if TYPE_CHECKING:
    from drover.files.service import StoredFile


@dataclass(frozen=True, slots=True)
class JoinedShare:
    """The file the conversation should show, and whether the new bytes matched the last version."""

    file: StoredFile
    unchanged: bool
    discarded_key: str | None


async def join_bot_share(
    db: asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    *,
    pending_id: UUID,
    thread_id: UUID,
    bot_id: UUID,
    message_id: UUID,
    caption: str | None,
    created_by_bot: bool = False,
) -> JoinedShare | None:
    """Attach a pending bot file, joining the series of the same name when there is one.

    Identical bytes add no row: the existing version is attached to the new message.
    A person's upload never calls this.
    """
    pending = await db.fetchrow(
        """SELECT * FROM files WHERE id=$1 AND thread_id=$2 AND message_id IS NULL
             AND created_by_bot_id=$3 AND created_by_user_id IS NULL FOR UPDATE""",
        pending_id,
        thread_id,
        bot_id,
    )
    if pending is None:
        return None
    # Same conversation, bot and name share one series, including two first shares racing.
    await db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
        f"{thread_id}:{bot_id}:{str(pending['name']).lower()}",
    )
    newest = await _newest_version(db, thread_id, bot_id, pending["name"], pending_id)
    if newest is not None and newest["sha256"] == pending["sha256"]:
        await db.execute("DELETE FROM files WHERE id=$1", pending_id)
        await db.execute(
            """UPDATE spaces SET stored_file_bytes=greatest(0, stored_file_bytes-$2)
               WHERE id=$1""",
            pending["space_id"],
            pending["size"],
        )
        kept = await db.fetchrow("SELECT * FROM files WHERE id=$1", newest["id"])
        if kept is None:
            return None
        from drover.files.service import StoredFile

        return JoinedShare(StoredFile.read(kept), True, pending["storage_key"])
    if newest is not None:
        await db.execute(
            """UPDATE files SET series_id=$2, version=$3, message_id=$4, reading_note=$5,
                   created_by_user_id=CASE WHEN $6 THEN NULL ELSE created_by_user_id END,
                   created_by_bot_id=CASE WHEN $6 THEN $7 ELSE created_by_bot_id END
               WHERE id=$1""",
            pending_id,
            newest["series_id"],
            newest["version"] + 1,
            message_id,
            caption,
            created_by_bot,
            bot_id,
        )
    else:
        await db.execute(
            """UPDATE files SET message_id=$2, reading_note=$3,
                   created_by_user_id=CASE WHEN $4 THEN NULL ELSE created_by_user_id END,
                   created_by_bot_id=CASE WHEN $4 THEN $5 ELSE created_by_bot_id END
               WHERE id=$1""",
            pending_id,
            message_id,
            caption,
            created_by_bot,
            bot_id,
        )
    kept = await db.fetchrow("SELECT * FROM files WHERE id=$1", pending_id)
    if kept is None:
        return None
    from drover.files.service import StoredFile

    return JoinedShare(StoredFile.read(kept), False, None)


async def _newest_version(
    db: asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    thread_id: UUID,
    bot_id: UUID,
    name: str,
    pending_id: UUID,
) -> asyncpg.Record | None:
    """The newest attached version of this name, locked so two shares cannot take one number."""
    while True:
        newest = await db.fetchrow(
            """SELECT id, series_id, version, sha256 FROM files
               WHERE thread_id=$1 AND created_by_bot_id=$2 AND lower(name)=lower($3)
                 AND message_id IS NOT NULL AND id<>$4
               ORDER BY version DESC, created_at DESC, id DESC
               LIMIT 1""",
            thread_id,
            bot_id,
            name,
            pending_id,
        )
        if newest is None:
            return None
        locked = await db.fetchrow(
            """SELECT id, series_id, version, sha256 FROM files WHERE id=$1 FOR UPDATE""",
            newest["id"],
        )
        if locked is None:
            continue
        again = await db.fetchrow(
            """SELECT id FROM files
               WHERE thread_id=$1 AND created_by_bot_id=$2 AND lower(name)=lower($3)
                 AND message_id IS NOT NULL AND id<>$4
               ORDER BY version DESC, created_at DESC, id DESC
               LIMIT 1""",
            thread_id,
            bot_id,
            name,
            pending_id,
        )
        if again is not None and again["id"] == locked["id"]:
            return locked
