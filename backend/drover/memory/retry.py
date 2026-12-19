"""Retry forget requests without holding a database transaction during network I/O."""

import asyncio
import logging
from typing import Protocol
from uuid import UUID

import aiohttp
import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope


class ForgetProvider(Protocol):
    @property
    def timeout(self) -> int: ...

    async def forget(self, space: UUID, person: UUID, thread: UUID | None) -> None: ...


class ForgetRetry:
    def __init__(self, pool: DatabasePool, provider: ForgetProvider) -> None:
        self.pool = pool
        self.provider = provider

    async def sweep(self) -> int:
        async with self.pool.acquire() as db:
            due = await db.fetch(
                "SELECT * FROM sys.memory_forget_requests_due(now()-interval '30 minutes',100)"
            )
        done = 0
        for item in due:
            try:
                done += await self.one(item["space_id"], item["request_id"])
            except (
                OSError,
                ValueError,
                RecursionError,
                aiohttp.ClientError,
                asyncpg.PostgresError,
            ) as error:
                logging.getLogger(__name__).warning(
                    "Memory deletion deferred after %s", type(error).__name__
                )
        return done

    async def one(self, space: UUID, request: UUID) -> bool:
        scope = TenantScope(self.pool.raw_pool, TenantContext(space))
        async with scope.begin() as work:
            row = await work.connection.fetchrow(
                """UPDATE memory_forget_requests SET attempted_at=clock_timestamp()
                WHERE id=$1 AND space_id=$2 AND (attempted_at IS NULL OR attempted_at<now()-interval '30 minutes')
                RETURNING person_id,thread_id,attempted_at""",
                request,
                space,
            )
            if not row:
                return False
            await work.commit()
        async with asyncio.timeout(self.provider.timeout):
            await self.provider.forget(space, row["person_id"], row["thread_id"])
        async with scope.begin() as work:
            result = await work.connection.execute(
                "DELETE FROM memory_forget_requests WHERE id=$1 AND space_id=$2 AND attempted_at=$3",
                request,
                space,
                row["attempted_at"],
            )
            await work.commit()
        return result == "DELETE 1"
