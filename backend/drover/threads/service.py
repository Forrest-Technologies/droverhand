"""Thread reads and single-writer queue transitions."""

import json
from uuid import UUID, uuid4

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.runs.contracts import UserSignal
from drover.runs.repository import Runs
from drover.runs.signals import publish_user_signal

_FIELDS = """
SELECT t.*, active.id active_id, recent.id finished_id, recent.status finished_status,
       recent.started_at, recent.finished_at, mine.status mine_status, mine.finished_at mine_finished,
       mine.error mine_error, seen.seen_at,
       EXISTS(SELECT 1 FROM messages m JOIN runs r ON m.run_id=r.id
              WHERE m.thread_id=t.id AND m.shelved_at IS NULL AND m.role='assistant'
              AND m.position>coalesce(seen.seen_through_position,0)
              AND r.principal_user_id=sys.current_user_id()) has_new
FROM threads t
LEFT JOIN thread_reads seen ON seen.thread_id=t.id AND seen.audience_user_id=sys.current_user_id()
LEFT JOIN LATERAL (SELECT id FROM runs WHERE thread_id=t.id AND status IN
                    ('queued','running','waiting') LIMIT 1) active ON true
LEFT JOIN LATERAL (SELECT * FROM runs WHERE thread_id=t.id AND id=root_run_id
                    AND finished_at IS NOT NULL ORDER BY finished_at DESC,id DESC LIMIT 1) recent ON true
LEFT JOIN LATERAL (SELECT * FROM runs WHERE thread_id=t.id AND id=root_run_id
                    AND principal_user_id=sys.current_user_id() ORDER BY id DESC LIMIT 1) mine ON true
WHERE ($1::uuid IS NULL OR t.id=$1) AND ($2::uuid IS NULL OR t.bot_id=$2)
  AND ($1 IS NOT NULL OR t.archived_at IS NULL)
  AND ($3::uuid IS NULL OR t.project_id=$3)
  AND ($1 IS NOT NULL OR $2 IS NOT NULL OR $3 IS NOT NULL OR t.owner_user_id=sys.current_user_id())
ORDER BY t.last_activity_at DESC,t.id DESC LIMIT 200
"""


def summary(row: asyncpg.Record, *, created: bool = False) -> dict[str, object]:
    timing = None
    if row["finished_id"]:
        timing = {
            "runId": row["finished_id"],
            "status": row["finished_status"],
            "startedAt": row["started_at"],
            "finishedAt": row["finished_at"],
        }
    failed = row["mine_status"] == "failed"
    return {
        "id": row["id"],
        "botId": row["bot_id"],
        "isShared": row["audience_user_id"].int == 0,
        "title": row["title"],
        "lastActivityAt": row["last_activity_at"],
        "activeRunId": row["active_id"],
        "isMain": row["is_main"],
        "projectId": row["project_id"],
        "contextFromPosition": row["context_from_position"],
        "lastRunTiming": timing,
        "attention": None
        if created
        else {
            "waitingForYou": row["mine_status"] == "waiting",
            "failed": failed and (not row["seen_at"] or row["seen_at"] < row["mine_finished"]),
            "hasNew": row["has_new"],
            "lastFailure": None,
        },
    }


