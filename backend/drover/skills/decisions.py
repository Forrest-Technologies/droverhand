"""The person's answer to a skill a bot proposed. Only this handler can approve one."""

import json
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request
from pydantic import BaseModel, StrictBool

from drover.accounts.routes import Authentication
from drover.agents.governance import JsonValue
from drover.catalog import catalog_name
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.policy import Policy
from drover.runs.signals import notify_decision
from drover.skills import proposals, service
from drover.skills.document import read
from drover.skills.service import DbConnection, SkillBody, Trimmed
from drover.spaces import lock_membership
from drover.worker.tools import preview

_ENDED = "This call is no longer waiting for an answer."
_OFF = "Bots cannot propose skills in this space now."
_GONE = "This skill is no longer in the library, so it cannot be changed."


class SkillDecision(BaseModel):
    """The answer, and when approving the three values as the person left them."""

    approved: StrictBool
    name: Trimmed = ""
    description: str = ""
    steps: str = ""


class SkillProposal(BaseModel):
    """What the card shows. ``before`` is the skill as it is now, for a change that waits."""

    toolCallId: UUID
    kind: Literal["new", "change"]
    state: Literal["waiting", "saved", "declined", "closed"]
    canSave: bool
    skillId: UUID | None
    values: SkillBody
    before: SkillBody | None


async def _events(
    db: DbConnection, root: UUID, call: asyncpg.Record, events: list[tuple[str, dict[str, object]]]
) -> None:
    first = await db.fetchval(
        """UPDATE runs SET last_event_seq=last_event_seq+$2 WHERE id=$1
           RETURNING last_event_seq-$2""",
        root,
        len(events),
    )
    await db.executemany(
        """INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
           VALUES($1,$2,$3,$4,$5,$6,$7,$8)""",
        [
            (
                call["space_id"],
                root,
                first + n,
                call["run_id"],
                call["thread_id"],
                call["audience_user_id"],
                kind,
                json.dumps({"toolCallId": str(call["id"]), **data}),
            )
            for n, (kind, data) in enumerate(events, 1)
        ],
    )


async def _held(work: TenantWork, call_id: UUID) -> tuple[asyncpg.Record, asyncpg.Record]:
    """The waiting call and its root run, locked in the order a cancellation locks them."""
    db = work.connection
    run = await db.fetchrow(
        """SELECT r.*,child.id AS acting_run,child.bot_id AS acting_bot
           FROM runs r JOIN runs child ON child.root_run_id=r.id
           JOIN tool_calls c ON c.run_id=child.id JOIN threads t ON t.id=c.thread_id
           WHERE c.id=$1 FOR UPDATE OF r""",
        call_id,
    )
    if run is None:
        raise Problem(404)
    live = await db.fetchval(
        "SELECT cancel_requested_at IS NULL FROM runs WHERE id=$1 FOR UPDATE", run["acting_run"]
    )
    call = await db.fetchrow("SELECT * FROM tool_calls WHERE id=$1 FOR UPDATE", call_id)
    if call is None or catalog_name(call["tool_name"]) not in proposals.NAMES:
        raise Problem(404)
    if (
        not live
        or run["status"] != "waiting"
        or run["cancel_requested_at"]
        or call["status"] != "pending_approval"
    ):
        raise Problem(409, _ENDED)
    return call, run


async def _save(
    work: TenantWork, policy: Policy, user: UUID, call: asyncpg.Record, bot: UUID, body: SkillBody
) -> dict[str, JsonValue]:
    """Saves what the person approved, for the bot that proposed it. The result is what the bot
    is told, so it works from the saved words and not from its own."""
    db, space = work.connection, call["space_id"]
    if not await proposals.allowed(db, space, policy):
        raise Problem(409, _OFF)
    skill = None
    if catalog_name(call["tool_name"]) == proposals.CHANGE:
        found = await proposals.own_skill(db, bot, json.loads(call["arguments"]).get("skill"))
        if found is None:
            raise Problem(409, _GONE)
        skill = found["id"]
    saved = await service.save(work, space, user, body, policy, skill, bot=bot)
    if skill is None:
        await service.switch(work, space, user, bot, saved.id, policy, on=True)
    return {
        "saved": True,
        "skill_id": str(saved.id),
        "name": saved.name,
        "description": saved.description,
        "steps": saved.steps,
    }


