"""The notes a person writes once for every bot of theirs in a space.

They are rows of ``memories`` that belong to no bot. Only the person writes them: a bot's memory
tools read and change the rows of that bot, so no tool call can reach one.
"""

from __future__ import annotations

from datetime import datetime
from typing import cast
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.memory.contracts import MemoryNoteResponse
from drover.memory.service import (
    _NOTE_LOCK_SEED,
    Access,
    DbConnection,
    MemoryPlans,
    MemoryProblem,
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

    async def list_notes(self, access: Access) -> tuple[int, list[MemoryNoteResponse]]:
        """How many characters the notes hold, and the notes, newest change first."""
        async with self._scope(access).begin() as work:
            rows = await work.connection.fetch(
                """SELECT * FROM memories WHERE bot_id IS NULL AND audience_user_id=$1
                    ORDER BY updated_at DESC,id DESC""",
                access.user_id,
            )
            await work.commit()
        return sum(_text_length(row["text"]) for row in rows), [_row_note(row) for row in rows]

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
                "UPDATE memories SET text=$2,updated_at=now() WHERE id=$1 RETURNING *",
                note_id,
                clean,
            )
            await work.commit()
        return _row_note(cast("asyncpg.Record", row))

    async def remove_note(self, access: Access, note_id: UUID) -> bool:
        async with self._scope(access).begin() as work:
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
