"""Serialize pending message placement under the conversation lock."""

from collections.abc import Sequence
from uuid import UUID

import asyncpg
from fastapi.encoders import jsonable_encoder

from drover.data import DatabasePool, TenantWork
from drover.threads.service import Threads, message_view
from drover.worker.ledger import Claim, append


async def place(work: TenantWork, claim: Claim) -> tuple[UUID, ...]:
    """Places the run's pending messages; answers the ids placed (ThreadLine.PlaceMessagesOf)."""
    db = work.connection
    await db.fetchval("SELECT id FROM threads WHERE id=$1 FOR NO KEY UPDATE", claim.thread)
    run = await claim.lock(work)
    triggered = await db.fetchval(
        "SELECT true FROM messages WHERE id=$1 AND position IS NULL", run["trigger_message_id"]
    )
    pending = await db.fetch(
        """SELECT id FROM messages WHERE thread_id=$1 AND position IS NULL
           AND author_user_id=$2 AND shelved_at IS NULL AND NOT withheld
           AND ($3 OR steers) AND ($4 OR id=$5) ORDER BY created_at,id FOR UPDATE""",
        claim.thread,
        claim.user,
        bool(triggered),
        run["cancel_requested_at"] is None,
        run["trigger_message_id"],
    )
    placed = [item["id"] for item in pending]
    await append_in_place(work, claim, placed)
    return tuple(placed)


async def append_in_place(
    work: TenantWork, claim: Claim, ids: Sequence[UUID]
) -> list[asyncpg.Record]:
    """Gives waiting messages their places after the last placed one, as this run's, in order.

    The caller holds the conversation lock and has locked the rows.
    """
    if not ids:
        return []
    db = work.connection
    last = await db.fetchrow(
        """SELECT id,position FROM messages WHERE thread_id=$1 AND position IS NOT NULL
           AND shelved_at IS NULL ORDER BY position DESC LIMIT 1""",
        claim.thread,
    )
    position, parent = (last["position"], last["id"]) if last else (0, None)
    placed = []
    for item in ids:
        position += 1
        stored = await db.fetchrow(
            """UPDATE messages SET position=$1,parent_id=$2,steers=false,run_id=$3
               WHERE id=$4 RETURNING *""",
            position,
            parent,
            claim.run,
            item,
        )
        if not stored:
            raise RuntimeError("Missing pending message")
        parent = item
        view = message_view(stored)
        view["runPrincipalUserId"] = claim.user
        await append(work, claim, "message.delivered", {"message": jsonable_encoder(view)})
        placed.append(stored)
    return placed


async def queue_next(pool: DatabasePool, work: TenantWork, claim: Claim) -> None:
    db = work.connection
    # ThreadLine.RunEnded: a pending message a rule withheld joins the conversation where
    # people read it and starts nothing (AppendMessages: the next positions, each the parent of
    # the next, not steering). The oldest other pending message starts the next run. One
    # statement: the placing is a side effect of the read.
    pending = await db.fetchrow(
        """WITH last AS (
             SELECT position,id FROM messages WHERE thread_id=$1 AND position IS NOT NULL
               AND shelved_at IS NULL ORDER BY position DESC LIMIT 1
           ), held AS (
             SELECT id,row_number() OVER w AS n,lag(id) OVER w AS prior FROM messages
             WHERE thread_id=$1 AND position IS NULL AND shelved_at IS NULL AND withheld
             WINDOW w AS (ORDER BY created_at,id)
           ), placed AS (
             UPDATE messages m SET position=coalesce((SELECT position FROM last),0)+h.n,
               parent_id=coalesce(h.prior,(SELECT id FROM last)),steers=false
             FROM held h WHERE m.id=h.id RETURNING m.id
           )
           SELECT id,author_user_id FROM messages WHERE thread_id=$1 AND position IS NULL
           AND author_user_id IS NOT NULL AND shelved_at IS NULL AND NOT withheld
           ORDER BY created_at,id LIMIT 1""",
        claim.thread,
    )
    if pending:
        thread = await db.fetchrow("SELECT * FROM threads WHERE id=$1", claim.thread)
        if not thread:
            raise RuntimeError("Missing thread")
        await Threads(pool, claim.space, pending["author_user_id"]).queue(
            work, thread, pending["id"]
        )