async def _view(work: TenantWork, call: asyncpg.Record, bot: UUID, role: str) -> SkillProposal:
    asked = json.loads(call["arguments"])
    result = json.loads(call["result"] or "null")
    saved = isinstance(result, dict) and result.get("saved") is True
    change = catalog_name(call["tool_name"]) == proposals.CHANGE
    waiting = call["status"] == "pending_approval"
    before = None
    if change and waiting:
        found = await proposals.own_skill(work.connection, bot, asked.get("skill"))
        before = read(found["document"]) if found else None
    shown = result if saved else asked
    return SkillProposal(
        toolCallId=call["id"],
        kind="change" if change else "new",
        state="waiting"
        if waiting
        else "saved"
        if saved
        else "declined"
        if call["status"] == "denied"
        else "closed",
        canSave=waiting and role in {"owner", "admin"},
        skillId=result["skill_id"] if saved else None,
        values=SkillBody(
            **{name: str(shown.get(name) or "") for name in ("name", "description", "steps")}
        ),
        before=SkillBody(name=before.name, description=before.description, steps=before.steps)
        if before
        else None,
    )


def skill_decision_routes(auth: Authentication, pool: DatabasePool, policy: Policy) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/tool-calls/{call_id:uuid}")

    @router.get("/skill-proposal")
    async def proposal(request: Request, space_id: UUID, call_id: UUID) -> SkillProposal:
        who, role = await auth.require_member(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, who.user_id)).begin() as work:
            call = await work.connection.fetchrow(
                """SELECT c.*,r.bot_id AS acting_bot FROM tool_calls c JOIN runs r ON r.id=c.run_id
                   WHERE c.id=$1""",
                call_id,
            )
            if call is None or catalog_name(call["tool_name"]) not in proposals.NAMES:
                raise Problem(404)
            return await _view(work, call, call["acting_bot"], role)

    @router.post("/skill-decision")
    async def decide(
        request: Request, space_id: UUID, call_id: UUID, body: SkillDecision
    ) -> SkillProposal:
        who, _ = await auth.require_member(request, space_id)
        async with TenantScope(pool.raw_pool, TenantContext(space_id, who.user_id)).begin() as work:
            db = work.connection
            role = await lock_membership(work, space_id, who.user_id)
            if role not in {"owner", "admin"}:
                raise Problem(403)
            call, run = await _held(work, call_id)
            result: dict[str, JsonValue] = {"error": "The person declined this call."}
            if body.approved:
                values = SkillBody(name=body.name, description=body.description, steps=body.steps)
                result = await _save(work, policy, who.user_id, call, run["acting_bot"], values)
            answered = await db.fetchrow(
                """UPDATE tool_calls SET status=CASE WHEN $2 THEN 'completed' ELSE 'denied' END,
                   decided_by_user_id=$3,decided_at=now(),is_error=NOT $2,result=$4,
                   started_at=CASE WHEN $2 THEN now() END,finished_at=now()
                   WHERE id=$1 RETURNING *""",
                call_id,
                body.approved,
                who.user_id,
                json.dumps(result),
            )
            if answered is None:
                raise RuntimeError("The answered proposal could not be read")
            by: dict[str, object] = {"decidedByUserId": str(who.user_id)}
            ended: dict[str, object] = {
                "outcome": "completed",
                "isError": False,
                "preview": preview(result, (), call["tool_name"]),
                "durationMs": 0,
            }
            await _events(
                db,
                run["id"],
                call,
                [("tool.approved", by), ("tool.completed", ended)]
                if body.approved
                else [("tool.denied", by)],
            )
            await notify_decision(work, run)
            shown = await _view(work, answered, run["acting_bot"], role)
            await work.commit()
        return shown

    return router
