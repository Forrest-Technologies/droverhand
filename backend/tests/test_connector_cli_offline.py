"""Exercise the connector loop without a server or access to the computer."""

import asyncio
from unittest.mock import AsyncMock, Mock, call

import pytest

from drover.connector_cli.api import ConnectorApi, TokenStoreLike
from drover.connector_cli.folder_guard import FolderGuard
from drover.connector_cli.local_jobs import LocalJobs
from drover.connector_cli.local_process import OutputCallback
from drover.connector_cli.loop import ConnectorLoop
from drover.connector_cli.models import (
    ConnectorFolder,
    ConnectorSettings,
    JobAssignment,
    JobOutcome,
)


async def test_reconnect_resends_state_and_cancellation_leaves_the_next_job_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = ConnectorFolder("sample", "synthetic")
    guard = Mock(spec=FolderGuard, folders=(folder,))
    api = Mock(spec=ConnectorApi)
    stop = asyncio.Event()
    started = asyncio.Event()
    cancelled = asyncio.Event()
    reached: list[bool] = []
    first = JobAssignment("one", "a", "list_files", {}, False, False)
    second = JobAssignment("two", "b", "read_file", {}, False, False)
    outcome = JobOutcome({"text": "sample"}, False)
    claims = iter([None, None, first, second])

    async def claim() -> JobAssignment | None:
        job = next(claims, None)
        if job is None:
            if not cancelled.is_set():
                raise TimeoutError
            await stop.wait()
        if job is second:
            await cancelled.wait()
        return job

    async def heartbeat(job: JobAssignment) -> bool:
        if job == first:
            await started.wait()
            return False
        return True

    async def handle(kind: str, request: object, output: OutputCallback) -> JobOutcome:
        if kind == first.kind:
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
        return outcome

    async def result(job: JobAssignment, answer: JobOutcome) -> None:
        stop.set()

    api.claim.side_effect = claim
    api.heartbeat.side_effect = heartbeat
    api.result.side_effect = result
    handler = AsyncMock(side_effect=handle)
    monkeypatch.setattr(LocalJobs, "do", handler)
    loop = ConnectorLoop(
        api,
        ConnectorSettings((folder,)),
        guard,
        Mock(spec=TokenStoreLike),
        retry_after=0,
        heartbeat_every=0.001,
        reached=reached.append,
    )
    async with asyncio.timeout(5):
        await loop.run(stop)

    state = {
        "folders": [{"name": folder.name, "path": folder.path}],
        "agents": [],
        "version": None,
        "allowRoutines": False,
        "allowShared": False,
        "screen": None,
    }
    assert api.send_state.await_args_list == [call(state), call(state)]
    assert reached == [True, False, True]
    assert [entry.args[0] for entry in handler.await_args_list] == [first.kind, second.kind]
    api.result.assert_awaited_once_with(second, outcome)
