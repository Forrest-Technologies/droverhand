"""File metadata, quota, storage, and deletion transactions."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.files.inspection import FileFacts, clean_name, inspect
from drover.files.reading import extract
from drover.files.settings import FileSettings
from drover.files.storage import (
    FileTooLargeError,
    LocalFiles,
    SavedFile,
    UnsafeStorageError,
    storage_key,
)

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


class SpaceFullError(Exception):
    pass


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
        self.store = LocalFiles(settings.root)

    async def attachment_rules(self, thread: UUID) -> FileAbilities | None:
        async with self.scope.begin() as work:
            return await _abilities(work.connection, thread, self.settings)

    async def upload_thread(
        self,
        thread: UUID,
        name: str | None,
        chunks: AsyncIterator[bytes],
        declared_length: int | None,
    ) -> UploadResult:
        async with self.scope.begin() as work:
            exists = await work.connection.fetchval("SELECT true FROM threads WHERE id=$1", thread)
        if not exists:
            return UploadResult(problem="not_found")
        return await self._upload("thread", thread, name, chunks, declared_length)

    async def upload_project(
        self,
        project: UUID,
        name: str | None,
        chunks: AsyncIterator[bytes],
        declared_length: int | None,
    ) -> UploadResult:
        async with self.scope.begin() as work:
            exists = await work.connection.fetchval(
                "SELECT true FROM projects WHERE id=$1", project
            )
        if not exists:
            return UploadResult(problem="not_found")
        return await self._upload("project", project, name, chunks, declared_length)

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
    ) -> UploadResult:
        if declared_length is not None and declared_length > self.settings.max_file_bytes:
            return UploadResult(problem="too_large")
        file_id = uuid4()
        key = storage_key(self.space, file_id)
        try:
            saved = await self.store.save(self.space, key, chunks, self.settings.max_file_bytes)
        except FileTooLargeError:
            return UploadResult(problem="too_large")
        try:
            facts = inspect(saved.head, clean_name(name))
            vision = False
            if owner_kind == "thread":
                async with self.scope.begin() as work:
                    abilities = await _abilities(work.connection, owner, self.settings)
                if abilities is None:
                    await asyncio.to_thread(self.store.delete, self.space, key)
                    return UploadResult(problem="not_found")
                if refusal := _refusal(facts.kind, abilities):
                    await asyncio.to_thread(self.store.delete, self.space, key)
                    return UploadResult(problem=refusal)
                vision = abilities.model_reads_images
            note = None
            if facts.kind == "document" and owner_kind in {"thread", "project"}:
                path = self.store.path(self.space, key)
                if path is None:
                    raise FileNotFoundError
                reading = await extract(
                    path,
                    facts.content_type,
                    self.settings.max_file_bytes,
                    self.settings.max_document_pages,
                )
                note = reading.note(vision)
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
            await asyncio.to_thread(self.store.delete, self.space, key)
            raise
        if stored is None:
            await asyncio.to_thread(self.store.delete, self.space, key)
            return UploadResult(problem="not_found")
        if isinstance(stored, bool):
            await asyncio.to_thread(self.store.delete, self.space, key)
            return UploadResult(problem="space_full")
        if isinstance(stored, str):
            await asyncio.to_thread(self.store.delete, self.space, key)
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
            elif owner_kind == "bot":
                parent = await db.fetchrow("SELECT id FROM bots WHERE id=$1 FOR UPDATE", owner)
                audience = EVERYONE if parent else None
            else:
                parent = await db.fetchrow("SELECT id FROM projects WHERE id=$1 FOR UPDATE", owner)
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
                owner if owner_kind == "project" else None,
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

    def path(self, file: StoredFile) -> Path | None:
        return self.store.path(self.space, file.storage_key)

    async def read_bounded(self, file: StoredFile, limit: int) -> bytes | None:
        path = self.path(file)
        if path is None or file.size > limit:
            return None

        def read() -> bytes:
            with path.open("rb") as source:
                return source.read(limit + 1)

        content = await asyncio.to_thread(read)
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
        await asyncio.to_thread(self.store.delete, self.space, row["storage_key"])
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
        await asyncio.to_thread(self.store.delete, self.space, row["storage_key"])
        return True

    async def remove_project(self, project: UUID, file: UUID) -> bool:
        async with self.scope.begin() as work:
            removed = await work.connection.fetchval(
                "DELETE FROM files WHERE id=$1 AND project_id=$2 RETURNING true", file, project
            )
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
                  coalesce((c.capabilities->>'vision')::boolean,false)
                    OR coalesce((c.operator_capabilities->>'vision')::boolean,false) vision,
                  (SELECT count(*)=1 FROM memberships m WHERE m.space_id=t.space_id) one_member,
                  EXISTS (
                    SELECT 1 FROM effective_grants(b.id) g JOIN tools x ON x.id=g.tool_id
                    WHERE x.name=ANY($2::text[]) AND x.state='available' AND g.effect<>'deny'
                  ) sandbox_granted
           FROM threads t JOIN bots b ON b.id=t.bot_id JOIN spaces s ON s.id=t.space_id
           LEFT JOIN model_catalog c ON c.model_connection_id=b.model_connection_id
                                    AND c.model=b.model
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
    return FileAbilities(row["vision"], has_sandbox, audience_covers)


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
    if kind == "image" and abilities.model_reads_images:
        return None
    if abilities.accepts_sandbox_files:
        return None
    if abilities.has_sandbox:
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
    store = LocalFiles(settings.root)
    async with scope.begin() as work:
        rows = await work.connection.fetch(
            """UPDATE pending_file_deletions SET cleanup_claim_until=now()+interval '5 minutes'
               WHERE id IN (
                   SELECT id FROM pending_file_deletions
                   WHERE ($1::uuid IS NULL OR project_id=$1)
                     AND (cleanup_claim_until IS NULL OR cleanup_claim_until<=now())
                   ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 100)
               RETURNING id,storage_key""",
            project_id,
        )
        await work.commit()
    failed = False
    removed = 0
    for row in rows:
        try:
            await asyncio.wait_for(
                asyncio.to_thread(store.delete, space_id, row["storage_key"]), timeout=15
            )
            async with scope.begin() as work:
                await work.connection.execute(
                    "DELETE FROM pending_file_deletions WHERE id=$1", row["id"]
                )
                await work.commit()
            removed += 1
        except (OSError, TimeoutError, UnsafeStorageError):
            failed = True
            async with scope.begin() as work:
                await work.connection.execute(
                    """UPDATE pending_file_deletions SET cleanup_claim_until=NULL
                       WHERE id=$1""",
                    row["id"],
                )
                await work.commit()
    if failed:
        raise FileCleanupError("Stored bytes for a removed project file could not be deleted.")
    return removed
