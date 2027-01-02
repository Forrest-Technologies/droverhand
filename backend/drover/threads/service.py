"""Thread reads and single-writer queue transitions."""

import json
from datetime import UTC, datetime
from uuid import UUID

import asyncpg

from drover.catalog import sync_builtins_once
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.files import FileSettings, attach_message_files
from drover.files.service import FileAttachmentError
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import DEFAULT, Policy
from drover.rules.suggestions import briefs as suggestion_briefs
from drover.runs.contracts import RunSummary, UserSignal
from drover.runs.repository import Runs
from drover.runs.signals import USER_CHANNEL, signal_users, user_signal_payload
from drover.schedules.initiative import first_brief
from drover.threads import exchanges as bot_exchanges
from drover.threads import handoff
from drover.threads.cards import Answer, answer_text
from drover.threads.host import CHAT_TOOLS, chat_host
from drover.threads.parts import Quote, Reference, assemble, direct_text
from drover.timestamps import format_offset

HANDOFF_READ_ONLY = (
    "This is a bot's work on a task another bot handed over, so it is read-only. "
    "To change the work, send your message in the conversation where the task was given."
)


def _thread_query(*, recent: bool, where: str = "", limit: int = 200) -> str:
    """The thread summary rows: $1 one thread or none, $2 a bot or none, $3 a project or none.

    The threads are picked and cut to `limit` first, and only those get the run laterals and the
    new-message check. The newest finished run is read only for one thread ($1): a list leaves it
    out, so the planner never prices it. Priced for every thread, its estimate put the list over
    PostgreSQL's JIT threshold, and compiling cost far more than the query itself.
    """
    finished = (
        """LEFT JOIN LATERAL (SELECT * FROM runs WHERE thread_id=t.id AND parent_run_id IS NULL
                    AND bot_id=t.bot_id AND active.id IS NULL AND $1::uuid IS NOT NULL
                    AND finished_at IS NOT NULL ORDER BY finished_at DESC,id DESC LIMIT 1) recent ON true"""
        if recent
        else """LEFT JOIN LATERAL (SELECT NULL::uuid id,NULL::varchar status,
                    NULL::timestamptz started_at,NULL::timestamptz finished_at) recent ON true"""
    )
    # Unfinished runs are few and have an index of their own, so a list reads them once. One thread
    # reads only its own runs.
    active = (
        """LEFT JOIN LATERAL (SELECT id FROM runs WHERE thread_id=t.id AND parent_run_id IS NULL
                    AND status IN ('queued','running','waiting') ORDER BY id LIMIT 1) active ON true"""
        if recent
        else """LEFT JOIN (SELECT DISTINCT ON (thread_id) thread_id,id FROM runs
                    WHERE parent_run_id IS NULL AND status IN ('queued','running','waiting')
                    ORDER BY thread_id,id) active ON active.thread_id=t.id"""
    )
    # Every part is a constant of this module; values only ever go in as $n parameters.
    return f"""
SELECT t.id, t.bot_id, t.bot_id=t.space_id AS is_yours, t.audience_user_id, t.title, t.last_activity_at, t.is_main, t.project_id,
       t.context_from_position, active.id active_id, recent.id finished_id, recent.status finished_status,
       recent.started_at, recent.finished_at, mine.status mine_status, mine.finished_at mine_finished,
       mine.id mine_id, mine.error mine_error, seen.seen_at,
       mine.status='waiting' AND (mine.status_reason IS DISTINCT FROM 'awaiting_approval'
         OR EXISTS(SELECT 1 FROM runs child JOIN tool_calls c ON c.run_id=child.id
            WHERE child.root_run_id=mine.id AND c.status='pending_approval')) awaiting,
       EXISTS(SELECT 1 FROM messages m LEFT JOIN runs r ON m.run_id=r.id
              WHERE m.thread_id=t.id AND m.shelved_at IS NULL AND m.role='assistant'
              AND m.position>coalesce(seen.seen_through_position,0)
              AND ((r.principal_user_id=sys.current_user_id() AND r.parent_run_id IS NULL)
                   OR (m.run_id IS NULL AND m.author_bot_id<>t.bot_id
                       AND m.parts->0->>'exchange' IS DISTINCT FROM 'true')
                   OR m.mark='initiative'
                   OR (m.run_id IS NULL AND m.schedule_id IS NOT NULL))) has_new
FROM (SELECT * FROM threads t
       WHERE ($1::uuid IS NULL OR t.id=$1) AND ($2::uuid IS NULL OR t.bot_id=$2)
         AND ($1 IS NOT NULL OR t.archived_at IS NULL)
         AND ($3::uuid IS NULL OR t.project_id=$3)
         AND ($1 IS NOT NULL OR $2 IS NOT NULL OR $3 IS NOT NULL
              OR t.owner_user_id=sys.current_user_id()){where}
       ORDER BY t.last_activity_at DESC,t.id DESC LIMIT {limit}) t
LEFT JOIN thread_reads seen ON seen.thread_id=t.id AND seen.audience_user_id=sys.current_user_id()
{active}
{finished}
LEFT JOIN LATERAL (SELECT id,status,status_reason,error,finished_at FROM runs
                    WHERE thread_id=t.id AND parent_run_id IS NULL
                    AND principal_user_id=sys.current_user_id() ORDER BY id DESC LIMIT 1) mine ON true
ORDER BY t.last_activity_at DESC,t.id DESC
"""  # noqa: S608


