"""Notes brought in from pasted text: split by rule, shown to the person, and kept only when chosen.

The text is untrusted. No model reads it, nothing is stored until the person picks it, and no part
of it is logged or audited.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from drover.audit import record
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.memory.contracts import (
    ImportCandidate,
    ImportProposalResponse,
    MemoryNoteResponse,
    RefusedImport,
)
from drover.memory.service import (
    _NOTE_LOCK_SEED,
    Access,
    DbConnection,
    MemoryPlans,
    MemoryProblem,
    _memory_limits,
    _row_note,
    _text_length,
    flatten,
    validate_text,
    validate_total,
)
from drover.memory.shared import FULL
from drover.policy import UNLIMITED, Policy

_ITEM = re.compile(r"(?:[-*+•]|\d{1,9}[.)])\s")
_HEADING = re.compile(r"#{1,6}\s")


def split(text: str, limit: int) -> list[str]:
    """One candidate for each bullet, numbered item or line that says something, in order, each
    once. A bullet stays whole however long it is; a paragraph on one line is cut to notes."""
    found: list[str] = []
    for indented in text.splitlines():
        line = indented.lstrip()
        item = _ITEM.match(line)
        mark = item or _HEADING.match(line)
        clean = flatten(line[mark.end() :] if mark else line)
        if any(character.isalnum() for character in clean):
            found += [clean] if item else _cut(clean, limit)
    return list(dict.fromkeys(found))


def _cut(paragraph: str, limit: int) -> list[str]:
    """The paragraph in pieces of at most ``limit``, each ending with a word where it can."""
    pieces: list[str] = []
    start = 0
    while start < len(paragraph):
        stop = _reach(paragraph, start, limit)
        if paragraph[stop : stop + 1] not in {"", " "}:
            word = paragraph.rfind(" ", start, stop)
            stop = word if word > start else stop
        pieces.append(paragraph[start:stop])
        start = stop + 1 if paragraph[stop : stop + 1] == " " else stop
    return pieces


def _reach(text: str, start: int, limit: int) -> int:
    """Where at most ``limit`` UTF-16 units from ``start`` end, one character on at the least."""
    room = limit
    at = start
    while at < len(text):
        room -= 2 if ord(text[at]) > 0xFFFF else 1
        if room < 0:
            return max(start + 1, at)
        at += 1
    return at


@dataclass(frozen=True, slots=True)
class _Target:
    """The notes an import goes to: one bot's, or with no bot the ones every bot is given."""

    bot: UUID | None
    note_limit: int
    total_limit: int
    refusal: str | None = None

    def check(self, text: str, used: int) -> None:
        if self.refusal is not None:
            raise MemoryProblem(400, self.refusal)
        validate_text(text, self.note_limit)
        adding = _text_length(text)
        if self.bot is not None:
            validate_total(used, adding, self.total_limit)
        elif used + adding > self.total_limit:
            raise MemoryProblem(400, FULL)


class MemoryImport:
    def __init__(self, pool: DatabasePool, policy: Policy) -> None:
        self._pool = pool
        self._max_note = policy.limit("MaxMemoryNoteCharacters")
        self._max_notes = policy.limit("MaxMemoryCharactersPerPerson")
        self._max_shared = policy.limit("MaxSharedMemoryCharactersPerPerson")

    def _scope(self, access: Access) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(access.space_id, access.user_id))

    async def _target(self, connection: DbConnection, bot_id: UUID | None) -> _Target | None:
        if bot_id is None:
            return _Target(None, self._max_note, self._max_shared)
        bot = await MemoryPlans._bot(connection, bot_id)
        if bot is None:
            return None
        note, notes, enabled = _memory_limits(
            bot["memory_settings"], self._max_note, self._max_notes
        )
        off = None if enabled else f"Memory is off for {bot['name']}, so it keeps no notes."
        return _Target(bot_id, note, notes, off)

    async def propose(
        self, access: Access, bot_id: UUID | None, text: str
    ) -> ImportProposalResponse | None:
        """What could be kept from the text, leaving out what the bot is already given."""
        async with self._scope(access).begin() as work:
            target = await self._target(work.connection, bot_id)
            if target is None:
                return None
            saved = await work.connection.fetch(
                """SELECT text FROM memories
                    WHERE audience_user_id=$1 AND (bot_id IS NULL OR bot_id=$2)""",
                access.user_id,
                bot_id,
            )
            await work.commit()
        known = {row["text"] for row in saved}
        return ImportProposalResponse(
            candidates=[
                ImportCandidate(text=note, fits=_text_length(note) <= target.note_limit)
                for note in split(text, target.note_limit)
                if note not in known
            ],
            maxNoteCharacters=None if target.note_limit == UNLIMITED else target.note_limit,
        )

    async def save(
        self, access: Access, bot_id: UUID | None, texts: Sequence[str]
    ) -> tuple[list[MemoryNoteResponse], list[RefusedImport]] | None:
        """Keep the texts the person chose, each held to the same limits as a note they typed."""
        async with self._scope(access).begin() as work:
            db = work.connection
            target = await self._target(db, bot_id)
            if target is None:
                return None
            await MemoryPlans._lock(db, bot_id or access.space_id, access.user_id, _NOTE_LOCK_SEED)
            used = sum(
                _text_length(row["text"])
                for row in await db.fetch(
                    """SELECT text FROM memories
                        WHERE audience_user_id=$1 AND bot_id IS NOT DISTINCT FROM $2::uuid""",
                    access.user_id,
                    bot_id,
                )
            )
            kept: list[str] = []
            refused: list[RefusedImport] = []
            for text in texts:
                clean = flatten(text)
                try:
                    target.check(clean, used)
                except MemoryProblem as error:
                    refused.append(RefusedImport(text=text, reason=error.title))
                else:
                    kept.append(clean)
                    used += _text_length(clean)
            if not kept:
                return [], refused
            # A microsecond apart, so they are listed and given in the order they were chosen.
            rows = await db.fetch(
                """INSERT INTO memories(id,space_id,audience_user_id,bot_id,text,
                       written_by_user_id,created_at,updated_at)
                    SELECT n.id,$1,$2,$3,n.text,$2,at.moment,at.moment
                      FROM unnest($4::uuid[],$5::text[]) WITH ORDINALITY n(id,text,place),
                      LATERAL (SELECT now()+n.place*interval '1 microsecond' AS moment) at
                    RETURNING *""",
                access.space_id,
                access.user_id,
                bot_id,
                [uuid7() for _ in kept],
                kept,
            )
            await record(
                db,
                access.space_id,
                access.user_id,
                "memory.imported",
                "space" if bot_id is None else "bot",
                bot_id or access.space_id,
                about={"saved": len(kept), "refused": len(refused)},
            )
            await work.commit()
        rows.sort(key=lambda row: row["created_at"])
        return [_row_note(row) for row in rows], refused
