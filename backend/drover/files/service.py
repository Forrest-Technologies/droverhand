"""File metadata, quota, storage, and deletion transactions."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.files.inspection import FileFacts, clean_name, inspect
from drover.files.library import FileVersion, LibraryPage, LibraryQuery, list_library, list_versions
from drover.files.reading import extract
from drover.files.settings import FileSettings
from drover.files.storage import (
    FileTooLargeError,
    SavedFile,
    UnsafeStorageError,
    storage_key,
)
from drover.files.store import FileStore

EVERYONE = UUID(int=0)
_FILE_NAMES = (
    "id",
    "space_id",
    "audience_user_id",
    "storage_key",
    "thread_id",
    "project_id",
    "bot_id",
    "message_id",
    "name",
    "content_type",
    "size",
    "sha256",
    "created_by_user_id",
    "created_by_bot_id",
    "width",
    "height",
    "preview",
    "reading_note",
    "created_at",
)
_FILE_COLUMNS = ",".join(_FILE_NAMES)


# A project upload holds its bytes against the space while they arrive. One with no declared
# length holds a step at a time. A hold that is not renewed for its lifetime is given back by
# the next project upload, which also removes what the abandoned upload left in the store.
_HOLD_STEP_BYTES = 1024 * 1024
_HOLD_RENEW_SECONDS = 5 * 60.0
_HOLD_LIFETIME = "15 minutes"
_CLEANUP_SECONDS = 15.0

_RELEASE_EXPIRED_HOLDS = f"""
WITH expired AS (
    SELECT id FROM file_byte_reservations
    WHERE space_id=$1 AND created_at <= now() - interval '{_HOLD_LIFETIME}'
    FOR UPDATE SKIP LOCKED),
gone AS (
    DELETE FROM file_byte_reservations r USING expired e WHERE r.id=e.id
    RETURNING r.id, r.bytes),
loose AS (
    SELECT g.id, g.bytes FROM gone g
    WHERE NOT EXISTS (SELECT 1 FROM files f WHERE f.id=g.id)
      AND NOT EXISTS (SELECT 1 FROM pending_file_deletions d WHERE d.id=g.id)),
freed AS (
    UPDATE spaces s SET stored_file_bytes=greatest(0, s.stored_file_bytes - t.bytes)
    FROM (SELECT coalesce(sum(bytes), 0)::bigint bytes FROM loose) t
    WHERE s.id=$1 AND t.bytes > 0
    RETURNING s.stored_file_bytes)
SELECT (SELECT coalesce(array_agg(id), '{{}}'::uuid[]) FROM loose) loose,
       coalesce((SELECT stored_file_bytes FROM freed),
                (SELECT stored_file_bytes FROM spaces WHERE id=$1)) stored
"""  # noqa: S608 - the lifetime is a constant of this module.

# The bytes are added to the space's total only when the total stays within the limit, in one
# statement, so two uploads at once cannot both pass.
_HOLD = """
WITH room AS (
    UPDATE spaces SET stored_file_bytes=stored_file_bytes+$3
    WHERE id=$1 AND stored_file_bytes+$3 <= $4 RETURNING id)
INSERT INTO file_byte_reservations(id, space_id, bytes, created_at)
SELECT $2::uuid, id, $3::bigint, now() FROM room RETURNING true
"""

_EXTEND_HOLD = """
WITH held AS (
    SELECT id FROM file_byte_reservations WHERE id=$2 AND space_id=$1 FOR UPDATE),
room AS (
    UPDATE spaces SET stored_file_bytes=stored_file_bytes+$3
    WHERE id=$1 AND stored_file_bytes+$3 <= $4 AND EXISTS (SELECT 1 FROM held) RETURNING id),
grown AS (
    UPDATE file_byte_reservations r SET bytes=r.bytes+$3, created_at=now()
    FROM room WHERE r.id=$2 AND r.space_id=$1 RETURNING r.bytes)
SELECT EXISTS (SELECT 1 FROM projects WHERE id=$5) project,
       EXISTS (SELECT 1 FROM held) held,
       (SELECT bytes FROM grown) bytes
"""

_RENEW_HOLD = """
WITH renewed AS (
    UPDATE file_byte_reservations SET created_at=now() WHERE id=$2 AND space_id=$1 RETURNING id)
