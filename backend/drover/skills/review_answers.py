"""What a person does with a skill review's proposal: read it, apply it, discard it or undo it."""

from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request
from pydantic import BaseModel

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.policy import Policy
from drover.runs.contracts import UserSignal
from drover.runs.signals import signal_users
from drover.skills import proposals, service
from drover.skills.decisions import SkillDecision
from drover.skills.document import read
from drover.skills.reviews import STALE
from drover.skills.service import DbConnection, SkillBody
from drover.spaces import lock_membership

UNDO_FOR = timedelta(days=7)
_SHOWN = 20

_OFF = "Bots cannot propose skills in this space now."
_ANSWERED = "This proposal was already answered."
_CLOSED = "The skill or the bot changed since, so this proposal is closed."
_NO_TEXT = "This only points out a problem. Change the skill yourself in the library."
_NOTHING_APPLIED = "There is no applied change to undo."
_UNDONE = "This change was already undone."
_TOO_LATE = "A change can be undone for 7 days, and this one is older."
_GONE = "This skill is no longer in the library, so there is nothing to undo."
_EDITED = "This skill was edited after the change. Undoing would lose that edit."


class SkillReviewProposal(BaseModel):
    """One line in a conversation and the card behind it. ``values`` are the words proposed, or once
    applied the words saved. ``before`` is the skill as it was. A problem has no words to save."""

    id: UUID
    kind: Literal["change", "new", "problem"]
    status: Literal["waiting", "applied", "discarded", "undone", "closed"]
    line: str
    skillId: UUID | None
    values: SkillBody | None
    before: SkillBody | None
    messageIds: list[UUID]
    canDecide: bool
    canUndo: bool
    undoUntil: datetime | None
    createdAt: datetime
    decidedAt: datetime | None


class SkillReviewProposals(BaseModel):
    proposals: list[SkillReviewProposal]


_VIEW = f"""SELECT p.*,b.name AS bot,s.content_hash AS hash,
      CASE WHEN p.status='waiting' AND {STALE} THEN 'closed' ELSE p.status END AS shown
    FROM skill_proposals p JOIN bots b ON b.id=p.bot_id LEFT JOIN skills s ON s.id=p.skill_id"""  # noqa: S608 - fixed text.


def _words(document: str) -> SkillBody:
    skill = read(document)
    return SkillBody(name=skill.name, description=skill.description, steps=skill.steps)


def _line(row: asyncpg.Record, before: SkillBody | None) -> str:
    if before is None:
        return f"{row['bot']} has a new skill, {row['name']}: {row['what']}."
    if row["kind"] == "change":
        return f"{row['bot']} has a fix for {before.name}: {row['what']}."
    return (
        f"{before.name} went wrong here. This conversation holds text from outside, so "
        f"{row['bot']} did not write a fix."
    )


def _view(row: asyncpg.Record, role: str, now: datetime) -> SkillReviewProposal:
    before = _words(row["before_document"]) if row["before_document"] else None
    may = role in {"owner", "admin"}
    until = row["decided_at"] + UNDO_FOR if row["shown"] == "applied" else None
    can_undo = until is not None and now < until and row["hash"] == row["applied_hash"]
    return SkillReviewProposal(
        id=row["id"],
        kind=row["kind"],
        status=row["shown"],
        line=_line(row, before),
        skillId=row["skill_id"],
        values=SkillBody(name=row["name"], description=row["description"], steps=row["steps"])
        if row["steps"] is not None
        else None,
        before=before,
        messageIds=row["message_ids"],
        canDecide=may and row["shown"] == "waiting",
        canUndo=may and can_undo,
        undoUntil=until if can_undo else None,
        createdAt=row["created_at"],
        decidedAt=row["decided_at"],
    )


async def _read(db: DbConnection, proposal: UUID, role: str) -> SkillReviewProposal:
    row = await db.fetchrow(f"{_VIEW} WHERE p.id=$1", proposal)
    if row is None:
        raise RuntimeError("The answered proposal could not be read")
    return _view(row, role, await db.fetchval("SELECT now()"))


async def _locked(
    work: TenantWork, space: UUID, user: UUID, proposal: UUID
) -> tuple[asyncpg.Record, str]:
    """The proposal, held for an owner or admin until their answer is saved."""
    db = work.connection
    role = await lock_membership(work, space, user)
    if role not in {"owner", "admin"}:
        raise Problem(403)
    row = await db.fetchrow("SELECT * FROM skill_proposals WHERE id=$1 FOR UPDATE", proposal)
    if row is None:
        raise Problem(404)
    # Every change to a skill's words holds the space's row, so none can happen from here on.
    await db.execute("SELECT 1 FROM spaces WHERE id=$1 FOR UPDATE", space)
    return row, role


