"""Stage expired uploads under tenant locks and retry physical deletion after commit."""

import asyncio
import logging
from datetime import timedelta

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files.settings import FileSettings
from drover.files.storage import UnsafeStorageError, storage_key
from drover.files.store import FileStore

_LOG = logging.getLogger(__name__)


class UploadCleanup:
    def __init__(self, pool: DatabasePool, settings: FileSettings) -> None:
        self.pool = pool
        self.age = timedelta(days=settings.unsent_upload_days)
        self.store = FileStore(pool, settings)
        self.system = TenantScope(pool.raw_pool, TenantContext())

    def _tenant(self, row: asyncpg.Record) -> TenantScope:
        audience = row["audience_user_id"]
        return TenantScope(
            self.pool.raw_pool, TenantContext(row["space_id"], audience if audience.int else None)
        )

    async def _stage(self, row: asyncpg.Record) -> bool:
        async with self._tenant(row).begin() as work:
            db = work.connection
            if not await db.fetchval(
                "SELECT id FROM threads WHERE id=$1 FOR UPDATE", row["thread_id"]
            ):
                return False
            size = await db.fetchval(
                """DELETE FROM files WHERE id=$1 AND thread_id=$2 AND audience_user_id=$3
              AND project_id IS NULL AND message_id IS NULL AND created_by_bot_id IS NULL
              AND created_by_user_id<>'00000000-0000-0000-0000-000000000000'::uuid
              AND created_at<now()-$4::interval RETURNING size""",
                row["file_id"],
                row["thread_id"],
                row["audience_user_id"],
                self.age,
            )
            if size is None:
                return False
            await db.execute(
                "UPDATE spaces SET stored_file_bytes=greatest(0,stored_file_bytes-$2) WHERE id=$1",
                row["space_id"],
                size,
            )
            await work.commit()
            return True

    async def _remove(self, row: asyncpg.Record) -> None:
        space, file = row["space_id"], row["file_id"]
        async with asyncio.timeout(15):
            await self.store.delete(space, storage_key(space, file))
            async with self._tenant(row).begin() as work:
                await work.connection.execute(
                    "DELETE FROM pending_upload_deletions WHERE id=$1", file
                )
                await work.commit()

    async def sweep(self) -> int:
        removed = 0
        if self.age:
            async with self.system.begin() as work:
                expired = await work.connection.fetch(
                    "SELECT * FROM sys.expired_uploads(50,$1::interval)", self.age
                )
                await work.commit()
            for row in expired:
                try:
                    removed += int(await self._stage(row))
                except asyncpg.PostgresError:
                    _LOG.warning("PostgreSQL deferred an expired upload")
        async with self.system.begin() as work:
            pending = await work.connection.fetch(
                "SELECT * FROM sys.claim_pending_upload_deletions(50)"
            )
            await work.commit()
        for row in pending:
            try:
                await self._remove(row)
            except (OSError, UnsafeStorageError, asyncpg.PostgresError):
                _LOG.warning("An upload deletion will retry after its claim expires")
        async with self.system.begin() as work:
            orphans = await work.connection.fetch("SELECT * FROM sys.claim_orphan_file_locations()")
            await work.commit()
        for row in orphans:
            space = row["space_id"]
            try:
                async with asyncio.timeout(15):
                    await self.store.delete(space, storage_key(space, row["file_id"]))
            except (OSError, UnsafeStorageError, asyncpg.PostgresError):
                _LOG.warning("A remote object deletion will retry after its claim expires")
        return removed
