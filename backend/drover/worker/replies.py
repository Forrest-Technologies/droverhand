"""Conversation tools can address only visible messages of this thread."""

import json
from uuid import UUID

from drover.agents import ToolOutcome
from drover.data import TenantWork
from drover.http import Problem
from drover.policy import Policy
from drover.redaction import redact
from drover.threads.cards import card, limit
from drover.threads.parts import Quote, _quote, excerpt
from drover.worker.ledger import Claim


async def show(work: TenantWork, c: Claim, policy: Policy, args: dict[str, object]) -> ToolOutcome:
    # ConversationCards.Write: every earlier card call of the run counts, across a pause for a
    # person (RunContext.EarlierCallsOfSameTool). This call's own row is among those counted.
    count = await work.connection.fetchval(
        """SELECT count(*) FROM tool_calls WHERE run_id=$1 AND
        tool_name IN ('conversation.show','conversation_show')""",
        c.run,
    )
    most = limit(policy, "MaxCardsPerReply")
    if count > most:
        return ToolOutcome({"error": f"A reply can show at most {most} cards."}, True)
    try:
        return ToolOutcome(card(args, policy))
    except (KeyError, ValueError, TypeError, OverflowError):
        return ToolOutcome(
            {"error": "Check the kind, labels, fields and limits for this card."}, True
        )


async def choose(work: TenantWork, c: Claim, args: dict[str, object]) -> ToolOutcome:
    unavailable = ToolOutcome({"error": "This message cannot be replied to."}, True)
    try:
        target = UUID(str(args["message_id"])) if "message_id" in args else None
        before = UUID(str(args["before_message_id"])) if "before_message_id" in args else None
    except ValueError:
        return unavailable
    db = work.connection
    position = None
    if target or before:
        position = await db.fetchval(
            """SELECT position FROM messages WHERE id=$1 AND thread_id=$2
            AND audience_user_id=$3 AND position IS NOT NULL AND shelved_at IS NULL AND deleted_at IS NULL AND NOT withheld
            AND (role='user' OR role='assistant' AND run_id IS DISTINCT FROM $4)""",
            target or before,
            c.thread,
            c.audience,
            c.run,
        )
        if position is None:
            return unavailable
        if target:
            return ToolOutcome({"message_id": str(target)})
    rows = await db.fetch(
        """SELECT id,role,parts FROM messages WHERE thread_id=$1 AND audience_user_id=$2 AND position IS NOT NULL
        AND ($3::bigint IS NULL OR position<$3) AND shelved_at IS NULL AND deleted_at IS NULL AND NOT withheld
        AND (role='user' OR role='assistant' AND run_id IS DISTINCT FROM $4)
        ORDER BY position DESC LIMIT 20""",
        c.thread,
        c.audience,
        position,
        c.run,
    )
    return ToolOutcome(
        {
            "messages": [
                {
                    "message_id": str(r["id"]),
                    "from": "person" if r["role"] == "user" else "bot",
                    "excerpt": excerpt(
                        redact(
                            " ".join(
                                p.get("text", "")
                                for p in json.loads(r["parts"])
                                if p["type"] == "text"
                            )
                        )
                    ),
                }
                for r in reversed(rows)
            ]
        }
    )


async def selected_quote(work: TenantWork, c: Claim) -> list[dict[str, object]]:
    # RunExecutor.ApplyReplyQuote: the run's latest successful reply_to call whose result names a
    # message (ListSuccessfulCalls, newest first; ConversationReply.SelectedMessage).
    row = await work.connection.fetchrow(
        """SELECT t.*,v.result->>'message_id' AS quoted FROM threads t JOIN LATERAL
        (SELECT result FROM tool_calls tc JOIN tools q ON q.id=tc.tool_id
        WHERE tc.thread_id=t.id AND tc.run_id=$1 AND q.source_kind='builtin' AND q.name='conversation.reply_to'
        AND tc.status='completed' AND NOT tc.is_error
        AND jsonb_typeof(tc.result->'message_id')='string'
        AND tc.result->>'message_id' ~ '^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$'
        ORDER BY tc.finished_at DESC,tc.id DESC LIMIT 1) v ON true
        WHERE t.id=$2""",
        c.run,
        c.thread,
    )
    if not row or not row["quoted"]:
        return []
    try:
        return [await _quote(work, row, Quote(threadId=c.thread, messageId=UUID(row["quoted"])))]
    except (Problem, ValueError):
        return []
