"""Claim root runs and execute up to ``RunOptions.workers`` of them at once.

One loop claims for every slot: each call to ``sys.claim_runs`` writes an audit row, so an idle
worker asks once per poll interval, not once per slot. It wakes at once when a run is queued
(the ``drover_runs`` notification) and when one of its own runs ends; the poll is only the
fallback for a lost notification and for leases that expire.

A run gives its slot up when it has ended, before its memory write and its summary, so a queued
message does not wait for another run's. As many runs as there are slots may be followed up beside
them. A run that ends while that many are keeps its slot until one is through, so this work is
bounded, and none is dropped. In one conversation it is done in the order the runs ended.
"""

import asyncio
import logging
import socket
from uuid import UUID, uuid4

from drover.data import DatabasePool
from drover.worker.execute import Runner
from drover.worker.ledger import Claim, Claimed, LeaseLost, claim_runs, load_claim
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
        self._followed_up = asyncio.Semaphore(self.options.workers)
        # The run of each conversation that ended last and is still followed up.
        self._following: dict[UUID, asyncio.Task[None]] = {}
        # A new name for every start, so a restarted worker never mistakes an old lease for its own.
        self.worker_id = f"{socket.gethostname()}/{uuid4().hex}"

    @property
    def running(self) -> int:
        return len(self._running)

    async def run(self) -> None:
        """Dispatch until cancelled.

        Cancelling is the worker stopping: nothing more is claimed, every execution is cancelled
        and releases its run for the next worker, the work after ended runs is cancelled, and this
        returns once they and the listener have ended. A summary cut off is written after a later
        run; the words of a run whose memory write was cut off are not remembered.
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
            task.add_done_callback(self._free)
        return len(claimed) == free

    def _free(self, task: asyncio.Task[None]) -> None:
        """Give the slot up, once: every wake asks for runs, and asking writes an audit row."""
        if task in self._running:
            self._running.remove(task)
            self.signal.wake()

    async def _execute(self, run: Claimed) -> None:
        try:
            claim = await load_claim(self.pool, run, self.worker_id)
            await self.runner.run(claim)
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
        else:
            await self._follow_up(claim)

    async def _follow_up(self, claim: Claim) -> None:
        """What follows the run this task has executed, outside its slot once there is room."""
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("A run is followed up in the task that executed it")
        async with self._followed_up:
            before = self._following.get(claim.thread)
            self._following[claim.thread] = task
            self._free(task)
            try:
                if before is not None:
                    await asyncio.wait({before})
                await self.runner.follow_up(claim)
            finally:
                if self._following.get(claim.thread) is task:
                    del self._following[claim.thread]
