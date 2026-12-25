"""One paired computer's connection: send state, claim jobs, run up to eight at once."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Sequence
from typing import Final, cast

import aiohttp

from drover.connector_cli.api import ConnectorApi, TokenStoreLike
from drover.connector_cli.errors import (
    ConnectorRefusedError,
    ConnectorRemovedError,
    JobCancelledError,
)
from drover.connector_cli.folder_guard import FolderGuard
from drover.connector_cli.local_jobs import LocalJobs
from drover.connector_cli.local_process import POSIX_SHELL, StartedCallback
from drover.connector_cli.logger import Logger, NullLogger
from drover.connector_cli.models import (
    ConnectorSettings,
    JobAssignment,
    JobOutcome,
)
from drover.connector_cli.screens import (
    ROUTINE_SCREEN_SENTENCE,
    SCREEN_JOB_KINDS,
    ScreenCaller,
    ScreenHost,
)

MAX_JOBS: Final = 8
ROUTINES_OFF_SENTENCE: Final = "This computer does not let routines use it. Its person can allow that where the connector runs."
SHARED_OFF_SENTENCE: Final = (
    "This computer does not take work from shared conversations. "
    "Its person can allow that where the connector runs."
)
HEARTBEAT_EVERY: Final = 15.0
RETRY_AFTER: Final = 5.0
# A picture for the conversation is worth nothing when it comes late.
FRAME_SECONDS: Final = 10.0

_UNREACHABLE = (aiohttp.ClientError, TimeoutError, OSError)


class ConnectorLoop:
    def __init__(
        self,
        api: ConnectorApi,
        settings: ConnectorSettings,
        guard: FolderGuard,
        store: TokenStoreLike,
        logger: Logger | None = None,
        *,
        retry_after: float = RETRY_AFTER,
        heartbeat_every: float = HEARTBEAT_EVERY,
        screen: ScreenHost | None = None,
        started: StartedCallback | None = None,
        shell: Sequence[str] = POSIX_SHELL,
    ) -> None:
        self._api = api
        self._settings = settings
        self._guard = guard
        self._store = store
        self._logger: Logger = logger or NullLogger()
        self._retry_after = retry_after
        self._heartbeat_every = heartbeat_every
        self._screen = screen
        self._started = started
        self._shell = shell
        self._caller: ScreenCaller | None = None
        self._failed_claims = 0
        self._framing: asyncio.Task[None] | None = None
        self._steps = self._framed_step = 0

    async def run(self, stop: asyncio.Event | None = None) -> None:
        stopping = stop or asyncio.Event()
        running: set[asyncio.Task[None]] = set()
        try:
            await self._api.send_state(await self._state())
            while not stopping.is_set():
                while len(running) >= MAX_JOBS and not stopping.is_set():
                    await _wait_for_capacity(running, stopping)
                if stopping.is_set():
                    break
                job = await self._claim_or_wait(stopping)
                if job is None:
                    continue
                if stopping.is_set():
                    break
                task = asyncio.create_task(self._handle(job))
                running.add(task)
                task.add_done_callback(running.discard)
        except ConnectorRemovedError:
            await self._store.delete()
            raise
        finally:
            for task in list(running):
                if not task.done():
                    task.cancel()
            if running:
                await asyncio.gather(*running, return_exceptions=True)
            if self._framing is not None:
                self._framing.cancel()
                await asyncio.gather(self._framing, return_exceptions=True)
            if stopping.is_set():
                self._logger.info("The connector stopped.")

    async def _state(self) -> dict[str, object]:
        screen_value: object = None
        if self._screen is not None:
            credential = await self._store.load()
            if credential is None:
                raise ConnectorRemovedError()
            self._caller = ScreenCaller(
                connector_id=credential.connector_id,
                connector_name=credential.connector_name,
                account_name=credential.account_name,
            )
            screen_value = await self._screen.offered()
        return {
            "folders": [
                {"name": folder.name, "path": folder.path} for folder in self._guard.folders
            ],
            "agents": list(self._settings.agents),
            "version": self._settings.version,
            "allowRoutines": self._settings.allow_routines,
            "allowShared": self._settings.allow_shared,
            "screen": screen_value,
        }

    async def _claim_or_wait(self, stopping: asyncio.Event) -> JobAssignment | None:
        claim_task = asyncio.create_task(self._api.claim())
        stop_task = asyncio.create_task(stopping.wait())
        try:
            done, pending = await asyncio.wait(
                {claim_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if stop_task in done and stop_task.result():
                if claim_task in done and not claim_task.cancelled():
                    claim_task.exception()
                return None
            try:
                job = claim_task.result()
            except _UNREACHABLE as error:
                self._failed_claims += 1
                self._logger.warning(f"The server could not be reached. Trying again. ({error})")
                if self._failed_claims > 1:
                    await _sleep_or_stop(self._retry_after, stopping)
                return None
            self._failed_claims = 0
            return job
        finally:
            for task in (claim_task, stop_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(claim_task, stop_task, return_exceptions=True)

    async def _handle(self, job: JobAssignment) -> None:
        self._logger.info(_describe(job))
        refusal = self._refusal(job)
        if refusal is not None:
            self._logger.info(f"  refused: {refusal}")
            try:
                await self._api.result(job, JobOutcome({"error": refusal}, True))
            except _UNREACHABLE as error:
                self._logger.warning(f"  the server could not be reached ({error})")
            except ConnectorRemovedError as error:
                self._logger.warning(f"  {ConnectorRemovedError.SENTENCE} ({error})")
            except ConnectorRefusedError as error:
                self._logger.warning(f"  the server refused: {error}")
            return
        execution = asyncio.create_task(self._execute(job))
        beat_stop = asyncio.Event()
        heartbeat = asyncio.create_task(self._beat(job, execution, beat_stop))
        try:
            try:
                outcome = await execution
                # What follows can take longer for this step than for the next one.
                self._steps += 1
                step = self._steps
            except asyncio.CancelledError:
                if not execution.done():
                    execution.cancel()
                    await asyncio.gather(execution, return_exceptions=True)
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    raise
                self._logger.info("  stopped")
                return
            except JobCancelledError:
                self._logger.info("  stopped")
                return
            except ConnectorRemovedError as error:
                self._logger.warning(f"  {ConnectorRemovedError.SENTENCE} ({error})")
                return
            except (aiohttp.ClientError, OSError, TimeoutError) as error:
                self._logger.warning(f"  the server could not be reached ({error})")
                return
        finally:
            beat_stop.set()
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
        try:
            await self._api.result(job, outcome)
        except ConnectorRemovedError as error:
            self._logger.warning(f"  {ConnectorRemovedError.SENTENCE} ({error})")
        except ConnectorRefusedError as error:
            self._logger.warning(f"  the server refused: {error}")
        except _UNREACHABLE as error:
            self._logger.warning(f"  the server could not be reached ({error})")
        else:
            if outcome.frame is not None and step > self._framed_step:
                self._framed_step = step
                # A slow connection must not hold up the next job, and only the newest step counts.
                if self._framing is not None:
                    self._framing.cancel()
                self._framing = asyncio.create_task(self._send_frame(job, outcome.frame))

    async def _send_frame(
        self, job: JobAssignment, take: Callable[[], Awaitable[bytes | None]]
    ) -> None:
        """The step is over and answered, so a picture that cannot be sent changes nothing."""
        with contextlib.suppress(*_UNREACHABLE):
            async with asyncio.timeout(FRAME_SECONDS):
                picture = await take()
                if picture is not None:
                    await self._api.frame(job, picture)

    async def _execute(self, job: JobAssignment) -> JobOutcome:
        jobs = LocalJobs(
            self._guard,
            screen=self._screen,
            caller=self._caller,
            started=self._started,
            shell=self._shell,
        )

        async def send_output(stream: str, text: str) -> None:
            try:
                sent = await self._api.output(job, stream, text)
            except ConnectorRemovedError:
                raise
            except _UNREACHABLE as error:
                raise JobCancelledError() from error
            if not sent:
                raise JobCancelledError()

        return await jobs.do(job.kind, job.request, send_output)

    async def _beat(
        self,
        job: JobAssignment,
        execution: asyncio.Task[JobOutcome],
        stop: asyncio.Event,
    ) -> None:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=self._heartbeat_every)
                return
            except TimeoutError:
                pass
            try:
                keep = await self._api.heartbeat(job)
            except ConnectorRemovedError:
                execution.cancel()
                return
            except _UNREACHABLE as error:
                self._logger.warning(f"The server could not be reached. ({error})")
                continue
            if not keep:
                execution.cancel()
                return

    def _refusal(self, job: JobAssignment) -> str | None:
        if job.unattended and job.kind in SCREEN_JOB_KINDS:
            return ROUTINE_SCREEN_SENTENCE
        if job.unattended and not self._settings.allow_routines:
            return ROUTINES_OFF_SENTENCE
        if job.shared and not self._settings.allow_shared:
            return SHARED_OFF_SENTENCE
        return None


async def _wait_for_capacity(running: set[asyncio.Task[None]], stopping: asyncio.Event) -> None:
    stop_task = asyncio.create_task(stopping.wait())
    try:
        await asyncio.wait({*running, stop_task}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        stop_task.cancel()
        await asyncio.gather(stop_task, return_exceptions=True)


async def _sleep_or_stop(seconds: float, stopping: asyncio.Event) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stopping.wait(), timeout=max(seconds, 0))


def _describe(job: JobAssignment) -> str:
    request: dict[str, object] = (
        cast("dict[str, object]", job.request) if isinstance(job.request, dict) else {}
    )
    what: object = None
    if job.kind in SCREEN_JOB_KINDS:
        what = None
    elif job.kind == "run":
        what = request.get("command")
    elif job.kind == "agent":
        agent = request.get("agent")
        what = agent if isinstance(agent, str) else "the first agent"
    else:
        what = request.get("path")
    if not isinstance(what, str):
        line = job.kind
    else:
        safe = what.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
        line = f"{job.kind}: {safe}"
    return line if len(line) <= 120 else f"{line[:117]}..."
