"""Space-owned destinations. Bind the address and credentials together in the vault."""

import asyncio
import json
import os
from collections.abc import AsyncIterator
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files.remote import RemoteConfig, RemoteFiles, validate
from drover.files.storage import LocalFiles, UnsafeStorageError, storage_key
from drover.http import Problem
from drover.vault import Vault

_KIND = "file_destination"
_SHARED = UUID(int=0)


def unseal(vault: Vault, space: UUID, destination: UUID, configuration: bytes) -> RemoteConfig:
    value = vault.open(space, destination, _SHARED, _KIND, configuration)
    return RemoteConfig(**json.loads(value))


def _address(config: RemoteConfig) -> RemoteConfig:
    return replace(config, access_key="", secret="")


class Destinations:
    def __init__(
        self, pool: DatabasePool, vault: Vault, space: UUID, user: UUID, root: Path
    ) -> None:
        self.scope = TenantScope(pool.raw_pool, TenantContext(space, user))
        self.space = space
        self.vault = vault
        self.local = LocalFiles(root)
        self.user = user

    async def current(self) -> RemoteConfig:
        async with self.scope.begin() as work:
            row = await work.connection.fetchrow(
                "SELECT id,configuration FROM file_destinations WHERE active"
            )
        if row is None:
            return RemoteConfig(kind="local")
        return _address(unseal(self.vault, self.space, row["id"], row["configuration"]))

    async def check(self, config: RemoteConfig) -> None:
        if config.kind == "local":
            if config != RemoteConfig(kind="local"):
                raise ValueError("Local storage needs no connection details.")
            key = storage_key(self.space, uuid4())
            sample = os.urandom(32)

            async def probe() -> AsyncIterator[bytes]:
                yield sample

            try:
                await self.local.save(self.space, key, probe(), len(sample))
                try:
                    path = self.local.path(self.space, key)
                    if path is None or await asyncio.to_thread(path.read_bytes) != sample:
                        raise OSError("Storage verification failed.")
                finally:
                    await asyncio.to_thread(self.local.delete, self.space, key)
            except UnsafeStorageError:
                raise OSError("File storage unavailable.") from None
            return
        validate(config)
        remote = RemoteFiles(config)
        key = storage_key(self.space, uuid4())
        with TemporaryDirectory() as folder:
            source = Path(folder) / "probe"
            target = Path(folder) / "result"
            sample = os.urandom(32)
            source.write_bytes(sample)
            try:
                async with asyncio.timeout(30):
                    await remote.put(key, source)
                    if (
                        not await remote.get(key, target, len(sample))
                        or target.read_bytes() != sample
                    ):
                        raise OSError("Storage verification failed.")
            finally:
                async with asyncio.timeout(15):
                    await remote.delete(key)

    async def select(self, config: RemoteConfig) -> None:
        await self.check(config)
        async with self.scope.begin() as work:
            db = work.connection
            await db.fetchval("SELECT id FROM spaces WHERE id=$1 FOR UPDATE", self.space)
            if not await db.fetchval(
                """SELECT true FROM memberships WHERE space_id=$1 AND user_id=$2
                   AND role IN ('owner','admin') FOR SHARE""",
                self.space,
                self.user,
            ):
                raise Problem(403)
            await db.execute("UPDATE file_destinations SET active=false WHERE active")
            if config.kind != "local":
                destination = uuid4()
                # Re-entering the same address rotates credentials for earlier objects too.
                for row in await db.fetch("SELECT id,configuration FROM file_destinations"):
                    previous = unseal(self.vault, self.space, row["id"], row["configuration"])
                    if _address(previous) == _address(config):
                        destination = row["id"]
                        break
                sealed = self.vault.seal(
                    self.space, destination, _SHARED, _KIND, json.dumps(asdict(config))
                )
                await db.execute(
                    """INSERT INTO file_destinations(space_id,id,configuration,active)
                       VALUES($1,$2,$3,true) ON CONFLICT(space_id,id)
                       DO UPDATE SET configuration=excluded.configuration,active=true""",
                    self.space,
                    destination,
                    sealed,
                )
            await work.commit()