# One thread's row ($1 set), with its newest finished run.
_FIELDS = _thread_query(recent=True)
# A list of threads ($1 null).
# Removed bots keep their history by thread id, but cannot answer from the inbox.
_LIST = _thread_query(
    recent=False,
    # The inbox has neither a bot nor a project filter. Open delegated work from its caller.
    where="""
         AND ($2::uuid IS NOT NULL OR $3::uuid IS NOT NULL OR t.origin<>'delegation')
         AND EXISTS (SELECT 1 FROM bots b WHERE b.id=t.bot_id AND b.status<>'removed')""",
)
# A bot's side chats, 30 to a page and one more to tell whether there are older ones.
_SIDE_CHATS = _thread_query(
    recent=False,
    where="""
         AND NOT t.is_main AND t.project_id IS NULL AND t.origin<>'delegation'
         AND ($4::timestamptz IS NULL OR (t.last_activity_at,t.id)<($4,$5::uuid))""",
    limit=31,
)


# What stands beside the messages of a page ($2) of a thread ($1): one row for each parent in $3,
# or for none when $4, whose message has several versions, or one row with no version. Every row
# says whether the page has a reaction, a rule suggested to its reader ($5) or outreach to them,
# which most pages have none of, and whether an earlier message than $6 exists.
_BESIDE = """
SELECT beside.*, line.parent_id, line.versions
FROM (SELECT EXISTS(SELECT 1 FROM message_reactions WHERE message_id=ANY($2::uuid[])) reacted,
             EXISTS(SELECT 1 FROM rule_suggestions
                    WHERE message_id=ANY($2::uuid[]) AND user_id=$5) suggested,
             EXISTS(SELECT 1 FROM initiative_outreach
                    WHERE message_id=ANY($2::uuid[]) AND audience_user_id=$5) reached_out,
             EXISTS(SELECT 1 FROM messages
                    WHERE thread_id=$1 AND position<$6::int AND shelved_at IS NULL) earlier) beside
LEFT JOIN (SELECT parent_id, array_agg(id ORDER BY created_at,id) AS versions
             FROM messages WHERE thread_id=$1 AND position IS NOT NULL AND deleted_at IS NULL
              AND (parent_id=ANY($3::uuid[]) OR ($4 AND parent_id IS NULL))
            GROUP BY parent_id HAVING count(*)>1) line ON true
"""

# What a post by $5 leaves beside its message ($11) and run ($12), in one statement: the thread's
# activity and title, the bot's initiative, the key the send can be repeated under, and the signal
# to the person's clients. The parts may run in any order; the send key reads only the row the
# thread update returns. Two of their locks can wait for another transaction: the one on a new
# initiative, and the key share the send key's reference takes on the run, which waits for
# whoever holds that run for update. Each post locks its own thread and bot before this
# statement, and the person's initiative is the only row two posts compete for, so posts at the same
# time cannot wait in a circle.
# A first private turn ($7) enrolls the person once, with this bot as their lead, and never resets a
# pause or an opt-out. A later bot takes the role only when no bot holds it. The device's zone ($15,
# with the first brief $16 in it) is taken once, until a device or the person gave one. The lead then
# introduces itself with the next delivery, after the answer to this message had time to arrive.
_POSTED = """
WITH moved AS (
    UPDATE threads SET last_activity_at=clock_timestamp(),
      title=CASE WHEN is_main OR $2 THEN title ELSE coalesce(nullif(title,''),nullif($3,'')) END
    WHERE id=$1 RETURNING id, project_id, audience_user_id),
  target AS (
    SELECT p.id FROM projects p JOIN moved t
      ON p.id=t.project_id AND t.audience_user_id=sys.everyone()
    FOR NO KEY UPDATE OF p SKIP LOCKED),
  touched AS (
    UPDATE projects SET last_moved_at=now() WHERE id IN (SELECT id FROM target)
    RETURNING id),
  enrolled AS (
    INSERT INTO person_initiative(space_id,audience_user_id,lead_bot_id,next_check_at,quiet_hours,
      next_brief_at,zone_known,next_outreach_at)
    SELECT space_id,$5,id,now()+make_interval(mins=>$8),
      '{"start":"21:00:00","end":"07:00:00"}'::jsonb
        ||jsonb_build_object('time_zone',coalesce($15::text,'UTC')),
      $16,$15::text IS NOT NULL,now()+interval '1 minute' FROM bots
     WHERE $7 AND id=$6 AND initiative_allowed
    ON CONFLICT(space_id,audience_user_id) DO NOTHING),
  known AS (
    UPDATE person_initiative SET
      lead_bot_id=coalesce(lead_bot_id,(SELECT id FROM bots
        WHERE id=$6 AND initiative_allowed AND NOT id=ANY(private_bot_ids))),
      quiet_hours=CASE WHEN zone_known OR $15::text IS NULL THEN quiet_hours
        ELSE quiet_hours||jsonb_build_object('time_zone',$15::text) END,
      next_brief_at=CASE WHEN zone_known OR $15::text IS NULL THEN next_brief_at ELSE $16 END,
      zone_known=zone_known OR $15::text IS NOT NULL,
      next_outreach_at=CASE WHEN introduced_at IS NULL
        THEN coalesce(next_outreach_at,now()+interval '1 minute') ELSE next_outreach_at END
     WHERE $7 AND audience_user_id=$5 AND (
       lead_bot_id IS NULL AND EXISTS(SELECT FROM bots
         WHERE id=$6 AND initiative_allowed AND NOT id=ANY(private_bot_ids))
       OR NOT zone_known AND $15::text IS NOT NULL
       OR introduced_at IS NULL AND next_outreach_at IS NULL)),
  keyed AS (
    INSERT INTO message_send_keys(space_id,audience_user_id,thread_id,request_key,payload_hash,
      message_id,run_id)
    SELECT $4,$5,id,$9,$10,$11,$12 FROM moved WHERE $9::uuid IS NOT NULL)
SELECT (SELECT project_id FROM moved) AS project_id,
       (SELECT audience_user_id FROM moved) AS audience_user_id,
       (SELECT id FROM touched) AS touched_project_id,
       pg_notify($13,$14)
"""

