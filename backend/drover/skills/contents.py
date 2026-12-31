"""The files beside an imported SKILL.md, kept as one archive in the space's file store."""

import asyncio
import hashlib
import json
import zipfile
from collections.abc import AsyncIterator, Collection, Mapping
from pathlib import Path
from uuid import UUID, uuid4

from drover.data import DatabasePool, TenantWork
from drover.files.service import EVERYONE
from drover.files.settings import FileSettings
from drover.files.storage import SavedFile, storage_key
from drover.files.store import FileStore
from drover.http import Problem

_MISSING = "The files of this skill are missing from this server's file store."


def listed(others: Mapping[str, bytes]) -> list[dict[str, object]]:
    """What a skill's row says of each file beside its SKILL.md."""
    return [
        {"path": path, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}
        for path, content in sorted(others.items())
    ]


def digests(files: str) -> dict[str, str]:
    """Each path with the hash of its bytes, from a skill's row."""
    return {file["path"]: file["sha256"] for file in json.loads(files)}


class SkillContents:
    """One space's stored skill folders. Bytes are written and removed outside a transaction."""

    def __init__(self, pool: DatabasePool, settings: FileSettings, space: UUID) -> None:
        self._settings = settings
        self._space = space
        self._store = FileStore(pool, settings)

    async def write(self, packed: bytes) -> tuple[UUID, SavedFile]:
        async def chunks() -> AsyncIterator[bytes]:
            yield packed

        file = uuid4()
        saved = await self._store.save(
            self._space, storage_key(self._space, file), chunks(), len(packed)
        )
        return file, saved

    async def discard(self, files: Collection[UUID]) -> None:
        """Removes written bytes that no row was kept for."""
        for file in files:
            await self._store.delete(self._space, storage_key(self._space, file))

    async def keep(self, work: TenantWork, file: UUID, saved: SavedFile, name: str) -> None:
        """Counts the archive against the space and gives it its row."""
        reserved = await work.connection.fetchval(
            """UPDATE spaces SET stored_file_bytes=stored_file_bytes+$2
               WHERE id=$1 AND stored_file_bytes+$2 <= $3 RETURNING true""",
            self._space,
            saved.size,
            self._settings.max_space_bytes,
        )
        if not reserved:
            megabytes = self._settings.max_space_bytes // (1 << 20)
            raise Problem(
                400,
                f"This space keeps at most {megabytes:,} MB of files, and the files of {name} "
                "would take it past that.",
            )
        await self._store.keep(work, file, saved)
        await work.connection.execute(
            """INSERT INTO files(id,space_id,audience_user_id,storage_key,name,content_type,size,
                   sha256,created_at)
               VALUES($1,$2,$3,$4,$5,'application/zip',$6,$7,now())""",
            file,
            self._space,
            EVERYONE,
            storage_key(self._space, file),
            f"{name}.zip",
            saved.size,
            saved.sha256,
        )

    async def read(self, file: UUID, wanted: Collection[str]) -> dict[str, bytes]:
        key = storage_key(self._space, file)
        async with self._store.open(self._space, key, self._settings.max_file_bytes) as path:
            if path is None:
                raise Problem(409, _MISSING)
            return await read_files(path, wanted)


async def let_go(work: TenantWork, space: UUID, file: UUID | None) -> None:
    """Gives an archive's bytes back to the space. Its row's trigger has them deleted."""
    if file is None:
        return
    await work.connection.execute(
        """WITH gone AS (DELETE FROM files WHERE id=$2 RETURNING size)
           UPDATE spaces SET stored_file_bytes=greatest(0,stored_file_bytes-(SELECT size FROM gone))
           WHERE id=$1 AND EXISTS(SELECT FROM gone)""",
        space,
        file,
    )


async def read_files(path: Path, wanted: Collection[str]) -> dict[str, bytes]:
    """These files of a stored folder, whose first path part is the name it was packed under."""

    def read() -> dict[str, bytes]:
        with zipfile.ZipFile(path) as packed:
            inside = {name.split("/", 1)[1]: name for name in packed.namelist()}
            return {file: packed.read(inside[file]) for file in wanted}

    return await asyncio.to_thread(read)
