"""A person's open matters and the decisions their bots made on their own."""

from __future__ import annotations

import json
from collections import defaultdict
from decimal import Decimal
from typing import Any
from uuid import UUID

from drover.awareness import evidence, sources
from drover.awareness.items import Connection
from drover.models.connections import costs_nothing
from drover.schedules.contracts import (
    ActivityCost,
    ActivityLine,
    ActivitySource,
    LeadActivity,
    TrackedItem,
)

# The reasons in awareness_log are written by the dispatcher, never taken from a model reply.
REASONS = {
    "raised": "This needed your attention.",
    "raised_in_brief": "This was due by the end of the day.",
    "raised_with_draft": "A reply is ready for you to check.",
    "already_raised": "You’d already heard about this.",
    "closed": "This was already done.",
    "dismissed": "You dismissed this.",
    "muted": "You muted this topic.",
    "kind_off": "You turned off this kind of message.",
    "no_evidence": "There was no source to back this up.",
    "not_read": "The bot hadn’t checked the source yet.",
    "looked": "It was time to check again.",
    "news_first": "New information came in before the check.",
    "unreadable": "The bot couldn’t read the source.",
    "left_alone": "There was nothing new to tell you.",
    "enough_today": "The bot reached today’s limit on checks.",
}
_MESSAGES = {
    "morning_brief": "It was time for your weekday brief.",
    "idea": "Your lead had a suggestion for you.",
    "draft_ready": "A draft needed your approval.",
    "open_loop": "Something you were waiting for was still open.",
    "prep": "Something coming up needed preparation.",
    "heads_up": "Your lead noticed a change.",
}
_UNAVAILABLE = ActivitySource(label="Source no longer available", threadId=None, messageId=None)


# A stored reference is not authority to read a conversation. Check it just as when citing it.
async def _sources(
    db: Connection, user: UUID, refs: set[str], tools: bool
) -> dict[tuple[str, str], ActivitySource]:
    visible: dict[tuple[str, str], ActivitySource] = {}
    ids = []
    for ref in refs:
        try:
            ids.append(UUID(ref.removeprefix(evidence.MESSAGE)))
        except ValueError:
            continue
    if ids:
        for row in await db.fetch(evidence.VISIBLE_MESSAGES, ids, user):
            visible[evidence.CONVERSATION, str(row["id"])] = ActivitySource(
                label="Open message", threadId=row["thread_id"], messageId=row["id"]
            )
        for row in await db.fetch(
            """SELECT n.id,n.text FROM memories n JOIN bots b ON b.id=n.bot_id
               JOIN person_initiative p ON p.audience_user_id=n.audience_user_id
               WHERE n.id=ANY($1::uuid[]) AND n.audience_user_id=$2 AND NOT b.id=ANY(p.private_bot_ids)
                 AND NOT b.is_chat_host AND b.status<>'removed' AND b.memory_settings->'enabled'='true'""",
            ids,
            user,
        ):
            visible[evidence.NOTE, str(row["id"])] = ActivitySource(
                label="Note: " + row["text"], threadId=None, messageId=None
            )
    if not tools or not any(ref.startswith(("mail:", "calendar:")) for ref in refs):
        return visible
    # A different mailbox, a revoked grant or a disconnected server must not reveal a cached title.
    for row in await db.fetch(
        """SELECT w.kind,t.name,c.url,(s.value->'items')::text AS items
           FROM watched_sources w JOIN person_initiative p USING (space_id,audience_user_id)
           CROSS JOIN LATERAL jsonb_each(w.seen) s
           JOIN tools t ON t.id::text=s.key AND t.space_id=w.space_id
           JOIN tool_connections c ON c.id=t.tool_connection_id
           JOIN tool_connection_credentials k ON k.tool_connection_id=c.id
             AND k.audience_user_id=$1 AND k.status='active' AND k.id::text=s.value->>'account'
           WHERE w.audience_user_id=$1 AND w.stopped_at IS NULL AND p.sources ? 'tool_reads'
             AND c.status<>'disabled' AND c.credential_scope='per_user' AND c.auth_kind<>'none'
             AND t.state='available' AND t.reviewed_definition IS NULL AND t.sensitivity='read'
             AND EXISTS(SELECT FROM effective_grants(p.lead_bot_id) g WHERE g.tool_id=t.id AND g.effect='allow')
             AND NOT EXISTS(SELECT FROM tool_grants r JOIN bot_ancestors a
               ON a.ancestor_bot_id=r.bot_id AND a.space_id=r.space_id
               WHERE a.descendant_bot_id=p.lead_bot_id AND r.tool_id=t.id AND r.review_state<>'current')""",
        user,
    ):
        reader = sources.reader_of(row["url"], row["name"])
        if not reader or reader.kind != row["kind"]:
            continue
        for key, item in json.loads(row["items"]).items():
            ref = f"{reader.kind}:{key}"
            if ref in refs:
                label = "Email" if reader.kind == "mail" else "Calendar"
                visible[reader.kind, ref] = ActivitySource(
                    label=f"{label}: {item[2]}" if item[2] else label, threadId=None, messageId=None
                )
    return visible