# How far back a page looks for the person's message that opens it.
_WINDOW = 200

_CAUSES = {
    "unreachable": "model_unreachable",
    "invalid_key": "model_unreachable",
    "model_unavailable": "model_unreachable",
    "rejected": "model_refused",
    "retry_later": "model_busy",
    "out_of_credit": "model_out_of_credit",
    "step_limit": "budget_reached",
    "token_limit": "budget_reached",
    "unmetered_call_limit": "budget_reached",
    # Only the model-step tree budget fails a run with this code; a refused handoff does not.
    "budget_exceeded": "budget_reached",
    "stopped_by_rule": "stopped_by_rule",
    "blocked_by_rule": "stopped_by_rule",
    "lease_lost": "server_restarted",
}


def _failure(row: asyncpg.Record) -> dict[str, object]:
    error = json.loads(row["mine_error"] or "null") or {}
    code = error.get("code", "")
    limit = error.get("limit")
    return {
        "runId": row["mine_id"],
        "cause": _CAUSES.get(code, "unknown"),
        "reported": f"{code}: {error.get('message', '')}" if error else "",
        "limit": {key: limit[key] for key in ("kind", "used", "cap")} if limit else None,
    }


def summary(
    row: asyncpg.Record, *, created: bool = False, detail: bool = False
) -> dict[str, object]:
    timing = None
    if detail and row["finished_id"]:
        timing = {
            "runId": row["finished_id"],
            "status": row["finished_status"],
            "startedAt": format_offset(row["started_at"]) if row["started_at"] else None,
            "finishedAt": format_offset(row["finished_at"]),
        }
    failed = row["mine_status"] == "failed"
    return {
        "id": row["id"],
        "botId": row["bot_id"],
        "isShared": row["audience_user_id"].int == 0,
        "title": row["title"],
        "lastActivityAt": format_offset(row["last_activity_at"]),
        "activeRunId": row["active_id"],
        "isMain": row["is_main"],
        **({"isYours": True} if row.get("is_yours") else {}),
        "projectId": row["project_id"],
        "contextFromPosition": row["context_from_position"],
        "lastRunTiming": timing,
        "attention": None
        if created
        else {
            "waitingForYou": bool(row["awaiting"]),
            "failed": failed and (not row["seen_at"] or row["seen_at"] < row["mine_finished"]),
            "hasNew": row["has_new"],
            "lastFailure": _failure(row) if failed else None,
        },
    }


