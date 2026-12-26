from __future__ import annotations

import asyncio
import json
import posixpath
from collections import OrderedDict, defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Literal
from uuid import UUID

import asyncpg

from drover.connectors import consent
from drover.connectors.auth import ConnectorIdentity
from drover.connectors.contracts import (
    ConnectorJobAssignment,
    ConnectorJobFrameRequest,
    ConnectorJobOutputRequest,
    ConnectorJobResultRequest,
)
from drover.connectors.pictures import receive_picture
from drover.connectors.previews import MAX_PICTURE_BYTES, ScreenPreviews
from drover.data import DatabasePool, TenantContext, TenantScope, storable
from drover.data.wakes import JOB_CHANNEL
from drover.decisions.client import KINDS
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import DEFAULT, Policy

MAX_ACTIVE_JOBS = 8
MAX_OUTPUT_BODY_BYTES = 256 * 1024
MAX_RESULT_BYTES = 2 * 1024 * 1024
MAX_FRAME_BYTES = 512 * 1024
# How long after its answer a computer may still send the picture for the conversation.
FRAME_SECONDS = 20.0
_MAX_FRAMES_AWAITED = 1024
CLAIM_SECONDS = 25.0
LEASE = timedelta(seconds=45)
# How long a job may wait for its computer to take it while that computer does nothing else.
UNCLAIMED_SECONDS = 30.0
_MAX_CAPTURED_OUTPUT = 1024 * 1024
_MAX_CAPTURED_OUTPUT_TOTAL = 8 * 1024 * 1024
_MAX_OUTPUT_ENTRIES = 256
_MAX_OUTPUT_ENTRIES_TOTAL = 2048
_KINDS = frozenset(
    {
        "run",
        "read_file",
        "write_file",
        "list_files",
        "agent",
        "browser",
        "screen_windows",
        "screen_look",
        "screen_click",
        "screen_type",
        "screen_key",
        "screen_scroll",
        "screen_open",
        "screen_clipboard_read",
        "screen_clipboard_write",
        "screen_notifications",
    }
)
_SCREEN_KINDS = frozenset(kind for kind in _KINDS if kind.startswith("screen_"))
# Jobs that change nothing, so one whose claim ran out may be handed out again.
_READ_KINDS = frozenset(
    {
        "read_file",
        "list_files",
        "screen_windows",
        "screen_look",
        "screen_clipboard_read",
        "screen_notifications",
    }
)
_BROWSER_PILOT_STEPS = frozenset({"click", "type", "key", "scroll", "wait"})


def _browser_pilot(request: object) -> bool:
    value = _json_object(request)
    return value.get("action") == "pilot"


def browser_request_valid(request: object) -> bool:
    """A browser job carries executable actions only, never a raw plan or touch steps."""
    value = _json_object(request)
    action = value.get("action")
    if not isinstance(action, str) or not action or len(action) > 64:
        return False
    if "plan" in value:
        return False
    if action == "pilot":
        if any(name in value for name in ("goal", "guidance", "inputs", "computer", "window")):
            return False
        tab = value.get("tab")
        steps = value.get("steps")
        if isinstance(tab, bool) or not isinstance(tab, int) or tab < 1:
            return False
        if not isinstance(steps, list) or len(steps) > 20:
            return False
        for step in steps:
            if not isinstance(step, dict):
                return False
            do = step.get("do")
            if not isinstance(do, str) or do not in _BROWSER_PILOT_STEPS:
                return False
            if "strokes" in step or (do != "wait" and "ms" in step):
                return False
        return True
    return "steps" not in value


def connector_job_allowed(connector: asyncpg.Record, job: asyncpg.Record) -> bool:
    """Recheck mutable connector capabilities against one persisted job."""
    if connector["paired_at"] is None or connector["last_seen_at"] is None:
        return False
    if datetime.now(UTC) - connector["last_seen_at"] > timedelta(seconds=60):
        return False
    if job["unattended"] and not connector["allow_routines"]:
        return False
    if job["shared"] and not connector["allow_shared"]:
        return False
    kind = str(job["kind"])
    request = _json_object(job["request"])
    if kind == "browser":
        return bool(
            connector["platform"] == "browser"
            and not job["unattended"]
            and not job["shared"]
            and browser_request_valid(request)
        )
    if connector["platform"] == "browser":
        return False
    if kind in _SCREEN_KINDS:
        return connector["screen"] is not None
    folders = _json_list(connector["folders"])
    if not folders:
        return False
    if kind == "agent":
        agents = [str(item) for item in _json_list(connector["agents"]) if isinstance(item, str)]
        requested = request.get("agent")
        if requested is not None and (
            not isinstance(requested, str)
            or requested.casefold() not in {agent.casefold() for agent in agents}
        ):
            return False
        if not agents:
            return False
        return _folder_allowed(
            request.get("folder"), folders, str(connector["platform"]), allow_relative=False
        )
    if kind == "run":
        return _folder_allowed(
            request.get("folder"), folders, str(connector["platform"]), allow_relative=False
        )
    if kind in {"read_file", "write_file", "list_files"}:
        return _folder_allowed(request.get("path"), folders, str(connector["platform"]))
    return False


