"""Supervise independent dispatch and maintenance loops in the worker process."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack

import asyncpg

from drover.files.cleanup import UploadCleanup
from drover.files.settings import FileSettings
from drover.memory.honcho import Honcho
from drover.memory.retry import ForgetRetry
from drover.push.channel import Channel
from drover.push.jobs import PushQueue
from drover.sandboxes import SandboxBroker, SandboxSweeper
from drover.sandboxes.host import sandbox_host
from drover.schedules import InitiativeDispatcher, ScheduleDispatcher
from drover.status import CHANNEL
from drover.worker.feed import MemoryFeed
from drover.worker.renewal import SignInRenewal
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
    async with AsyncExitStack() as resources, asyncio.TaskGroup() as tasks:
        provider = await resources.enter_async_context(
            sandbox_host(runtime.pool, runtime.policy, listen=False)
        )
        if provider:
            runtime.sandbox = SandboxBroker(runtime.pool, runtime.vault, provider, runtime.policy)
        memory = Honcho.load(runtime.policy)
        if memory:
            resources.push_async_callback(memory.transport.aclose)
            runtime.memory = MemoryFeed(runtime.pool, memory)
            retry = ForgetRetry(runtime.pool, memory)
            tasks.create_task(periodic(retry.sweep, 3600), name="memory-forget")
        renewal = SignInRenewal(runtime.pool, runtime.vault, runtime.policy)
        tasks.create_task(periodic(renewal.renew_models, 3600), name="model-sign-in-renewal")
        if runtime.policy.enabled("AllowToolConnections"):
            tasks.create_task(
                periodic(renewal.renew_tools, renewal.tool_interval_seconds),
                name="tool-sign-in-renewal",
            )
        channel = Channel.load()
        push = PushQueue(runtime.pool, channel) if channel else None
        if push:
            tasks.create_task(push.serve(), name="push")
        tasks.create_task(runtime.serve(push), name="runs")
        tasks.create_task(periodic(cleanup.sweep, 60), name="upload-cleanup")
        if provider is not None:
            sweeper = SandboxSweeper(runtime.pool, runtime.pool, runtime.vault, provider)
            tasks.create_task(periodic(sweeper.sweep, 30), name="sandbox-cleanup")
        schedules = ScheduleDispatcher(runtime.pool, runtime.policy)

        async def dispatch() -> None:
            await schedules.run_due()
            if runtime.policy.enabled("SpaceAdminsSeeServerStatus"):
                async with runtime.pool.acquire() as db:
                    await db.execute("SELECT pg_notify($1,'ok')", CHANNEL)

        tasks.create_task(periodic(dispatch, 30), name="schedules")
        if runtime.policy.enabled("AllowInitiative"):
            initiative = InitiativeDispatcher(runtime.pool, runtime.policy)
            tasks.create_task(periodic(initiative.run_due, 30), name="initiative")
