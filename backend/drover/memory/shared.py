"""Notes the person and their own chats keep for all of their bots in a space."""

from __future__ import annotations

import json
from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.memory.contracts import MemoryNoteResponse, SharedMemoryResponse, SharedNote
from drover.memory.service import (
    _NOTE_LOCK_SEED,
    Access,
    DbConnection,
    MemoryPlans,
    MemoryProblem,
    _origin,
    _row_note,
    _text_length,
    flatten,
    validate_text,
)

FULL = "Your notes for every bot are full. Shorten or remove one first."


class SharedNotes:
    def __init__(self, pool: DatabasePool, max_note_characters: int, max_characters: int) -> None:
        self._pool = pool
        self._max_note_characters = max_note_characters
        self.max_characters = max_characters

    def _scope(self, access: Access) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(access.space_id, access.user_id))

    async def list_notes(self, access: Access) -> SharedMemoryResponse:
        async with self._scope(access).begin() as work:
            rows = await work.connection.fetch(
                """SELECT m.saves_chat_notes_without_asking,n.*,t.is_main open_is_main
                   FROM memberships m LEFT JOIN memories n ON n.audience_user_id=m.user_id
                     AND n.space_id=m.space_id AND n.bot_id IS NULL
                   LEFT JOIN threads t ON t.id=n.source_thread_id AND t.audience_user_id=m.user_id
                   WHERE m.user_id=$1 AND m.space_id=$2 ORDER BY n.updated_at DESC,n.id DESC""",
                access.user_id,
                access.space_id,
            )
            await work.commit()
        if not rows:
            raise MemoryProblem(404)
        notes = [
            SharedNote(**_row_note(row, _origin(row)).model_dump(), tainted=row["tainted"])
            for row in rows
            if row["id"]
        ]
        return SharedMemoryResponse(
            notes=notes,
            used=sum(_text_length(n.text) for n in notes),
            limit=self.max_characters,
            savesChatNotesWithoutAsking=rows[0]["saves_chat_notes_without_asking"],
        )

    async def set_preference(self, access: Access, always: bool) -> None:
        async with self._scope(access).begin() as work:
            await work.connection.execute(
                """UPDATE memberships SET saves_chat_notes_without_asking=$3
                    WHERE space_id=$1 AND user_id=$2""",
                access.space_id,
                access.user_id,
                always,
            )
            await work.commit()

    async def undo(self, access: Access, call: UUID) -> None:
        async with self._scope(access).begin() as work:
            db = work.connection
            row = await db.fetchrow(
                """SELECT c.chat_note FROM tool_calls c JOIN runs r ON r.id=c.run_id
                   WHERE c.id=$1 AND c.audience_user_id=$2 AND r.principal_user_id=$2
                     AND r.bot_id=r.space_id AND c.status='completed' FOR UPDATE OF c""",
                call,
                access.user_id,
            )
            if not row:
                raise MemoryProblem(404)
            receipt = json.loads(row["chat_note"] or "{}")
            if "id" not in receipt:
                raise MemoryProblem(409, "This note has changed since.")
            await self._lock(db, access)
            note = UUID(receipt["id"])
            current = await db.fetchrow(
                """SELECT updated_at,text FROM memories
                   WHERE id=$1 AND audience_user_id=$2 AND bot_id IS NULL FOR UPDATE""",
                note,
                access.user_id,
            )
            if (str(current["updated_at"]) if current else None) != receipt["changed"]:
                raise MemoryProblem(409, "This note has changed since.")
            before = receipt["before"]
            if before:
                validate_text(before["text"], self._max_note_characters)
                growth = _text_length(before["text"]) - (
                    _text_length(current["text"]) if current else 0
                )
                if (
                    growth > 0
                    and await self._used(db, access.user_id) + growth > self.max_characters
                ):
                    raise MemoryProblem(400, FULL)
                # A different source chat may have been deleted in the meantime.
                await db.execute(
                    """INSERT INTO memories(id,space_id,audience_user_id,text,written_by_user_id,
                       written_by_bot_id,tainted,source_thread_id,source_message_id,created_at,updated_at)
                       SELECT $1,$2,$3,$4,CASE WHEN $5::uuid IS NULL THEN $3::uuid END,
                              $5,$6,t.id,CASE WHEN t.id IS NOT NULL THEN $8::uuid END,$9,clock_timestamp()
                       FROM (SELECT 1) v LEFT JOIN threads t ON t.id=$7 AND t.audience_user_id=$3
                       ON CONFLICT (id) DO UPDATE SET text=excluded.text,
                        written_by_user_id=excluded.written_by_user_id,written_by_bot_id=excluded.written_by_bot_id,
                        tainted=excluded.tainted,source_thread_id=excluded.source_thread_id,
                        source_message_id=excluded.source_message_id,updated_at=excluded.updated_at
                       WHERE memories.bot_id IS NULL AND memories.audience_user_id=$3""",
                    note,
                    access.space_id,
                    access.user_id,
                    before["text"],
                    UUID(before["written_by_bot_id"]) if before["written_by_bot_id"] else None,
                    before["tainted"],
                    UUID(before["source_thread_id"]) if before["source_thread_id"] else None,
                    UUID(before["source_message_id"]) if before["source_message_id"] else None,
                    datetime.fromisoformat(before["created_at"]),
                )
            else:
                await db.execute("DELETE FROM memories WHERE id=$1", note)
            await db.execute(
                "UPDATE tool_calls SET chat_note=jsonb_build_object('undone',true) WHERE id=$1",
                call,
            )
            await work.commit()

    async def add_note(self, access: Access, text: str) -> MemoryNoteResponse:
        clean = flatten(text)
        validate_text(clean, self._max_note_characters)
        async with self._scope(access).begin() as work:
            await self._lock(work.connection, access)
            used = await self._used(work.connection, access.user_id)
            if used + _text_length(clean) > self.max_characters:
                raise MemoryProblem(400, FULL)
            row = await work.connection.fetchrow(
                """INSERT INTO memories(id,space_id,audience_user_id,text,written_by_user_id)
                    VALUES($1,$2,$3,$4,$3) RETURNING *""",
                uuid7(),
                access.space_id,
                access.user_id,
                clean,
            )
            await work.commit()
        return _row_note(cast("asyncpg.Record", row))

    async def change_note(
        self, access: Access, note_id: UUID, text: str, expected: datetime
    ) -> MemoryNoteResponse | None:
        clean = flatten(text)
        validate_text(clean, self._max_note_characters)
        async with self._scope(access).begin() as work:
            await self._lock(work.connection, access)
            before = await work.connection.fetchrow(
                "SELECT * FROM memories WHERE id=$1 AND bot_id IS NULL AND audience_user_id=$2",
                note_id,
                access.user_id,
            )
            if before is None:
                return None
            if before["updated_at"] != expected:
                raise MemoryProblem(409, "This note has changed since.")
            growth = _text_length(clean) - _text_length(before["text"])
            # A note that gets shorter is always taken, also over a limit that was lowered since.
            if growth > 0:
                used = await self._used(work.connection, access.user_id)
                if used + growth > self.max_characters:
                    raise MemoryProblem(400, FULL)
            row = await work.connection.fetchrow(
                """UPDATE memories SET text=$2,updated_at=clock_timestamp(),
                   written_by_user_id=audience_user_id,written_by_bot_id=NULL,
                   source_thread_id=NULL,source_message_id=NULL,tainted=false WHERE id=$1 RETURNING *""",
                note_id,
                clean,
            )
            await work.commit()
        return _row_note(cast("asyncpg.Record", row))

    async def remove_note(self, access: Access, note_id: UUID) -> bool:
        async with self._scope(access).begin() as work:
            await self._lock(work.connection, access)
            removed = await work.connection.fetchval(
                """DELETE FROM memories WHERE id=$1 AND bot_id IS NULL AND audience_user_id=$2
                    RETURNING true""",
                note_id,
                access.user_id,
            )
            await work.commit()
        return removed is True

    @staticmethod
    async def _lock(connection: DbConnection, access: Access) -> None:
        # The space stands where a bot's own notes name the bot.
        await MemoryPlans._lock(connection, access.space_id, access.user_id, _NOTE_LOCK_SEED)

    @staticmethod
    async def _used(connection: DbConnection, user_id: UUID) -> int:
        rows = await connection.fetch(
            "SELECT text FROM memories WHERE bot_id IS NULL AND audience_user_id=$1", user_id
        )
        return sum(_text_length(row["text"]) for row in rows)