def message_view(row: asyncpg.Record) -> dict[str, object]:
    parts = []
    receipts = json.loads(row.get("pending_receipts") or "{}")
    for item in json.loads(row["parts"]):
        kind = item["type"]
        if kind not in {
            "text",
            "reasoning",
            "source",
            "quote",
            "tool_call",
            "tool_result",
            "image",
            "file",
            "bot_mention",
            "thread_reference",
            "skill_reference",
            "page_reference",
            "call_body",
            "answer",
            "handoff",
        }:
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
                "skillReference",
                "pageReference",
            )
        )
        part.update(kind=kind, isError=item.get("is_error", False))
        if kind in {"file", "image"}:
            media = item["media_type"]
            image = kind == "image"
            file_kind = (
                "image"
                if image
                else "text"
                if media.startswith("text/")
                or media in {"application/json", "application/xml", "application/yaml"}
                else "other"
            )
            part.update(
                fileId=item["file_id"],
                mediaType=media,
                text=item.get("alt_text") if image else item["name"],
                file={
                    "id": item["file_id"],
                    "name": item.get("name") or "picture",
                    "contentType": media,
                    "kind": file_kind,
                    "size": item.get("size", 0),
                    "width": item.get("width"),
                    "height": item.get("height"),
                    "preview": item.get("preview"),
                    "caption": item.get("caption"),
                },
            )
        elif kind == "handoff":
            part["handoff"] = {
                "childRunId": item["child_run_id"],
                "fromBotId": item["from_bot_id"],
                "fromBotName": item["from_bot_name"],
                "toBotId": item["to_bot_id"],
                "delegationThreadId": item["delegation_thread_id"],
                "task": item["task"],
                "outcome": item["outcome"],
                "answer": item.get("answer"),
                "answerCut": item.get("answer_cut", False),
            }
            if row.get("split_note"):
                part["separateRequest"] = True
            # RunViews.ToResponses: the note's plain words follow, for a client that does not know it.
            parts.append(part)
            part = dict.fromkeys(part) | {"kind": "text", "isError": False}
            part.pop("separateRequest", None)
            part["text"] = handoff.plain_text(item)
        elif kind == "call_body":
            part["text"] = item["text"]
        elif kind == "bot_mention":
            part["botMention"] = {"botId": item["bot_id"], "botName": item["bot_name"]}
        elif kind == "thread_reference":
            part["threadReference"] = {
                "threadId": item["thread_id"],
                "title": item["title"],
                "cut": item.get("cut", False),
            }
        elif kind == "skill_reference":
            part["skillReference"] = {"skillId": item["skill_id"], "name": item["name"]}
        elif kind == "page_reference":
            part["pageReference"] = {
                "pageId": item["page_id"],
                "title": item["title"],
                "version": item.get("version"),
            }
            part["text"] = item.get("excerpt")
        elif kind == "answer":
            part["answer"] = {
                "toolCallId": item["tool_call_id"],
                "choices": item.get("choices"),
                "text": item.get("text"),
                "values": item.get("values"),
                "otherFields": item.get("other_fields"),
            }
        elif kind == "quote":
            part.update(
                text=item.get("excerpt"),
                quotedMessageId=item.get("message_id"),
                author=item.get("author_label"),
                quotedAuthorUserId=item.get("author_user_id"),
            )
        elif kind in {"text", "reasoning", "source"}:
            part.update(text=item.get("text", item.get("title")), url=item.get("url"))
        else:
            # A failed reply can leave a committed note without a tool message.
            if kind == "tool_call" and item.get("tool_call_id") in receipts:
                item["result"] = {"aboutYou": receipts[item["tool_call_id"]]}
            # Reflect a later Undo without rewriting the stored conversation or model input.
            if kind == "tool_result" and item.get("tool_call_id") in (
                row.get("undone_notes") or ()
            ):
                about = item["result"].get("aboutYou")
                if isinstance(about, dict):
                    about["undone"] = True
            if kind == "tool_call" and item.get("tool_call_id") in (
                row.get("exchange_calls") or ()
            ):
                part["separateRequest"] = True
            part.update(
                toolCallId=item.get("tool_call_id"),
                toolName=item.get("tool_name"),
                arguments=json.dumps(item["arguments"], separators=(",", ":"))
                if "arguments" in item
                else None,
                result=json.dumps(item["result"], separators=(",", ":"))
                if "result" in item
                else None,
            )
        parts.append(part)
    return {
        "id": row["id"],
        "threadId": row["thread_id"],
        "position": row["position"],
        "role": row["role"],
        "runId": row["run_id"],
        "createdAt": format_offset(row["created_at"]),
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

    async def side_chats(
        self, bot: UUID | None, before: datetime | None, cursor: UUID | None
    ) -> dict[str, object]:
        async with self.scope.begin() as work:
            db = work.connection
            if bot is None:
                bot = self.space
            elif not await db.fetchval(
                "SELECT true FROM bots WHERE id=$1 AND NOT is_chat_host AND status<>'removed'",
                bot,
            ):
                raise Problem(404)
            rows = await db.fetch(_SIDE_CHATS, None, bot, None, before, cursor)
            return {
                "chats": [summary(r) for r in rows[:30]],
                "older": {
                    "lastActivityAt": format_offset(rows[29]["last_activity_at"]),
                    "id": rows[29]["id"],
                }
                if len(rows) > 30
                else None,
            }

    async def steer(self, thread: UUID, message: UUID, run: UUID) -> dict[str, object]:
        async with self.scope.begin() as work:
            db = work.connection
            origin = await db.fetchval("SELECT origin FROM threads WHERE id=$1 FOR UPDATE", thread)
            found = await db.fetchrow(
                "SELECT * FROM messages WHERE id=$1 AND thread_id=$2 AND role='user' FOR UPDATE",
                message,
                thread,
            )
            if not origin or not found:
                raise Problem(404)
            if found["author_user_id"] != self.user:
                raise Problem(403)
            if origin in {"delegation", "initiative"}:
                raise Problem(409, HANDOFF_READ_ONLY)
            if found["withheld"] or any(
                found[k] is not None
                for k in ("position", "run_id", "schedule_id", "mark", "shelved_at", "deleted_at")
            ):
                raise Problem(409, "This message is no longer waiting to be sent.")
            active = await db.fetchrow(
                "SELECT * FROM runs WHERE id=$1 AND thread_id=$2 FOR UPDATE", run, thread
            )
            if not active:
                raise Problem(404)
            if (
                active["parent_run_id"]
                or active["status"] not in {"queued", "running", "waiting"}
                or active["cancel_requested_at"]
            ):
                raise Problem(409, "That run is no longer available to steer.")
            if active["principal_user_id"] != self.user:
                raise Problem(403)
            changed = await db.fetchrow(
                "UPDATE messages SET steers=true WHERE id=$1 RETURNING *", message
            )
            if not changed:
                raise Problem(404)
            await signal_users(
                work,
                self.space,
                [self.user],
                UserSignal(kind="thread.changed", threadId=thread, runId=run),
            )
            await work.commit()
        return message_view(changed)

    async def assign(self, thread: UUID, project: UUID | None) -> dict[str, object]:
        async with self.scope.begin() as work:
            db = work.connection
            row = await db.fetchrow(
                """SELECT bot_id,owner_user_id,project_id,audience_user_id FROM threads
                   WHERE id=$1 AND bot_id<>space_id""",
                thread,
            )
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
                """WITH moved AS (
                    UPDATE threads SET project_id=$2 WHERE id=$1 AND owner_user_id=$3 RETURNING id
                ) UPDATE runs SET cancel_requested_at=now() WHERE thread_id IN (SELECT id FROM moved)
                  AND board_number IS NOT NULL AND board_project_id IS DISTINCT FROM $2
                  AND status IN ('queued','running','waiting')""",
                thread,
                project,
                self.user,
            )
            changed = await db.fetchrow(_FIELDS, thread, None, None)
            if not changed:
                raise Problem(404)
            missed: list[UUID] = []
            if row["audience_user_id"] == UUID(int=0):
                affected = sorted({p for p in (row["project_id"], project) if p})
                if affected:
                    touched = {
                        r["id"]
                        for r in await db.fetch(
                            """WITH target AS (
                                SELECT id FROM projects WHERE id=ANY($1::uuid[])
                                ORDER BY id FOR NO KEY UPDATE SKIP LOCKED
                            ) UPDATE projects SET last_moved_at=now()
                              WHERE id IN (SELECT id FROM target) RETURNING id""",
                            affected,
                        )
                    }
                    missed = [p for p in affected if p not in touched]
            await work.commit()
        if missed:
            async with self.scope.begin() as work:
                await work.connection.execute(
                    "UPDATE projects SET last_moved_at=now() WHERE id=ANY($1::uuid[])",
                    missed,
                )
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
            rows = await work.connection.fetch(
                _LIST if thread is None else _FIELDS, thread, bot, project
            )
            return [summary(row, detail=thread is not None) for row in rows]

    @staticmethod
    async def read(work: TenantWork, thread: UUID) -> dict[str, object]:
        """One thread as ``list_threads`` shows it, in a transaction the caller already has."""
        row = await work.connection.fetchrow(_FIELDS, thread, None, None)
        if not row:
            raise Problem(404)
        return summary(row, detail=True)

    async def create(
        self, bot: UUID | None, *, main: bool, title: str | None = None, project: UUID | None = None
    ) -> dict[str, object]:
        async with self.scope.begin() as work:
            db = work.connection
            if bot is None:
                if main or project:
                    raise Problem(400)
                bot = await chat_host(work, self.space)
                state = "active"
            else:
                state = await db.fetchval(
                    "SELECT status FROM bots WHERE id=$1 AND NOT is_chat_host AND status<>'removed'",
                    bot,
                )
            if not state:
                raise Problem(404)
            if project and not await db.fetchval(
                "SELECT true FROM projects WHERE id=$1 AND (cardinality(bot_ids)=0 OR $2=ANY(bot_ids)) FOR SHARE",
                project,
                bot,
            ):
                raise Problem(404)
            thread = uuid7()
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
            from drover.work import touch_shared_thread

            if row["audience_user_id"].int == 0:
                await touch_shared_thread(work, row["id"])
            await work.commit()
            return summary(row, created=not main, detail=main)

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
        exchanges: bool = False,
    ) -> dict[str, object]:
        if not exchanges:
            messages, earlier = await self._window(thread, before, from_id, around, limit)
            return {"messages": messages, "hasEarlier": earlier}
        entries: list[dict[str, object]] = []
        messages, earlier = await self._window(thread, before, from_id, around, limit, entries)
        return {
            "messages": messages,
            "hasEarlier": earlier,
            "exchanges": entries,
        }

    async def _window(
        self,
        thread: UUID,
        before: UUID | None = None,
        from_id: UUID | None = None,
        around: UUID | None = None,
        limit: int | None = None,
        entries: list[dict[str, object]] | None = None,
    ) -> tuple[list[dict[str, object]], bool]:
        from drover.threads.activity import reactions
        from drover.threads.outreach import attach

        async with self.scope.begin() as work:
            db = work.connection
            cursor = before or from_id or around
            end = start = position = None
            earlier: bool | None = None
            selection = None
            if entries is not None and limit:
                selection = await bot_exchanges.window(
                    work, thread, self.user, before, from_id, around, limit, _WINDOW
                )
                entries.extend(selection.entries)
                earlier = selection.earlier
            elif cursor:
                position = await db.fetchval(
                    "SELECT position FROM messages WHERE thread_id=$1 AND id=$2 AND shelved_at IS NULL",
                    thread,
                    cursor,
                )
                if position is None:
                    raise Problem(404)
            if before:
                end = position
            if selection is None and from_id:
                start = position
            elif selection is None and limit:
                window = await db.fetch(
                    """SELECT role,position FROM messages WHERE thread_id=$1 AND position IS NOT NULL
                     AND shelved_at IS NULL AND ($2::int IS NULL OR position<$2) AND ($3::int IS NULL OR position<=$3)
                     ORDER BY position DESC LIMIT $4""",
                    thread,
                    end,
                    position if around else None,
                    _WINDOW,
                )
                reached = 0 if around else limit - 1
                if len(window) > reached:
                    start = next(
                        (r["position"] for r in window[reached:] if r["role"] == "user"),
                        window[-1]["position"],
                    )
                    # A window that ends above the start has not looked below it.
                    earlier = window[-1]["position"] < start or None
                if len(window) < _WINDOW:
                    earlier = bool(earlier)
            rows = await db.fetch(
                """SELECT m.*,r.principal_user_id,
                  CASE WHEN $4::uuid[] IS NOT NULL AND m.parts->0->>'type'='handoff'
                    THEN EXISTS(SELECT FROM runs child JOIN tool_calls c ON c.id=child.parent_tool_call_id
                       JOIN messages q ON q.id=child.trigger_message_id
                       JOIN threads t ON t.id=m.thread_id
                       WHERE child.id=(m.parts->0->>'child_run_id')::uuid AND child.bot_id=t.bot_id
                         AND child.principal_user_id=sys.current_user_id() AND t.is_main
                         AND t.audience_user_id=sys.current_user_id() AND t.owner_user_id=sys.current_user_id()
                         AND c.tool_name IN ('delegate','message_bot') AND c.child_run_id=child.id
                         AND c.started_at IS NOT NULL AND NOT q.withheld AND q.deleted_at IS NULL
                         AND q.shelved_at IS NULL)
                  END AS split_note,
                  CASE WHEN $4::uuid[] IS NOT NULL AND m.role='assistant' THEN
                    ARRAY(SELECT c.id::text FROM tool_calls c WHERE c.run_id=m.run_id
                      AND c.tool_name IN ('delegate','message_bot') AND c.child_run_id IS NOT NULL)
                  END AS exchange_calls,
                  CASE WHEN r.bot_id=r.space_id AND m.role='tool' THEN
                    ARRAY(SELECT c.id::text FROM tool_calls c
                          WHERE c.space_id=r.space_id AND c.run_id=r.id AND c.chat_note->>'undone'='true')
                  END AS undone_notes,
                  CASE WHEN r.bot_id=r.space_id AND m.role='assistant' AND NOT m.withheld
                    AND r.status IN ('failed','cancelled','completed') THEN
                    (SELECT jsonb_object_agg(c.id::text,(c.result->'aboutYou') ||
                             jsonb_build_object('undone',coalesce(c.chat_note->>'undone'='true',false)))
                       FROM tool_calls c WHERE c.space_id=r.space_id AND c.run_id=r.id
                        AND c.status='completed' AND c.chat_note IS NOT NULL AND c.result ? 'aboutYou'
                        AND m.parts @> jsonb_build_array(jsonb_build_object('type','tool_call','tool_call_id',c.id::text))
                        AND NOT EXISTS(SELECT FROM messages t WHERE t.thread_id=m.thread_id AND t.run_id=r.id
                            AND t.role='tool' AND t.parts @> jsonb_build_array(
                                  jsonb_build_object('type','tool_result','tool_call_id',c.id::text))))
                  END AS pending_receipts,
                  CASE WHEN m.author_user_id=sys.current_user_id() AND m.role='user'
                    AND m.position IS NULL AND m.run_id IS NULL AND m.schedule_id IS NULL
                    AND m.mark IS NULL AND NOT m.withheld AND m.deleted_at IS NULL AND NOT m.steers
                  THEN (SELECT active.id FROM runs active WHERE active.thread_id=$1
                    AND active.parent_run_id IS NULL AND active.cancel_requested_at IS NULL
                    AND active.principal_user_id=sys.current_user_id()
                    AND active.status IN ('queued','waiting','running') ORDER BY active.id LIMIT 1)
                  END AS steerable_run_id
               FROM messages m LEFT JOIN runs r ON m.run_id=r.id
               WHERE m.thread_id=$1 AND m.shelved_at IS NULL AND
                 ((m.position IS NULL AND $2::int IS NULL AND NOT $5::boolean) OR
                  (m.position IS NOT NULL AND CASE WHEN $4::uuid[] IS NULL
                   THEN m.position>=coalesce($3::int,0) AND ($2 IS NULL OR m.position<$2)
                   ELSE m.id=ANY($4) END))
               ORDER BY m.position NULLS LAST,m.created_at,m.id""",
                thread,
                end,
                start,
                selection.ids if selection else None,
                before is not None,
            )
            # A message is only ever in a thread its reader can see, so only an empty page asks.
            if (
                not rows
                and not entries
                and not await db.fetchval("SELECT true FROM threads WHERE id=$1", thread)
            ):
                raise Problem(404)
            if not rows:
                return [], bool(earlier)
            if selection is None and (not rows[0]["position"] or not start):
                earlier = False
            ids = [r["id"] for r in rows]
            placed = [r["parent_id"] for r in rows if r["position"] is not None]
            beside = await db.fetch(
                _BESIDE,
                thread,
                ids,
                [parent for parent in placed if parent],
                None in placed,
                self.user,
                start if earlier is None else None,
            )
            any_of = beside[0]
            if earlier is None:
                earlier = any_of["earlier"]
            versions = {line["parent_id"]: line["versions"] for line in beside if line["versions"]}
            counts = await reactions(work, ids, self.user) if any_of["reacted"] else {}
            suggestions = (
                await suggestion_briefs(work, ids, self.user) if any_of["suggested"] else {}
            )
            rendered = [
                message_view(r)
                | {
                    "reactions": counts.get(r["id"], []),
                    "steerableRunId": r["steerable_run_id"],
                    "versions": versions.get(r["parent_id"]) if r["position"] is not None else None,
                    "suggestion": suggestions.get(r["id"]),
                }
                for r in rows
            ]
            if any_of["reached_out"]:
                await attach(db, rendered, self.user)
            return rendered, earlier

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
            await signal_users(
                work, self.space, [self.user], UserSignal(kind="thread.seen", threadId=thread)
            )
            await work.commit()

    async def queue(self, work: TenantWork, thread: asyncpg.Record, message: UUID) -> UUID:
        """Store the run and its first event and wake the worker on commit, in one statement."""
        run = uuid7()
        if thread["bot_id"] == self.space:
            # Worker synchronization would be too late for the fixed host grants below.
            await sync_builtins_once(work, self.space)
        await work.connection.execute(
            # A chat may predate a new fixed grant. Fill missing rows before the
            # worker reads effective grants, including on the first turn after an upgrade.
            """WITH missing AS (
                 INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
                 SELECT $2,$4,t.id,'allow','current' FROM tools t
                 WHERE $2::uuid=$4::uuid AND t.space_id=$2 AND t.source_kind='builtin'
                   AND t.state='available' AND t.name=ANY($9::text[])
                   AND NOT EXISTS (SELECT FROM tool_grants g WHERE g.bot_id=$4 AND g.tool_id=t.id)
                 ORDER BY t.id ON CONFLICT DO NOTHING),
               queued AS (
                 INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,
                 trigger_message_id,root_run_id,depth,status,tainted,attempt,last_event_seq)
                 VALUES ($1,$2,$3,$4,$5,'message',$6,$1,0,'queued',$10,0,1)),
               logged AS (
                 INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,
                 type,data) VALUES ($2,$1,1,$1,$3,$7,'run.queued',$8))
               SELECT pg_notify('drover_runs','')""",
            run,
            self.space,
            thread["id"],
            thread["bot_id"],
            self.user,
            message,
            thread["audience_user_id"],
            json.dumps(
                {"status": "queued", "reason": None, "error": None, "attempt": 0, "usage": None}
            ),
            sorted(CHAT_TOOLS) if thread["bot_id"] == self.space else [],
            thread["inherited_chat_taint"],
        )
        return run

    async def send(
        self,
        thread: UUID,
        text: str,
        steer: bool,
        *,
        policy: Policy = DEFAULT,
        settings: FileSettings | None = None,
        files: list[UUID] | None = None,
        quote: Quote | None = None,
        answer: Answer | None = None,
        refs: list[Reference] | None = None,
        summary: bool = True,
        request_key: UUID | None = None,
        payload_hash: bytes | None = None,
        time_zone: str | None = None,
    ) -> tuple[UUID, dict[str, object]]:
        """``summary=False`` leaves out the run's view and gives only its ``lastEventSeq`` (a live
        call's hand-over). ``time_zone`` is the sending device's, when this server knows it."""
        if files and (not settings or len(files) > settings.max_files_per_message):
            raise Problem(400, "Attach up to 10 files.")
        if files and len(files) != len(set(files)):
            raise Problem(400, "The same file is attached twice.")
        if answer is not None and (text or files or refs or quote):
            raise Problem(400, "Send a card answer by itself.")
        if (not text.strip() and not files and not refs and answer is None) or len(
            text.encode("utf-16-le")
        ) > 200000:
            raise Problem(400, "Write a message of up to 100000 characters.")
        if request_key is not None and payload_hash is None:
            raise RuntimeError("A request identity needs its payload hash")
        replayed: tuple[asyncpg.Record, UUID, bool, bool, int] | None = None
        posted: asyncpg.Record | None = None
        async with self.scope.begin() as work:
            db = work.connection
            row = await db.fetchrow("SELECT * FROM threads WHERE id=$1 FOR UPDATE", thread)
            if not row:
                raise Problem(404)
            if row["origin"] in {"delegation", "initiative"}:
                raise Problem(409, HANDOFF_READ_ONLY)
            # A waiter that locked the thread after another send committed must read the
            # key in a new statement: READ COMMITTED rechecks the locked thread row, but
            # a join in that same command can miss the other transaction's insert.
            prior = None
            if request_key is None:
                active = await db.fetchrow(
                    """SELECT id, principal_user_id, cancel_requested_at, board_review, last_event_seq FROM runs WHERE thread_id=$1
                       AND parent_run_id IS NULL AND status IN ('queued','waiting','running') ORDER BY id LIMIT 1""",
                    thread,
                )
            else:
                state = await db.fetchrow(
                    """SELECT active.id, active.principal_user_id, active.cancel_requested_at,
                              active.last_event_seq,active.board_review, prior.payload_hash AS send_payload_hash,
                              prior.message_id AS send_message_id, prior.run_id AS send_run_id
                       FROM (SELECT $1::uuid AS thread_id) t
                       LEFT JOIN LATERAL (
                           SELECT id, principal_user_id, cancel_requested_at, board_review, last_event_seq FROM runs
                           WHERE thread_id=t.thread_id AND parent_run_id IS NULL
                             AND status IN ('queued','waiting','running') ORDER BY id LIMIT 1
                       ) active ON true
                       LEFT JOIN message_send_keys prior
                         ON prior.space_id=$2 AND prior.audience_user_id=$3
                        AND prior.thread_id=t.thread_id AND prior.request_key=$4""",
                    thread,
                    self.space,
                    self.user,
                    request_key,
                )
                if state is None:
                    raise RuntimeError("Missing send state")
                active = state if state["id"] is not None else None
                if state["send_message_id"] is not None:
                    prior = state
            if active and active["board_review"]:
                raise Problem(
                    409, "Wait for the repository review to stop before sending a message."
                )
            if prior is not None:
                replayed = await self._replay_send(work, thread, prior, payload_hash, active)
            if replayed is None:
                last = None
                if not active:
                    ready = await db.fetchrow(
                        """SELECT m.id,m.position FROM bots b LEFT JOIN LATERAL (
                             SELECT id,position FROM messages WHERE thread_id=$2
                             AND position IS NOT NULL AND shelved_at IS NULL
                             ORDER BY position DESC LIMIT 1) m ON true
                           WHERE b.id=$1 AND b.status='active'""",
                        row["bot_id"],
                        thread,
                    )
                    if ready is None:
                        raise Problem(400, "This bot is paused or removed, so it cannot answer.")
                    last = ready if ready["id"] is not None else None
                author_can_steer = bool(
                    active
                    and active["principal_user_id"] == self.user
                    and not active["cancel_requested_at"]
                )
                if answer:
                    text = await answer_text(work, thread, self.user, answer)
                    if not text.strip() or len(text.encode("utf-16-le")) > 200000:
                        raise Problem(400, "Write a message of up to 100000 characters.")
                parts = await assemble(work, row, self.user, text, refs or [], quote, files or [])
                if answer:
                    parts.append(
                        {
                            "type": "answer",
                            "tool_call_id": str(answer.toolCallId),
                            "choices": answer.choices,
                            "text": answer.text,
                            "values": answer.values,
                            "other_fields": answer.otherFields,
                        }
                    )
                message = uuid7()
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
                    json.dumps(parts),
                    steer and author_can_steer,
                    last["id"] if last else None,
                )
                if stored is None:
                    raise RuntimeError("Missing persisted message")
                if files:
                    if not settings:
                        raise Problem(400)
                    try:
                        await attach_message_files(
                            work, settings, thread, message, self.user, files
                        )
                    except FileAttachmentError as exc:
                        raise Problem(
                            400, "The bot cannot open this attachment in this conversation."
                        ) from exc
                run = active["id"] if active else await self.queue(work, row, message)
                # Naming a personal chat later compares the resolved names in the message.
                title = direct_text(parts) if refs and row["bot_id"] == self.space else text.strip()
                posted = await db.fetchrow(
                    _POSTED,
                    thread,
                    bool(active),
                    title[:80],
                    self.space,
                    self.user,
                    row["bot_id"],
                    not active
                    and row["bot_id"] != self.space
                    and row["audience_user_id"] == self.user
                    and policy.enabled("AllowInitiative"),
                    policy.limit("InitiativeCheckMinutes"),
                    request_key,
                    payload_hash,
                    message,
                    run,
                    USER_CHANNEL,
                    user_signal_payload(
                        self.space,
                        self.user,
                        UserSignal(kind="thread.changed", threadId=thread, runId=run),
                    ),
                    time_zone,
                    first_brief(time_zone, datetime.now(UTC)),
                )
                view = await Runs.read(work, self.user, run) if summary else None
                await work.commit()
        if posted is not None:
            from drover.work import touch_contended_project

            await touch_contended_project(
                self.pool,
                self.space,
                self.user,
                posted["project_id"],
                posted["audience_user_id"],
                posted["touched_project_id"],
            )
        if replayed is not None:
            replay_stored, replay_run, replay_steer, replay_can_steer, last_event_seq = replayed
            found = (
                await Runs(self.pool).get(self.space, self.user, replay_run) if summary else None
            )
            if summary and found is None:
                raise Problem(409, "This send can no longer be returned.")
            return self._send_result(
                replay_stored,
                replay_run,
                steer=replay_steer,
                author_can_steer=replay_can_steer,
                summary=summary,
                last_event_seq=last_event_seq,
                run_view=found,
            )
        if stored is None:
            raise RuntimeError("Missing persisted message")
        return self._send_result(
            stored,
            run,
            steer=steer,
            author_can_steer=author_can_steer,
            summary=summary,
            last_event_seq=active["last_event_seq"] if active else 1,
            run_view=view,
        )

    async def _replay_send(
        self,
        work: TenantWork,
        thread: UUID,
        row: asyncpg.Record,
        payload_hash: bytes | None,
        active: asyncpg.Record | None,
    ) -> tuple[asyncpg.Record, UUID, bool, bool, int]:
        db = work.connection
        if payload_hash is None or row["send_payload_hash"] != payload_hash:
            raise Problem(409, "This request identity was already used for a different message.")
        stored = await db.fetchrow(
            "SELECT * FROM messages WHERE id=$1 AND thread_id=$2",
            row["send_message_id"],
            thread,
        )
        if stored is None:
            raise Problem(409, "This send can no longer be returned.")
        if (
            stored["deleted_at"] is not None
            or stored["shelved_at"] is not None
            or stored["author_user_id"] != self.user
        ):
            raise Problem(409, "This send can no longer be returned.")
        await work.commit()
        author_can_steer = bool(
            active
            and active["principal_user_id"] == self.user
            and not active["cancel_requested_at"]
        )
        return (
            stored,
            row["send_run_id"],
            bool(stored["steers"]),
            author_can_steer,
            active["last_event_seq"] if active else 1,
        )

    def _send_result(
        self,
        stored: asyncpg.Record,
        run: UUID,
        *,
        steer: bool,
        author_can_steer: bool,
        summary: bool,
        last_event_seq: int,
        run_view: RunSummary | None,
    ) -> tuple[UUID, dict[str, object]]:
        view = message_view(stored)
        if author_can_steer and not steer:
            view["steerableRunId"] = run
        if not summary:
            # A top-level run is its own root; a new one has written run.queued, seq 1.
            return run, {"message": view, "lastEventSeq": last_event_seq}
        return run, {"message": view, "run": run_view}
