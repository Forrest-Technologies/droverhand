"""Serialize run commands against leases and answered tool calls."""

import json
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, StrictBool

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.runs.contracts import RunSummary, UserSignal
from drover.runs.repository import Runs
from drover.runs.signals import RUN_CHANNEL, publish_user_signal
from drover.spaces import require_space
from drover.threads.service import HANDOFF_READ_ONLY, Threads
from drover.worker.cancellation import request_cancel
from drover.worker.tools import ENABLED


class Decision(BaseModel):
    approved: StrictBool
    reason: str | None = None


def command_routes(auth: Authentication, pool: DatabasePool) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def summary(space: UUID, user: UUID, run: UUID) -> RunSummary:
        found = await Runs(pool).get(space, user, run)
        if not found:
            raise Problem(404)
        return found

    @router.post("/tool-calls/{call_id:uuid}/decision")
    async def decide(request: Request, space_id: UUID, call_id: UUID, body: Decision) -> RunSummary:
        identity = await auth.require(request)
        role = await require_space(pool, identity, space_id)
        user = identity.user_id
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            db = work.connection
            run = await db.fetchrow(
                """SELECT r.*,child.id AS acting_run FROM runs r JOIN runs child ON child.root_run_id=r.id JOIN tool_calls c ON c.run_id=child.id
                   JOIN threads t ON t.id=c.thread_id WHERE c.id=$1 FOR UPDATE OF r""",
                call_id,
            )
            if not run:
                raise Problem(404)
            call = await db.fetchrow("SELECT * FROM tool_calls WHERE id=$1 FOR UPDATE", call_id)
            if not call:
                raise Problem(404)
            if run["principal_user_id"] != user and role not in {"admin", "owner"}:
                raise Problem(403)
            if (
                run["status"] != "waiting"
                or run["cancel_requested_at"]
                or call["status"] != "pending_approval"
            ):
                raise Problem(409, "This call is no longer waiting for an answer.")
            source = await db.fetchval("SELECT source_kind FROM tools WHERE id=$1", call["tool_id"])
            if (source == "mcp" or call["tool_name"].startswith("local.")) and run[
                "principal_user_id"
            ] != user:
                raise Problem(403)
            if source != "mcp" and (
                call["tool_name"] not in ENABLED
                or call["tool_name"] in {"computer.ask_secret", "computer.handover"}
            ):
                raise Problem(409, "This call needs its own decision handler.")
            reason = (body.reason or "").strip()[:1000]
            declined = "The person declined this call." + (
                " They said: " + reason if reason else ""
            )
            await db.execute(
                """UPDATE tool_calls SET status=CASE WHEN $1 THEN 'approved' ELSE 'denied' END,
                   decided_by_user_id=$2,decided_at=now(),is_error=NOT $1,
                   result=$3,finished_at=CASE WHEN NOT $1 THEN now() END WHERE id=$4""",
                body.approved,
                user,
                None if body.approved else json.dumps({"error": declined}),
                call_id,
            )
            seq = await db.fetchval(
                "UPDATE runs SET last_event_seq=last_event_seq+1 WHERE id=$1 RETURNING last_event_seq",
                run["id"],
            )
            await db.execute(
                """INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
                   VALUES($1,$2,$3,$8,$4,$5,$6,$7)""",
                space_id,
                run["id"],
                seq,
                call["thread_id"],
                call["audience_user_id"],
                "tool.approved" if body.approved else "tool.denied",
                json.dumps({"toolCallId": str(call_id), "decidedByUserId": str(user)}),
                run["acting_run"],
            )
            await db.execute("SELECT pg_notify($1,$2)", RUN_CHANNEL, run["id"].hex)
            await db.execute("SELECT pg_notify('drover_runs','')")
            await work.commit()
        return await summary(space_id, user, run["id"])

    @router.post("/runs/{run_id:uuid}/cancel")
    async def cancel(request: Request, space_id: UUID, run_id: UUID) -> RunSummary:
        identity = await auth.require(request)
        user = identity.user_id
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            db = work.connection
            role = await db.fetchval(
                "SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2 FOR SHARE",
                space_id,
                user,
            )
            if not role:
                raise Problem(404)
            # Same lock order as Runner._finish.
            thread = await db.fetchval(
                "SELECT t.id FROM threads t JOIN runs r ON r.thread_id=t.id WHERE r.id=$1 FOR UPDATE OF t",
                run_id,
            )
            if not thread:
                raise Problem(404)
            run = await db.fetchrow(
                "SELECT * FROM runs WHERE id=$1 AND thread_id=$2 FOR UPDATE", run_id, thread
            )
            if not run:
                raise Problem(404)
            if run["principal_user_id"] != user and role not in {"owner", "admin"}:
                raise Problem(403)
            await request_cancel(pool, work, run)
            await work.commit()
        return await summary(space_id, user, run_id)

    @router.post("/runs/{run_id:uuid}/retry", status_code=202)
    async def retry(
        request: Request, response: Response, space_id: UUID, run_id: UUID
    ) -> RunSummary:
        identity = await auth.require(request)
        await require_space(pool, identity, space_id)
        threads = Threads(pool, space_id, identity.user_id)
        async with threads.scope.begin() as work:
            db = work.connection
            row = await db.fetchrow(
                """SELECT t.*,r.principal_user_id,r.status run_status,r.parent_run_id,r.trigger_message_id
                FROM threads t JOIN runs r ON r.thread_id=t.id WHERE r.id=$1 FOR UPDATE OF t""",
                run_id,
            )
            if not row:
                raise Problem(404)
            if row["origin"] in {"delegation", "initiative"} or row["parent_run_id"]:
                raise Problem(409, HANDOFF_READ_ONLY)
            if row["principal_user_id"] != identity.user_id:
                raise Problem(403)
            eligible = await db.fetchval(
                """SELECT EXISTS (SELECT 1 FROM messages WHERE id=$2 AND thread_id=$1)
                AND NOT EXISTS(SELECT 1 FROM runs WHERE thread_id=$1 AND parent_run_id IS NULL
                               AND status IN ('running','queued','waiting'))
                AND (SELECT id FROM runs WHERE thread_id=$1 AND principal_user_id=$4
                     AND parent_run_id IS NULL ORDER BY id DESC LIMIT 1)=$3""",
                row["id"],
                row["trigger_message_id"],
                run_id,
                identity.user_id,
            )
            if row["run_status"] != "failed" or not eligible:
                raise Problem(
                    409,
                    "This run cannot be tried again because it did not fail or something came after it.",
                )
            if not await db.fetchval(
                "SELECT true FROM bots WHERE id=$1 AND status='active'", row["bot_id"]
            ):
                raise Problem(409, "This bot is paused or removed, so it cannot answer.")
            await db.execute("UPDATE threads SET last_activity_at=now() WHERE id=$1", row["id"])
            run = await threads.queue(work, row, row["trigger_message_id"])
            await work.commit()
        await publish_user_signal(
            pool,
            space_id,
            identity.user_id,
            UserSignal(kind="thread.changed", threadId=row["id"], runId=run),
        )
        response.headers["location"] = f"/api/spaces/{space_id}/runs/{run}"
        return await summary(space_id, identity.user_id, run)

    return router
