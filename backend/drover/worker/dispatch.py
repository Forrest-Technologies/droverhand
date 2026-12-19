"""Claim root runs and execute up to ``RunOptions.workers`` of them at once.

One loop claims for every slot: each call to ``sys.claim_runs`` writes an audit row, so an idle
worker asks once per poll interval, not once per slot. It wakes at once when a run is queued
(the ``drover_runs`` notification) and when one of its own runs ends; the poll is only the
fallback for a lost notification and for leases that expire.
"""

import asyncio
import logging
import socket
from uuid import uuid4

from drover.data import DatabasePool
from drover.worker.execute import Runner
from drover.worker.ledger import Claimed, LeaseLost, claim_runs, load_claim
from drover.worker.options import RunOptions
from drover.worker.stream import Sleep

_LOG = logging.getLogger(__name__)


class RunSignal:
    """There may be a run to claim. Signals collapse: one pending wake is enough."""

    def __init__(self) -> None:
        self._wake = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    async def wait(self, seconds: float) -> None:
        """Return when woken, or after ``seconds`` at the latest."""
        try:
            async with asyncio.timeout(seconds):
                await self._wake.wait()
        except TimeoutError:
            pass
        self._wake.clear()


class Dispatcher:
    def __init__(
        self,
        pool: DatabasePool,
        runner: Runner,
        options: RunOptions | None = None,
        *,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self.pool = pool
        self.runner = runner
        self.options = options or runner.options
        self.signal = RunSignal()
        self._sleep = sleep
        self._running: set[asyncio.Task[None]] = set()
        # A new name for every start, so a restarted worker never mistakes an old lease for its own.
        self.worker_id = f"{socket.gethostname()}/{uuid4().hex}"

    @property
    def running(self) -> int:
        return len(self._running)

    async def run(self) -> None:
        """Dispatch until cancelled.

        Cancelling is the worker stopping: nothing more is claimed, every execution is cancelled
        and releases its run for the next worker, and this returns once they and the listener
        have ended.
        """
        _LOG.info("Run dispatcher %s started with %d workers", self.worker_id, self.options.workers)
        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(self._listen(), name="run-wakes")
                while True:
                    if not await self._claim_and_start(tasks):
                        await self.signal.wait(self.options.poll_interval)
        finally:
            _LOG.info("Run dispatcher %s stopped", self.worker_id)

    async def _listen(self) -> None:
        try:
            await self.pool.job_wakes.listen_for_runs(self.signal.wake)
        except Exception as error:  # noqa: BLE001 - without a listener the poll still finds work.
            _LOG.warning(
                "Run dispatcher %s cannot listen for runs (%s); polling only",
                self.worker_id,
                type(error).__name__,
            )

    async def _claim_and_start(self, tasks: asyncio.TaskGroup) -> bool:
        """True when every free slot got a run, so there may be more to claim right away."""
        free = self.options.workers - len(self._running)
        if free <= 0:
            return False
        try:
            claimed = await claim_runs(self.pool, self.worker_id, free)
        except Exception as error:  # noqa: BLE001 - the dispatcher outlives any failed claim.
            _LOG.error("Claiming runs failed (%s); trying again shortly", type(error).__name__)
            await self._sleep(self.options.claim_retry_delay)
            return False
        for run in claimed:
            # Tracked by execution, not by run: a run this worker still executes can be claimed
            # again after its lease lapsed, and the stale execution, which stops at its next
            # write, must not free the new one's slot.
            task = tasks.create_task(self._execute(run), name=f"run-{run.run}")
            self._running.add(task)
            task.add_done_callback(self._ended)
        return len(claimed) == free

    def _ended(self, task: asyncio.Task[None]) -> None:
        self._running.discard(task)
        self.signal.wake()

    async def _execute(self, run: Claimed) -> None:
        try:
            claim = await load_claim(self.pool, run, self.worker_id)
            await self.runner.run_claimed(claim)
        except LeaseLost:
            _LOG.warning(
                "Run %s was taken over by another worker; this one stops without writing", run.run
            )
        except Exception as error:  # noqa: BLE001 - one run's failure never ends the dispatcher.
            # The run keeps its lease until it expires; the next claim takes it over as another attempt.
            _LOG.error(
                "Run %s stopped on an error the runner did not handle (%s)",
                run.run,
                type(error).__name__,
            )
