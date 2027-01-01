"""Share a public price snapshot across processes without I/O on model calls."""

import asyncio
import logging
from datetime import datetime

import aiohttp

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.providers import model_prices

_LOG = logging.getLogger(__name__)
version: datetime | None = None


async def load(pool: DatabasePool) -> None:
    global version
    async with TenantScope(pool.raw_pool, TenantContext()).begin() as work:
        row = await work.connection.fetchrow(
            """SELECT prices,changed_at FROM model_price_cache
               WHERE changed_at IS DISTINCT FROM $1::timestamptz""",
            version,
        )
    if row:
        model_prices.book = model_prices.codec.validate_json(row["prices"])
        version = row["changed_at"]


async def refresh(pool: DatabasePool) -> None:
    """Only one worker downloads the catalog. Leave the last good copy on failure."""
    scope = TenantScope(pool.raw_pool, TenantContext())
    async with scope.begin() as work:
        claimed = await work.connection.fetchval(
            """UPDATE model_price_cache SET next_fetch=now()+interval '15 minutes'
               WHERE next_fetch<=now() RETURNING next_fetch"""
        )
        await work.commit()
    if claimed:
        try:
            prices = await model_prices.fetch()
        except (TypeError, ValueError, OSError, aiohttp.ClientError, RecursionError) as error:
            _LOG.warning(
                "Public prices unavailable (%s). Keeping cached prices.", type(error).__name__
            )
        else:
            data = model_prices.codec.dump_json(prices).decode()
            async with scope.begin() as work:
                await work.connection.execute(
                    """UPDATE model_price_cache SET prices=prices || $1::jsonb,
                          changed_at=CASE WHEN prices<>(prices || $1::jsonb) THEN now() ELSE changed_at END,
                          next_fetch=now()+interval '24 hours'
                       WHERE next_fetch=$2""",
                    data,
                    claimed,
                )
                await work.commit()
    await load(pool)


async def follow(pool: DatabasePool) -> None:
    """API processes read the worker's cache without contacting the public service."""
    while True:
        await asyncio.sleep(60)
        try:
            await load(pool)
        except Exception as error:  # noqa: BLE001 - an unavailable cache must not stop API service.
            _LOG.warning("Could not reload model prices (%s)", type(error).__name__)