def message_view(row: asyncpg.Record) -> dict[str, object]:
    parts = []
    for item in json.loads(row["parts"]):
        kind = item["type"]
        if kind not in {"text", "reasoning", "source", "quote", "tool_call", "tool_result"}:
            continue
        part: dict[str, object] = dict.fromkeys(
            (
                "text",
                "quotedMessageId",
                "author",
                "quotedAuthorUserId",
                "toolCallId",
                "toolName",
                "arguments",
                "result",
                "fileId",
                "mediaType",
                "file",
                "url",
                "answer",
                "handoff",
                "botMention",
                "threadReference",
            )
        )
        part.update(kind=kind, isError=item.get("is_error", False))
        if kind == "quote":
            part.update(
                text=item.get("excerpt"),
                quotedMessageId=item.get("message_id"),
                author=item.get("author_label"),
                quotedAuthorUserId=item.get("author_user_id"),
            )
        elif kind in {"text", "reasoning", "source"}:
            part.update(text=item.get("text", item.get("title")), url=item.get("url"))
        else:
            part.update(
                toolCallId=item.get("tool_call_id"),
                toolName=item.get("name"),
                arguments=item.get("arguments"),
                result=item.get("result"),
            )
        parts.append(part)
    return {
        "id": row["id"],
        "threadId": row["thread_id"],
        "position": row["position"],
        "role": row["role"],
        "runId": row["run_id"],
        "createdAt": row["created_at"],
        "steers": row["steers"],
        "withheld": row["withheld"],
        "scheduleId": row["schedule_id"],
        "scheduleCron": None,
        "runPrincipalUserId": row.get("principal_user_id"),
        "model": row["model"],
        "versions": None,
        "edited": row["edited_at"] is not None,
        "authorUserId": row["author_user_id"] if row["role"] == "user" else None,
        "suggestion": None,
        "reactions": None,
        "outreach": None,
        "steerableRunId": None,
        "parts": parts,
    }