async def _items(
    db: Connection, user: UUID, ids: list[UUID] | None, tools: bool
) -> dict[UUID, TrackedItem]:
    rows = await db.fetch(
        """SELECT i.id,i.title,i.kind,i.state,i.due_at,i.next_check_at,b.name,i.evidence::text
           FROM awareness_items i LEFT JOIN bots b ON b.id=i.noticed_by_bot_id
           WHERE i.audience_user_id=$1 AND CASE WHEN $2::uuid[] IS NULL
             THEN i.state IN ('open','waiting') ELSE i.id=ANY($2) END
           ORDER BY i.due_at NULLS LAST,i.updated_at DESC,i.id""",
        user,
        ids,
    )
    shown = {r["id"]: json.loads(r["evidence"]) for r in rows}
    refs = {e["ref"] for group in shown.values() for e in group if e.get("ref")}
    visible = await _sources(db, user, refs, tools)
    result = {}
    for row in rows:
        found = []
        for entry in shown[row["id"]]:
            source, ref = entry.get("source"), entry.get("ref") or ""
            if source == "person":
                found.append(ActivitySource(label="Added by you", threadId=None, messageId=None))
            else:
                found.append(
                    visible.get((source, ref.removeprefix(evidence.MESSAGE)), _UNAVAILABLE)
                )
        result[row["id"]] = TrackedItem(
            id=row["id"],
            title=row["title"] or "Dismissed item",
            kind=row["kind"],
            state=row["state"],
            due=row["due_at"],
            nextCheckAt=row["next_check_at"],
            noticedBy=row["name"],
            sources=found or [_UNAVAILABLE],
        )
    return result


# Each usage row belongs to one run. Showing a child lookup alongside the pass must not count it twice.
async def _costs(db: Connection, user: UUID, ids: list[UUID]) -> dict[UUID, list[ActivityCost]]:
    totals: dict[UUID, dict[str, ActivityCost]] = defaultdict(dict)
    for row in await db.fetch(
        """SELECT u.run_id,u.cost,u.currency,c.kind,coalesce(c.base_url,d.address) AS address
           FROM usage_records u JOIN runs r ON r.id=u.run_id
           LEFT JOIN model_connections c ON c.id=u.model_connection_id
           LEFT JOIN decision_connections d ON u.model_connection_id IS NULL AND d.model=u.model
           WHERE r.principal_user_id=$1 AND r.id=ANY($2::uuid[])""",
        user,
        ids,
    ):
        currency = row["currency"] or "USD"
        total = totals[row["run_id"]].setdefault(
            currency, ActivityCost(currency=currency, amount=Decimal(0), unpriced=False)
        )
        if row["cost"] is not None:
            total.amount += row["cost"]
        elif not costs_nothing(row["kind"], row["address"]):
            total.unpriced = True
    return {key: list(values.values()) for key, values in totals.items()}


