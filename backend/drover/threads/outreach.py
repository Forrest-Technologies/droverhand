"""Private initiative feedback and live draft approvals."""

from __future__ import annotations

import json
from uuid import UUID

import asyncpg
from pydantic import BaseModel, StrictBool

from drover.http import Problem
from drover.schedules.outreach import INTRODUCTION, WATCHING
from drover.threads.service import Threads

_SUFFIX = " It waits for your approval, and nothing is sent until you approve it."


class Feedback(BaseModel):
    feedback: str | None = None


class Dismiss(BaseModel):
    stopReminding: StrictBool = False


def view(
    item: asyncpg.Record, on: bool = True, sources: dict[str, bool] | None = None
) -> dict[str, object]:
    ref = item["ref"] or ""
    named = ref.removeprefix(WATCHING).split(",") if ref.startswith(WATCHING) else None
    return {
        "kind": item["kind"],
        "state": item["state"],
        "feedback": item["feedback"],
        "draftThreadId": item["draft_thread_id"],
        "approval": None,
        # The lead's one message about itself, and whether initiative is on for this person now.
        "introduction": {"on": on} if ref == INTRODUCTION else None,
        # The message that a calendar or mailbox is looked at now, and whether each still is.
        "watching": [
            {"kind": kind, "on": sources[kind]} for kind in named if sources and kind in sources
        ]
        if named
        else None,
    }


async def respond(
    service: Threads, thread: UUID, message: UUID, body: Feedback | Dismiss
) -> dict[str, object]:
    if isinstance(body, Feedback) and body.feedback not in {None, "useful", "less_of_this"}:
        raise Problem(400, "The answer is useful or less_of_this.")
    async with service.scope.begin() as work:
        db = work.connection
        item = await db.fetchrow(
            """SELECT o.* FROM initiative_outreach o JOIN messages m ON m.id=o.message_id
           WHERE m.thread_id=$1 AND m.id=$2 AND o.audience_user_id=$3 FOR UPDATE OF o""",
            thread,
            message,
            service.user,
        )
        if not item:
            raise Problem(404)
        if isinstance(body, Feedback):
            updated = await db.fetchrow(
                "UPDATE initiative_outreach SET feedback=$2 WHERE id=$1 RETURNING *",
                item["id"],
                body.feedback,
            )
        else:
            updated = await db.fetchrow(
                """UPDATE initiative_outreach SET state='dismissed',
                dismissed_at=coalesce(dismissed_at,now()) WHERE id=$1 RETURNING *""",
                item["id"],
            )
            if body.stopReminding and item["item_id"]:
                await db.execute(
                    """UPDATE awareness_items SET state='dismissed',updated_at=now()
                       WHERE audience_user_id=$1 AND id=$2 AND state IN ('open','waiting')""",
                    service.user,
                    item["item_id"],
                )
            elif body.stopReminding:
                topic = " ".join((item["ref"] or item["text"]).split())[:100]
                topics = await db.fetchval(
                    "SELECT muted_topics FROM person_initiative WHERE audience_user_id=$1 FOR UPDATE",
                    service.user,
                )
                if (
                    topics
                    and topic
                    and all(t.casefold() != topic.casefold() for t in json.loads(topics))
                ):
                    await db.execute(
                        """UPDATE person_initiative SET updated_at=now(),
                        muted_topics=muted_topics||jsonb_build_array($2::text)
                        WHERE audience_user_id=$1""",
                        service.user,
                        topic,
                    )
        if not updated:
            raise Problem(404)
        await work.commit()
        return view(updated)


async def attach(
    db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    messages: list[dict[str, object]],
    user: UUID,
) -> None:
    by_id = {m["id"]: m for m in messages}
    if not by_id:
        return
    rows = await db.fetch(
        """SELECT o.*,coalesce(i.level<>'off',false) AS initiative_on,
             (SELECT jsonb_object_agg(w.kind,w.stopped_at IS NULL) FROM watched_sources w
               WHERE w.audience_user_id=o.audience_user_id AND o.ref LIKE 'watching:%')::text AS watched
           FROM initiative_outreach o
           LEFT JOIN person_initiative i ON i.audience_user_id=o.audience_user_id
           WHERE o.message_id=ANY($1::uuid[]) AND o.audience_user_id=$2""",
        list(by_id),
        user,
    )
    drafts: dict[UUID, asyncpg.Record] = {}
    for row in rows:
        by_id[row["message_id"]]["outreach"] = view(
            row, row["initiative_on"], json.loads(row["watched"]) if row["watched"] else None
        )
        ref = row["ref"] or ""
        if row["kind"] == "draft_ready" and row["draft_thread_id"] and ref.startswith("tool-call:"):
            try:
                drafts[UUID(ref[10:])] = row
            except ValueError:
                continue
    if not drafts:
        return
    calls = {
        c["id"]: c
        for c in await db.fetch(
            """SELECT id,thread_id,run_id,status,decided_by_user_id,arguments
        FROM tool_calls WHERE id=ANY($1::uuid[]) AND audience_user_id=$2
        AND replace(tool_name,'.','_') NOT IN ('computer_handover','computer_ask_secret')""",
            list(drafts),
            user,
        )
    }
    for key, row in drafts.items():
        call = calls.get(key)
        state, args = "closed", None
        if call and call["thread_id"] == row["draft_thread_id"] and call["run_id"] == row["run_id"]:
            args = call["arguments"]
            if call["status"] == "pending_approval":
                state = "pending"
            elif call["decided_by_user_id"]:
                state = "denied" if call["status"] == "denied" else "approved"
        message = by_id[row["message_id"]]
        message["outreach"] = view(row) | {
            "approval": {"toolCallId": key, "state": state, "arguments": args}
        }
        parts = message["parts"]
        if isinstance(parts, list):
            for part in parts:
                if isinstance(part.get("text"), str):
                    part["text"] = part["text"].removesuffix(_SUFFIX)
