"""Resolve deployment, space and ancestor approval restrictions on each call."""

import json
from collections.abc import Mapping, Sequence
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, StrictBool

from drover.accounts.routes import Authentication
from drover.catalog import Builtin
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy

LEVELS = ("writes", "risky", "never")
STORED = ("ask_before_writes", "ask_before_risky", "never_ask")
_NAMES = ("AskBeforeWrites", "AskBeforeRisky", "NeverAsk")
_TITLES = ("Ask before anything that writes", "Ask before risky actions", "Never ask")


def rank(value: object) -> int:
    for values in (LEVELS, STORED, _NAMES):
        if isinstance(value, str) and value in values:
            return values.index(value)
    return 0


def name(value: str | None) -> str:
    return LEVELS[rank(value)] if value is not None else "space"


class Approvals(BaseModel):
    level: str
    locked: StrictBool


def describe(settings: dict[str, object], policy: Policy) -> dict[str, object]:
    chosen = rank(settings.get("approval_level"))
    limit = rank(policy.values["LoosestApprovalLevel"])
    return {
        "level": LEVELS[chosen],
        "locked": settings.get("approval_level_locked") is True,
        "available": list(LEVELS[: limit + 1]),
        "inForce": LEVELS[min(chosen, limit)],
    }


def _ancestor_limit(space: int, ancestors: Sequence[str | None]) -> int:
    return min((space if item is None else rank(item) for item in ancestors), default=2)


def limit_in_force(
    settings: Mapping[str, object],
    level: str | None,
    ancestors: Sequence[str | None],
    policy: Policy,
) -> int:
    """The approval level a bot works at: its own or its space's, narrowed by everything above."""
    space = rank(settings.get("approval_level"))
    chosen = space if level is None else rank(level)
    locked = settings.get("approval_level_locked") is True
    return min(
        chosen,
        _ancestor_limit(space, ancestors),
        rank(policy.values["LoosestApprovalLevel"]),
        space if locked else 2,
    )


async def bot_limit(
    work: TenantWork, bot: UUID, policy: Policy, *, requested: str | None = None
) -> int:
    row = await work.connection.fetchrow(
        """SELECT s.settings,b.approval_level,
        ARRAY(SELECT p.approval_level FROM bot_ancestors a JOIN bots p ON a.ancestor_bot_id=p.id
          WHERE a.descendant_bot_id=b.id AND distance>0 ORDER BY distance) AS ancestors
        FROM bots b JOIN spaces s ON s.id=b.space_id WHERE b.id=$1""",
        bot,
    )
    if row is None:
        raise Problem(404)
    settings = json.loads(row["settings"])
    space = rank(settings.get("approval_level"))
    ceiling = rank(policy.values["LoosestApprovalLevel"])
    ancestor = _ancestor_limit(space, row["ancestors"])
    locked = settings.get("approval_level_locked") is True
    if requested is not None:
        selected = rank(requested)
        if selected > ceiling:
            raise Problem(400, f'This server does not let bots ask less than "{_TITLES[ceiling]}".')
        if selected > ancestor:
            raise Problem(
                400,
                f'A bot is never less careful than the bots above it, and one of them is at "{_TITLES[ancestor]}".',
            )
        if locked and selected > space:
            raise Problem(
                400,
                f'This space keeps every bot at "{_TITLES[space]}" or stricter. An owner or admin can change that on the Approvals page.',
            )
    return limit_in_force(settings, row["approval_level"], row["ancestors"], policy)


def effect(tool: Builtin, granted: str, level: int, *, reviewed: bool, force: bool) -> str:
    if granted not in {"allow", "ask"}:
        return "deny"
    if tool.alwaysAsks or not reviewed or (force and tool.sensitivity != "Read"):
        return "ask"
    if granted == "ask" and (level == 2 or (level == 1 and tool.risk == "Contained")):
        return "allow"
    return granted


def approval_routes(auth: Authentication, pool: DatabasePool, policy: Policy) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")

    async def read(request: Request, space: UUID, body: Approvals | None) -> dict[str, object]:
        identity, role = await auth.require_member(request, space)
        if body is not None and role not in {"admin", "owner"}:
            raise Problem(403)
        async with TenantScope(
            pool.raw_pool, TenantContext(space, identity.user_id)
        ).begin() as work:
            db = work.connection
            raw = await db.fetchval(
                "SELECT settings FROM spaces WHERE id=$1 FOR UPDATE"
                if body
                else "SELECT settings FROM spaces WHERE id=$1",
                space,
            )
            if raw is None:
                raise Problem(404)
            settings = json.loads(raw)
            if body:
                if body.level not in LEVELS:
                    raise Problem(
                        400,
                        "Choose ask before anything that writes, ask before risky actions, or never ask.",
                    )
                limit = rank(policy.values["LoosestApprovalLevel"])
                if rank(body.level) > limit:
                    raise Problem(
                        400, f'This server does not let bots ask less than "{_TITLES[limit]}".'
                    )
                before = {
                    "approval_level": LEVELS[rank(settings.get("approval_level"))],
                    "approval_level_locked": settings.get("approval_level_locked", False),
                }
                after = {"approval_level": body.level, "approval_level_locked": body.locked}
                if before != after:
                    patch = {
                        "approval_level": STORED[rank(body.level)],
                        "approval_level_locked": body.locked,
                    }
                    await db.execute(
                        "UPDATE spaces SET settings=settings||$2::jsonb WHERE id=$1",
                        space,
                        json.dumps(patch),
                    )
                    await db.execute(
                        """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                        VALUES($1,$2,'user',$3,'space.approval_level_changed','space',$2,$4)""",
                        uuid7(),
                        space,
                        identity.user_id,
                        json.dumps({"before": before, "after": after}),
                    )
                    settings.update(patch)
                await work.commit()
            return describe(settings, policy)

    @router.get("/approvals")
    async def get(request: Request, space_id: UUID) -> dict[str, object]:
        return await read(request, space_id, None)

    @router.put("/approvals")
    async def update(request: Request, space_id: UUID, body: Approvals) -> dict[str, object]:
        return await read(request, space_id, body)

    return router