def _json_object(value: object) -> dict[str, object]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return {}
    return value if isinstance(value, dict) else {}


def _json_list(value: object) -> list[object]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    return value if isinstance(value, list) else []


def _folder_allowed(
    value: object, folders: list[object], platform: str, *, allow_relative: bool = True
) -> bool:
    available = [item for item in folders if isinstance(item, dict)]
    if value is None:
        return bool(available)
    if not isinstance(value, str) or not value:
        return False
    folded = value.casefold()
    if any(str(item.get("name", "")).casefold() == folded for item in available):
        return True
    candidate = value.replace("\\", "/")
    absolute = candidate.startswith("/") or (
        len(candidate) >= 3 and candidate[1] == ":" and candidate[2] == "/"
    )
    normalized = posixpath.normpath(candidate)
    if not absolute:
        return allow_relative and normalized != ".." and not normalized.startswith("../")
    if platform == "windows":
        normalized = normalized.casefold()
    for item in available:
        root = str(item.get("path", "")).replace("\\", "/")
        root = posixpath.normpath(root)
        if platform == "windows":
            root = root.casefold()
        if normalized == root or normalized.startswith(f"{root.rstrip('/')}/"):
            return True
    return False


def _did_something(answer: ConnectorJobResultRequest) -> bool:
    """A step that was refused has nothing new to show, and may have been refused for a reason."""
    if answer.isError:
        return False
    value = answer.result if isinstance(answer.result, dict) else {}
    return value.get("done") is not False and value.get("stop") != "refused"


async def _woken(wake: asyncio.Event, seconds: float) -> None:
    """Wait to be woken for up to ``seconds``, and never past the poll a lost wake falls back on."""
    try:
        await asyncio.wait_for(wake.wait(), min(seconds, 5.0))
    except TimeoutError:
        pass


@dataclass(frozen=True, slots=True)
class _AwaitedFrame:
    """An answered job whose computer may send one picture for the person's own conversation."""

    connector_id: UUID
    claim_id: UUID
    space_id: UUID
    user_id: UUID
    tool_call_id: UUID
    until: float


@dataclass(frozen=True, slots=True)
class JobResult:
    result: object
    is_error: bool
    truncated: bool
    output: tuple[tuple[str, str], ...] = ()
    picture: bytes | None = field(default=None, repr=False)


