"""Bounded worker lifecycle for expired and retiring sandbox rows."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.sandboxes.protocol import Handle, SandboxProvider
from drover.sandboxes.runtime import SandboxBusy, sandbox_operation
from drover.vault import Vault

_KIND = "sandbox_token"


class SandboxSweeper:
    def __init__(
        self,
        system_pool: DatabasePool,
        tenant_pool: DatabasePool,
        vault: Vault,
        provider: SandboxProvider,
    ) -> None:
        self._system = system_pool
        self._tenant = tenant_pool
        self._vault = vault
        self._provider = provider

    async def sweep(self, *, limit: int = 100) -> int:
        if not 1 <= limit <= 1000:
            raise ValueError("Sweep limit must be from 1 through 1000.")
        now = datetime.now(UTC)
        async with self._system.acquire() as connection:
            due = await connection.fetch(
                "SELECT * FROM sys.sandboxes_to_sweep($1,$2,$3,$4)",
                now,
                now - timedelta(minutes=10),
                limit,
                not self._provider.capabilities.pauses_on_own,
            )
        finished = 0
        for item in due:
            if await self._one(item["space_id"], item["sandbox_id"], now):
                finished += 1
        return finished

    async def _one(self, space: UUID, identifier: UUID, now: datetime) -> bool:
        # Tidying up never waits for a sandbox in use and never queues behind its commands.
        try:
            async with sandbox_operation(self._tenant, space, identifier, idle_only=True):
                return await self._one_locked(space, identifier, now)
        except SandboxBusy:
            return False

    async def _one_locked(self, space: UUID, identifier: UUID, now: datetime) -> bool:
        scope = TenantScope(self._tenant.raw_pool, TenantContext(space_id=space))
        async with scope.begin() as work:
            row = await work.connection.fetchrow(
                "SELECT * FROM sandboxes WHERE id=$1 FOR UPDATE", identifier
            )
            if row is None:
                return False
            action = _action(row, now)
            if action is None:
                return False
            handle = await self._handle(work, space, row)
        if action == "abandon":
            await self._mark_destroyed(space, identifier, row["access_secret_id"])
            return True
        if handle is None:
            return False
        if action == "pause":
            await self._provider.pause(handle)
            await self._mark_paused(space, identifier, row["provider_sandbox_id"])
            return True
        await self._provider.destroy(handle)
        await self._mark_destroyed(space, identifier, row["access_secret_id"])
        return True

    async def _handle(self, work: TenantWork, space: UUID, row: asyncpg.Record) -> Handle | None:
        if not row["provider_sandbox_id"] or not row["access_secret_id"]:
            return None
        token = await self._vault.reveal(work, space, row["access_secret_id"], _KIND)
        return Handle(row["provider_sandbox_id"], space, row["owner_bot_id"], token)

    async def _mark_paused(self, space: UUID, identifier: UUID, provider_id: str) -> None:
        async with TenantScope(
            self._tenant.raw_pool, TenantContext(space_id=space)
        ).begin() as work:
            await work.connection.execute(
                """UPDATE sandboxes SET state='paused',expires_at=NULL
                WHERE id=$1 AND state='running' AND provider_sandbox_id=$2""",
                identifier,
                provider_id,
            )
            await work.commit()

    async def _mark_destroyed(self, space: UUID, identifier: UUID, secret_id: UUID | None) -> None:
        async with TenantScope(
            self._tenant.raw_pool, TenantContext(space_id=space)
        ).begin() as work:
            changed = await work.connection.fetchval(
                """UPDATE sandboxes SET state='destroyed',access_secret_id=NULL,
                expires_at=NULL,retire_after=NULL WHERE id=$1
                AND state IN ('creating','retiring') RETURNING true""",
                identifier,
            )
            if changed and secret_id:
                await work.connection.execute(
                    "DELETE FROM secrets WHERE id=$1 AND kind=$2", secret_id, _KIND
                )
            await work.commit()


def _action(row: asyncpg.Record, now: datetime) -> str | None:
    if row["state"] == "creating" and not row["provider_sandbox_id"]:
        return "abandon"
    if row["state"] == "retiring" and row["retire_after"] and row["retire_after"] <= now:
        return "destroy"
    if row["state"] == "running" and row["expires_at"] and row["expires_at"] <= now:
        return "pause"
    return None
