"""Supervise independent dispatch and maintenance loops in the worker process."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

import asyncpg

from drover.files.cleanup import UploadCleanup
from drover.files.settings import FileSettings
from drover.worker.runtime import Runtime

_LOG = logging.getLogger(__name__)


async def periodic(job: Callable[[], Awaitable[object]], interval: float) -> None:
    while True:
        try:
            await job()
        except (asyncpg.PostgresError, OSError) as error:
            _LOG.warning("Background job will retry after %s", type(error).__name__)
        await asyncio.sleep(interval)


async def serve(runtime: Runtime) -> None:
    cleanup = UploadCleanup(runtime.pool, FileSettings.from_environment())
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(runtime.serve(), name="runs")
        tasks.create_task(periodic(cleanup.sweep, 60), name="upload-cleanup")
