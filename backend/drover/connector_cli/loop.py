"""One paired computer's connection: send state, claim jobs, run up to eight at once."""

from __future__ import annotations

import asyncio
import contextlib
import random
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from typing import Final, cast

import aiohttp

from drover.connector_cli.api import ConnectorApi, TokenStoreLike
from drover.connector_cli.errors import (
    ConnectorRefusedError,
    ConnectorRemovedError,
    JobCancelledError,
    ServerUnreachableError,
)
from drover.connector_cli.folder_guard import FolderGuard
from drover.connector_cli.local_jobs import LocalJobs
from drover.connector_cli.local_process import POSIX_SHELL, OutputCallback, StartedCallback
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
# With the half that _pause can add, still well under the minute after which the server shows a
# computer as not connected.
RETRY_MOST: Final = 20.0
# The server keeps a job for 45 seconds after its last heartbeat.
RESULT_TRIES: Final = 4
# The server takes 256 KiB in one part and keeps 1 MiB of a job. A character is at most 4 bytes, and
# one more read of 4096 bytes can come on top.
OUTPUT_PART_CHARACTERS: Final = 60 * 1024
OUTPUT_KEPT_BYTES: Final = 1024 * 1024
# A picture for the conversation is worth nothing when it comes late.
FRAME_SECONDS: Final = 10.0

_UNREACHABLE = (ServerUnreachableError, aiohttp.ClientError, TimeoutError, OSError)
# Receives whether the server can be reached, each time that changes.
ReachedCallback = Callable[[bool], None]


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
        reached: ReachedCallback | None = None,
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
        self._reached = reached
        self._is_reached: bool | None = None
        self._is_told = False
        # The server takes the state but still fails the claims.
        self._claims_fail = False
        self._failures = 0
        self._framing: asyncio.Task[None] | None = None
        self._steps = self._framed_step = 0

    async def run(self, stop: asyncio.Event | None = None) -> None:
        stopping = stop or asyncio.Event()
        running: set[asyncio.Task[None]] = set()
        try:
            while not stopping.is_set():
                if not self._is_told:
                    self._is_told = await self._ask(self._tell(), stopping) or False
                    continue
                while len(running) >= MAX_JOBS and not stopping.is_set():
                    await _wait_for_capacity(running, stopping)
                if stopping.is_set():
                    break
                job = await self._ask(self._api.claim(), stopping)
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

    async def _tell(self) -> bool:
        await self._api.send_state(await self._state())
        return True

    async def _ask[Answer](
        self, request: Coroutine[object, object, Answer], stopping: asyncio.Event
    ) -> Answer | None:
        """The server's answer, or None when the loop stops or has to ask again."""
        asked = asyncio.create_task(request)
        stop_task = asyncio.create_task(stopping.wait())
        try:
            done, pending = await asyncio.wait(
                {asked, stop_task}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if stop_task in done and stop_task.result():
                if asked in done and not asked.cancelled():
                    asked.exception()
                return None
            try:
                answer = asked.result()
            except _UNREACHABLE as error:
                self._failures += 1
                self._claims_fail |= self._is_told and self._failures > 2
                self._logger.warning(f"The server could not be reached. Trying again. ({error})")
                # One failure is often only a connection that the network dropped.
                if self._failures > 1:
                    # The state is answered at once, and a claim only when there is a job.
                    self._is_told = False
                    self._set_reached(False)
                    await _sleep_or_stop(_pause(self._failures - 1, self._retry_after), stopping)
                return None
            if self._is_told:
                # This answered a claim. An answer to the state alone does not end an outage in which
                # only the claims fail, or the pauses would never grow.
                self._failures = 0
                self._claims_fail = False
            if not self._claims_fail:
                self._set_reached(True)
            return answer
        finally:
            for task in (asked, stop_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(asked, stop_task, return_exceptions=True)

    def _set_reached(self, reached: bool) -> None:
        if reached is self._is_reached:
            return
        self._is_reached = reached
        if self._reached is not None:
            self._reached(reached)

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
            except (*_UNREACHABLE, ConnectorRefusedError) as error:
                self._logger.warning(f"  the server could not be reached ({error})")
                return
        finally:
            beat_stop.set()
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
        try:
            await self._send_result(job, outcome)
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

    async def _send_result(self, job: JobAssignment, outcome: JobOutcome) -> None:
        """Tries again after a short outage, so that it does not cost the work that was done."""
        for tried in range(1, RESULT_TRIES):
            try:
                return await self._api.result(job, outcome)
            except _UNREACHABLE as error:
                self._logger.warning(f"  the server could not be reached ({error})")
                await asyncio.sleep(_pause(tried, self._retry_after))
        await self._api.result(job, outcome)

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
            failures = 0
            while True:
                try:
                    if not await self._api.output(job, stream, text):
                        raise JobCancelledError()
                    return
                except _UNREACHABLE as error:
                    # The heartbeat ends the job when the server no longer wants it.
                    failures += 1
                    self._logger.warning(f"  the server takes no output now ({error})")
                    await asyncio.sleep(_pause(failures, self._retry_after))

        output = _Output(send_output)
        outcome = await jobs.do(job.kind, job.request, output.add)
        await output.finish()
        return outcome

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
            except (*_UNREACHABLE, ConnectorRefusedError) as error:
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


class _Output:
    """Gathers what a command writes and sends it in large parts, each stream in its own order.

    The server uses it only together with the result, and takes a limited number of parts a minute.
    """

    def __init__(self, send: OutputCallback) -> None:
        self._send = send
        self._parts: dict[str, str] = {}
        self._sent = 0

    async def add(self, stream: str, text: str) -> None:
        # The server would drop what comes after the most that it keeps, and says so in the result.
        if self._sent > OUTPUT_KEPT_BYTES:
            return
        self._parts[stream] = self._parts.get(stream, "") + text
        if len(self._parts[stream]) >= OUTPUT_PART_CHARACTERS:
            await self._send_part(stream)

    async def finish(self) -> None:
        for stream in list(self._parts):
            await self._send_part(stream)

    async def _send_part(self, stream: str) -> None:
        text = self._parts[stream]
        await self._send(stream, text)
        # Only now, because a command that runs out of time ends a part that is on its way.
        del self._parts[stream]
        self._sent += len(text.encode())


def _pause(failures: int, first: float) -> float:
    """Longer after each failure, and different for each computer when a server comes back."""
    return min(first * 2.0 ** min(failures - 1, 8), max(first, RETRY_MOST)) * random.uniform(1, 1.5)  # noqa: S311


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