async def _apply(
    work: TenantWork,
    policy: Policy,
    user: UUID,
    proposal: asyncpg.Record,
    body: SkillDecision,
) -> None:
    """Saves the words this person approved, under the rules for any skill a bot proposed."""
    space, bot = proposal["space_id"], proposal["bot_id"]
    if proposal["kind"] == "problem":
        raise Problem(409, _NO_TEXT)
    if not await proposals.allowed(work.connection, space, policy):
        raise Problem(409, _OFF)
    values = SkillBody(name=body.name, description=body.description, steps=body.steps)
    saved = await service.save(work, space, user, values, policy, proposal["skill_id"], bot=bot)
    if proposal["kind"] == "new":
        await service.switch(work, space, user, bot, saved.id, policy, on=True)
    await work.connection.execute(
        """UPDATE skill_proposals SET status='applied',decided_by_user_id=$2,decided_at=now(),
             skill_id=$3,name=$4,description=$5,steps=$6,
             applied_hash=(SELECT content_hash FROM skills WHERE id=$3) WHERE id=$1""",
        proposal["id"],
        user,
        saved.id,
        saved.name,
        saved.description,
        saved.steps,
    )


async def _undo(work: TenantWork, user: UUID, proposal: asyncpg.Record) -> None:
    db, space = work.connection, proposal["space_id"]
    if proposal["status"] != "applied":
        raise Problem(409, _UNDONE if proposal["status"] == "undone" else _NOTHING_APPLIED)
    if await db.fetchval("SELECT now()>=$1::timestamptz", proposal["decided_at"] + UNDO_FOR):
        raise Problem(409, _TOO_LATE)
    skill = await db.fetchrow("SELECT * FROM skills WHERE id=$1 FOR UPDATE", proposal["skill_id"])
    if skill is None:
        raise Problem(409, _GONE)
    if skill["content_hash"] != proposal["applied_hash"]:
        raise Problem(409, _EDITED)
    if proposal["kind"] == "new":
        await service.remove(work, space, user, skill["id"])
    else:
        await service.restore(
            work, space, user, skill, proposal["before_document"], proposal["before_trust"]
        )
    await db.execute("UPDATE skill_proposals SET status='undone' WHERE id=$1", proposal["id"])


def skill_review_routes(auth: Authentication, pool: DatabasePool, policy: Policy) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    def scope(space: UUID, user: UUID) -> TenantScope:
        return TenantScope(pool.raw_pool, TenantContext(space, user))

    async def answered(
        work: TenantWork, user: UUID, role: str, proposal: asyncpg.Record
    ) -> SkillReviewProposal:
        shown = await _read(work.connection, proposal["id"], role)
        changed = UserSignal(kind="thread.changed", threadId=proposal["thread_id"])
        await signal_users(work, proposal["space_id"], [user], changed)
        await work.commit()
        return shown

    @router.get("/threads/{thread_id:uuid}/skill-proposals")
    async def listed(request: Request, space_id: UUID, thread_id: UUID) -> SkillReviewProposals:
        who, role = await auth.require_member(request, space_id)
        async with scope(space_id, who.user_id).begin() as work:
            now = await work.connection.fetchval("SELECT now() FROM threads WHERE id=$1", thread_id)
            if now is None:
                raise Problem(404)
            rows = await work.connection.fetch(
                f"{_VIEW} WHERE p.thread_id=$1 ORDER BY p.created_at DESC,p.id DESC LIMIT {_SHOWN}",
                thread_id,
            )
        return SkillReviewProposals(proposals=[_view(row, role, now) for row in reversed(rows)])

    @router.post("/skill-proposals/{proposal_id:uuid}/decision")
    async def decide(
        request: Request, space_id: UUID, proposal_id: UUID, body: SkillDecision
    ) -> SkillReviewProposal:
        who, _ = await auth.require_member(request, space_id)
        async with scope(space_id, who.user_id).begin() as work:
            db = work.connection
            proposal, role = await _locked(work, space_id, who.user_id, proposal_id)
            if proposal["status"] != "waiting":
                raise Problem(409, _CLOSED if proposal["status"] == "closed" else _ANSWERED)
            closed = await db.fetchval(
                f"""UPDATE skill_proposals p SET status='closed',decided_at=now()
                    WHERE p.id=$1 AND {STALE} RETURNING true""",  # noqa: S608 - fixed text.
                proposal_id,
            )
            if closed:
                await work.commit()
                raise Problem(409, _CLOSED)
            if body.approved:
                await _apply(work, policy, who.user_id, proposal, body)
            else:
                await db.execute(
                    """UPDATE skill_proposals SET status='discarded',decided_by_user_id=$2,
                         decided_at=now() WHERE id=$1""",
                    proposal_id,
                    who.user_id,
                )
            return await answered(work, who.user_id, role, proposal)

    @router.post("/skill-proposals/{proposal_id:uuid}/undo")
    async def undo(request: Request, space_id: UUID, proposal_id: UUID) -> SkillReviewProposal:
        who, _ = await auth.require_member(request, space_id)
        async with scope(space_id, who.user_id).begin() as work:
            proposal, role = await _locked(work, space_id, who.user_id, proposal_id)
            await _undo(work, who.user_id, proposal)
            return await answered(work, who.user_id, role, proposal)

    return router
