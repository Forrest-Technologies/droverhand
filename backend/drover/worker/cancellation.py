"""Cancel an authorized run under its conversation and run locks."""

from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantWork
from drover.runs.signals import RUN_CHANNEL
from drover.threads.handoff import append_note
from drover.worker.delivery import queue_next
from drover.worker.ledger import Claim, notify, roll_up_usage


async def request_cancel(pool: DatabasePool, work: TenantWork, run: asyncpg.Record) -> None:
    if run["status"] in ("completed", "failed", "cancelled"):
        return
    db = work.connection
    affected = await db.fetch(
        """WITH RECURSIVE branch(id) AS (
             SELECT id FROM runs WHERE id=$1
             UNION SELECT r.id FROM runs r JOIN branch b ON r.parent_run_id=b.id
              WHERE r.root_run_id=$2
           )
           UPDATE runs r SET cancel_requested_at=coalesce(cancel_requested_at,clock_timestamp())
           FROM branch WHERE r.id=branch.id AND r.status IN ('queued','running','waiting')
           RETURNING r.id,r.status""",
        run["id"],
        run["root_run_id"],
    )
    if run["parent_run_id"]:
        await expire(work, [r["id"] for r in affected if r["status"] == "waiting"], child=True)
    elif run["status"] in ("queued", "waiting"):
        await place_trigger(work, run)
        await finish_cancelled(pool, work, run, [r["id"] for r in affected])
    await db.execute("SELECT pg_notify('drover_runs','')")


async def expire(work: TenantWork, runs: list[UUID], *, child: bool = False) -> None:
    if not runs:
        return
    await work.connection.execute(
        """UPDATE tool_calls SET status='denied',finished_at=now(),
             is_error=status<>'claimed',
             result=CASE WHEN status='claimed' THEN
                '{"typed":false,"note":"The value was not confirmed typed."}'::jsonb
                ELSE jsonb_build_object('error',$2::text) END
           WHERE run_id=ANY($1::uuid[]) AND (status='pending_approval' OR (NOT $3 AND status='claimed'))""",
        runs,
        "The run was cancelled before this call was approved."
        if child
        else "The run ended before this call was approved.",
        child,
    )


async def place_trigger(work: TenantWork, run: asyncpg.Record) -> None:
    db = work.connection
    root = run["id"]
    # A trigger queued behind another run may still be unpositioned. Place only
    # that trigger, leaving later messages to start the next run.
    await db.execute(
        """WITH prior AS (
             SELECT id,position FROM messages WHERE thread_id=$1 AND position IS NOT NULL
                AND shelved_at IS NULL ORDER BY position DESC LIMIT 1
           )
           UPDATE messages SET position=coalesce((SELECT position FROM prior),0)+1,
             parent_id=(SELECT id FROM prior),run_id=$3,steers=false
           WHERE id=$2 AND thread_id=$1 AND position IS NULL AND shelved_at IS NULL
             AND author_user_id=$4""",
        run["thread_id"],
        run["trigger_message_id"],
        root,
        run["principal_user_id"],
    )


async def finish_cancelled(
    pool: DatabasePool, work: TenantWork, run: asyncpg.Record, ids: list[UUID]
) -> None:
    if not ids:
        return
    db = work.connection
    root = run["id"]
    await expire(work, ids)
    ended = await db.fetch(
        """WITH changed AS (
             UPDATE runs SET status='cancelled',finished_at=now(),lease_expires_at=NULL,
                lease_owner=NULL,waiting_since=NULL,cancel_requested_at=coalesce(cancel_requested_at,now()),
                status_reason=CASE WHEN id=$1 THEN 'cancelled_by_user' ELSE 'cancelled_by_parent' END
             WHERE id=ANY($2::uuid[]) RETURNING *
           )
           SELECT c.id,c.thread_id,c.bot_id,c.principal_user_id,c.attempt,t.audience_user_id
           FROM changed c JOIN threads t ON t.id=c.thread_id ORDER BY c.depth DESC,c.id""",
        root,
        ids,
    )
    await db.execute(
        """WITH visible AS (
             SELECT r.*,t.audience_user_id,row_number() OVER (ORDER BY r.depth,r.id) AS n
             FROM runs r JOIN threads t ON t.id=r.thread_id WHERE r.id=ANY($2::uuid[])
           ), seq AS (
             UPDATE runs SET last_event_seq=last_event_seq+(SELECT count(*) FROM visible)
             WHERE id=$1 RETURNING last_event_seq-(SELECT count(*) FROM visible) AS base
           )
           INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
           SELECT space_id,$1,seq.base+n,id,thread_id,audience_user_id,'run.cancelled',
              jsonb_build_object('status','cancelled','reason',status_reason,'error',NULL,
                'attempt',attempt,'usage',jsonb_build_object(
                  'input',coalesce(usage->'input_tokens','0'::jsonb),
                  'output',coalesce(usage->'output_tokens','0'::jsonb),
                  'cached',coalesce(usage->'cached_tokens','0'::jsonb),
                  'cost',coalesce(usage->'cost','0'::jsonb)))
           FROM visible CROSS JOIN seq""",
        root,
        ids,
    )
    for item in ended:
        # Only identity fields are used by the post-run helpers. There is no worker lease.
        ref = Claim(
            item["id"],
            run["space_id"],
            item["principal_user_id"],
            "",
            item["attempt"],
            item["thread_id"],
            item["bot_id"],
            item["audience_user_id"],
            root if item["id"] != root else None,
        )
        await roll_up_usage(work, ref)
        await append_note(work, item["id"])
        if ref.root is None:
            await queue_next(pool, work, ref)
            await notify(work, ref, "run.finished")
    await db.execute("SELECT pg_notify($1,$2)", RUN_CHANNEL, root.hex)
