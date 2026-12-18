"""Serialize run commands against leases and answered tool calls."""

import json
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, StrictBool

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.runs.contracts import RunSummary
from drover.runs.repository import Runs
from drover.runs.signals import RUN_CHANNEL
from drover.spaces import require_space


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
                """SELECT r.* FROM runs r JOIN tool_calls c ON c.run_id=r.id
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
            if call["tool_name"] != "time.now" or run["id"] != run["root_run_id"]:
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
                   VALUES($1,$2,$3,$2,$4,$5,$6,$7)""",
                space_id,
                run["id"],
                seq,
                call["thread_id"],
                call["audience_user_id"],
                "tool.approved" if body.approved else "tool.denied",
                json.dumps({"toolCallId": str(call_id), "decidedByUserId": str(user)}),
            )
            await db.execute("SELECT pg_notify($1,$2)", RUN_CHANNEL, run["id"].hex)
            await db.execute("SELECT pg_notify('drover_runs','')")
            await work.commit()
        return await summary(space_id, user, run["id"])

    @router.post("/runs/{run_id:uuid}/cancel")
    async def cancel(request: Request, space_id: UUID, run_id: UUID) -> RunSummary:
        identity = await auth.require(request)
        role = await require_space(pool, identity, space_id)
        user = identity.user_id
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            db = work.connection
            run = await db.fetchrow(
                """SELECT r.* FROM runs r JOIN threads t ON r.thread_id=t.id
                   WHERE r.id=$1 FOR UPDATE OF r""",
                run_id,
            )
            if not run:
                raise Problem(404)
            if run["principal_user_id"] != user and role not in {"owner", "admin"}:
                raise Problem(403)
            await db.execute(
                """UPDATE runs SET cancel_requested_at=coalesce(cancel_requested_at,now())
                   WHERE root_run_id=$1 AND status IN ('queued','running','waiting')""",
                run["root_run_id"],
            )
            await db.execute("SELECT pg_notify('drover_runs','')")
            await work.commit()
        return await summary(space_id, user, run_id)

    return router