class Threads:
    def __init__(self, pool: DatabasePool, space: UUID, user: UUID) -> None:
        self.pool = pool
        self.space = space
        self.user = user
        self.scope = TenantScope(pool.raw_pool, TenantContext(space, user))

    async def assign(self, thread: UUID, project: UUID | None) -> dict[str, object]:
        async with self.scope.begin() as work:
            db = work.connection
            row = await db.fetchrow("SELECT bot_id,owner_user_id FROM threads WHERE id=$1", thread)
            if not row:
                raise Problem(404)
            if row["owner_user_id"] != self.user:
                raise Problem(403)
            if project and not await db.fetchval(
                "SELECT true FROM projects WHERE id=$1 AND (cardinality(bot_ids)=0 OR $2=ANY(bot_ids)) FOR SHARE",
                project,
                row["bot_id"],
            ):
                raise Problem(404)
            await db.execute(
                "UPDATE threads SET project_id=$2 WHERE id=$1 AND owner_user_id=$3",
                thread,
                project,
                self.user,
            )
            changed = await db.fetchrow(_FIELDS, thread, None, None)
            if not changed:
                raise Problem(404)
            await work.commit()
            return summary(changed)

    async def list_threads(
        self, thread: UUID | None = None, bot: UUID | None = None, project: UUID | None = None
    ) -> list[dict[str, object]]:
        async with self.scope.begin() as work:
            if project and not await work.connection.fetchval(
                "SELECT true FROM projects WHERE id=$1", project
            ):
                raise Problem(404)
            rows = await work.connection.fetch(_FIELDS, thread, bot, project)
            return [summary(row) for row in rows]

    async def create(
        self, bot: UUID, *, main: bool, title: str | None = None, project: UUID | None = None
    ) -> dict[str, object]:
        async with self.scope.begin() as work:
            db = work.connection
            state = await db.fetchval("SELECT status FROM bots WHERE id=$1", bot)
            if not state:
                raise Problem(404)
            if project and not await db.fetchval(
                "SELECT true FROM projects WHERE id=$1 AND (cardinality(bot_ids)=0 OR $2=ANY(bot_ids)) FOR SHARE",
                project,
                bot,
            ):
                raise Problem(404)
            thread = uuid4()
            if state == "active":
                await db.execute(
                    """INSERT INTO threads(id,space_id,bot_id,owner_user_id,audience_user_id,
                         origin,last_activity_at,is_main,title,project_id)
                       VALUES ($1,$2,$3,$4,$4,'chat',now(),$5,$6,$7)
                       ON CONFLICT (space_id,bot_id,owner_user_id) WHERE is_main DO NOTHING""",
                    thread,
                    self.space,
                    bot,
                    self.user,
                    main,
                    title,
                    project,
                )
            if main:
                thread = await db.fetchval(
                    "SELECT id FROM threads WHERE bot_id=$1 AND owner_user_id=$2 AND is_main",
                    bot,
                    self.user,
                )
            row = await db.fetchrow(_FIELDS, thread, None, None) if thread else None
            if not row:
                raise Problem(404)
            await work.commit()
            return summary(row, created=not main)

    async def messages(self, thread: UUID) -> list[dict[str, object]]:
        messages, _ = await self._window(thread)
        return messages

    async def page(
        self,
        thread: UUID,
        *,
        before: UUID | None,
        from_id: UUID | None,
        around: UUID | None,
        limit: int,
    ) -> dict[str, object]:
        messages, earlier = await self._window(thread, before, from_id, around, limit)
        return {"messages": messages, "hasEarlier": earlier}

    async def _window(
        self,
        thread: UUID,
        before: UUID | None = None,
        from_id: UUID | None = None,
        around: UUID | None = None,
        limit: int | None = None,
    ) -> tuple[list[dict[str, object]], bool]:
        from drover.threads.activity import reactions

        async with self.scope.begin() as work:
            db = work.connection
            if not await db.fetchval("SELECT true FROM threads WHERE id=$1", thread):
                raise Problem(404)
            cursor = before or from_id or around
            end = start = position = None
            if cursor:
                position = await db.fetchval(
                    "SELECT position FROM messages WHERE thread_id=$1 AND id=$2 AND shelved_at IS NULL",
                    thread,
                    cursor,
                )
                if position is None:
                    raise Problem(404)
            if before:
                end = position
            if from_id:
                start = position
            elif limit:
                window = await db.fetch(
                    """SELECT role,position FROM messages WHERE thread_id=$1 AND position IS NOT NULL
                     AND shelved_at IS NULL AND ($2::int IS NULL OR position<$2) AND ($3::int IS NULL OR position<=$3)
                     ORDER BY position DESC LIMIT 200""",
                    thread,
                    end,
                    position if around else None,
                )
                reached = 0 if around else limit - 1
                if len(window) > reached:
                    start = next(
                        (r["position"] for r in window[reached:] if r["role"] == "user"),
                        window[-1]["position"],
                    )
            rows = await db.fetch(
                """SELECT m.*,r.principal_user_id FROM messages m LEFT JOIN runs r ON m.run_id=r.id
               WHERE m.thread_id=$1 AND m.shelved_at IS NULL AND
                 ((m.position IS NULL AND $2::int IS NULL) OR (m.position>=coalesce($3::int,0) AND ($2 IS NULL OR m.position<$2)))
               ORDER BY m.position NULLS LAST,m.created_at,m.id""",
                thread,
                end,
                start,
            )
            earlier = bool(
                rows
                and rows[0]["position"]
                and start
                and await db.fetchval(
                    "SELECT true FROM messages WHERE thread_id=$1 AND position<$2 AND shelved_at IS NULL",
                    thread,
                    start,
                )
            )
            counts = await reactions(work, [r["id"] for r in rows], self.user)
            return [message_view(r) | {"reactions": counts.get(r["id"])} for r in rows], earlier

    async def seen(self, thread: UUID) -> None:
        async with self.scope.begin() as work:
            result = await work.connection.fetchval(
                """INSERT INTO thread_reads(space_id,audience_user_id,thread_id,seen_through_position,seen_at)
                   SELECT t.space_id,$1,t.id,coalesce(max(m.position),0),now()
                   FROM threads t LEFT JOIN messages m ON m.thread_id=t.id AND m.shelved_at IS NULL
                   WHERE t.id=$2 GROUP BY t.space_id,t.id
                   ON CONFLICT (space_id,thread_id,audience_user_id) DO UPDATE SET
                   seen_through_position=excluded.seen_through_position,seen_at=excluded.seen_at RETURNING true""",
                self.user,
                thread,
            )
            if not result:
                raise Problem(404)
            await work.commit()
        await publish_user_signal(
            self.pool, self.space, self.user, UserSignal(kind="thread.seen", threadId=thread)
        )

    async def queue(self, work: TenantWork, thread: asyncpg.Record, message: UUID) -> UUID:
        run = uuid4()
        await work.connection.execute(
            """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,
               trigger_message_id,root_run_id,depth,status,tainted,attempt,last_event_seq)
               VALUES ($1,$2,$3,$4,$5,'message',$6,$1,0,'queued',false,0,1)""",
            run,
            self.space,
            thread["id"],
            thread["bot_id"],
            self.user,
            message,
        )
        await work.connection.execute(
            """INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
               VALUES ($1,$2,1,$2,$3,$4,'run.queued',$5)""",
            self.space,
            run,
            thread["id"],
            thread["audience_user_id"],
            json.dumps(
                {"status": "queued", "reason": None, "error": None, "attempt": 0, "usage": None}
            ),
        )
        await work.connection.execute("SELECT pg_notify('drover_runs','')")
        return run

    async def send(self, thread: UUID, text: str, steer: bool) -> tuple[UUID, dict[str, object]]:
        if not text.strip() or len(text.encode("utf-16-le")) > 200000:
            raise Problem(400, "Write a message of up to 100000 characters.")
        async with self.scope.begin() as work:
            db = work.connection
            row = await db.fetchrow("SELECT * FROM threads WHERE id=$1 FOR UPDATE", thread)
            if not row:
                raise Problem(404)
            if row["origin"] in {"delegation", "initiative"}:
                raise Problem(409, "This conversation is read-only.")
            active = await db.fetchrow(
                """SELECT id, principal_user_id, cancel_requested_at FROM runs WHERE thread_id=$1
                   AND status IN ('queued','waiting','running')""",
                thread,
            )
            last = None
            if not active:
                if not await db.fetchval(
                    "SELECT status='active' FROM bots WHERE id=$1", row["bot_id"]
                ):
                    raise Problem(400, "This bot is paused or removed, so it cannot answer.")
                last = await db.fetchrow(
                    """SELECT id,position FROM messages WHERE thread_id=$1 AND position IS NOT NULL
                       AND shelved_at IS NULL ORDER BY position DESC LIMIT 1""",
                    thread,
                )
            author_can_steer = bool(
                active
                and active["principal_user_id"] == self.user
                and not active["cancel_requested_at"]
            )
            message = uuid4()
            stored = await db.fetchrow(
                """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                   author_user_id,parts,steers,parent_id) VALUES($1,$2,$3,$4,$5,'user',$6,$7,$8,$9)
                   RETURNING *""",
                message,
                self.space,
                row["audience_user_id"],
                thread,
                None if active else (last["position"] + 1 if last else 1),
                self.user,
                json.dumps([{"type": "text", "text": text}]),
                steer and author_can_steer,
                last["id"] if last else None,
            )
            if stored is None:
                raise RuntimeError("Missing persisted message")
            run = active["id"] if active else await self.queue(work, row, message)
            await db.execute(
                """UPDATE threads SET last_activity_at=clock_timestamp(),
                title=CASE WHEN is_main OR $2 THEN title ELSE coalesce(title,$3) END WHERE id=$1""",
                thread,
                bool(active),
                text.strip()[:80],
            )
            await work.commit()
        await publish_user_signal(
            self.pool,
            self.space,
            self.user,
            UserSignal(kind="thread.changed", threadId=thread, runId=run),
        )
        view = message_view(stored)
        if author_can_steer and not steer:
            view["steerableRunId"] = run
        return run, {"message": view, "run": await Runs(self.pool).get(self.space, self.user, run)}
