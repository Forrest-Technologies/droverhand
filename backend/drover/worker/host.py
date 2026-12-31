"""Supervise independent dispatch and maintenance loops in the worker process."""

import asyncio
import logging
import os
import signal
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import AsyncExitStack

from drover.files.cleanup import UploadCleanup
from drover.files.settings import FileSettings
from drover.git.board import Feeds, adapters
from drover.meaning.indexer import MeaningIndexer
from drover.memory.registry import load_memory
from drover.memory.retry import ForgetRetry
from drover.models import price_cache
from drover.models.embeddings import EmbeddingOptions, EmbeddingService
from drover.providers import OutboundConnections
from drover.push.channel import Channel
from drover.push.expo_channel import ExpoPushChannel
from drover.push.expo_service import ExpoPushReceipts
from drover.push.jobs import PushQueue
from drover.sandboxes import SandboxBroker, SandboxSweeper
from drover.sandboxes.host import sandbox_host
from drover.schedules import InitiativeDispatcher, ScheduleDispatcher
from drover.status import CHANNEL
from drover.threads.search_backfill import SearchBackfill
from drover.websearch.tool import configured as web_search_configured
from drover.worker.feed import MemoryFeed
from drover.worker.options import RunOptions
from drover.worker.renewal import SignInRenewal
from drover.worker.runtime import Runtime
from drover.worker.summaries import ConversationSummarizer
from drover.worker.usage_prices import update_prices

_LOG = logging.getLogger(__name__)


async def periodic(
    job: Callable[[], Awaitable[object]],
    interval: float,
    *,
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
) -> None:
    """Run ``job`` every ``interval`` seconds for as long as the worker is up.

    No failure of one pass ends the loop: it is logged by type, never by message, which may
    carry what the pass was working on, and the next pass runs on time. Cancellation is not
    a failure and is never caught.
    """
    while True:
        try:
            await job()
        except Exception as error:  # noqa: BLE001 - no failed pass ends a worker loop.
            _LOG.warning(
                "Worker loop %s failed (%s); it runs again next time",
                _loop_name(),
                type(error).__name__,
            )
        await sleep(interval)


async def supervised(
    loop: Callable[[], Awaitable[object]],
    *,
    retry_seconds: float = 2.0,
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
) -> None:
    """Keep a loop that should never return running: one that fails is started again."""
    while True:
        try:
            await loop()
        except Exception as error:  # noqa: BLE001 - a loop that fails is started again.
            _LOG.error(
                "Worker loop %s ended (%s); starting it again", _loop_name(), type(error).__name__
            )
        await sleep(retry_seconds)


def _loop_name() -> str:
    task = asyncio.current_task()
    return task.get_name() if task else "unnamed"


def _stop_on_sigterm(stopping: asyncio.Event) -> None:
    """A service manager stops the worker with SIGTERM. Without this the process dies with its leases."""
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stopping.set)
    except (NotImplementedError, RuntimeError, ValueError):
        _LOG.info("This platform delivers no stop signal; leases lapse on their own")


