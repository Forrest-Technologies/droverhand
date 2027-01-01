"""Tenant-scoped durable run queries."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.runs.contracts import (
    RunEvent,
    RunPage,
    RunProblem,
    RunRow,
    RunSummary,
    UsageTotals,
    WaitingOnCaller,
    WaitingPage,
)

PAGE_SIZE = 30
EVENT_PAGE_SIZE = 200
TERMINAL = frozenset({"completed", "failed", "cancelled"})
_DOTNET_EPOCH = datetime(1, 1, 1, tzinfo=UTC)
PERSONAL_TOOLS = frozenset(
    {
        "conversation.request_input",
        "conversation_request_input",
        "computer.ask_secret",
        "computer_ask_secret",
        "local.browser",
        "local_browser",
        "local.run",
        "local_run",
        "local.read_file",
        "local_read_file",
        "local.write_file",
        "local_write_file",
        "local.list_files",
        "local_list_files",
        "local.agent",
        "local_agent",
        "local.windows",
        "local_windows",
        "local.look",
        "local_look",
        "local.show",
        "local_show",
        "local.click",
        "local_click",
        "local.type",
        "local_type",
        "local.key",
        "local_key",
        "local.scroll",
        "local_scroll",
        "local.open",
        "local_open",
        "local.clipboard_read",
        "local_clipboard_read",
        "local.clipboard_write",
        "local_clipboard_write",
        "local.notifications",
        "local_notifications",
        "local.pilot",
        "local_pilot",
    }
)


def _json(value: str | None) -> dict[str, object]:
    if value is None:
        return {}
    parsed = json.loads(value)
    return parsed if isinstance(parsed, dict) else {}


def _problem(value: str | None) -> RunProblem | None:
    parsed = _json(value)
    code = parsed.get("code")
    message = parsed.get("message")
    return (
        RunProblem(kind=code, message=message)
        if isinstance(code, str) and isinstance(message, str)
        else None
    )


def _usage(value: str | None) -> UsageTotals:
    parsed = _json(value)
    return UsageTotals(
        input=_integer(parsed.get("input_tokens", parsed.get("inputTokens"))),
        output=_integer(parsed.get("output_tokens", parsed.get("outputTokens"))),
        cached=_integer(parsed.get("cached_tokens", parsed.get("cachedTokens"))),
        cost=Decimal(str(parsed.get("cost", 0))),
    )


def _integer(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _asked(parts: str | None) -> str | None:
    if parts is None:
        return None
    parsed = json.loads(parts)
    if not isinstance(parsed, list):
        return None
    for part in parsed:
        if (
            isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(text := part.get("text"), str)
        ):
            for line in text.split("\n"):
                if stripped := line.strip():
                    return stripped[:200]
    return None


def parse_waiting_cursor(value: str) -> tuple[datetime, UUID] | None:
    ticks_text, separator, identifier = value.partition(".")
    if (
        not separator
        or not ticks_text.isascii()
        or not ticks_text.isdigit()
        or len(identifier) != 32
    ):
        return None
    try:
        ticks = int(ticks_text)
        return _DOTNET_EPOCH + timedelta(microseconds=ticks // 10), UUID(hex=identifier)
    except (OverflowError, ValueError):
        return None


def write_waiting_cursor(at: datetime, identifier: UUID) -> str:
    delta = at.astimezone(UTC) - _DOTNET_EPOCH
    ticks = (delta.days * 86400 + delta.seconds) * 10_000_000 + delta.microseconds * 10
    return f"{ticks}.{identifier.hex}"


class Runs:
    def __init__(self, pool: DatabasePool) -> None:
        self._pool = pool

    def _scope(self, space_id: UUID, user_id: UUID) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(space_id, user_id))

    async def list_runs(
        self,
        space_id: UUID,
        user_id: UUID,
        is_admin: bool,
        *,
        after: UUID | None,
        bot_id: UUID | None,
        outcome: str | None,
        started: str | None,
        waiting_for_me: bool,
    ) -> RunPage:
        parameters: list[object] = [user_id, is_admin, list(PERSONAL_TOOLS)]
        filters = ["r.parent_run_id IS NULL"]
        for column, value in (
            ("r.id <", after),
            ("r.bot_id =", bot_id),
            ("r.status =", outcome),
            ("r.trigger =", started),
        ):
            if value is not None:
                parameters.append(value)
                filters.append(f"{column} ${len(parameters)}")
        if waiting_for_me:
            filters.append("waiting.root_run_id IS NOT NULL")
        parameters.append(PAGE_SIZE + 1)
        # Every interpolated fragment is selected above from fixed column names and operators. Values stay bound.
        sql = f"""
            SELECT r.*, r.error::text AS error_text, r.usage::text AS usage_text,
                   CASE WHEN b.is_chat_host THEN coalesce(nullif(t.title,''),'New chat') ELSE b.name END AS bot_name, m.parts::text AS message_parts, m.schedule_id,
                   waiting.root_run_id IS NOT NULL AS waiting_for_caller
              FROM runs r
              JOIN threads t ON t.id = r.thread_id
              JOIN bots b ON b.id = r.bot_id
              LEFT JOIN messages m ON m.id = r.trigger_message_id
              LEFT JOIN LATERAL (
                SELECT root.id AS root_run_id
                  FROM tool_calls call
                  JOIN runs child ON child.id = call.run_id
                  JOIN runs root ON root.id = child.root_run_id
                  JOIN threads root_thread ON root_thread.id = root.thread_id
                 WHERE root.id = r.id AND (call.status = 'pending_approval'
                   OR (call.status='claimed' AND call.tool_name='conversation_request_input'
                       AND call.result->>'status'='pending'))
                   AND root.status = 'waiting' AND root.cancel_requested_at IS NULL
                   AND (child.principal_user_id = $1 OR ($2 AND NOT call.tool_name = ANY($3::text[])))
                 LIMIT 1
              ) waiting ON true
             WHERE {" AND ".join(filters)}
             ORDER BY r.id DESC LIMIT ${len(parameters)}
        """  # noqa: S608
        async with self._scope(space_id, user_id).begin() as work:
            records = await work.connection.fetch(sql, *parameters)
            await work.commit()
        more = len(records) > PAGE_SIZE
        records = records[:PAGE_SIZE]
        rows = [self._row(record) for record in records]
        return RunPage(runs=rows, next=rows[-1].id if more else None)

    async def get(
        self, space_id: UUID, user_id: UUID, run_id: UUID, *, admin: bool = False
    ) -> RunSummary | None:
        async with self._scope(space_id, user_id).begin() as work:
            found = await self.read(work, user_id, run_id, admin=admin)
            await work.commit()
        return found

    @classmethod
    async def read(
        cls, work: TenantWork, user_id: UUID, run_id: UUID, *, admin: bool = False
    ) -> RunSummary | None:
        """The run as ``get`` shows it, read in a transaction the caller already has."""
        record = await work.connection.fetchrow(
            """
            SELECT r.*, r.error::text AS error_text, r.usage::text AS usage_text
              FROM runs r WHERE r.id=$1 AND (EXISTS(SELECT 1 FROM threads WHERE id=r.thread_id)
                OR ($2 AND EXISTS(SELECT 1 FROM memberships WHERE user_id=$3 AND space_id=r.space_id
                AND role IN ('owner','admin'))))
            """,
            run_id,
            admin,
            user_id,
        )
        return cls._summary(record) if record is not None else None

    async def can_watch(self, space_id: UUID, user_id: UUID, root_run_id: UUID) -> bool:
        async with self._scope(space_id, user_id).begin() as work:
            visible = await work.connection.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM runs r JOIN threads t ON t.id = r.thread_id
                     WHERE r.id = $1 AND r.root_run_id = r.id)
                """,
                root_run_id,
            )
            await work.commit()
        return bool(visible)

    async def event_page(
        self, space_id: UUID, user_id: UUID, root_run_id: UUID, after: int
    ) -> tuple[list[RunEvent], bool, int]:
        events, ended, last_event = await self.tree_page(space_id, user_id, root_run_id, after)
        return [event for event, _ in events], ended, last_event

    async def tree_page(
        self, space_id: UUID, user_id: UUID, root_run_id: UUID, after: int
    ) -> tuple[list[tuple[RunEvent, UUID | None]], bool, int]:
        """The events after ``after`` that this person may see, with who else may see each.

        Each event carries None when everyone in the space may see it, or the one person
        who may. The run's state and its events come from one statement, so one snapshot:
        every event numbered up to the returned last sequence was committed when it was
        taken. Once terminal, a short page exhausts the visible stream even when its final
        sequence numbers are private.

        The thread behind each event is looked up one event at a time (OFFSET 0 keeps it a
        subquery), so the read follows the event index in order and stops at the page. Joined
        plainly, the planner read and sorted every later event of the tree for every page.
        """
        async with self._scope(space_id, user_id).begin() as work:
            records = await work.connection.fetch(
                """
                SELECT r.status, r.last_event_seq, e.seq, e.run_id, e.type, e.data, e.created_at,
                       e.audience
                  FROM runs r JOIN threads t ON t.id = r.thread_id
                  LEFT JOIN LATERAL (
                        SELECT e.seq, e.run_id, e.type, e.data::text AS data, e.created_at,
                               COALESCE(NULLIF(e.audience_user_id, sys.everyone()),
                                        NULLIF(et.audience_user_id, sys.everyone())) AS audience
                          FROM run_events e CROSS JOIN LATERAL (
                               SELECT audience_user_id FROM threads
                                WHERE id = e.thread_id OFFSET 0) et
                         WHERE e.root_run_id = r.id AND e.seq > $2
                         ORDER BY e.seq LIMIT $3) e ON true
                 WHERE r.id = $1
                 ORDER BY e.seq
                """,
                root_run_id,
                after,
                EVENT_PAGE_SIZE,
            )
            await work.commit()
        if not records:
            return [], True, 0
        events = [
            (
                RunEvent(
                    seq=row["seq"],
                    runId=row["run_id"],
                    type=row["type"],
                    data=row["data"],
                    createdAt=row["created_at"],
                ),
                row["audience"],
            )
            for row in records
            if row["seq"] is not None
        ]
        head = records[0]
        return events, head["status"] in TERMINAL, head["last_event_seq"]

    async def waiting(
        self,
        space_id: UUID,
        user_id: UUID,
        is_admin: bool,
        after: tuple[datetime, UUID] | None,
    ) -> WaitingPage:
        parameters: list[object] = [user_id, is_admin, list(PERSONAL_TOOLS)]
        cursor = ""
        if after is not None:
            parameters.extend(after)
            cursor = "AND (COALESCE(root.waiting_since, call.started_at, TIMESTAMPTZ '0001-01-01 00:00:00+00') > $4 OR (COALESCE(root.waiting_since, call.started_at, TIMESTAMPTZ '0001-01-01 00:00:00+00') = $4 AND call.id > $5))"
        parameters.append(PAGE_SIZE + 1)
        async with self._scope(space_id, user_id).begin() as work:
            # The optional cursor is a fixed SQL fragment; both cursor values stay bound.
            records = await work.connection.fetch(
                f"""
                SELECT call.id, child.id AS run_id, root.id AS root_run_id, call.thread_id,
                       child.bot_id, CASE WHEN bot.is_chat_host THEN coalesce(nullif(t.title,''),'New chat') ELSE bot.name END AS bot_name, call.tool_name, tool.title,
                       call.arguments::text AS arguments,
                       COALESCE(root.waiting_since, call.started_at) AS since,
                       COALESCE(root.waiting_since, call.started_at, TIMESTAMPTZ '0001-01-01 00:00:00+00') AS waiting_at
                  FROM tool_calls call
                  JOIN runs child ON child.id = call.run_id
                  JOIN runs root ON root.id = child.root_run_id
                  JOIN threads t ON t.id = root.thread_id
                  JOIN bots bot ON bot.id = child.bot_id
                  JOIN tools tool ON tool.id = call.tool_id
                 WHERE call.status = 'pending_approval' AND root.status = 'waiting'
                   AND root.cancel_requested_at IS NULL
                   AND (child.principal_user_id = $1 OR ($2 AND NOT call.tool_name = ANY($3::text[])))
                   {cursor}
                 ORDER BY waiting_at, call.id LIMIT ${len(parameters)}
                """,  # noqa: S608
                *parameters,
            )
            await work.commit()
        more = len(records) > PAGE_SIZE
        records = records[:PAGE_SIZE]
        calls = [self._waiting(row) for row in records]
        next_cursor = (
            write_waiting_cursor(records[-1]["waiting_at"], records[-1]["id"]) if more else None
        )
        return WaitingPage(calls=calls, next=next_cursor)

    @staticmethod
    def _summary(row: asyncpg.Record) -> RunSummary:
        return RunSummary(
            id=row["id"],
            threadId=row["thread_id"],
            botId=row["bot_id"],
            rootRunId=row["root_run_id"],
            status=row["status"],
            statusReason=row["status_reason"],
            error=_problem(row["error_text"]),
            attempt=row["attempt"],
            lastEventSeq=row["last_event_seq"],
            usage=_usage(row["usage_text"]),
            startedAt=row["started_at"],
            finishedAt=row["finished_at"],
        )

    @staticmethod
    def _row(row: asyncpg.Record) -> RunRow:
        return RunRow(
            id=row["id"],
            threadId=row["thread_id"],
            botId=row["bot_id"],
            botName=row["bot_name"],
            status=row["status"],
            statusReason=row["status_reason"],
            error=_problem(row["error_text"]),
            started=row["trigger"],
            scheduleId=row["schedule_id"],
            asked=_asked(row["message_parts"]),
            startedAt=row["started_at"],
            finishedAt=row["finished_at"],
            waitingForCaller=row["waiting_for_caller"],
        )

    @staticmethod
    def _waiting(row: asyncpg.Record) -> WaitingOnCaller:
        tool = row["tool_name"]
        kind: Literal["approval", "takeover", "secret"] = (
            "takeover"
            if tool in {"computer.handover", "computer_handover"}
            else "secret"
            if tool in {"computer.ask_secret", "computer_ask_secret"}
            else "approval"
        )
        return WaitingOnCaller(
            id=row["id"],
            runId=row["run_id"],
            rootRunId=row["root_run_id"],
            threadId=row["thread_id"],
            botId=row["bot_id"],
            botName=row["bot_name"],
            toolName=tool,
            toolTitle=row["title"],
            arguments="{}" if row["arguments"] in (None, "null") else row["arguments"],
            kind=kind,
            since=row["since"],
        )