SELECT EXISTS (SELECT 1 FROM projects WHERE id=$3) project, EXISTS (SELECT 1 FROM renewed) held
"""

_RELEASE_HOLD = """
WITH gone AS (
    DELETE FROM file_byte_reservations WHERE id=$2 AND space_id=$1 RETURNING bytes)
UPDATE spaces s SET stored_file_bytes=greatest(0, s.stored_file_bytes - g.bytes)
FROM gone g WHERE s.id=$1
"""

# Drops the hold and gives back what the stored file did not use, or all of it when the file
# outgrew the hold. No row when the hold is already gone.
_COMPLETE_HOLD = """
WITH gone AS (
    DELETE FROM file_byte_reservations WHERE id=$2 AND space_id=$1 RETURNING bytes),
back AS (
    UPDATE spaces s SET stored_file_bytes=greatest(
        0, s.stored_file_bytes - CASE WHEN $3 > g.bytes THEN g.bytes ELSE g.bytes - $3 END)
    FROM gone g WHERE s.id=$1 AND g.bytes <> $3 RETURNING 1)
SELECT bytes FROM gone
"""


class SpaceFullError(Exception):
    pass


class _UploadStopped(Exception):
    """A project upload ended while its bytes were arriving, for the reason it carries."""

    def __init__(self, problem: str) -> None:
        super().__init__(problem)
        self.problem = problem


@dataclass(slots=True)
class _Hold:
    id: UUID
    bytes: int
    touched: float


class FileCleanupError(OSError):
    pass


class FileAttachmentError(ValueError):
    def __init__(self, refusal: str) -> None:
        super().__init__(refusal)
        self.refusal = refusal


@dataclass(frozen=True, slots=True)
class FileAbilities:
    model_reads_images: bool
    has_sandbox: bool
    audience_covers_sandbox: bool
    has_image_reader: bool = False

    @property
    def accepts_images(self) -> bool:
        return self.model_reads_images or self.has_image_reader

    @property
    def accepts_sandbox_files(self) -> bool:
        return self.has_sandbox and self.audience_covers_sandbox


@dataclass(frozen=True, slots=True)
class StoredFile:
    id: UUID
    space_id: UUID
    audience_user_id: UUID
    storage_key: str
    thread_id: UUID | None
    project_id: UUID | None
    bot_id: UUID | None
    message_id: UUID | None
    name: str
    content_type: str
    size: int
    sha256: str
    created_by_user_id: UUID | None
    created_by_bot_id: UUID | None
    width: int | None
    height: int | None
    preview: str | None
    reading_note: str | None
    created_at: datetime

    @classmethod
    def read(cls, row: asyncpg.Record) -> StoredFile:
        return cls(*(row[name] for name in _FILE_NAMES))

    def response(self) -> dict[str, object | None]:
        kind = (
            "image"
            if self.content_type.startswith("image/")
            else "text"
            if self.content_type.startswith("text/")
            or self.content_type in {"application/json", "application/xml", "application/yaml"}
            else "other"
        )
        return {
            "id": self.id,
            "name": self.name,
            "contentType": self.content_type,
            "kind": kind,
            "size": self.size,
            "width": self.width,
            "height": self.height,
            "preview": self.preview,
            "caption": self.reading_note,
        }

    def project_response(self) -> dict[str, object]:
        if self.project_id is None:
            raise ValueError("The file does not belong to a project.")
        return {
            "file": self.response(),
            "projectId": self.project_id,
            "uploadedAt": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class UploadResult:
    file: StoredFile | None = None
    problem: str | None = None


class Files:
    def __init__(
        self,
        pool: DatabasePool,
        settings: FileSettings,
        space: UUID,
        user: UUID,
    ) -> None:
        self.pool = pool
        self.settings = settings
        self.space = space
        self.user = user
        self.scope = TenantScope(pool.raw_pool, TenantContext(space, user))
        self.store = FileStore(pool, settings)

    async def attachment_rules(self, thread: UUID) -> FileAbilities | None:
        async with self.scope.begin() as work:
            return await _abilities(work.connection, thread, self.settings)

    async def list_library(self, query: LibraryQuery) -> LibraryPage | None:
        async with self.scope.begin() as work:
            if query.bot is not None and not await work.connection.fetchval(
                "SELECT true FROM bots WHERE NOT is_chat_host AND id=$1", query.bot
            ):
                await work.commit()
                return None
            page = await list_library(work.connection, query)
            await work.commit()
        return page

    async def list_versions(self, file_id: UUID) -> list[FileVersion] | None:
        async with self.scope.begin() as work:
            found = await list_versions(work.connection, file_id)
            await work.commit()
        return found

    async def upload_thread(
        self,
        thread: UUID,
        name: str | None,
        chunks: AsyncIterator[bytes],
        declared_length: int | None,
    ) -> UploadResult:
        if declared_length is not None and declared_length > self.settings.max_file_bytes:
            return UploadResult(problem="too_large")
        # What the conversation's bot can take and the room the space has left are read before
        # any byte is, so a conversation the person cannot see takes nothing.
        async with self.scope.begin() as work:
            abilities = await _abilities(work.connection, thread, self.settings)
            stored = (
                await work.connection.fetchval(
                    "SELECT stored_file_bytes FROM spaces WHERE id=$1", self.space
                )
                if abilities
                else None
            )
        if abilities is None:
            return UploadResult(problem="not_found")
        room = max(0, self.settings.max_space_bytes - (stored or 0))
        if (declared_length or 0) > room:
            return UploadResult(problem="space_full")
        return await self._upload(
            "thread", thread, name, chunks, declared_length, abilities=abilities, room=room
        )

    async def upload_project(
        self,
        project: UUID,
        name: str | None,
        chunks: AsyncIterator[bytes],
        declared_length: int | None,
    ) -> UploadResult:
        """Stores a shared project file, holding its bytes against the space while they arrive.

        Opens short scopes of its own so no transaction stays open while bytes stream.
        """
        limit = self.settings.max_file_bytes
        if declared_length is not None and declared_length > limit:
            return UploadResult(problem="too_large")
        measured = declared_length is not None and declared_length > 0
        file_id = uuid4()
        async with self.scope.begin() as work:
            db = work.connection
            if not await db.fetchval("SELECT true FROM projects WHERE id=$1", project):
                return UploadResult(problem="not_found")
            expired = await db.fetchrow(_RELEASE_EXPIRED_HOLDS, self.space)
            if expired is None:
                raise RuntimeError("The space's stored bytes were not returned.")
            room = max(0, self.settings.max_space_bytes - (expired["stored"] or 0))
            allowance = declared_length if measured else min(_HOLD_STEP_BYTES, limit, room)
            held = bool(
                allowance
                and allowance <= room
                and await db.fetchval(
                    _HOLD, self.space, file_id, allowance, self.settings.max_space_bytes
                )
            )
            await work.commit()
        for abandoned in expired["loose"]:
            await self._delete_staged(storage_key(self.space, abandoned))
        if not held or not allowance:
            return UploadResult(problem="space_full")
        hold = _Hold(file_id, allowance, monotonic())
        key = storage_key(self.space, file_id)
        stream_limit = hold.bytes if measured else limit
        try:
            try:
                saved = await self.store.save(
                    self.space,
                    key,
                    self._held(project, hold, chunks, measured, stream_limit),
                    stream_limit,
                )
            except FileTooLargeError:
                await self._abandon(key, hold)
                return UploadResult(problem="space_full" if stream_limit < limit else "too_large")
            except _UploadStopped as stopped:
                await self._abandon(key, hold)
                return UploadResult(problem=stopped.problem)
            clean = clean_name(name)
            facts = inspect(saved.head, clean)
            note = await self._reading_note(key, facts, False)
            stored = await self._keep_project(project, hold, key, clean, saved, facts, note)
        except BaseException:
            # A request that went away mid-upload still gives its hold back.
            await asyncio.shield(self._abandon(key, hold))
            raise
        if not isinstance(stored, StoredFile):
            await self._delete_staged(key)
            return UploadResult(problem=stored)
        return UploadResult(file=stored)

    async def _held(
        self,
        project: UUID,
        hold: _Hold,
        chunks: AsyncIterator[bytes],
        measured: bool,
        limit: int,
    ) -> AsyncIterator[bytes]:
        """Passes the body on while keeping its hold ahead of it: an unmeasured body grows the
        hold before each piece past it is written, and a slow one renews it."""
        total = 0
        async for chunk in chunks:
            if not chunk:
                continue
            total += len(chunk)
            if total > limit:
                raise FileTooLargeError
            if not measured and total > hold.bytes:
                await self._extend_hold(project, hold, total)
            elif monotonic() - hold.touched >= _HOLD_RENEW_SECONDS:
                await self._renew_hold(project, hold)
            yield chunk

    async def _extend_hold(self, project: UUID, hold: _Hold, needed: int) -> None:
        exact = needed - hold.bytes
        target = min(self.settings.max_file_bytes, max(needed, hold.bytes + _HOLD_STEP_BYTES))
        # A whole step is asked for first. Where the space has less than that left, exactly
        # what this piece needs.
        for more in dict.fromkeys((target - hold.bytes, exact)):
            async with self.scope.begin() as work:
                row = await work.connection.fetchrow(
                    _EXTEND_HOLD,
                    self.space,
                    hold.id,
                    more,
                    self.settings.max_space_bytes,
                    project,
                )
                await work.commit()
            if row is None or not row["project"]:
                raise _UploadStopped("not_found")
            if not row["held"]:
                raise _UploadStopped("upload_expired")
            if row["bytes"] is not None:
                hold.bytes = row["bytes"]
                hold.touched = monotonic()
                return
        raise _UploadStopped("space_full")

    async def _renew_hold(self, project: UUID, hold: _Hold) -> None:
        async with self.scope.begin() as work:
            row = await work.connection.fetchrow(_RENEW_HOLD, self.space, hold.id, project)
            await work.commit()
        if row is None or not row["project"]:
            raise _UploadStopped("not_found")
        if not row["held"]:
            raise _UploadStopped("upload_expired")
        hold.touched = monotonic()

    async def _abandon(self, key: str, hold: _Hold) -> None:
        """Removes what an upload that will not be kept left in the store and gives back its hold.
        A failure to remove the bytes never keeps the hold."""
        try:
            async with asyncio.timeout(_CLEANUP_SECONDS):
                await self._delete_staged(key)
                async with self.scope.begin() as work:
                    await work.connection.execute(_RELEASE_HOLD, self.space, hold.id)
                    await work.commit()
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError):
            # The hold expires on its own, and the next project upload gives it back.
            return

    async def _delete_staged(self, key: str) -> None:
        with suppress(OSError, UnsafeStorageError):
            await self.store.delete(self.space, key)

    async def _reading_note(self, key: str, facts: FileFacts, vision: bool) -> str | None:
        if facts.kind != "document":
            return None
        async with self.store.open(self.space, key, self.settings.max_file_bytes) as path:
            if path is None:
                raise FileNotFoundError
            reading = await extract(
                path,
                facts.content_type,
                self.settings.max_file_bytes,
                self.settings.max_document_pages,
            )
        return reading.note(vision)

    async def _keep_project(
        self,
        project: UUID,
        hold: _Hold,
        key: str,
        name: str,
        saved: SavedFile,
        facts: FileFacts,
        note: str | None,
    ) -> StoredFile | str:
        """Trades the hold for the file's row in one transaction. The hold's unused bytes go
        back to the space, and a hold that is gone keeps nothing."""
        async with self.scope.begin() as work:
            db = work.connection
            if not await db.fetchval(
                "SELECT true FROM projects WHERE id=$1 FOR NO KEY UPDATE", project
            ):
                await db.execute(_RELEASE_HOLD, self.space, hold.id)
                await work.commit()
                return "not_found"
            held = await db.fetchval(_COMPLETE_HOLD, self.space, hold.id, saved.size)
            if held is None:
                await work.commit()
                return "upload_expired"
            if saved.size > held:
                await work.commit()
                return "space_full"
            await self.store.keep(work, hold.id, saved)
            row = await db.fetchrow(
                f"""INSERT INTO files({_FILE_COLUMNS}) VALUES (
                   $1,$2,$3,$4,NULL,$5,NULL,NULL,$6,$7,$8,$9,$10,NULL,$11,$12,$13,$14,now())
                   RETURNING {_FILE_COLUMNS}""",  # noqa: S608 - fixed column declarations.
                hold.id,
                self.space,
                EVERYONE,
                key,
                project,
                name,
                facts.content_type,
                saved.size,
                saved.sha256,
                self.user,
                facts.width,
                facts.height,
                facts.preview,
                note,
            )
            if row is None:
                raise RuntimeError("The stored file row was not returned.")
            await db.execute("UPDATE projects SET last_moved_at=now() WHERE id=$1", project)
            await work.commit()
            return StoredFile.read(row)

    async def upload_picture(self, bot: UUID, clean_png: bytes) -> UploadResult:
        async def chunks() -> AsyncIterator[bytes]:
            yield clean_png

        return await self._upload("bot", bot, "bot-picture.png", chunks(), len(clean_png))

    async def upload_generated(
        self,
        thread: UUID,
        bot: UUID,
        name: str,
        chunks: AsyncIterator[bytes],
        declared_length: int,
    ) -> UploadResult:
        return await self._upload(
            "generated",
            thread,
            name,
            chunks,
            declared_length,
            created_by_bot=bot,
        )

    async def upload_sandbox(
        self,
        thread: UUID,
        bot: UUID,
        name: str,
        chunks: AsyncIterator[bytes],
        declared_length: int,
        *,
        expect_image: bool = False,
    ) -> UploadResult:
        """Stage sandbox output for later attachment by the governed worker."""
        return await self._upload(
            "sandbox_image" if expect_image else "sandbox",
            thread,
            name,
            chunks,
            declared_length,
            created_by_bot=bot,
        )

    async def _upload(
        self,
        owner_kind: str,
        owner: UUID,
        name: str | None,
        chunks: AsyncIterator[bytes],
        declared_length: int | None,
        *,
        created_by_bot: UUID | None = None,
        abilities: FileAbilities | None = None,
        room: int | None = None,
    ) -> UploadResult:
        """`abilities` and `room` are what a conversation upload read before its bytes moved:
        what the bot can take, and how many more bytes the space may hold."""
        most = self.settings.max_file_bytes
        if declared_length is not None and declared_length > most:
            return UploadResult(problem="too_large")
        file_id = uuid4()
        key = storage_key(self.space, file_id)
        # A body with no declared length is cut off at the space's room as well as at the file
        # limit, so it never fills the disk past what the space may hold. Keeping the file
        # counts its bytes for good once the size is known.
        limit = most if room is None else min(most, room)
        try:
            saved = await self.store.save(self.space, key, chunks, limit)
        except FileTooLargeError:
            return UploadResult(problem="space_full" if limit < most else "too_large")
        try:
            facts = inspect(saved.head, clean_name(name))
            vision = False
            if abilities is not None:
                if refusal := _refusal(facts.kind, abilities):
                    await self.store.delete(self.space, key)
                    return UploadResult(problem=refusal)
                vision = abilities.model_reads_images
            note = await self._reading_note(key, facts, vision) if owner_kind == "thread" else None
            stored = await self._keep(
                file_id,
                key,
                clean_name(name),
                saved,
                facts,
                owner_kind,
                owner,
                created_by_bot,
                note,
            )
        except BaseException:
            await self.store.delete(self.space, key)
            raise
        if stored is None:
            await self.store.delete(self.space, key)
            return UploadResult(problem="not_found")
        if isinstance(stored, bool):
            await self.store.delete(self.space, key)
            return UploadResult(problem="space_full")
        if isinstance(stored, str):
            await self.store.delete(self.space, key)
            return UploadResult(problem=stored)
        return UploadResult(file=stored)

    async def _keep(
        self,
        file_id: UUID,
        key: str,
        name: str,
        saved: SavedFile,
        facts: FileFacts,
        owner_kind: str,
        owner: UUID,
        created_by_bot: UUID | None,
        note: str | None,
    ) -> StoredFile | bool | str | None:
        async with self.scope.begin() as work:
            db = work.connection
            if owner_kind in {"thread", "generated", "sandbox", "sandbox_image"}:
                parent = await db.fetchrow(
                    "SELECT id,audience_user_id,bot_id FROM threads WHERE id=$1 FOR UPDATE", owner
                )
                audience = parent["audience_user_id"] if parent else None
                if owner_kind == "generated":
                    if (
                        parent is None
                        or parent["bot_id"] != created_by_bot
                        or facts.kind != "image"
                    ):
                        return None
                elif owner_kind in {"sandbox", "sandbox_image"}:
                    abilities = await _abilities(db, owner, self.settings)
                    if (
                        parent is None
                        or parent["bot_id"] != created_by_bot
                        or abilities is None
                        or not abilities.accepts_sandbox_files
                        or (owner_kind == "sandbox_image" and facts.kind != "image")
                    ):
                        return "private_conversation"
                else:
                    abilities = await _abilities(db, owner, self.settings)
                    if abilities is None:
                        return None
                    if refusal := _refusal(facts.kind, abilities):
                        return refusal
            else:
                parent = await db.fetchrow("SELECT id FROM bots WHERE id=$1 FOR UPDATE", owner)
                audience = EVERYONE if parent else None
            if parent is None or audience is None:
                return None
            reserved = await db.fetchval(
                """UPDATE spaces SET stored_file_bytes=stored_file_bytes+$2
                   WHERE id=$1 AND stored_file_bytes+$2 <= $3 RETURNING true""",
                self.space,
                saved.size,
                self.settings.max_space_bytes,
            )
            if not reserved:
                await work.commit()
                return False
            await self.store.keep(work, file_id, saved)
            row = await db.fetchrow(
                f"""INSERT INTO files({_FILE_COLUMNS}) VALUES (
                   $1,$2,$3,$4,$5,$6,$15,NULL,$7,$8,$9,$10,$11,$16,$12,$13,$14,$17,now())
                   RETURNING {_FILE_COLUMNS}""",  # noqa: S608 - fixed column declarations.
                file_id,
                self.space,
                audience,
                key,
                owner
                if owner_kind in {"thread", "generated", "sandbox", "sandbox_image"}
                else None,
                None,
                name,
                facts.content_type,
                saved.size,
                saved.sha256,
                None if owner_kind in {"generated", "sandbox", "sandbox_image"} else self.user,
                facts.width,
                facts.height,
                facts.preview,
                owner if owner_kind == "bot" else None,
                created_by_bot,
                note,
            )
            if row is None:
                raise RuntimeError("The stored file row was not returned.")
            await work.commit()
            return StoredFile.read(row)

    async def find(self, file: UUID, project: UUID | None = None) -> StoredFile | None:
        async with self.scope.begin() as work:
            row = await work.connection.fetchrow(
                f"""SELECT {_FILE_COLUMNS} FROM files
                    WHERE id=$1 AND ($2::uuid IS NULL OR project_id=$2)
                      AND NOT(message_id IS NULL AND created_by_bot_id IS NOT NULL)""",  # noqa: S608
                file,
                project,
            )
            return StoredFile.read(row) if row else None

    async def list_project(self, project: UUID) -> list[StoredFile] | None:
        async with self.scope.begin() as work:
            if not await work.connection.fetchval("SELECT true FROM projects WHERE id=$1", project):
                return None
            rows = await work.connection.fetch(
                f"""SELECT {_FILE_COLUMNS} FROM files WHERE project_id=$1
                    ORDER BY created_at DESC,id DESC""",  # noqa: S608
                project,
            )
            return [StoredFile.read(row) for row in rows]

    async def read_bounded(self, file: StoredFile, limit: int) -> bytes | None:
        if file.size > limit:
            return None

        def read(path: Path) -> bytes:
            with path.open("rb") as source:
                return source.read(limit + 1)

        async with self.store.open(self.space, file.storage_key, file.size) as path:
            if path is None:
                return None
            content = await asyncio.to_thread(read, path)
            return content if len(content) <= limit else None

    async def remove_pending(self, file: UUID) -> bool:
        async with self.scope.begin() as work:
            row = await work.connection.fetchrow(
                """DELETE FROM files WHERE id=$1 AND project_id IS NULL AND message_id IS NULL
                   AND bot_id IS NULL AND created_by_bot_id IS NULL AND created_by_user_id=$2
                   RETURNING id,storage_key,size""",
                file,
                self.user,
            )
            if row is None:
                return False
            await work.connection.execute(
                """UPDATE spaces SET stored_file_bytes=greatest(0,stored_file_bytes-$2)
                   WHERE id=$1""",
                self.space,
                row["size"],
            )
            await work.commit()
        await self.store.delete(self.space, row["storage_key"])
        async with self.scope.begin() as work:
            await work.connection.execute("DELETE FROM pending_upload_deletions WHERE id=$1", file)
            await work.commit()
        return True

    async def remove_generated_pending(self, file: UUID, bot: UUID) -> bool:
        async with self.scope.begin() as work:
            row = await work.connection.fetchrow(
                """DELETE FROM files WHERE id=$1 AND thread_id IS NOT NULL
                   AND project_id IS NULL AND message_id IS NULL AND bot_id IS NULL
                   AND created_by_bot_id=$2 AND created_by_user_id IS NULL
                   RETURNING storage_key,size""",
                file,
                bot,
            )
            if row is None:
                return False
            await work.connection.execute(
                """UPDATE spaces SET stored_file_bytes=greatest(0,stored_file_bytes-$2)
                   WHERE id=$1""",
                self.space,
                row["size"],
            )
            await work.commit()
        await self.store.delete(self.space, row["storage_key"])
        return True

    async def discard_stored(self, key: str) -> None:
        """Remove bytes a series join no longer needs. The row is already gone."""
        await self.store.delete(self.space, key)

    async def remove_project(self, project: UUID, file: UUID) -> bool:
        async with self.scope.begin() as work:
            await work.connection.fetchval(
                "SELECT true FROM projects WHERE id=$1 FOR UPDATE", project
            )
            removed = await work.connection.fetchval(
                "DELETE FROM files WHERE id=$1 AND project_id=$2 RETURNING true", file, project
            )
            if removed:
                from drover.work import touch_project

                await touch_project(work, project)
            pending = await work.connection.fetchval(
                "SELECT true FROM pending_file_deletions WHERE id=$1 AND project_id=$2",
                file,
                project,
            )
            if not removed and not pending:
                return False
            await work.commit()
        await cleanup_pending_project_files(
            self.pool, self.settings, self.space, self.user, project_id=project
        )
        return True


async def attach_message_files(
    work: TenantWork,
    settings: FileSettings,
    thread_id: UUID,
    message_id: UUID,
    user_id: UUID,
    file_ids: list[UUID],
) -> None:
    """Validate pending files against current abilities and attach them atomically."""
    if len(file_ids) > settings.max_files_per_message or len(set(file_ids)) != len(file_ids):
        raise FileAttachmentError("too_many")
    if not file_ids:
        return
    abilities = await _abilities(work.connection, thread_id, settings)
    if abilities is None:
        raise FileAttachmentError("not_found")
    rows = await work.connection.fetch(
        """SELECT id,content_type FROM files WHERE id=ANY($1::uuid[]) AND thread_id=$2
           AND project_id IS NULL AND message_id IS NULL AND bot_id IS NULL
           AND created_by_bot_id IS NULL AND created_by_user_id=$3 FOR UPDATE""",
        file_ids,
        thread_id,
        user_id,
    )
    if len(rows) != len(file_ids):
        raise FileAttachmentError("not_found")
    for row in rows:
        if refusal := _refusal(_kind(row["content_type"]), abilities):
            raise FileAttachmentError(refusal)
    changed = await work.connection.execute(
        "UPDATE files SET message_id=$2 WHERE id=ANY($1::uuid[])", file_ids, message_id
    )
    if changed != f"UPDATE {len(file_ids)}":
        raise RuntimeError("The pending file set changed while it was attached.")


async def _abilities(
    connection: asyncpg.Connection[asyncpg.Record]
    | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    thread: UUID,
    settings: FileSettings,
) -> FileAbilities | None:
    row = await connection.fetchrow(
        """SELECT b.id bot_id,b.sandbox_policy,t.audience_user_id,s.kind space_kind,
                  coalesce((c.operator_capabilities->>'vision')::boolean,
                           (c.capabilities->>'vision')::boolean,false) vision,
                  (SELECT mc.kind FROM model_catalog v JOIN model_connections mc ON mc.id=v.model_connection_id
                      WHERE mc.id::text=b.model_settings#>>'{image_reader,connection_id}'
                        AND v.model=b.model_settings#>>'{image_reader,model}'
                        AND mc.status='ready' AND v.state='available'
                        AND coalesce((v.operator_capabilities->>'vision')::boolean,
                                     (v.capabilities->>'vision')::boolean,false)
                    ) reader_kind,
                  (SELECT count(*)=1 FROM memberships m WHERE m.space_id=t.space_id) one_member,
                  EXISTS (
                    SELECT 1 FROM effective_grants(b.id) g JOIN tools x ON x.id=g.tool_id
                    WHERE x.name=ANY($2::text[]) AND x.state='available' AND g.effect<>'deny'
                  ) sandbox_granted
           FROM threads t JOIN bots b ON b.id=t.bot_id JOIN spaces s ON s.id=t.space_id
           LEFT JOIN model_connections chosen ON chosen.id=t.model_connection_id
           LEFT JOIN model_catalog c ON c.model_connection_id=coalesce(chosen.id,b.model_connection_id)
                AND c.model=CASE WHEN t.model_connection_id IS NULL OR chosen.id IS NOT NULL
                                 THEN coalesce(t.model,b.model) ELSE b.model END
           WHERE t.id=$1""",
        thread,
        [
            "sandbox.run",
            "sandbox.read_file",
            "sandbox.write_file",
            "sandbox.list_files",
            "sandbox.share_file",
        ],
    )
    if row is None:
        return None
    has_sandbox = (
        settings.sandbox_available and row["sandbox_policy"] != "none" and row["sandbox_granted"]
    )
    audience_covers = row["audience_user_id"] == EVERYONE or (
        row["space_kind"] == "personal" and row["one_member"]
    )
    reader = row["reader_kind"]
    return FileAbilities(
        row["vision"],
        has_sandbox,
        audience_covers,
        reader is not None and settings.policy.offers(reader),
    )


def _kind(content_type: str) -> str:
    if content_type.startswith("image/"):
        return "image"
    if content_type.startswith("text/") or content_type in {
        "application/json",
        "application/xml",
        "application/yaml",
    }:
        return "text"
    if content_type == "application/pdf" or content_type.startswith(
        "application/vnd.openxmlformats-officedocument"
    ):
        return "document"
    return "other"


def _refusal(kind: str, abilities: FileAbilities) -> str | None:
    if kind in {"text", "document"}:
        return None
    if kind == "image" and abilities.accepts_images:
        return None
    if kind != "image" and abilities.accepts_sandbox_files:
        return None
    if abilities.has_sandbox and not abilities.audience_covers_sandbox:
        return "private_conversation"
    return "model_cannot_read_images" if kind == "image" else "nothing_can_open_it"


async def cleanup_pending_project_files(
    pool: DatabasePool,
    settings: FileSettings,
    space_id: UUID,
    user_id: UUID,
    project_id: UUID | None = None,
) -> int:
    """Claim and remove staged project bytes after the deleting transaction commits."""
    scope = TenantScope(pool.raw_pool, TenantContext(space_id, user_id))
    store = FileStore(pool, settings)
    removed = 0
    refused: list[UUID] = []
    while True:
        async with scope.begin() as work:
            rows = await work.connection.fetch(
                """UPDATE pending_file_deletions SET cleanup_claim_until=now()+interval '5 minutes'
                   WHERE id IN (
                       SELECT id FROM pending_file_deletions
                       WHERE ($1::uuid IS NULL OR project_id=$1) AND id<>ALL($2::uuid[])
                         AND (cleanup_claim_until IS NULL OR cleanup_claim_until<=now())
                       ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 100)
                   RETURNING id,storage_key""",
                project_id,
                refused,
            )
            await work.commit()
        if not rows:
            break
        deleted: list[UUID] = []
        for row in rows:
            try:
                await asyncio.wait_for(store.delete(space_id, row["storage_key"]), timeout=15)
                deleted.append(row["id"])
            except (OSError, TimeoutError, UnsafeStorageError):
                refused.append(row["id"])
        async with scope.begin() as work:
            await work.connection.execute(
                "DELETE FROM pending_file_deletions WHERE id=ANY($1::uuid[])", deleted
            )
            await work.commit()
        removed += len(deleted)
    if refused:
        async with scope.begin() as work:
            await work.connection.execute(
                """UPDATE pending_file_deletions SET cleanup_claim_until=NULL
                   WHERE id=ANY($1::uuid[])""",
                refused,
            )
            await work.commit()
        raise FileCleanupError("Stored bytes for a removed project file could not be deleted.")
    return removed