async def serve(runtime: Runtime, stopping: asyncio.Event | None = None) -> None:
    """Run the worker's loops until ``stopping`` is set or SIGTERM arrives, then stop them."""
    if stopping is None:
        stopping = asyncio.Event()
        _stop_on_sigterm(stopping)
    await price_cache.load(runtime.pool)
    runtime.options = RunOptions.load(os.environ)
    # A malformed search address stops the worker here, as it stops the other server at start.
    web_search_configured()
    cleanup = UploadCleanup(runtime.pool, FileSettings.from_environment())
    async with AsyncExitStack() as resources, asyncio.TaskGroup() as group:
        # Closed after every loop has ended: a run may use them until it does.
        runtime.connections = OutboundConnections()
        resources.push_async_callback(runtime.connections.aclose)
        runtime.summaries = ConversationSummarizer(
            runtime.pool,
            runtime.vault,
            runtime.policy,
            options=runtime.options,
            connections=runtime.connections,
        )
        tasks = _Loops(group)
        provider = await resources.enter_async_context(
            sandbox_host(runtime.pool, runtime.policy, listen=False)
        )
        if provider:
            runtime.sandbox = SandboxBroker(runtime.pool, runtime.vault, provider, runtime.policy)
        memory = load_memory(runtime.policy)
        if memory:
            resources.push_async_callback(memory.aclose)
            runtime.memory = MemoryFeed(
                runtime.pool, memory, leads=runtime.policy.enabled("AllowInitiative")
            )
            retry = ForgetRetry(runtime.pool, memory)
            # A deleted conversation is asked to be forgotten within a minute; a request the service
            # did not take waits half an hour before it is sent again.
            tasks.create_task(periodic(retry.sweep, 60), name="memory-forget")
        renewal = SignInRenewal(runtime.pool, runtime.vault, runtime.policy)
        tasks.create_task(periodic(renewal.renew_models, 3600), name="model-sign-in-renewal")
        if runtime.policy.enabled("AllowToolConnections"):
            tasks.create_task(
                periodic(renewal.renew_tools, renewal.tool_interval_seconds),
                name="tool-sign-in-renewal",
            )
        channel = Channel.load(runtime.vault)
        expo = ExpoPushChannel() if runtime.policy.enabled("AllowExpoPush") else None
        push = (
            PushQueue(runtime.pool, channel, expo=expo, policy=runtime.policy, vault=runtime.vault)
            if (channel or expo)
            else None
        )
        if push:
            tasks.create_task(supervised(push.serve), name="push")
        if expo:
            receipts = ExpoPushReceipts(runtime.pool, expo, runtime.policy)
            tasks.create_task(periodic(receipts.check, 300), name="expo-push-receipts")
        tasks.create_task(supervised(lambda: runtime.serve(push)), name="runs")
        tasks.create_task(periodic(cleanup.sweep, 60), name="upload-cleanup")
        tasks.create_task(periodic(lambda: update_prices(runtime.pool), 60), name="usage-prices")
        # Work only after an upgrade: once every space is indexed, a pass is one index lookup.
        backfill = SearchBackfill(runtime.pool)
        tasks.create_task(periodic(backfill.sweep, 60), name="search-backfill")
        if runtime.policy.enabled("AllowMemorySearch"):
            embeddings = EmbeddingService(
                runtime.pool, runtime.vault, runtime.policy, EmbeddingOptions.load(os.environ)
            )
            # One statement a pass while no space has new text to index.
            indexer = MeaningIndexer(runtime.pool, runtime.policy, embeddings)
            tasks.create_task(periodic(indexer.sweep, 30), name="meaning-index")
        if provider is not None:
            sweeper = SandboxSweeper(runtime.pool, runtime.pool, runtime.vault, provider)
            tasks.create_task(periodic(sweeper.sweep, 30), name="sandbox-cleanup")
        if runtime.policy.enabled("AllowGitHostEvents") and runtime.policy.enabled(
            "AllowProjectBoards"
        ):
            feeds = Feeds(runtime.pool, runtime.policy, adapters())
            tasks.create_task(periodic(feeds.poll, 30), name="board-repositories")
        schedules = ScheduleDispatcher(runtime.pool, runtime.policy)

        async def dispatch() -> None:
            await schedules.run_due()
            if runtime.policy.enabled("SpaceAdminsSeeServerStatus"):
                async with runtime.pool.acquire() as db:
                    await db.execute("SELECT pg_notify($1,'ok')", CHANNEL)

        tasks.create_task(periodic(dispatch, 30), name="schedules")
        if runtime.policy.enabled("AllowInitiative"):
            initiative = InitiativeDispatcher(
                runtime.pool, runtime.policy, vault=runtime.vault, push=push
            )
            tasks.create_task(periodic(initiative.run_due, 30), name="initiative")
        # A loop that ends by failing cancels this wait and the other loops with it.
        await stopping.wait()
        _LOG.info("The worker is stopping")
        tasks.cancel()


class _Loops:
    """The worker's loops, so that a stop cancels each of them and the group waits them out."""

    def __init__(self, group: asyncio.TaskGroup) -> None:
        self._group = group
        self._started: list[asyncio.Task[None]] = []

    def create_task(self, loop: Coroutine[object, object, None], *, name: str) -> None:
        self._started.append(self._group.create_task(loop, name=name))

    def cancel(self) -> None:
        for task in self._started:
            task.cancel()
