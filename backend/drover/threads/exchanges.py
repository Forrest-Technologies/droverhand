"""Read-only main chat entries, derived from the durable work, never additional model turns."""

from dataclasses import dataclass
from uuid import UUID

import asyncpg

from drover.data import TenantWork
from drover.http import Problem
from drover.threads.handoff import clip
from drover.timestamps import format_offset

# A request sits after the last placed message at dispatch. The recipient's existing
# reference note already occupies the reply position. The sender sees only the tool
# gate's stored result, which can differ from what the recipient wrote.
_WINDOW = """
WITH viewing AS (
    SELECT id,bot_id,is_main AND owner_user_id=$2 AND audience_user_id=$2 AS personal
    FROM threads WHERE id=$1
), participants AS (
    SELECT r.id, true AS incoming FROM viewing v JOIN runs r ON r.bot_id=v.bot_id
    WHERE v.personal AND r.principal_user_id=$2 AND r.trigger='delegation'
    UNION ALL
    SELECT r.id, false FROM viewing v JOIN runs p ON p.bot_id=v.bot_id
    JOIN runs r ON r.parent_run_id=p.id
    WHERE (p.thread_id=v.id OR (v.personal AND p.principal_user_id=$2))
      AND r.trigger='delegation'
), edges AS (
    SELECT r.id AS child, r.thread_id AS work, r.bot_id AS target, p.id AS parent,
           p.bot_id AS sender, c.id AS call, c.started_at, r.trigger_message_id AS task,
           CASE WHEN c.status IN ('completed','failed') THEN c.finished_at
                WHEN r.status IN ('failed','cancelled') THEN r.finished_at
                WHEN p.status IN ('failed','cancelled') THEN p.finished_at END AS ended,
           CASE WHEN x.incoming AND r.status='completed' THEN 'done'
                WHEN r.status='cancelled' OR (c.status='running' AND p.status='cancelled')
                THEN 'stopped' WHEN c.status='completed' AND NOT c.is_error THEN 'done'
                WHEN r.status='waiting' THEN 'waiting'
                WHEN r.status='failed' OR c.status IN ('failed','interrupted')
                  OR p.status IN ('failed','cancelled') THEN 'failed' ELSE 'running' END AS outcome,
           x.incoming
    FROM participants x JOIN runs r ON r.id=x.id
    JOIN runs p ON p.id=r.parent_run_id
    JOIN tool_calls c ON c.id=r.parent_tool_call_id AND c.child_run_id=r.id AND c.run_id=p.id
    JOIN messages q ON q.id=r.trigger_message_id AND q.thread_id=r.thread_id
    WHERE c.tool_name IN ('delegate','message_bot') AND c.started_at IS NOT NULL
      AND NOT q.withheld AND q.deleted_at IS NULL AND q.shelved_at IS NULL
), events AS (
    SELECT e.child, step.id, step.at, step.reply
    FROM edges e CROSS JOIN LATERAL (VALUES
        (e.child,e.started_at,false),(e.call,e.ended,true)
    ) step(id,at,reply)
    WHERE step.at IS NOT NULL AND NOT (step.reply AND e.incoming)
), moments AS (
    SELECT m.id,m.position,m.role,m.created_at AS at,NULL::uuid AS child,false AS reply
    FROM messages m WHERE m.thread_id=$1 AND m.position IS NOT NULL AND m.shelved_at IS NULL
    UNION ALL
    SELECT ev.id,NULL,'exchange',ev.at,ev.child,ev.reply FROM events ev
), timeline AS (
    SELECT id,role,child,reply,
        coalesce(position,max(position) OVER (ORDER BY at),0) AS position,
        CASE WHEN child IS NULL THEN '-infinity'::timestamptz ELSE at END AS at
    FROM moments
), anchor AS (SELECT * FROM timeline WHERE id=$3),
selected AS (
    SELECT t.*, CASE WHEN $4='from' THEN EXISTS (
         SELECT FROM timeline prev WHERE (prev.position,prev.at,prev.reply,prev.id)
             < (a.position,a.at,a.reply,a.id)) END AS earlier FROM timeline t LEFT JOIN anchor a ON true
    WHERE $3::uuid IS NULL OR CASE WHEN $4='before' THEN
        (t.position,t.at,t.reply,t.id)<=(a.position,a.at,a.reply,a.id)
        WHEN $4='from' THEN (t.position,t.at,t.reply,t.id)>=(a.position,a.at,a.reply,a.id)
        ELSE a.id IS NOT NULL END
    ORDER BY t.position DESC,t.at DESC,t.reply DESC,t.id DESC LIMIT $5
)
SELECT s.*,e.parent,e.sender,e.target,e.work,e.call,e.incoming,e.outcome,
       b.name AS peer,
       CASE WHEN NOT s.reply THEN q.parts->0->>'text'
            WHEN e.outcome='done' AND jsonb_typeof(c.result)='string' THEN c.result#>>'{}'
       END AS words
FROM selected s LEFT JOIN edges e ON s.child=e.child
LEFT JOIN bots b ON b.id=CASE WHEN e.incoming THEN e.sender ELSE e.target END
LEFT JOIN messages q ON q.id=e.task LEFT JOIN tool_calls c ON c.id=e.call
ORDER BY s.position DESC,s.at DESC,s.reply DESC,s.id DESC
"""


@dataclass(frozen=True)
class Window:
    ids: list[UUID]
    entries: list[dict[str, object]]
    earlier: bool


async def window(
    work: TenantWork,
    thread: UUID,
    user: UUID,
    before: UUID | None,
    from_id: UUID | None,
    around: UUID | None,
    limit: int,
    maximum: int,
) -> Window:
    cursor = before or from_id or around
    mode = "before" if before else "from" if from_id else "around"
    rows = await work.connection.fetch(
        _WINDOW,
        thread,
        user,
        cursor,
        mode,
        None if from_id or around else maximum + 1 + int(before is not None),
    )
    if cursor and not rows:
        raise Problem(404)
    if before:
        rows = rows[1:]
    if from_id:
        end = len(rows)
    else:
        reached = next((i for i, r in enumerate(rows) if r["id"] == around), limit - 1)
        end = min(len(rows), reached + maximum if around else maximum)
        for i in range(reached, end):
            if rows[i]["role"] in {"user", "exchange"}:
                end = i + 1
                break
    page = rows[:end]
    return Window(
        [r["id"] for r in page if not r["child"]],
        [_entry(r) for r in reversed(page) if r["child"]],
        bool(rows[0]["earlier"]) if from_id else len(rows) > end,
    )


def _entry(row: asyncpg.Record) -> dict[str, object]:
    words, cut = clip(row["words"] or "")
    return {
        "id": row["id"],
        "afterPosition": row["position"],
        "createdAt": format_offset(row["at"]),
        "childRunId": row["child"],
        "parentRunId": row["parent"],
        "toolCallId": row["call"],
        "fromBotId": row["sender"],
        "toBotId": row["target"],
        "peerName": row["peer"],
        "delegationThreadId": row["work"],
        "incoming": row["incoming"],
        "reply": row["reply"],
        "outcome": row["outcome"],
        "text": words,
        "cut": cut,
    }
