"""Advance one disposable pairing to expiry without waiting ten minutes."""

import asyncio
import os
import sys
from uuid import UUID

import asyncpg

from drover.data.roles import APPLICATION_ROLE
from drover.data.tenancy import TenantContext, TenantScope


async def expire(space: UUID, user: UUID, connector: UUID) -> None:
    async with (
        asyncpg.create_pool(
            host="127.0.0.1",
            port=int(os.environ["Database__Port"]),
            user=APPLICATION_ROLE,
            password=os.environ["Database__AppPassword"],
            database="postgres",
            min_size=1,
            max_size=1,
        ) as pool,
        TenantScope(pool, TenantContext(space_id=space, user_id=user)).begin() as work,
    ):
        result = await work.connection.execute(
            """UPDATE connectors SET pairing_expires_at = now() - interval '1 second'
                   WHERE id = $1 AND paired_at IS NULL AND pairing_expires_at > now()""",
            connector,
        )
        if result != "UPDATE 1":
            raise RuntimeError("Expected one unused pairing in the sample space.")
        await work.commit()


if __name__ == "__main__":
    asyncio.run(expire(UUID(sys.argv[1]), UUID(sys.argv[2]), UUID(sys.argv[3])))
