"""What a person does with what their bot proposed overnight: read it, apply it, discard it or undo
it. Every row is private to the person it is about."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request
from pydantic import BaseModel

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.memory import dream_changes, dreams
from drover.memory.contracts import MemoryNoteOrigin
from drover.memory.dream_changes import Change, Held, Kind, Stored, text_of
from drover.memory.dreams import UNDO_FOR
from drover.memory.service import Access, _memory_limits
from drover.policy import Policy
from drover.runs.contracts import UserSignal
from drover.runs.signals import signal_users
from drover.schedules.initiative import _parse_moment

_ANSWERED = "These changes were already answered."
_REPLACED = "The notes or the plan moved on since, so these changes are closed."
_REMOVED = "This bot was removed, so its notes and plan stay as they are."
_NOTHING_LEFT = "Everything here was changed since, so there is nothing left to apply."
_NO_ROOM = "There is no room for these changes. Shorten or remove a note or a plan entry first."
_NOTHING_APPLIED = "There is no applied change to undo."
_UNDONE = "These changes were already undone."
_TOO_LATE = "Changes can be undone for 7 days, and these are older."
_EDITED = "Everything here was changed since. Undoing would lose those edits."
_NO_ROOM_BACK = "There is no room to put this back. Shorten or remove a note or a plan entry first."


class DreamEntry(BaseModel):
    text: str
    due: datetime | None


class DreamChange(BaseModel):
    """One change. ``list`` names the list of a plan entry, and is null for a note. ``source`` is
    the message an added entry came from, while the person can still open it."""

    kind: Kind
    list: Literal["goals", "upcoming", "loops", "ideas"] | None
    before: Sequence[DreamEntry]
    after: DreamEntry | None
    source: MemoryNoteOrigin | None


class Dream(BaseModel):
    """One line in the main conversation and the card behind it. ``leftOut`` counts the changes
    that an edit since the dream left out, and ``kept`` those that an edit kept from being undone."""

    id: UUID
    status: Literal["waiting", "applied", "discarded", "undone", "closed"]
    line: str
    changes: list[DreamChange]
    leftOut: int
    kept: int
    unchanged: int
    tainted: bool
    canUndo: bool
    undoUntil: datetime | None
    createdAt: datetime
    decidedAt: datetime | None


class Dreams(BaseModel):
    dreams: list[Dream]


class DreamDecision(BaseModel):
    approved: bool


def _entry(stored: Stored) -> DreamEntry:
    due = stored["entry"].get("due") if "entry" in stored else None
    return DreamEntry(text=text_of(stored), due=_parse_moment(due))


def _line(bot: str, changes: Sequence[Change]) -> str:
    """How many entries were merged and retired, and what is new."""
    counts = {
        "linked": sum(len(c.before) for c in changes if c.kind == "linked"),
        "merged": sum(len(c.before) for c in changes if c.kind == "merged"),
        "reworded": sum(c.kind == "reworded" for c in changes),
        "retired": sum(c.kind == "retired" for c in changes),
    }
    said = [f"{count} {word}" for word, count in counts.items() if count]
    added = [c.list_name for c in changes if c.kind == "added"]
    if loops := added.count("loops"):
        said.append(f"{loops} new loop{'s' if loops > 1 else ''}")
    if upcoming := added.count("upcoming"):
        said.append(f"{upcoming} new upcoming {'entries' if upcoming > 1 else 'entry'}")
    subject = "your plan" if any(c.place == "plan" for c in changes) else "its notes"
    return f"{bot} updated {subject} overnight." + (f" {', '.join(said)}." if said else "")


def _view(row: asyncpg.Record, held: Held | None) -> Dream:
    """The dream as it stands now: a waiting one without what was edited since, and an applied one
    with what can still be undone."""
    changes = dream_changes.changes_from_json(row["changes"])
    status, now = row["status"], row["now"]
    until = row["decided_at"] + UNDO_FOR if status == "applied" else None
    can_undo = False
    if status == "waiting" and held is not None:
        dream_changes.make(held.copy(), changes, now)
        if all(change.state == "left" for change in changes):
            status = "closed"
    elif until is not None and now < until and held is not None:
        after = held.copy()
        tried = dream_changes.changes_from_json(row["changes"])
        dream_changes.take_back(after, tried)
        can_undo = any(change.state == "undone" for change in tried)
    shown = [change for change in changes if change.state != "left"]
    messages: Mapping[str, MemoryNoteOrigin] = held.messages if held else {}
    return Dream(
        id=row["id"],
        status=status,
        line=(
            f"{row['bot']} suggested changes to its notes."
            if status == "waiting" and all(c.place == "notes" for c in shown)
            else _line(row["bot"], shown)
        ),
        changes=[
            DreamChange.model_validate(
                {
                    "kind": change.kind,
                    "list": change.list_name,
                    "before": [_entry(stored) for stored in change.before],
                    "after": _entry(change.after) if change.after else None,
                    "source": messages.get(change.message or ""),
                }
            )
            for change in shown
        ],
        leftOut=len(changes) - len(shown),
        kept=sum(change.state == "kept" for change in changes),
        unchanged=row["unchanged"],
        tainted=row["tainted"],
        canUndo=can_undo,
        undoUntil=until if can_undo else None,
        createdAt=row["created_at"],
        decidedAt=row["decided_at"],
    )


_ROW = """SELECT d.id,d.bot_id,d.status,d.changes::text AS changes,d.unchanged,d.tainted,d.plan_at,
      d.created_at,d.decided_at,now() AS now,b.name AS bot,b.status='removed' AS removed,
      b.memory_settings::text AS memory
    FROM dreams d JOIN bots b ON b.id=d.bot_id"""


def dream_routes(auth: Authentication, pool: DatabasePool, policy: Policy) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    def scope(space: UUID, user: UUID) -> TenantScope:
        return TenantScope(pool.raw_pool, TenantContext(space, user))

    async def views(work: TenantWork, user: UUID, rows: Sequence[asyncpg.Record]) -> list[Dream]:
        if not rows:
            return []
        cited = [c for row in rows for c in dream_changes.changes_from_json(row["changes"])]
        held = await dream_changes.read_held(work.connection, rows[0]["bot_id"], user, cited)
        return [_view(row, held) for row in rows]

    async def locked(work: TenantWork, dream: UUID) -> asyncpg.Record:
        row = await work.connection.fetchrow(f"{_ROW} WHERE d.id=$1 FOR UPDATE OF d", dream)
        if row is None or row["status"] in {"dreaming", "nothing", "failed"}:
            raise Problem(404)
        return row

    async def answered(work: TenantWork, space: UUID, user: UUID, dream: asyncpg.Record) -> Dream:
        db = work.connection
        row = await db.fetchrow(f"{_ROW} WHERE d.id=$1", dream["id"])
        if row is None:
            raise RuntimeError("The answered dream could not be read")
        [shown] = await views(work, user, [row])
        main = await db.fetchval(
            "SELECT id FROM threads WHERE bot_id=$1 AND owner_user_id=$2 AND is_main",
            dream["bot_id"],
            user,
        )
        if main is not None:
            changed = UserSignal(kind="thread.changed", threadId=main)
            await signal_users(work, space, [user], changed)
        await work.commit()
        return shown

    def limits(dream: asyncpg.Record) -> tuple[int, bool]:
        _, total, enabled = _memory_limits(
            dream["memory"],
            policy.limit("MaxMemoryNoteCharacters"),
            policy.limit("MaxMemoryCharactersPerPerson"),
        )
        return total, enabled

    @router.get("/bots/{bot_id:uuid}/dreams")
    async def listed(request: Request, space_id: UUID, bot_id: UUID) -> Dreams:
        who, _ = await auth.require_member(request, space_id)
        async with scope(space_id, who.user_id).begin() as work:
            rows = await work.connection.fetch(
                f"""{_ROW} WHERE d.bot_id=$1 AND d.audience_user_id=$2 AND (d.status='waiting'
                      OR d.status IN ('applied','discarded','undone') AND d.decided_at>now()-$3::interval)
                    ORDER BY d.created_at,d.id""",
                bot_id,
                who.user_id,
                UNDO_FOR,
            )
            if not rows and not await work.connection.fetchval(
                "SELECT EXISTS(SELECT FROM bots WHERE id=$1)", bot_id
            ):
                raise Problem(404)
            return Dreams(dreams=await views(work, who.user_id, rows))

    @router.post("/dreams/{dream_id:uuid}/decision")
    async def decide(
        request: Request, space_id: UUID, dream_id: UUID, body: DreamDecision
    ) -> Dream:
        who, _ = await auth.require_member(request, space_id)
        async with scope(space_id, who.user_id).begin() as work:
            db = work.connection
            dream = await locked(work, dream_id)
            if dream["status"] != "waiting":
                raise Problem(409, _REPLACED if dream["status"] == "closed" else _ANSWERED)
            if not body.approved:
                await db.execute(
                    "UPDATE dreams SET status='discarded',decided_at=now() WHERE id=$1", dream_id
                )
                return await answered(work, space_id, who.user_id, dream)
            if dream["removed"]:
                raise Problem(409, _REMOVED)
            changes = dream_changes.changes_from_json(dream["changes"])
            total, remembers = limits(dream)
            if not remembers and any(change.place == "notes" for change in changes):
                raise Problem(409, f"Memory is off for {dream['bot']}, so it keeps no notes.")
            refused = await dreams.apply(
                db, Access(space_id, who.user_id), dream["bot_id"], dream_id, changes, total
            )
            if refused == "edited":
                await db.execute("UPDATE dreams SET status='closed' WHERE id=$1", dream_id)
                await work.commit()
                raise Problem(409, _NOTHING_LEFT)
            if refused == "full":
                raise Problem(409, _NO_ROOM)
            return await answered(work, space_id, who.user_id, dream)

    @router.post("/dreams/{dream_id:uuid}/undo")
    async def undo(request: Request, space_id: UUID, dream_id: UUID) -> Dream:
        who, _ = await auth.require_member(request, space_id)
        async with scope(space_id, who.user_id).begin() as work:
            dream = await locked(work, dream_id)
            if dream["status"] != "applied":
                raise Problem(409, _UNDONE if dream["status"] == "undone" else _NOTHING_APPLIED)
            if dream["removed"]:
                raise Problem(409, _REMOVED)
            if dream["now"] >= dream["decided_at"] + UNDO_FOR:
                raise Problem(409, _TOO_LATE)
            refused = await dreams.undo(
                work.connection,
                Access(space_id, who.user_id),
                dream,
                dream_changes.changes_from_json(dream["changes"]),
                limits(dream)[0],
            )
            if refused:
                raise Problem(409, _EDITED if refused == "edited" else _NO_ROOM_BACK)
            return await answered(work, space_id, who.user_id, dream)

    return router
