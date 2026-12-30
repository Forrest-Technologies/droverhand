"""Load visible user image attachments for one bounded model call."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Protocol
from uuid import UUID

from drover.agents.history import CanonicalMessage, ImagePart
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files.prepared import PreparedFiles
from drover.files.service import Files, StoredFile
from drover.files.settings import FileSettings
from drover.policy import Policy

_MAX_IMAGES = 20
_MAX_ENCODED_BYTES = 10 * 1024 * 1024
_MAX_DECODED_BYTES = 64 * 1024 * 1024


class _ReadableFiles(Protocol):
    async def find(self, file: UUID, project: UUID | None = None) -> StoredFile | None: ...

    async def read_bounded(self, file: StoredFile, limit: int) -> bytes | None: ...


@dataclass(slots=True)
class ImageBudget:
    remaining: int = _MAX_IMAGES
    encoded: int = _MAX_ENCODED_BYTES
    decoded: int = _MAX_DECODED_BYTES

    def take(self, data: bytes, width: int, height: int) -> bool:
        pixels = width * height * 4
        if self.remaining <= 0 or len(data) > self.encoded or pixels > self.decoded:
            return False
        self.remaining -= 1
        self.encoded -= len(data)
        self.decoded -= pixels
        return True


@dataclass(frozen=True, slots=True)
class ImagePermissionCheck:
    """Recheck model ability and exact attachment bindings before every inference."""

    pool: DatabasePool
    space_id: UUID
    user_id: UUID
    thread_id: UUID
    bot_id: UUID
    connection_id: UUID
    model: str
    bindings: tuple[tuple[UUID, UUID, bool], ...]
    reader: bool = False

    @classmethod
    def for_messages(
        cls,
        pool: DatabasePool,
        *,
        space_id: UUID,
        user_id: UUID,
        thread_id: UUID,
        bot_id: UUID,
        connection_id: UUID,
        model: str,
        messages: Sequence[CanonicalMessage],
    ) -> ImagePermissionCheck | None:
        bindings = {
            (part.file_id, message_id, part.pdf_page)
            for message in messages
            if message.role == "user" and (message_id := _uuid(message.message_id)) is not None
            for part in message.parts
            if isinstance(part, ImagePart) and part.data is not None
        }
        if not bindings:
            return None
        return cls(
            pool,
            space_id,
            user_id,
            thread_id,
            bot_id,
            connection_id,
            model,
            tuple(sorted(bindings)),
        )

    async def before_inference(self) -> None:
        scope = TenantScope(self.pool.raw_pool, TenantContext(self.space_id, self.user_id))
        file_ids = [binding[0] for binding in self.bindings]
        message_ids = [binding[1] for binding in self.bindings]
        async with scope.begin() as work:
            allowed = await work.connection.fetchval(
                """SELECT true FROM threads t
                   JOIN bots b ON b.id=t.bot_id AND b.status='active'
                   JOIN model_connections mc
                     ON mc.id=$3 AND (
                       ($5 AND mc.status='ready'
                           AND mc.id::text=b.model_settings#>>'{image_reader,connection_id}'
                           AND $4=b.model_settings#>>'{image_reader,model}')
                       OR (NOT $5 AND mc.id=coalesce(t.model_connection_id,b.model_connection_id)
                           AND coalesce(t.model,b.model)=$4))
                   JOIN model_catalog c ON c.model_connection_id=mc.id
                    AND c.model=$4 AND c.state='available'
                  WHERE t.id=$1 AND b.id=$2
                    AND coalesce((c.operator_capabilities->>'vision')::boolean,
                                 (c.capabilities->>'vision')::boolean,false)""",
                self.thread_id,
                self.bot_id,
                self.connection_id,
                self.model,
                self.reader,
            )
            if not allowed:
                raise PermissionError("Image input is no longer authorized.")
            count = await work.connection.fetchval(
                """SELECT count(*) FROM unnest($1::uuid[],$2::uuid[],$4::boolean[]) wanted(file_id,message_id,pdf)
                   JOIN files f ON f.id=wanted.file_id AND f.message_id=wanted.message_id
                   JOIN messages m ON m.id=f.message_id AND m.thread_id=$3 AND m.role='user'
                   JOIN threads t ON t.id=m.thread_id
                       AND (m.position>coalesce(t.context_from_position,0)
                            OR (m.position IS NULL AND m.steers))
                       AND m.shelved_at IS NULL AND m.deleted_at IS NULL AND NOT m.withheld
                  WHERE f.thread_id=$3 AND f.project_id IS NULL AND f.bot_id IS NULL
                    AND f.created_by_user_id IS NOT NULL AND f.created_by_bot_id IS NULL
                    AND CASE WHEN wanted.pdf THEN f.content_type='application/pdf'
                             ELSE f.content_type LIKE 'image/%' END""",
                file_ids,
                message_ids,
                self.thread_id,
                [binding[2] for binding in self.bindings],
            )
            if count != len(self.bindings):
                raise PermissionError("Image input is no longer authorized.")


async def hydrate_user_images(
    pool: DatabasePool,
    settings: FileSettings,
    policy: Policy,
    messages: Sequence[CanonicalMessage],
    *,
    space_id: UUID,
    user_id: UUID,
    thread_id: UUID,
    model_reads_images: bool,
    budget: ImageBudget | None = None,
    prepared: PreparedFiles | None = None,
) -> list[CanonicalMessage]:
    """Attach bytes only after tenant-scoped metadata reads have closed."""
    if not model_reads_images:
        return list(messages)
    files = Files(pool, _effective_settings(settings, policy), space_id, user_id)
    return await _hydrate(messages, files, thread_id, files.settings, budget, prepared)


async def _hydrate(
    messages: Sequence[CanonicalMessage],
    files: _ReadableFiles,
    thread_id: UUID,
    settings: FileSettings,
    budget: ImageBudget | None = None,
    prepared: PreparedFiles | None = None,
) -> list[CanonicalMessage]:
    hydrated = list(messages)
    refs: list[tuple[int, int, UUID, ImagePart]] = []
    for message_index, message in enumerate(messages):
        if message.role != "user" or (message_id := _uuid(message.message_id)) is None:
            continue
        image_parts = [
            (part_index, part)
            for part_index, part in enumerate(message.parts)
            if isinstance(part, ImagePart) and not part.pdf_page
        ]
        if len(image_parts) > settings.max_files_per_message:
            continue
        refs.extend(
            (message_index, part_index, message_id, part) for part_index, part in image_parts
        )

    budget = budget or ImageBudget()
    prepared = prepared or PreparedFiles()
    replacements: dict[tuple[int, int], ImagePart] = {}
    for message_index, part_index, message_id, part in reversed(refs):
        if budget.remaining == 0:
            break
        stored = await files.find(part.file_id)
        if not _belongs_to_user_message(stored, thread_id, message_id):
            continue
        if stored is None:
            continue
        content = await files.read_bounded(stored, settings.max_file_bytes)
        if content is None:
            continue
        fitted = await prepared.picture(stored.space_id, content)
        if fitted is None:
            continue
        data, media_type, width, height = fitted
        if not budget.take(data, width, height):
            continue
        replacements[(message_index, part_index)] = replace(
            part,
            name=stored.name,
            media_type=media_type,
            size=len(data),
            width=width,
            height=height,
            data=data,
        )

    for message_index, message in enumerate(messages):
        parts = [
            replacements.get((message_index, part_index), part)
            for part_index, part in enumerate(message.parts)
        ]
        hydrated[message_index] = replace(message, parts=parts)
    return hydrated


def _belongs_to_user_message(
    stored: StoredFile | None,
    thread_id: UUID,
    message_id: UUID,
) -> bool:
    return (
        stored is not None
        and stored.thread_id == thread_id
        and stored.message_id == message_id
        and stored.project_id is None
        and stored.bot_id is None
        and stored.created_by_user_id is not None
        and stored.created_by_bot_id is None
        and stored.content_type.startswith("image/")
        and 0 < stored.size
    )


def _effective_settings(settings: FileSettings, policy: Policy) -> FileSettings:
    raw_file = policy.values["MaxFileBytes"]
    raw_count = policy.values["MaxFilesPerMessage"]
    return replace(
        settings,
        max_file_bytes=(
            settings.max_file_bytes
            if raw_file == "No limit"
            else min(settings.max_file_bytes, int(raw_file))
        ),
        max_files_per_message=(
            settings.max_files_per_message
            if raw_count == "No limit"
            else min(settings.max_files_per_message, int(raw_count))
        ),
    )


def _uuid(value: str | None) -> UUID | None:
    try:
        return UUID(value) if value is not None else None
    except ValueError:
        return None
