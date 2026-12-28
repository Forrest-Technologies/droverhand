from __future__ import annotations

import copy
import json
import unicodedata
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Literal, cast
from uuid import UUID

import asyncpg

from drover.awareness import items
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.memory.contracts import (
    BotMemoryNote,
    BotMemoryResponse,
    MemoryNoteOrigin,
    MemoryNoteResponse,
    PlanEntryBody,
)
from drover.memory.given import Note, given

_NOTE_LOCK_SEED = 0x44524F5645520005
_MAX_NOTE_CHARACTERS = 1000
_MAX_NOTES_CHARACTERS = 20_000

type PlanList = Literal["goals", "upcoming", "loops", "ideas"]
type DbConnection = (
    asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record]
)


class MemoryProblem(Exception):
    def __init__(self, status: int, title: str = "") -> None:
        super().__init__(title)
        self.status = status
        self.title = title


@dataclass(frozen=True, slots=True)
class Access:
    space_id: UUID
    user_id: UUID


@dataclass(frozen=True, slots=True)
class RemovedNote:
    id: UUID
    space_id: UUID
    audience_user_id: UUID
    bot_id: UUID
    text: str
    written_by_bot_id: UUID | None
    written_by_user_id: UUID | None
    source_thread_id: UUID | None
    source_message_id: UUID | None
    tainted: bool
    created_at: datetime
    updated_at: datetime


def flatten(text: str) -> str:
    if text.isprintable():
        # Nearly every note: its only white space is spaces, and it has no control characters.
        return " ".join(text.split())
    flat: list[str] = []
    space = False
    for character in text:
        if character.isspace() or unicodedata.category(character) in {"Cc", "Cf"}:
            space = bool(flat)
            continue
        if space:
            flat.append(" ")
            space = False
        flat.append(character)
    return "".join(flat)