# The activity feed is chronological across all bots. Keep the message lookup independent of the
# feed limit so Why this? still works for older messages and for briefs with several sources.
_SENT = """
SELECT o.id,o.sent_at AS at,o.bot_id,o.kind,o.ref,o.message_id,m.thread_id,
  coalesce((SELECT array_agg(l.item_id) FROM awareness_log l WHERE l.audience_user_id=$1
    AND l.run_id=o.run_id AND l.reason='raised_in_brief' AND o.kind='morning_brief'
    AND l.item_id IS NOT NULL),array_remove(ARRAY[o.item_id],NULL)) AS ids,
  (SELECT l.reason FROM awareness_log l WHERE l.audience_user_id=$1 AND l.run_id=o.run_id
    AND l.item_id=o.item_id AND l.reason IN ('raised','raised_with_draft') LIMIT 1) AS why,
  CASE WHEN $2::uuid IS NOT NULL THEN o.run_id END AS charge,NULL::uuid AS undo
FROM initiative_outreach o JOIN messages m ON m.id=o.message_id
WHERE o.audience_user_id=$1 AND o.sent_at IS NOT NULL AND m.deleted_at IS NULL
  AND NOT m.withheld AND m.shelved_at IS NULL AND ($2::uuid IS NULL OR o.message_id=$2)
"""
_RUNS = """
SELECT r.id,coalesce(r.started_at,m.created_at),r.bot_id,
  CASE WHEN c.tool_name='ask_bot_to_look_up' THEN 'lookup'
       WHEN t.reviews_thread_id IS NOT NULL THEN 'review'
       WHEN d.id IS NOT NULL THEN 'dream' ELSE 'pass' END,
  NULL,NULL,NULL,'{}'::uuid[],r.status,r.id,
  CASE WHEN d.status='applied' AND d.decided_at>now()-interval '7 days' THEN d.id END
FROM runs r JOIN runs root ON root.id=r.root_run_id
JOIN threads t ON t.id=r.thread_id LEFT JOIN messages m ON m.id=r.trigger_message_id
LEFT JOIN tool_calls c ON c.id=r.parent_tool_call_id AND c.child_run_id=r.id
LEFT JOIN dreams d ON d.thread_id=t.id AND d.bot_id=r.bot_id AND d.audience_user_id=$1
  AND d.id=(SELECT first.id FROM dreams first WHERE first.thread_id=t.id AND first.audience_user_id=$1
            ORDER BY first.created_at,first.id LIMIT 1)
WHERE r.principal_user_id=$1 AND root.principal_user_id=$1 AND root.trigger='initiative'
  AND (r.started_at IS NOT NULL OR m.created_at IS NOT NULL)
UNION ALL
SELECT d.id,d.created_at,d.bot_id,'dream',NULL,NULL,NULL,'{}'::uuid[],d.status,NULL,
  CASE WHEN d.status='applied' AND d.decided_at>now()-interval '7 days' THEN d.id END
FROM dreams d WHERE d.audience_user_id=$1 AND d.status IN ('applied','waiting','undone','discarded')
  AND NOT EXISTS(SELECT FROM runs r WHERE r.thread_id=d.thread_id AND r.bot_id=d.bot_id
    AND r.principal_user_id=$1 AND NOT EXISTS(SELECT FROM dreams first WHERE first.thread_id=d.thread_id
      AND (first.created_at,first.id)<(d.created_at,d.id)))
"""
_DECISIONS = """
SELECT l.id,l.created_at AS at,l.bot_id,CASE WHEN l.reason='looked' THEN 'check' ELSE 'quiet' END AS kind,NULL AS ref,NULL::uuid AS message_id,
  NULL::uuid AS thread_id,array_remove(ARRAY[l.item_id],NULL) AS ids,l.reason AS why,
  NULL::uuid AS charge,NULL::uuid AS undo
FROM awareness_log l WHERE l.audience_user_id=$1
  AND l.reason NOT IN ('raised','raised_in_brief','raised_with_draft')
"""


def _reason(kind: str, why: str | None, ref: str | None) -> str:
    if why in REASONS:
        return REASONS[why]
    if ref == "introduction" or (ref or "").startswith("lead since "):
        return "This bot became your lead."
    if (ref or "").startswith("watching:"):
        return "Your lead started watching a connected account."
    if why == "failed":
        return "The check failed."
    if why == "cancelled":
        return "The check was cancelled."
    return _MESSAGES.get(kind) or {
        "lookup": "Your lead asked another bot to check a source.",
        "review": "The bot reviewed a conversation for a possible skill.",
        "pass": "Your lead checked what needed attention.",
        "dream": "The bot reviewed your plan or notes overnight.",
    }.get(kind, "Your lead checked for changes.")


async def read(
    db: Connection, user: UUID, view: str, message: UUID | None, tools: bool
) -> LeadActivity:
    if view == "open":
        return LeadActivity(items=list((await _items(db, user, None, tools)).values()), activity=[])
    args: list[Any] = [user]
    if view == "quiet":
        sql = _DECISIONS + " AND l.reason<>'looked'"
    else:
        args.append(message)
        sql = (
            _SENT
            if message
            else " UNION ALL ".join((_SENT, _RUNS, _DECISIONS + " AND l.reason='looked'"))
        )
    rows = await db.fetch(
        f"""SELECT a.*,b.name FROM ({sql}) a LEFT JOIN bots b ON b.id=a.bot_id
            ORDER BY a.at DESC,a.id DESC LIMIT 200""",  # noqa: S608 - fixed queries above.
        *args,
    )
    items = await _items(db, user, list({i for row in rows for i in row["ids"]}), tools)
    costs = await _costs(db, user, [r["charge"] for r in rows if r["charge"]])
    return LeadActivity(
        items=[],
        activity=[
            ActivityLine(
                id=row["id"],
                at=row["at"],
                kind=row["kind"],
                bot=row["name"],
                reason=_reason(row["kind"], row["why"], row["ref"]),
                costs=costs.get(row["charge"], []),
                items=[items[i] for i in row["ids"] if i in items],
                dreamId=row["undo"],
                messageId=row["message_id"],
                threadId=row["thread_id"],
            )
            for row in rows
        ],
    )
