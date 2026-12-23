"""Authenticated run reads and resumable Server-Sent Events."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter, Query, Request
from starlette.responses import Response, StreamingResponse

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.runs import feed
from drover.runs.contracts import RunPage, RunSummary, UserSignal, WaitingPage
from drover.runs.feed import Guard, RunFeeds, frame
from drover.runs.repository import EVENT_PAGE_SIZE, Runs, parse_waiting_cursor
from drover.runs.signals import Notifications

_OUTCOMES = frozenset({"queued", "running", "waiting", "completed", "failed", "cancelled"})
_TRIGGERS = frozenset({"message", "schedule", "delegation", "initiative"})
_CURSOR = re.compile(r"[0-9]+")
_MAX_INT64 = 9_223_372_036_854_775_807
_HEARTBEAT_SECONDS = 15.0
_KEEP_ALIVE = b": keep-alive\n\n"


def _sse(event: str, data: object, identifier: int | None = None) -> bytes:
    lines = [] if identifier is None else [f"id: {identifier}"]
    lines.extend((f"event: {event}", f"data: {json.dumps(data, separators=(',', ':'))}", ""))
    return ("\n".join(lines) + "\n").encode()


def _sequence(value: str, *, signed: bool) -> int | None:
    if signed:
        value = value.strip(" \t\r\n\v\f")
    negative = signed and value.startswith("-")
    if signed and value.startswith(("-", "+")):
        value = value[1:]
    if not _CURSOR.fullmatch(value):
        return None
    digits = value.lstrip("0") or "0"
    if len(digits) > 19:
        return None
    number = int(digits)
    if number > _MAX_INT64 + int(negative):
        return None
    return -number if negative else number


def _after(request: Request, query: str | None) -> int | None:
    # Query binding precedes Last-Event-ID handling in the original endpoint.
    cursor = _sequence(query, signed=True) if query is not None else 0
    if cursor is None or len(request.query_params.getlist("after")) > 1:
        return None
    headers = request.headers.getlist("last-event-id")
    if headers:
        cursor = _sequence(headers[0], signed=False)
    if len(headers) > 1 or cursor is None or cursor < 0:
        raise Problem(400, "The cursor must be a sequence number of zero or more.")
    return cursor


def _choice(value: str | None, choices: frozenset[str], title: str) -> str | None:
    if value is None or not value.strip():
        return None
    selected = value.strip().casefold()
    if selected not in choices:
        raise Problem(400, title)
    return selected


async def _still_allowed(request: Request, auth: Authentication, space_id: UUID) -> bool:
    try:
        await auth.require_member(request, space_id)
        return True
    except Problem:
        return False


def run_routes(auth: Authentication, pool: DatabasePool) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")
    runs = Runs(pool)
    notifications = Notifications(pool)
    feeds = RunFeeds(runs, notifications, poll_seconds=feed.HEARTBEAT_SECONDS)

    async def access(request: Request, space_id: UUID) -> tuple[UUID, bool]:
        identity, role = await auth.require_member(request, space_id)
        return identity.user_id, role in {"owner", "admin"}

    @router.get("/runs", response_model=RunPage)
    async def list_runs(
        request: Request,
        space_id: UUID,
        after: UUID | None = None,
        botId: UUID | None = None,
        outcome: str | None = None,
        started: str | None = None,
        waitingForMe: bool = False,
    ) -> RunPage:
        outcome = _choice(
            outcome,
            _OUTCOMES,
            "Outcome is queued, running, waiting, completed, failed, or cancelled.",
        )
        started = _choice(
            started,
            _TRIGGERS,
            "Started is message, schedule, delegation, or initiative.",
        )
        user_id, is_admin = await access(request, space_id)
        return await runs.list_runs(
            space_id,
            user_id,
            is_admin,
            after=after,
            bot_id=botId,
            outcome=outcome,
            started=started,
            waiting_for_me=waitingForMe,
        )

    @router.get("/runs/waiting", response_model=WaitingPage)
    async def list_waiting(
        request: Request, space_id: UUID, after: str | None = None
    ) -> WaitingPage:
        cursor = parse_waiting_cursor(after) if after else None
        if after and cursor is None:
            raise Problem(400, "The cursor is not one this list returned.")
        user_id, is_admin = await access(request, space_id)
        return await runs.waiting(space_id, user_id, is_admin, cursor)

    @router.get("/runs/{run_id}", response_model=RunSummary)
    async def get_run(request: Request, space_id: UUID, run_id: UUID) -> RunSummary:
        user_id, admin = await access(request, space_id)
        found = await runs.get(space_id, user_id, run_id, admin=admin)
        if found is None:
            raise Problem(404)
        return found

    @router.get("/runs/{run_id}/events")
    async def watch_run(
        request: Request,
        space_id: UUID,
        run_id: UUID,
        after: str | None = Query(default=None),
    ) -> Response:
        user_id, _ = await access(request, space_id)
        cursor = _after(request, after)
        if cursor is None:
            return Response(status_code=400)
        if not await runs.can_watch(space_id, user_id, run_id):
            raise Problem(404, "Not Found")

        guard = Guard(
            lambda: _still_allowed(request, auth, space_id),
            interval=feed.CHECK_SECONDS,
        )

        async def stream() -> AsyncIterator[bytes]:
            async with (
                feeds.join(space_id, user_id, run_id) as watcher,
                notifications.sessions_ended(user_id, lambda: guard.hear(watcher.wake)),
            ):
                watcher.seen = cursor
                reading = True
                while True:
                    if guard.heard and not await guard.check():
                        return
                    if watcher.failure is not None:
                        raise watcher.failure
                    if reading:
                        # Replay, and catching up when the shared feed cannot answer for us,
                        # read the table in pages, each in a short tenant transaction.
                        events, ended, last_event = await runs.event_page(
                            space_id, user_id, run_id, watcher.seen
                        )
                        short = len(events) < EVENT_PAGE_SIZE
                        if events:
                            if not await guard.may_write():
                                return
                            watcher.seen = events[-1].seq
                            yield b"".join(frame(stored) for stored in events)
                        if ended and (short or watcher.seen >= last_event):
                            return
                        if not short:
                            continue
                        watcher.live(last_event)
                        reading = False
                    watcher.signal.clear()
                    frames = watcher.take()
                    if frames is None:
                        reading = True
                        continue
                    if frames:
                        if not await guard.may_write():
                            return
                        yield b"".join(frames)
                    if watcher.ended:
                        return
                    try:
                        await asyncio.wait_for(watcher.signal.wait(), feed.HEARTBEAT_SECONDS)
                    except TimeoutError:
                        if not await guard.may_write():
                            return
                        yield _KEEP_ALIVE

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
        )

    @router.get("/stream")
    async def watch_signals(request: Request, space_id: UUID) -> StreamingResponse:
        identity, _ = await auth.require_member(request, space_id)

        guard = Guard(
            lambda: _still_allowed(request, auth, space_id),
            interval=feed.CHECK_SECONDS,
        )

        async def stream() -> AsyncIterator[bytes]:
            heard = asyncio.Event()
            getting: asyncio.Task[UserSignal] | None = None
            async with (
                notifications.user(space_id, identity.user_id) as queue,
                notifications.sessions_ended(identity.user_id, lambda: guard.hear(heard.set)),
            ):
                try:
                    while True:
                        # The pending read survives a wake for an ended session, so no signal
                        # is lost while the session is checked.
                        getting = getting or asyncio.ensure_future(queue.get())
                        hearing = asyncio.ensure_future(heard.wait())
                        try:
                            await asyncio.wait(
                                (getting, hearing),
                                timeout=_HEARTBEAT_SECONDS,
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                        finally:
                            hearing.cancel()
                        heard.clear()
                        signal = None
                        if getting.done():
                            try:
                                signal = getting.result()
                            except asyncio.QueueShutDown:
                                # Signals were missed and are not kept; a client that
                                # reconnects fetches again.
                                return
                            getting = None
                        elif not guard.heard:
                            # Quiet for a heartbeat interval.
                            if not await guard.may_write():
                                return
                            yield _KEEP_ALIVE
                            continue
                        if guard.heard and not await guard.check():
                            return
                        if signal is None:
                            continue
                        if not await guard.may_write():
                            return
                        yield _sse(signal.kind, signal.model_dump(mode="json", exclude_none=True))
                finally:
                    if getting is not None:
                        getting.cancel()

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
        )

    return router
