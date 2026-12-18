"""Serialize pending message placement under the conversation lock."""

from fastapi.encoders import jsonable_encoder

from drover.data import DatabasePool, TenantWork
from drover.threads.service import Threads, message_view
from drover.worker.ledger import Claim, append


async def place(work: TenantWork, claim: Claim) -> None:
    db = work.connection
    await db.fetchval("SELECT id FROM threads WHERE id=$1 FOR UPDATE", claim.thread)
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
    if not pending:
        return
    last = await db.fetchrow(
        """SELECT id,position FROM messages WHERE thread_id=$1 AND position IS NOT NULL
           AND shelved_at IS NULL ORDER BY position DESC LIMIT 1""",
        claim.thread,
    )
    position, parent = (last["position"], last["id"]) if last else (0, None)
    for item in pending:
        position += 1
        stored = await db.fetchrow(
            """UPDATE messages SET position=$1,parent_id=$2,steers=false,run_id=$3
               WHERE id=$4 RETURNING *""",
            position,
            parent,
            claim.run,
            item["id"],
        )
        if not stored:
            raise RuntimeError("Missing pending message")
        parent = item["id"]
        view = message_view(stored)
        view["runPrincipalUserId"] = claim.user
        await append(work, claim, "message.delivered", {"message": jsonable_encoder(view)})


async def queue_next(pool: DatabasePool, work: TenantWork, claim: Claim) -> None:
    db = work.connection
    pending = await db.fetchrow(
        """SELECT id,author_user_id FROM messages WHERE thread_id=$1 AND position IS NULL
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
