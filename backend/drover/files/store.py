"""Resolve a file's original destination even after the space changes providers."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol
from uuid import UUID

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.files.destinations import unseal
from drover.files.envelope import MAX_OVERHEAD, decrypt, encrypt
from drover.files.remote import ObjectStore, RemoteFiles, validate
from drover.files.settings import FileSettings
from drover.files.storage import LocalFiles, SavedFile, file_id
from drover.vault import Vault


class StorageAdapter(Protocol):
    """Paths remain usable only for the lifetime of the open context."""

    async def save(
        self, space: UUID, key: str, chunks: AsyncIterator[bytes], limit: int
    ) -> SavedFile: ...
    def open(
        self, space: UUID, key: str, limit: int
    ) -> AbstractAsyncContextManager[Path | None]: ...
    async def delete(self, space: UUID, key: str) -> None: ...


class LocalAdapter:
    def __init__(self, root: Path) -> None:
        self.files = LocalFiles(root)

    async def save(
        self, space: UUID, key: str, chunks: AsyncIterator[bytes], limit: int
    ) -> SavedFile:
        return await self.files.save(space, key, chunks, limit)

    @asynccontextmanager
    async def open(self, space: UUID, key: str, limit: int) -> AsyncIterator[Path | None]:
        yield self.files.path(space, key)

    async def delete(self, space: UUID, key: str) -> None:
        await asyncio.to_thread(self.files.delete, space, key)


class EncryptedAdapter:
    def __init__(
        self,
        transport: ObjectStore,
        vault: Vault,
        before_put: Callable[[UUID, UUID], Awaitable[None]] | None = None,
    ) -> None:
        self.before_put = before_put
        self.transport = transport
        self.vault = vault

    async def save(
        self, space: UUID, key: str, chunks: AsyncIterator[bytes], limit: int
    ) -> SavedFile:
        with TemporaryDirectory() as folder:
            staging = LocalFiles(Path(folder))
            saved = await staging.save(space, key, chunks, limit)
            path = staging.path(space, key)
            if path is None:
                raise FileNotFoundError
            encrypted = Path(folder) / "encrypted"
            await asyncio.to_thread(
                encrypt, self.vault, space, file_id(space, key), path, encrypted
            )
            if self.before_put is not None:
                await self.before_put(space, file_id(space, key))
            async with asyncio.timeout(150):
                await self.transport.put(key, encrypted)
            return replace(saved, remote=True)

    @asynccontextmanager
    async def open(self, space: UUID, key: str, limit: int) -> AsyncIterator[Path | None]:
        file = file_id(space, key)
        with TemporaryDirectory() as folder:
            target = Path(folder) / "content"
            encrypted = Path(folder) / "encrypted"
            if not await self.transport.get(key, encrypted, limit + MAX_OVERHEAD):
                yield None
                return
            await asyncio.to_thread(decrypt, self.vault, space, file, encrypted, target, limit)
            yield target

    async def delete(self, space: UUID, key: str) -> None:
        file_id(space, key)
        await self.transport.delete(key)


class FileStore:
    def __init__(self, pool: DatabasePool, settings: FileSettings) -> None:
        self.pool = pool
        self.local = LocalAdapter(settings.root)
        self.vault = settings.storage_vault

    def _scope(self, space: UUID) -> TenantScope:
        return TenantScope(self.pool.raw_pool, TenantContext(space))

    async def _resolve(self, space: UUID, key: str, *, new: bool = False) -> StorageAdapter:
        file = file_id(space, key)
        async with self._scope(space).begin() as work:
            if new:
                row = await work.connection.fetchrow(
                    """SELECT id,configuration FROM file_destinations WHERE active"""
                )
                if row:
                    await work.connection.execute(
                        """INSERT INTO file_locations(space_id,id,destination_id)
                           VALUES($1,$2,$3)""",
                        space,
                        file,
                        row["id"],
                    )
                    await work.commit()
            else:
                row = await work.connection.fetchrow(
                    """SELECT d.id,d.configuration FROM file_locations l
                       JOIN file_destinations d ON (d.space_id,d.id)=(l.space_id,l.destination_id)
                       WHERE l.id=$1""",
                    file,
                )
        if row is None:
            return self.local
        try:
            vault = self.vault
            if vault is None:
                vault = await asyncio.to_thread(Vault.load)
            config = unseal(vault, space, row["id"], row["configuration"])
            validate(config)
            return EncryptedAdapter(RemoteFiles(config), vault, self._begin_put)
        except (KeyError, ValueError, OSError):
            raise OSError("File storage unavailable.") from None

    async def save(
        self, space: UUID, key: str, chunks: AsyncIterator[bytes], limit: int
    ) -> SavedFile:
        adapter = await self._resolve(space, key, new=True)
        try:
            saved = await adapter.save(space, key, chunks, limit)
            if saved.remote:
                async with self._scope(space).begin() as work:
                    if not await work.connection.fetchval(
                        """UPDATE file_locations SET writing=false
                           WHERE id=$1 AND NOT claimed AND writing RETURNING true""",
                        file_id(space, key),
                    ):
                        raise OSError("The remote upload expired.")
                    await work.commit()
            return saved
        except BaseException:
            if adapter is not self.local:
                with suppress(OSError):
                    await asyncio.shield(self.delete(space, key))
            raise

    async def _begin_put(self, space: UUID, file: UUID) -> None:
        # A slow incoming stream must not start a write after its reservation expired.
        async with self._scope(space).begin() as work:
            if not await work.connection.fetchval(
                """UPDATE file_locations SET writing=true,cleanup_after=now()+interval '1 day'
                   WHERE id=$1 AND NOT claimed AND cleanup_after>now() RETURNING true""",
                file,
            ):
                raise OSError("The remote upload expired.")
            await work.commit()

    async def keep(self, work: TenantWork, file: UUID, saved: SavedFile) -> None:
        """Commit the remote reservation in the same transaction as the file row."""
        if saved.remote and not await work.connection.fetchval(
            """UPDATE file_locations SET cleanup_after=NULL
               WHERE id=$1 AND NOT writing AND NOT claimed AND cleanup_after>now() RETURNING true""",
            file,
        ):
            raise OSError("The remote upload expired.")

    @asynccontextmanager
    async def open(self, space: UUID, key: str, limit: int) -> AsyncIterator[Path | None]:
        adapter = await self._resolve(space, key)
        async with adapter.open(space, key, limit) as path:
            yield path

    async def delete(self, space: UUID, key: str) -> None:
        adapter = await self._resolve(space, key)
        await adapter.delete(space, key)
        if adapter is self.local:
            return
        async with self._scope(space).begin() as work:
            await work.connection.execute(
                # A timed-out PUT can arrive after a successful DELETE. Leave the receipt
                # for a second delete after the write timeout, including when DELETE saw 404.
                "DELETE FROM file_locations WHERE id=$1 AND (NOT writing OR claimed)",
                file_id(space, key),
            )
            await work.commit()