def quoted(text: str) -> str:
    """Text on one line, in quotes, with any quote or backslash in it escaped, so nothing in it can
    pass for the end of the quote, another line, or what a person said."""
    return '"' + flatten(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _text_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def validate_text(text: str, limit: int) -> None:
    """Refuse a note, already on one line, that says nothing or is longer than one may be."""
    if not text:
        raise MemoryProblem(400, "Write the note first.")
    length = _text_length(text)
    if length > limit:
        raise MemoryProblem(
            400,
            f"A note may hold at most {limit} characters, and this one has {length}. "
            "Keep one fact to a note, in fewer words.",
        )


def validate_total(used: int, adding: int, limit: int) -> None:
    if used + adding > limit:
        raise MemoryProblem(
            400,
            f"The notes hold {used} of the {limit} characters they may hold, and this note "
            f"needs {adding}. Shorten or remove a note first.",
        )


def _json_object(raw: str) -> dict[str, object]:
    value = json.loads(raw)
    return value if isinstance(value, dict) else {}


def _memory_limits(
    settings_raw: str, max_note_characters: int, max_notes_characters: int
) -> tuple[int, int, bool]:
    settings = _json_object(settings_raw)
    note = settings.get("max_note_characters")
    notes = settings.get("max_notes_characters")
    return (
        min(note, max_note_characters)
        if isinstance(note, int) and note > 0
        else max_note_characters,
        min(notes, max_notes_characters)
        if isinstance(notes, int) and notes > 0
        else max_notes_characters,
        settings.get("enabled") is True,
    )


def _row_note(row: asyncpg.Record, origin: MemoryNoteOrigin | None = None) -> MemoryNoteResponse:
    return MemoryNoteResponse(
        id=row["id"],
        text=row["text"],
        writtenBy="person" if row["written_by_bot_id"] is None else "bot",
        changedAt=row["updated_at"],
        origin=origin,
    )


def _origin(row: asyncpg.Record) -> MemoryNoteOrigin | None:
    if row["open_is_main"] is None:
        return None
    return MemoryNoteOrigin(
        threadId=row["source_thread_id"],
        messageId=row["source_message_id"],
        isMain=row["open_is_main"],
    )


def _removed(row: asyncpg.Record) -> RemovedNote:
    return RemovedNote(
        id=row["id"],
        space_id=row["space_id"],
        audience_user_id=row["audience_user_id"],
        bot_id=row["bot_id"],
        text=row["text"],
        written_by_bot_id=row["written_by_bot_id"],
        written_by_user_id=row["written_by_user_id"],
        source_thread_id=row["source_thread_id"],
        source_message_id=row["source_message_id"],
        tainted=row["tainted"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class MemoryPlans:
    def __init__(
        self,
        pool: DatabasePool,
        max_note_characters: int = _MAX_NOTE_CHARACTERS,
        max_notes_characters: int = _MAX_NOTES_CHARACTERS,
    ) -> None:
        self._pool = pool
        self._max_note_characters = max_note_characters
        self._max_notes_characters = max_notes_characters

    def _limits(self, settings_raw: str) -> tuple[int, int, bool]:
        return _memory_limits(settings_raw, self._max_note_characters, self._max_notes_characters)

    def _scope(self, access: Access) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(access.space_id, access.user_id))

    async def list_memory(self, access: Access, bot_id: UUID) -> BotMemoryResponse | None:
        async with self._scope(access).begin() as work:
            bot = await work.connection.fetchrow(
                """SELECT memory_settings::text,EXISTS(SELECT FROM person_initiative i
                     WHERE i.audience_user_id=$2 AND b.id=ANY(i.private_bot_ids)) AS kept_private
                   FROM bots b WHERE b.id=$1 AND NOT b.is_chat_host""",
                bot_id,
                access.user_id,
            )
            if bot is None:
                return None
            # Newest change first, with the conversation a note came from while it is still open.
            rows = await work.connection.fetch(
                """
                SELECT n.*,t.is_main AS open_is_main FROM memories n
                LEFT JOIN threads t ON t.id=n.source_thread_id AND t.audience_user_id=$2
                    AND t.archived_at IS NULL AND n.source_message_id IS NOT NULL
                WHERE n.bot_id=$1 AND n.audience_user_id=$2
                ORDER BY n.updated_at DESC,n.id DESC
                """,
                bot_id,
                access.user_id,
            )
            _, total, enabled = self._limits(bot["memory_settings"])
            await work.commit()
            private = bot["kept_private"]
        used = sum(_text_length(cast(str, row["text"])) for row in rows)
        notes = (Note(row["id"], row["text"], row["updated_at"].timestamp()) for row in rows)
        fits = given(notes, total) if enabled else frozenset()
        return BotMemoryResponse(
            enabled=enabled,
            nearlyFull=used * 10 >= total * 9,
            givenCharacters=sum(_text_length(row["text"]) for row in rows if row["id"] in fits),
            allowanceCharacters=total,
            notes=[
                BotMemoryNote(**dict(_row_note(row, _origin(row))), given=row["id"] in fits)
                for row in rows
            ],
            keptPrivate=private,
        )

    async def keep_private(
        self, access: Access, bot_id: UUID, private: bool, remove_shared: bool
    ) -> bool | None:
        """Keeps this bot's conversations from the person's other bots, or shares them again."""
        async with self._scope(access).begin() as work:
            db = work.connection
            if (
                await db.fetchval("SELECT id FROM bots WHERE id=$1 AND NOT is_chat_host", bot_id)
                is None
            ):
                return None
            now = datetime.now(UTC)
            row = await db.fetchrow(
                """INSERT INTO person_initiative AS i (space_id,audience_user_id,next_check_at,
                     private_bot_ids) VALUES($1,$2,$5,CASE WHEN $4 THEN ARRAY[$3::uuid] ELSE '{}' END)
                   ON CONFLICT(space_id,audience_user_id) DO UPDATE SET private_bot_ids=
                     array_remove(i.private_bot_ids,$3)||excluded.private_bot_ids
                   RETURNING lead_bot_id=$3 AS leads""",
                access.space_id,
                access.user_id,
                bot_id,
                private,
                now,
            )
            if private and row is not None and row["leads"]:
                raise MemoryProblem(409, "This is your lead bot. Make another bot your lead first.")
            if private and remove_shared:
                await items.forget_bot(db, access.space_id, access.user_id, bot_id, now)
            await work.commit()
        return True

    async def add_note(self, access: Access, bot_id: UUID, text: str) -> MemoryNoteResponse | None:
        clean = flatten(text)
        async with self._scope(access).begin() as work:
            bot = await self._bot(work.connection, bot_id)
            if bot is None:
                return None
            note_limit, total_limit, enabled = self._limits(bot["memory_settings"])
            self._validate_note(clean, note_limit, cast(str, bot["name"]), enabled)
            await self._lock(work.connection, bot_id, access.user_id, _NOTE_LOCK_SEED)
            used = await self._used(work.connection, bot_id, access.user_id)
            validate_total(used, _text_length(clean), total_limit)
            row = await work.connection.fetchrow(
                """
                INSERT INTO memories
                    (id,space_id,audience_user_id,bot_id,text,written_by_user_id)
                VALUES ($1,$2,$3,$4,$5,$3)
                RETURNING *
                """,
                uuid7(),
                access.space_id,
                access.user_id,
                bot_id,
                clean,
            )
            if row is None:
                raise RuntimeError("A created note was not returned.")
            await work.commit()
        return _row_note(row)

    async def change_note(
        self, access: Access, bot_id: UUID, note_id: UUID, text: str
    ) -> MemoryNoteResponse | None:
        clean = flatten(text)
        async with self._scope(access).begin() as work:
            bot = await self._bot(work.connection, bot_id)
            if bot is None:
                return None
            note_limit, total_limit, enabled = self._limits(bot["memory_settings"])
            self._validate_note(clean, note_limit, cast(str, bot["name"]), enabled)
            await self._lock(work.connection, bot_id, access.user_id, _NOTE_LOCK_SEED)
            before = await self._note(work.connection, bot_id, access.user_id, note_id)
            if before is None:
                return None
            old_length = _text_length(cast(str, before["text"]))
            # A note that gets shorter is always taken, also while the notes are over a lowered limit.
            if _text_length(clean) > old_length:
                used = await self._used(work.connection, bot_id, access.user_id)
                validate_total(used - old_length, _text_length(clean), total_limit)
            if before["tainted"]:
                row = await work.connection.fetchrow(
                    "UPDATE memories SET text=$1,updated_at=now() WHERE id=$2 RETURNING *",
                    clean,
                    note_id,
                )
            else:
                row = await work.connection.fetchrow(
                    """
                    UPDATE memories SET text=$1,updated_at=now(),written_by_user_id=$2,
                        written_by_bot_id=NULL,source_thread_id=NULL,source_message_id=NULL
                    WHERE id=$3 RETURNING *
                    """,
                    clean,
                    access.user_id,
                    note_id,
                )
            if row is None:
                raise RuntimeError("A changed note was not returned.")
            await work.commit()
        return _row_note(row)

    async def remove_note(
        self,
        access: Access,
        bot_id: UUID,
        note_id: UUID,
        expected_text: str | None = None,
    ) -> RemovedNote | None:
        async with self._scope(access).begin() as work:
            await self._lock(work.connection, bot_id, access.user_id, _NOTE_LOCK_SEED)
            row = await self._note(work.connection, bot_id, access.user_id, note_id)
            if row is None:
                return None
            if expected_text is not None and row["text"] != flatten(expected_text):
                raise MemoryProblem(409, "This note has changed since.")
            await work.connection.execute("DELETE FROM memories WHERE id=$1", note_id)
            await work.commit()
        return _removed(row)

    async def restore_note(
        self, access: Access, bot_id: UUID, removed: RemovedNote
    ) -> MemoryNoteResponse | None:
        if (
            removed.space_id != access.space_id
            or removed.audience_user_id != access.user_id
            or removed.bot_id != bot_id
        ):
            return None
        async with self._scope(access).begin() as work:
            bot = await self._bot(work.connection, bot_id)
            if bot is None:
                return None
            await self._lock(work.connection, bot_id, access.user_id, _NOTE_LOCK_SEED)
            existing = await self._note(work.connection, bot_id, access.user_id, removed.id)
            if existing is not None:
                await work.commit()
                return _row_note(existing)
            note_limit, total_limit, _ = self._limits(bot["memory_settings"])
            removed_length = _text_length(removed.text)
            if removed_length > note_limit:
                raise MemoryProblem(
                    400,
                    f"A note may now hold at most {note_limit} characters, and this one has "
                    f"{removed_length}, so it cannot be put back.",
                )
            used = await self._used(work.connection, bot_id, access.user_id)
            validate_total(used, removed_length, total_limit)
            row = await work.connection.fetchrow(
                """
                INSERT INTO memories
                    (id,space_id,audience_user_id,bot_id,text,written_by_bot_id,
                     written_by_user_id,source_thread_id,source_message_id,tainted,
                     created_at,updated_at)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)
                RETURNING *
                """,
                removed.id,
                removed.space_id,
                removed.audience_user_id,
                removed.bot_id,
                removed.text,
                removed.written_by_bot_id,
                removed.written_by_user_id,
                removed.source_thread_id,
                removed.source_message_id,
                removed.tainted,
                removed.created_at,
                removed.updated_at,
            )
            if row is None:
                raise RuntimeError("A restored note was not returned.")
            await work.commit()
        return _row_note(row)

    async def list_plan(self, access: Access, bot_id: UUID | None) -> list[PlanEntryBody] | None:
        async with self._scope(access).begin() as work:
            if await self._plan_limits(work.connection, access, bot_id) is None:
                return None
            content, _ = await items.read_plan(work.connection, access.user_id)
            await work.commit()
        return self._plan_entries(content or {})

    async def add_plan(
        self,
        access: Access,
        bot_id: UUID | None,
        list_name: PlanList,
        text: str,
        due: datetime | None,
    ) -> PlanEntryBody | None:
        clean = flatten(text)
        async with self._scope(access).begin() as work:
            limits = await self._plan_limits(work.connection, access, bot_id)
            if limits is None:
                return None
            note_limit, total_limit = limits
            self._validate_plan_text(clean, note_limit)
            self._validate_due(due)
            await items.lock_plan(work.connection, access.user_id)
            before, _ = await items.read_plan(work.connection, access.user_id)
            content = copy.deepcopy(before or {})
            self._validate_plan_total(self._plan_used(content), _text_length(clean), total_limit)
            entry = PlanEntryBody(
                id=uuid7(),
                list=list_name,
                text=clean,
                due=due,
                source="person",
                sourceRef=None,
                updatedAt=datetime.now(UTC),
            )
            cast(list[object], content.setdefault(list_name, [])).append(self._stored_entry(entry))
            await items.save_plan(
                work.connection, access.space_id, access.user_id, before, content, entry.updatedAt
            )
            await work.commit()
        return entry

    async def change_plan(
        self,
        access: Access,
        bot_id: UUID | None,
        entry_id: UUID,
        list_name: PlanList,
        text: str,
        due: datetime | None,
        clear_due: bool,
    ) -> PlanEntryBody | None:
        clean = flatten(text)
        async with self._scope(access).begin() as work:
            limits = await self._plan_limits(work.connection, access, bot_id)
            if limits is None:
                return None
            note_limit, total_limit = limits
            self._validate_plan_text(clean, note_limit)
            self._validate_due(due)
            await items.lock_plan(work.connection, access.user_id)
            before, _ = await items.read_plan(work.connection, access.user_id)
            if before is None:
                return None
            content = copy.deepcopy(before)
            found = self._find_entry(content, entry_id)
            if found is None:
                return None
            old_list, index, old = found
            old_text = old.get("text")
            old_length = _text_length(old_text) if isinstance(old_text, str) else 0
            if _text_length(clean) > old_length:
                self._validate_plan_total(
                    self._plan_used(content) - old_length, _text_length(clean), total_limit
                )
            old_due = self._read_due(old.get("due"))
            tainted = old.get("tainted") is True
            entry = PlanEntryBody(
                id=entry_id,
                list=list_name,
                text=clean,
                due=None if clear_due else due if due is not None else old_due,
                source=str(old.get("source", "person")) if tainted else "person",
                sourceRef=str(old["source_ref"]) if tainted and old.get("source_ref") else None,
                updatedAt=datetime.now(UTC),
            )
            cast(list[object], content[old_list]).pop(index)
            stored = self._stored_entry(entry)
            stored["tainted"] = tainted
            if tainted and old.get("bot_id"):
                stored["bot_id"] = old["bot_id"]
            known = cast("list[dict[str, object]]", old.get("evidence") or [])
            stored["evidence"] = (
                known
                if tainted
                else [{"source": "person", "ref": None}]
                + [shown for shown in known if shown.get("source") != "person"]
            )
            stored["owed_by"] = old.get("owed_by") if list_name == "loops" else None
            cast(list[object], content.setdefault(list_name, [])).append(stored)
            await items.save_plan(
                work.connection,
                access.space_id,
                access.user_id,
                before,
                content,
                entry.updatedAt,
                closed="dismissed",
            )
            await work.commit()
        return entry

    async def remove_plan(
        self,
        access: Access,
        bot_id: UUID | None,
        entry_id: UUID,
        *,
        closed: items.Closed = "dismissed",
    ) -> bool | None:
        async with self._scope(access).begin() as work:
            if await self._plan_limits(work.connection, access, bot_id) is None:
                return None
            await items.lock_plan(work.connection, access.user_id)
            before, _ = await items.read_plan(work.connection, access.user_id)
            if before is None:
                return None
            content = copy.deepcopy(before)
            found = self._find_entry(content, entry_id)
            if found is None:
                return None
            list_name, index, _ = found
            if closed == "done" and list_name not in ("loops", "upcoming"):
                return None
            cast(list[object], content[list_name]).pop(index)
            await items.save_plan(
                work.connection,
                access.space_id,
                access.user_id,
                before,
                content,
                datetime.now(UTC),
                closed=closed,
            )
            await work.commit()
        return True

    async def _plan_limits(
        self, connection: DbConnection, access: Access, bot_id: UUID | None
    ) -> tuple[int, int] | None:
        """The most an entry and the plan may hold: as this bot's notes, or without one as the lead's.
        None for a bot that is not there."""
        settings = await connection.fetchval(
            """SELECT memory_settings::text FROM bots WHERE NOT is_chat_host AND id=coalesce($1,
               (SELECT lead_bot_id FROM person_initiative WHERE audience_user_id=$2))""",
            bot_id,
            access.user_id,
        )
        if settings is None and bot_id is not None:
            return None
        note_limit, total_limit, _ = self._limits(settings or "{}")
        return note_limit, total_limit

    @staticmethod
    async def _bot(connection: DbConnection, bot_id: UUID) -> asyncpg.Record | None:
        return await connection.fetchrow(
            "SELECT id,name,memory_settings::text FROM bots WHERE id=$1 AND NOT is_chat_host",
            bot_id,
        )

    @staticmethod
    async def _lock(connection: DbConnection, bot_id: UUID, user_id: UUID, seed: int) -> None:
        await connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1::uuid::text || $2::uuid::text,$3))",
            bot_id,
            user_id,
            seed,
        )

    @staticmethod
    async def _notes(connection: DbConnection, bot_id: UUID, user_id: UUID) -> list[asyncpg.Record]:
        return await connection.fetch(
            """
            SELECT * FROM memories WHERE bot_id=$1 AND audience_user_id=$2
            ORDER BY created_at,id
            """,
            bot_id,
            user_id,
        )

    @staticmethod
    async def _note(
        connection: DbConnection, bot_id: UUID, user_id: UUID, note_id: UUID
    ) -> asyncpg.Record | None:
        return await connection.fetchrow(
            "SELECT * FROM memories WHERE id=$1 AND bot_id=$2 AND audience_user_id=$3",
            note_id,
            bot_id,
            user_id,
        )

    @staticmethod
    async def _used(connection: DbConnection, bot_id: UUID, user_id: UUID) -> int:
        rows = await connection.fetch(
            "SELECT text FROM memories WHERE bot_id=$1 AND audience_user_id=$2",
            bot_id,
            user_id,
        )
        return sum(_text_length(cast(str, row["text"])) for row in rows)

    @staticmethod
    def _validate_note(text: str, limit: int, bot_name: str, enabled: bool) -> None:
        if not enabled:
            raise MemoryProblem(400, f"Memory is off for {bot_name}, so it keeps no notes.")
        validate_text(text, limit)

    @staticmethod
    def _validate_plan_text(text: str, limit: int) -> None:
        if not text:
            raise MemoryProblem(400, "Write the plan entry first.")
        length = _text_length(text)
        if length > limit:
            raise MemoryProblem(
                400,
                f"A plan entry may hold at most {limit} characters, and this one has "
                f"{length}. Keep one idea to an entry.",
            )

    @staticmethod
    def _validate_due(due: datetime | None) -> None:
        if due is not None and not items.can_be_due(due):
            raise MemoryProblem(400, "Choose a due date from 1970 to 9998, or leave it empty.")

    @staticmethod
    def _validate_plan_total(used: int, adding: int, limit: int) -> None:
        if used + adding > limit:
            raise MemoryProblem(
                400,
                f"The game plan holds {used} of the {limit} characters it may hold, and this "
                f"entry needs {adding}. Shorten or remove an entry first.",
            )

    @staticmethod
    def _stored_entry(entry: PlanEntryBody) -> dict[str, object]:
        return {
            "id": str(entry.id),
            "text": entry.text,
            "due": entry.due.isoformat() if entry.due else None,
            "source": entry.source,
            "source_ref": entry.sourceRef,
            "tainted": False,
            "updated_at": entry.updatedAt.isoformat(),
        }

    @staticmethod
    def _read_due(value: object) -> datetime | None:
        if not isinstance(value, str):
            return None
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None

    @classmethod
    def _plan_entries(cls, content: dict[str, object]) -> list[PlanEntryBody]:
        entries: list[PlanEntryBody] = []
        for list_name in ("goals", "upcoming", "loops", "ideas"):
            values = content.get(list_name)
            if not isinstance(values, list):
                continue
            for raw in values:
                if not isinstance(raw, dict):
                    continue
                try:
                    updated_at = cls._read_due(raw.get("updated_at"))
                    if updated_at is None:
                        continue
                    entries.append(
                        PlanEntryBody(
                            id=raw["id"],
                            list=list_name,
                            text=raw["text"],
                            due=cls._read_due(raw.get("due")),
                            source=raw.get("source", "person"),
                            sourceRef=raw.get("source_ref"),
                            updatedAt=updated_at,
                        )
                    )
                except (KeyError, TypeError, ValueError):
                    continue
        return entries

    @staticmethod
    def _find_entry(
        content: dict[str, object], entry_id: UUID
    ) -> tuple[PlanList, int, dict[str, object]] | None:
        for list_name in ("goals", "upcoming", "loops", "ideas"):
            values = content.get(list_name)
            if not isinstance(values, list):
                continue
            for index, raw in enumerate(values):
                if isinstance(raw, dict) and raw.get("id") == str(entry_id):
                    return list_name, index, raw
        return None

    @staticmethod
    def _plan_used(content: dict[str, object]) -> int:
        return sum(_text_length(entry.text) for entry in MemoryPlans._plan_entries(content))


def removed_to_json(note: RemovedNote) -> bytes:
    payload = asdict(note)
    for key, value in payload.items():
        if isinstance(value, (UUID, datetime)):
            payload[key] = str(value)
    return json.dumps(payload, separators=(",", ":")).encode()


def removed_from_json(payload: bytes) -> RemovedNote:
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise TypeError("Invalid removed note.")
    return RemovedNote(
        id=UUID(value["id"]),
        space_id=UUID(value["space_id"]),
        audience_user_id=UUID(value["audience_user_id"]),
        bot_id=UUID(value["bot_id"]),
        text=value["text"],
        written_by_bot_id=UUID(value["written_by_bot_id"]) if value["written_by_bot_id"] else None,
        written_by_user_id=UUID(value["written_by_user_id"])
        if value["written_by_user_id"]
        else None,
        source_thread_id=UUID(value["source_thread_id"]) if value["source_thread_id"] else None,
        source_message_id=UUID(value["source_message_id"]) if value["source_message_id"] else None,
        tainted=value["tainted"],
        created_at=datetime.fromisoformat(value["created_at"]),
        updated_at=datetime.fromisoformat(value["updated_at"]),
    )
