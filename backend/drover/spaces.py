"""Resolve membership before establishing a space-scoped transaction."""

from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import UUID
from zoneinfo import TZPATH, ZoneInfo, ZoneInfoNotFoundError, available_timezones

from fastapi import APIRouter, Request

from drover.accounts.credentials import Identity
from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.precedence import admitted


async def lock_membership(
    work: TenantWork, space: UUID, user: UUID, *, updating: bool = False
) -> str:
    role = await work.connection.fetchval(
        "SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2 FOR UPDATE"
        if updating
        else "SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2 FOR SHARE",
        space,
        user,
    )
    if not isinstance(role, str) or role not in {"owner", "admin", "member"}:
        raise Problem(404)
    return role


async def lock_membership_change(
    work: TenantWork, space: UUID, target: UUID, role: Literal["owner", "admin", "member"] | None
) -> str:
    """Authorize a role change or departure (None) and return the previous role.

    All membership writers must take the space lock first and write in this transaction.
    A separate statement after the lock sees the preceding writer's committed changes.
    """
    db = work.connection
    row = await db.fetchrow(
        """SELECT kind,sys.current_user_id() AS actor,
                  current_setting('transaction_isolation') AS isolation
           FROM spaces WHERE id=$1 AND id=sys.current_space() FOR UPDATE""",
        space,
    )
    if not row or row["actor"] is None:
        raise Problem(404)
    if row["isolation"] != "read committed":
        raise RuntimeError("Membership changes require read committed isolation")
    actor = row["actor"]
    acting = await lock_membership(work, space, actor, updating=True)
    if row["kind"] != "shared":
        raise Problem(409, "Membership changes require a shared space.")
    if actor == target:
        if role is not None:
            raise Problem(403)
        previous = acting
    else:
        if acting == "member":
            raise Problem(403)
        previous = await lock_membership(work, space, target, updating=True)
        if acting == "admin" and (previous == "owner" or role == "owner"):
            raise Problem(403)
    if (
        previous == "owner"
        and role != "owner"
        and not await db.fetchval(
            """SELECT EXISTS(SELECT FROM memberships
                         WHERE space_id=$1 AND role='owner' AND user_id<>$2)""",
            space,
            target,
        )
    ):
        raise Problem(409, "A space needs an owner. Make someone else an owner first.")
    return previous


async def require_space(pool: DatabasePool, identity: Identity, space_id: UUID) -> str:
    if not space_id.int:
        raise Problem(404)
    scope = TenantScope(pool.raw_pool, TenantContext(user_id=identity.user_id))
    async with scope.begin() as work:
        role = await work.connection.fetchval(
            "SELECT role FROM memberships WHERE user_id=$1 AND space_id=$2",
            identity.user_id,
            space_id,
        )
        await work.commit()
    if not isinstance(role, str) or role not in {"member", "admin", "owner"}:
        raise Problem(404)
    admitted.set(role)
    return role


@lru_cache(maxsize=1)
def zones() -> tuple[ZoneInfo, ...]:
    for root in TZPATH:
        try:
            lines = (Path(root) / "zone.tab").read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        keys = {
            fields[2]
            for line in lines
            if not line.startswith("#") and len(fields := line.split()) >= 3
        }
        keys.add("UTC")
        found: list[ZoneInfo] = []
        for key in sorted(keys):
            try:
                found.append(ZoneInfo(key))
            except ZoneInfoNotFoundError:
                continue
        if found:
            return tuple(found)
    return tuple(
        ZoneInfo(key)
        for key in sorted(available_timezones())
        if key not in {"localtime", "posixrules"}
    )


def time_zone_choices(now: datetime) -> list[dict[str, object]]:
    return [
        {"id": zone.key, "offsetMinutes": int(offset.total_seconds() / 60)}
        for zone in zones()
        if (offset := now.astimezone(zone).utcoffset()) is not None
    ]


def space_routes(auth: Authentication, pool: DatabasePool) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.get("/agent-runtimes")
    async def runtimes(request: Request) -> list[dict[str, object]]:
        await auth.require(request)
        return [
            {
                "kind": "built_in",
                "displayName": "Built-in runtime",
                "capabilities": ["streaming", "governed_tools", "durable_history", "usage"],
                "builtInTools": [],
                "needsSandbox": False,
            }
        ]

    @router.get("/time-zones")
    async def time_zones(request: Request) -> list[dict[str, object]]:
        await auth.require(request)
        return time_zone_choices(datetime.now(UTC))

    @router.get("/spaces/{space_id:uuid}")
    async def space(request: Request, space_id: UUID) -> dict[str, object]:
        identity, role = await auth.require_member(request, space_id)
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            row = await work.connection.fetchrow(
                "SELECT id,kind,name,slug FROM spaces WHERE id=$1", space_id
            )
            if not row:
                raise Problem(404)
            return {**dict(row), "role": role}

    @router.get("/spaces/{space_id:uuid}/secrets")
    async def secrets(request: Request, space_id: UUID) -> list[dict[str, object]]:
        identity, role = await auth.require_member(request, space_id)
        if role not in {"owner", "admin"}:
            raise Problem(403)
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            rows = await work.connection.fetch(
                """SELECT id,kind,audience_user_id,created_at,last_used_at FROM secrets
                   WHERE space_id=$1 ORDER BY created_at,id""",
                space_id,
            )
            return [
                {
                    "id": row["id"],
                    "kind": row["kind"].title().replace("_", ""),
                    "hasValue": True,
                    "isPrivate": row["audience_user_id"].int != 0,
                    "createdAt": row["created_at"],
                    "lastUsedAt": row["last_used_at"],
                }
                for row in rows
            ]

    return router