class ConnectorBroker:
    """Durable connector leases with process-local wakes and bounded transient output."""

    def __init__(
        self, pool: DatabasePool, previews: ScreenPreviews, policy: Policy = DEFAULT
    ) -> None:
        self._policy = policy
        self._pool = pool
        self._previews = previews
        self._wakes = pool.job_wakes
        self._outputs: dict[UUID, list[tuple[str, str]]] = defaultdict(list)
        self._output_bytes: dict[UUID, int] = defaultdict(int)
        # When the claim each buffer belongs to runs out, unless a heartbeat renews it.
        self._output_until: dict[UUID, float] = {}
        self._truncated: set[UUID] = set()
        self._output_total_bytes = 0
        self._output_total_entries = 0
        # The answer's row is gone once a run has read it, so this is kept here, oldest first.
        self._frames: OrderedDict[UUID, _AwaitedFrame] = OrderedDict()
        # The claim each computer sent last, while that one is open.
        self._newest_claims: dict[UUID, object] = {}

    def _scope(self, space_id: UUID, user_id: UUID) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(space_id, user_id))

    def _allowed(self, kind: str) -> bool:
        return self._policy.enabled("AllowLocalConnectors") and (
            (kind not in _SCREEN_KINDS and kind != "browser")
            or self._policy.enabled("AllowLocalScreen")
        )

    async def queue(
        self,
        space_id: UUID,
        user_id: UUID,
        connector_id: UUID,
        tool_call_id: UUID,
        kind: str,
        request: object,
        *,
        bot_id: UUID | None = None,
        unattended: bool = False,
        shared: bool = False,
        job_id: UUID | None = None,
    ) -> UUID:
        if kind not in _KINDS:
            raise ValueError("Unknown connector job kind.")
        if not self._allowed(kind):
            raise Problem(403)
        encoded = json.dumps(request, separators=(",", ":"), ensure_ascii=False)
        if len(encoded.encode()) > MAX_RESULT_BYTES:
            raise ValueError("A connector job request must be at most 2 MiB.")
        job_id = job_id or uuid7()
        async with self._scope(space_id, user_id).begin() as work:
            connector = await work.connection.fetchrow(
                """SELECT paired_at,only_chosen_bots,platform,last_seen_at
                     FROM connectors WHERE id=$1 FOR UPDATE""",
                connector_id,
            )
            if connector is None or connector["paired_at"] is None:
                raise Problem(404, "That computer is no longer paired.")
            browser_request = isinstance(request, dict) and isinstance(request.get("action"), str)
            if (connector["platform"] == "browser") != browser_request or (
                kind == "browser"
            ) != browser_request:
                raise Problem(400, "This connector cannot accept that kind of job.")
            if browser_request and (unattended or shared):
                raise Problem(403, "A paired browser cannot run unattended or shared work.")
            if browser_request:
                if not browser_request_valid(request):
                    raise Problem(400, "This browser request is invalid.")
                if _browser_pilot(request) and not self._policy.enabled("AllowScreenPilot"):
                    raise Problem(403, "Fast computer use is disabled on this server.")
            last_seen = connector["last_seen_at"]
            if last_seen is None or datetime.now(UTC) - last_seen > timedelta(seconds=60):
                raise Problem(409, "That computer is not connected.")
            # One statement, sent once the computer is locked: it reads what is true by then.
            queued = await work.connection.fetchrow(
                """WITH now_true AS MATERIALIZED (
                       SELECT NOT $10 OR EXISTS(SELECT 1 FROM connector_bots
                                WHERE connector_id=$4 AND bot_id=$11) chosen,
                              (SELECT count(*) FROM connector_jobs
                                WHERE connector_id=$4 AND status<>'done')<$12 room
                   ), added AS (
                       INSERT INTO connector_jobs(id,space_id,audience_user_id,connector_id,
                              tool_call_id,kind,request,status,unattended,shared,created_at)
                       SELECT $1,$2,$3,$4,$5,$6,$7::jsonb,'queued',$8,$9,now()
                         FROM now_true WHERE chosen AND room RETURNING id)
                   SELECT chosen,room,(SELECT pg_notify($13,$14) FROM added) FROM now_true""",
                job_id,
                space_id,
                user_id,
                connector_id,
                tool_call_id,
                kind,
                storable(encoded),
                unattended,
                shared,
                connector["only_chosen_bots"],
                bot_id,
                MAX_ACTIVE_JOBS,
                JOB_CHANNEL,
                connector_id.hex,
            )
            if queued is None or not queued["chosen"]:
                raise Problem(403, "That bot is not allowed to use this computer.")
            if not queued["room"]:
                raise Problem(409, "That computer is busy.")
            await work.commit()
        self._wakes.wake(connector_id)
        return job_id

    async def ask(
        self,
        space_id: UUID,
        user_id: UUID,
        connector_id: UUID,
        tool_call_id: UUID,
        kind: str,
        request: object,
        *,
        bot_id: UUID | None = None,
        unattended: bool = False,
        shared: bool = False,
        timeout_seconds: float,
        running_seconds: float = 0.0,
    ) -> JobResult | None:
        """Queue a job and wait for its result, as ``queue`` and ``wait_result`` do.

        It listens before the job is there, so it need not look for an answer nobody can have
        given yet.
        """
        job_id = uuid7()
        async with self._wakes.listen(job_id, remote=True) as wake:
            await self.queue(
                space_id,
                user_id,
                connector_id,
                tool_call_id,
                kind,
                request,
                bot_id=bot_id,
                unattended=unattended,
                shared=shared,
                job_id=job_id,
            )
            return await self._poll_result(
                space_id, user_id, job_id, timeout_seconds, running_seconds, wake, look=False
            )

    async def claim(
        self,
        identity: ConnectorIdentity,
        *,
        wait_seconds: float = CLAIM_SECONDS,
        disconnected: Callable[[], Awaitable[bool]] | None = None,
    ) -> ConnectorJobAssignment | None:
        """The next job for this computer, or none after ``wait_seconds``.

        A caller that ``disconnected`` says has gone takes no job. Neither does one that has asked
        again since: a computer has one claim open, and a proxy or a lost network can hide that
        it gave the earlier one up. That one still waits out its time. Answered at once, two
        programs with the same pairing would keep replacing each other.
        """
        deadline = asyncio.get_running_loop().time() + max(wait_seconds, 0)
        connector_id = identity.connector_id
        turn = object()
        self._newest_claims[connector_id] = turn
        try:
            async with self._wakes.listen(connector_id, remote=wait_seconds > 0) as wake:
                while True:
                    wake.clear()
                    if disconnected is not None and await disconnected():
                        return None
                    if self._newest_claims.get(connector_id) is turn:
                        claimed = await self._try_claim(identity)
                        if claimed is not None:
                            if self._newest_claims.get(connector_id) is not turn or (
                                disconnected is not None and await disconnected()
                            ):
                                await self._unclaim(identity, claimed)
                                return None
                            return claimed
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        return None
                    await _woken(wake, remaining)
        finally:
            if self._newest_claims.get(connector_id) is turn:
                del self._newest_claims[connector_id]

    async def _unclaim(self, identity: ConnectorIdentity, job: ConnectorJobAssignment) -> None:
        """Queue again a job whose assignment was never sent, so nothing can have acted on it."""
        async with self._scope(identity.space_id, identity.user_id).begin() as work:
            await work.connection.execute(
                """UPDATE connector_jobs SET status='queued',claim_id=NULL,lease_expires_at=NULL
                     WHERE id=$1 AND status='claimed' AND claim_id=$2""",
                job.id,
                job.claimId,
            )
            await work.connection.execute(
                "SELECT pg_notify($1,$2)", JOB_CHANNEL, identity.connector_id.hex
            )
            await work.commit()
        self._wakes.wake(identity.connector_id)

    async def heartbeat(self, identity: ConnectorIdentity, job_id: UUID, claim_id: UUID) -> bool:
        async with self._scope(identity.space_id, identity.user_id).begin() as work:
            connector = await work.connection.fetchrow(
                """SELECT credential_stamp,paired_at,only_chosen_bots,platform,last_seen_at,
                          folders,agents,screen,allow_routines,allow_shared
                     FROM connectors WHERE id=$1 FOR UPDATE""",
                identity.connector_id,
            )
            if (
                connector is None
                or connector["paired_at"] is None
                or connector["credential_stamp"] != identity.credential_stamp
            ):
                raise Problem(401)
            job = await work.connection.fetchrow(
                "SELECT * FROM connector_jobs WHERE id=$1 FOR UPDATE", job_id
            )
            if job is None:
                self._clear_output(job_id)
                return True
            now = datetime.now(UTC)
            if (
                job["connector_id"] != identity.connector_id
                or job["claim_id"] != claim_id
                or job["status"] != "claimed"
                or job["lease_expires_at"] is None
                or job["lease_expires_at"] <= now
            ):
                raise Problem(409)
            if (
                not self._allowed(job["kind"])
                or not connector_job_allowed(connector, job)
                or not await self._authorized(
                    work.connection,
                    job["tool_call_id"],
                    identity.connector_id,
                    connector["only_chosen_bots"],
                    browser_request=job["request"] if job["kind"] == "browser" else None,
                )
            ):
                await work.connection.execute("DELETE FROM connector_jobs WHERE id=$1", job_id)
                await work.connection.execute("SELECT pg_notify($1,$2)", JOB_CHANNEL, job_id.hex)
                await work.commit()
                self._clear_output(job_id)
                self._wakes.wake(job_id)
                return True
            await work.connection.execute(
                "UPDATE connector_jobs SET lease_expires_at=$1 WHERE id=$2",
                now + LEASE,
                job_id,
            )
            await self._touch(work.connection, identity.connector_id, now)
            await work.commit()
        if job_id in self._output_until:
            self._output_until[job_id] = monotonic() + LEASE.total_seconds()
        return False

    async def output(
        self,
        identity: ConnectorIdentity,
        job_id: UUID,
        request: ConnectorJobOutputRequest,
    ) -> None:
        stream = request.stream.strip()
        if not stream or len(stream) > 32 or any(ord(character) < 32 for character in stream):
            raise Problem(400, "Output stream name must be between 1 and 32 characters.")
        if len(request.text.encode()) > MAX_OUTPUT_BODY_BYTES:
            raise Problem(413, "A job output must be at most 256 KiB.")
        await self._require_active(identity, job_id, request.claimId)
        if not request.text:
            return
        now = monotonic()
        # A computer that vanished never ends its job here, and its output would count
        # against every other job's room for as long as the server runs.
        for lapsed in [job for job, until in self._output_until.items() if until <= now]:
            self._clear_output(lapsed)
        self._output_until[job_id] = now + LEASE.total_seconds()
        encoded_size = len(request.text.encode())
        size = self._output_bytes[job_id] + encoded_size
        entries = len(self._outputs[job_id])
        if (
            size > _MAX_CAPTURED_OUTPUT
            or entries >= _MAX_OUTPUT_ENTRIES
            or self._output_total_bytes + encoded_size > _MAX_CAPTURED_OUTPUT_TOTAL
            or self._output_total_entries >= _MAX_OUTPUT_ENTRIES_TOTAL
        ):
            self._truncated.add(job_id)
            return
        self._outputs[job_id].append((stream, request.text))
        self._output_bytes[job_id] = size
        self._output_total_bytes += encoded_size
        self._output_total_entries += 1

    async def result(
        self,
        identity: ConnectorIdentity,
        job_id: UUID,
        request: ConnectorJobResultRequest,
    ) -> None:
        encoded = json.dumps(request.result, separators=(",", ":"), ensure_ascii=False)
        if len(encoded.encode()) > MAX_RESULT_BYTES:
            raise Problem(413, "A job result must be at most 2 MiB.")
        if request.picture is not None:
            if len(request.picture) > MAX_PICTURE_BYTES:
                raise Problem(413, "A picture must be at most 4 MiB.")
            if not self._picture_type(request.picture):
                raise Problem(400, "A picture must be a PNG or a JPEG.")
        async with self._scope(identity.space_id, identity.user_id).begin() as work:
            # The computer before its job, as a heartbeat and a state change lock them.
            await self._touch(work.connection, identity.connector_id, datetime.now(UTC))
            job = await work.connection.fetchrow(
                "SELECT * FROM connector_jobs WHERE id=$1 FOR UPDATE", job_id
            )
            if job is None:
                self._clear_output(job_id)
                raise Problem(410)
            self._check_active(job, identity.connector_id, request.claimId)
            output = tuple(self._outputs.get(job_id, ()))
            truncated = job_id in self._truncated
            stored = {
                "result": request.result,
                "isError": request.isError,
                "truncated": truncated,
                "output": output,
                "hasPicture": request.picture is not None,
            }
            await work.connection.execute(
                """UPDATE connector_jobs SET status='done',result=$1::jsonb,lease_expires_at=NULL
                     WHERE id=$2""",
                storable(json.dumps(stored, ensure_ascii=False)),
                job_id,
            )
            await work.connection.execute("SELECT pg_notify($1,$2)", JOB_CHANNEL, job_id.hex)
            await work.commit()
            if request.picture is not None:
                self._previews.keep(
                    identity.space_id,
                    identity.user_id,
                    job["tool_call_id"],
                    request.picture,
                    job=job_id,
                )
        self._forget_frames(identity, job["tool_call_id"])
        if self._asks_for_frame(job) and _did_something(request):
            self._await_frame(
                job_id,
                _AwaitedFrame(
                    identity.connector_id,
                    request.claimId,
                    identity.space_id,
                    identity.user_id,
                    job["tool_call_id"],
                    monotonic() + FRAME_SECONDS,
                ),
            )
        self._clear_output(job_id)
        self._wakes.wake(job_id)

    @staticmethod
    def _asks_for_frame(job: asyncpg.Record) -> bool:
        return (job["kind"] == "browser" or job["kind"] in _SCREEN_KINDS) and _json_object(
            job["request"]
        ).get("frame") is True

    def _forget_frames(self, identity: ConnectorIdentity, call_id: UUID) -> None:
        """A call can have many jobs. The picture of an earlier one must not follow a later one."""
        for job_id, awaited in list(self._frames.items()):
            if awaited.tool_call_id == call_id and awaited.space_id == identity.space_id:
                del self._frames[job_id]
        self._previews.forget_shown(identity.space_id, identity.user_id, call_id)

    def _await_frame(self, job_id: UUID, awaited: _AwaitedFrame) -> None:
        now = monotonic()
        while self._frames:
            oldest = next(iter(self._frames.values()))
            if oldest.until > now and len(self._frames) < _MAX_FRAMES_AWAITED:
                break
            self._frames.popitem(last=False)
        self._frames[job_id] = awaited

    def frame(
        self, identity: ConnectorIdentity, job_id: UUID, request: ConnectorJobFrameRequest
    ) -> None:
        """Keeps the picture of a step for the conversation. Only its own person can load it, and
        no run ever gets it."""
        awaited = self._frames.get(job_id)
        if (
            awaited is None
            or awaited.connector_id != identity.connector_id
            or awaited.claim_id != request.claimId
        ):
            raise Problem(410)
        del self._frames[job_id]
        if awaited.until <= monotonic():
            raise Problem(410)
        if len(request.picture) > MAX_FRAME_BYTES:
            raise Problem(413, "This picture must be at most 512 KiB.")
        if not self._picture_type(request.picture):
            raise Problem(400, "A picture must be a PNG or a JPEG.")
        self._previews.keep(
            awaited.space_id,
            awaited.user_id,
            awaited.tool_call_id,
            request.picture,
            shown=True,
        )

    async def wait_result(
        self,
        space_id: UUID,
        user_id: UUID,
        job_id: UUID,
        *,
        timeout_seconds: float = 90.0,
        running_seconds: float = 0.0,
    ) -> JobResult | None:
        """The job's result, or none after ``timeout_seconds``.

        A computer that took the job has ``running_seconds`` from then, if that is longer, for
        as long as it holds the job. One that stopped renewing its claim is not waited for, and
        neither is one that has left the job alone for ``UNCLAIMED_SECONDS`` while it held no
        other: many computers do one job at a time.
        """
        async with self._wakes.listen(job_id, remote=timeout_seconds > 0) as wake:
            return await self._poll_result(
                space_id, user_id, job_id, timeout_seconds, running_seconds, wake
            )

    async def _poll_result(
        self,
        space_id: UUID,
        user_id: UUID,
        job_id: UUID,
        timeout_seconds: float,
        running_seconds: float,
        wake: asyncio.Event,
        *,
        look: bool = True,
    ) -> JobResult | None:
        try:
            started, running_until = monotonic(), 0.0
            deadline = started + max(timeout_seconds, 0)
            unclaimed_until = started + UNCLAIMED_SECONDS
            if not look:
                await _woken(wake, deadline - started)
            while True:
                wake.clear()
                async with self._scope(space_id, user_id).begin() as work:
                    # Polling must not lock pending work. A connector claims with SKIP LOCKED.
                    # Only the transaction consuming the completed result can return its payload.
                    row = await work.connection.fetchrow(
                        """WITH consumed AS (
                               DELETE FROM connector_jobs WHERE id=$1 AND status='done'
                               RETURNING status,tool_call_id,result::text AS result
                           )
                           SELECT status,tool_call_id,result,false AS held,false AS busy
                             FROM consumed
                           UNION ALL
                           SELECT j.status,j.tool_call_id,NULL::text,
                                  j.status='claimed' AND j.lease_expires_at>now(),
                                  EXISTS(SELECT 1 FROM connector_jobs o
                                          WHERE o.connector_id=j.connector_id AND o.id<>j.id
                                            AND o.status='claimed' AND o.lease_expires_at>now())
                             FROM connector_jobs j
                            WHERE j.id=$1 AND j.status<>'done'""",
                        job_id,
                    )
                    if row is not None and row["status"] == "done":
                        value = json.loads(row["result"])
                    await work.commit()
                if row is not None and row["status"] == "done":
                    output = tuple(
                        (str(item[0]), str(item[1]))
                        for item in value.get("output", ())
                        if isinstance(item, list) and len(item) == 2
                    )
                    picture = None
                    if value.get("hasPicture") and not value["isError"]:
                        call = row["tool_call_id"]
                        picture = self._previews.read(space_id, user_id, call, job=job_id)
                        if picture is None:
                            picture = await receive_picture(space_id, user_id, call, job_id)
                    return JobResult(
                        value["result"],
                        value["isError"],
                        value.get("truncated", False),
                        output,
                        picture,
                    )
                if row is None:
                    return None
                now = monotonic()
                if row["held"]:
                    running_until = running_until or now + running_seconds
                    remaining = max(deadline, running_until) - now
                elif row["status"] == "claimed":
                    remaining = 0.0
                else:
                    if row["busy"]:
                        unclaimed_until = now + UNCLAIMED_SECONDS
                    remaining = min(deadline, unclaimed_until) - now
                if remaining <= 0:
                    async with self._scope(space_id, user_id).begin() as work:
                        # A job answered or taken since the look above is looked at again.
                        ended = await work.connection.fetchval(
                            """DELETE FROM connector_jobs WHERE id=$1 AND status<>'done'
                                 AND ($2 OR status='queued' OR lease_expires_at<=now())
                               RETURNING true""",
                            job_id,
                            row["held"],
                        )
                        await work.commit()
                    if not ended:
                        continue
                    self._wakes.wake(job_id)
                    return None
                await _woken(wake, remaining)
        except asyncio.CancelledError:
            async with self._scope(space_id, user_id).begin() as work:
                await work.connection.execute("DELETE FROM connector_jobs WHERE id=$1", job_id)
                await work.commit()
            self._wakes.wake(job_id)
            raise
        finally:
            self._clear_output(job_id)

    def take_output(self, job_id: UUID) -> tuple[list[tuple[str, str]], bool]:
        output = list(self._outputs.get(job_id, ()))
        truncated = job_id in self._truncated
        self._clear_output(job_id)
        return output, truncated

    def _clear_output(self, job_id: UUID) -> None:
        output = self._outputs.pop(job_id, ())
        size = self._output_bytes.pop(job_id, 0)
        self._output_until.pop(job_id, None)
        self._truncated.discard(job_id)
        self._output_total_bytes = max(0, self._output_total_bytes - size)
        self._output_total_entries = max(0, self._output_total_entries - len(output))

    async def _try_claim(self, identity: ConnectorIdentity) -> ConnectorJobAssignment | None:
        now = datetime.now(UTC)
        claim_id = uuid7()
        lease = now + LEASE
        async with self._scope(identity.space_id, identity.user_id).begin() as work:
            connector = await work.connection.fetchrow(
                """SELECT credential_stamp,paired_at,only_chosen_bots,platform,last_seen_at,
                          folders,agents,screen,allow_routines,allow_shared
                     FROM connectors WHERE id=$1 FOR UPDATE""",
                identity.connector_id,
            )
            if (
                connector is None
                or connector["paired_at"] is None
                or connector["credential_stamp"] != identity.credential_stamp
            ):
                raise Problem(401)
            job = None
            for _ in range(MAX_ACTIVE_JOBS):
                candidate = await work.connection.fetchrow(
                    """SELECT * FROM connector_jobs WHERE connector_id=$1
                         AND (status='queued' OR (status='claimed' AND lease_expires_at<=now()))
                         ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED""",
                    identity.connector_id,
                )
                if candidate is None:
                    break
                # An expired claim does not establish that the job was never done. A second peer
                # must not repeat a command, a written file, a click or a partial queue.
                may_have_acted = (
                    candidate["status"] == "claimed" and candidate["kind"] not in _READ_KINDS
                )
                if (
                    may_have_acted
                    or not self._allowed(candidate["kind"])
                    or not connector_job_allowed(connector, candidate)
                    or not await self._authorized(
                        work.connection,
                        candidate["tool_call_id"],
                        identity.connector_id,
                        connector["only_chosen_bots"],
                        browser_request=candidate["request"]
                        if candidate["kind"] == "browser"
                        else None,
                    )
                ):
                    await work.connection.execute(
                        "DELETE FROM connector_jobs WHERE id=$1", candidate["id"]
                    )
                    await work.connection.execute(
                        "SELECT pg_notify($1,$2)", JOB_CHANNEL, candidate["id"].hex
                    )
                    self._clear_output(candidate["id"])
                    continue
                job = await work.connection.fetchrow(
                    """UPDATE connector_jobs SET status='claimed',claim_id=$1,lease_expires_at=$2
                         WHERE id=$3 RETURNING *""",
                    claim_id,
                    lease,
                    candidate["id"],
                )
                break
            await self._touch(work.connection, identity.connector_id, now)
            await work.commit()
        return self._assignment(job) if job is not None else None

    def _decision_kinds(self) -> list[str]:
        if self._policy.values["DecisionModelKinds"] == "All":
            return list(KINDS)
        allowed = set(self._policy.values["AllowedDecisionModelKinds"].split(", "))
        return [kind for kind in KINDS if kind in allowed]

    async def _authorized(
        self,
        connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        tool_call_id: UUID,
        connector_id: UUID,
        only_chosen_bots: bool,
        *,
        browser_request: object = None,
    ) -> bool:
        authority = await connection.fetchrow(
            """SELECT c.status call_status,c.tool_name,c.run_id,c.arguments,
                      (c.tool_name IN ('local.browser','local_browser')
                        AND c.arguments->>'action'='pilot') browser_pilot_call,
                      r.status run_status,r.cancel_requested_at,r.principal_user_id run_principal,
                      root.status root_status,root.cancel_requested_at root_cancel_requested_at,
                      root.trigger root_trigger,root.principal_user_id root_principal,
                      h.audience_user_id thread_audience,b.status bot_status,
                      r.lease_owner,r.lease_expires_at,
                      EXISTS(SELECT 1 FROM effective_grants(r.bot_id) g
                               JOIN tools t ON t.id=g.tool_id AND t.space_id=r.space_id
                              WHERE CASE
                                WHEN $5::boolean OR (
                                  c.tool_name IN ('local.browser','local_browser')
                                  AND c.arguments->>'action'='pilot') THEN
                                  c.tool_name IN ('local.browser','local_browser')
                                  AND c.arguments->>'action'='pilot'
                                  AND t.name='local.browser' AND t.source_kind='builtin'
                                  AND t.state='available' AND g.tool_id=c.tool_id
                                  AND g.effect='allow'
                                  AND $4::boolean AND EXISTS(
                                    SELECT 1 FROM spaces s JOIN decision_connections d ON d.space_id=s.id
                                    WHERE s.id=r.space_id AND d.status='ready'
                                      AND d.kind=ANY($6::text[])
                                      AND s.settings->>'fast_computer_use'='true')
                                WHEN c.tool_name IN ('local.pilot','local_pilot') THEN
                                  $4::boolean AND t.name='local.look' AND t.source_kind='builtin'
                                  AND t.state='available' AND g.effect='allow' AND EXISTS(
                                    SELECT 1 FROM spaces s JOIN decision_connections d ON d.space_id=s.id
                                    WHERE s.id=r.space_id AND d.status='ready'
                                      AND d.kind=ANY($6::text[])
                                      AND s.settings->>'fast_computer_use'='true')
                                ELSE g.tool_id=c.tool_id AND g.effect IN ('ask','allow') END) tool_allowed,
                      CASE WHEN NOT $3 THEN true ELSE EXISTS(
                        SELECT 1 FROM connector_bots cb
                         WHERE cb.connector_id=$2 AND cb.bot_id=r.bot_id) END bot_allowed
                 FROM tool_calls c JOIN runs r ON r.id=c.run_id
                 JOIN runs root ON root.id=r.root_run_id
                 JOIN threads h ON h.id=root.thread_id
                 JOIN bots b ON b.id=r.bot_id
                WHERE c.id=$1 FOR UPDATE OF c,r,root""",
            tool_call_id,
            connector_id,
            only_chosen_bots,
            self._policy.enabled("AllowScreenPilot"),
            _browser_pilot(browser_request),
            self._decision_kinds(),
        )
        browser_pilot = _browser_pilot(browser_request)
        if authority and (browser_pilot or authority["browser_pilot_call"]):
            if not browser_pilot or not authority["browser_pilot_call"]:
                return False
            if _json_object(browser_request).get("tab") != _json_object(authority["arguments"]).get(
                "tab"
            ):
                return False
        if authority and consent.scope_of(authority["tool_name"]):
            target = await consent.resolve_connection(
                connection,
                authority["run_id"],
                authority["tool_name"],
                json.loads(authority["arguments"]),
            )
            if not target or target.id != connector_id or not target.allowed:
                return False
        return bool(
            authority is not None
            and authority["call_status"] == "running"
            and authority["run_status"] in {"queued", "running", "waiting"}
            and authority["root_status"] in {"queued", "running", "waiting"}
            and authority["cancel_requested_at"] is None
            and authority["root_cancel_requested_at"] is None
            and authority["lease_owner"] is not None
            and authority["lease_expires_at"] is not None
            and authority["lease_expires_at"] > datetime.now(UTC)
            and authority["tool_allowed"]
            and authority["bot_allowed"]
            and (
                not (browser_pilot or authority["browser_pilot_call"])
                or (
                    authority["root_trigger"] == "message"
                    and authority["run_principal"] == authority["root_principal"]
                    and authority["thread_audience"] == authority["root_principal"]
                    and authority["bot_status"] == "active"
                )
            )
        )

    async def _require_active(
        self, identity: ConnectorIdentity, job_id: UUID, claim_id: UUID
    ) -> None:
        async with self._scope(identity.space_id, identity.user_id).begin() as work:
            job = await work.connection.fetchrow("SELECT * FROM connector_jobs WHERE id=$1", job_id)
            if job is None:
                self._clear_output(job_id)
                raise Problem(410)
            self._check_active(job, identity.connector_id, claim_id)
            await self._touch(work.connection, identity.connector_id, datetime.now(UTC))
            await work.commit()

    @staticmethod
    def _check_active(job: asyncpg.Record | None, connector_id: UUID, claim_id: UUID) -> None:
        if job is None:
            raise Problem(410)
        if (
            job["connector_id"] != connector_id
            or job["claim_id"] != claim_id
            or job["status"] != "claimed"
            or job["lease_expires_at"] is None
            or job["lease_expires_at"] <= datetime.now(UTC)
        ):
            raise Problem(409)

    @staticmethod
    async def _touch(
        connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        connector_id: UUID,
        now: datetime,
    ) -> None:
        await connection.execute(
            """UPDATE connectors SET last_seen_at=$1 WHERE id=$2
                 AND (last_seen_at IS NULL OR last_seen_at<=$3)""",
            now,
            connector_id,
            now - timedelta(seconds=20),
        )

    @staticmethod
    def _assignment(row: asyncpg.Record) -> ConnectorJobAssignment:
        request = json.loads(
            row["request"] if isinstance(row["request"], str) else json.dumps(row["request"])
        )
        return ConnectorJobAssignment(
            id=row["id"],
            claimId=row["claim_id"],
            kind=ConnectorBroker._wire_kind(row["kind"], request),
            request=request,
            unattended=row["unattended"],
            shared=row["shared"],
            leaseExpiresAt=row["lease_expires_at"],
        )

    @staticmethod
    def _wire_kind(kind: str, request: object) -> str:
        if (
            kind == "browser"
            and isinstance(request, dict)
            and isinstance(request.get("action"), str)
        ):
            return "browser"
        # Marks are kept as a look, because they change nothing in an app either.
        if kind == "screen_look" and isinstance(request, dict) and "marks" in request:
            return "screen_show"
        if kind == "screen_look" and isinstance(request, dict) and request.get("treeOnly") is True:
            return "screen_tree"
        if kind == "screen_click" and isinstance(request, dict) and "steps" in request:
            return "screen_queue"
        if kind == "screen_key" and isinstance(request, dict) and "repeat" in request:
            return "screen_repeat"
        return kind

    @staticmethod
    def _picture_type(content: bytes) -> Literal["image/png", "image/jpeg"] | None:
        if content.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if content.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        return None
