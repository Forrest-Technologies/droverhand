"""Use the scheduled prompt service inside the same transaction as the tool result."""

from typing import cast
from uuid import UUID

from pydantic import ValidationError

from drover.agents import ToolOutcome
from drover.agents.governance import JsonValue
from drover.bots.service import Bots
from drover.data import DatabasePool, TenantWork
from drover.policy import Policy
from drover.redaction import redact
from drover.schedules.contracts import BotScheduleBody
from drover.schedules.service import Access, ScheduleProblem, Schedules
from drover.timestamps import format_offset

ROUTINES = {"routine.list", "routine.manage_own", "routine.manage_descendant"}
_FIELDS = {
    "id",
    "botId",
    "trigger",
    "cron",
    "timeZone",
    "prompt",
    "threadMode",
    "enabled",
    "nextRunAt",
}


async def routine(
    work: TenantWork,
    pool: DatabasePool,
    policy: Policy,
    space: UUID,
    user: UUID,
    bot: UUID,
    name: str,
    args: dict[str, object],
) -> ToolOutcome:
    db = work.connection
    refused = ToolOutcome(
        {"error": "Choose a routine belonging to this person and an authorized bot."}, True
    )
    role = await db.fetchval(
        "SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2 FOR SHARE", space, user
    )
    if role not in {"owner", "admin"} or name not in ROUTINES:
        return refused
    if name != "routine.list":
        await Bots._lock_tree(db, space)
    try:
        target = UUID(str(args["bot_id"])) if "bot_id" in args else bot
        if (
            name == "routine.manage_own"
            and target != bot
            or name == "routine.manage_descendant"
            and target == bot
        ):
            return refused
        if not await db.fetchval(
            """SELECT true FROM bots b JOIN bots t ON t.id=$2
            WHERE b.id=$1 AND b.status='active' AND t.status<>'removed' AND
            (b.id=t.id OR EXISTS(SELECT FROM bot_ancestors WHERE ancestor_bot_id=b.id AND descendant_bot_id=t.id))""",
            bot,
            target,
        ):
            return refused
        if name == "routine.list":
            listed = await db.fetch(
                """SELECT id,bot_id,trigger,cron,time_zone,prompt,thread_mode,enabled,next_run_at
                FROM bot_schedules WHERE bot_id=$1 AND owner_user_id=$2 ORDER BY id""",
                target,
                user,
            )
            bots = await db.fetch(
                """SELECT b.id,b.name,b.handle FROM bot_ancestors a JOIN bots b ON b.id=a.descendant_bot_id WHERE a.ancestor_bot_id=$1 AND a.distance>0 AND b.status<>'removed' ORDER BY b.name,b.id""",
                target,
            )
            return ToolOutcome(
                {
                    "routines": [
                        {
                            "id": str(r["id"]),
                            "botId": str(target),
                            "trigger": r["trigger"],
                            "cron": r["cron"],
                            "timeZone": r["time_zone"],
                            "prompt": r["prompt"],
                            "threadMode": r["thread_mode"],
                            "enabled": r["enabled"],
                            "nextRunAt": format_offset(r["next_run_at"])
                            if r["next_run_at"]
                            else None,
                        }
                        for r in listed
                    ],
                    "bots_beneath": [
                        {"id": str(r["id"]), "name": r["name"], "handle": r["handle"]} for r in bots
                    ],
                }
            )
        action = args.get("operation")
        if action not in ("add", "change", "remove"):
            return refused
        schedule = UUID(str(args.get("id"))) if action != "add" else None
        service = Schedules(pool, policy)
        access = Access(space, user, role)
        if schedule:
            if not await db.fetchval(
                "SELECT true FROM bot_schedules WHERE id=$1 AND bot_id=$2 AND owner_user_id=$3 FOR UPDATE",
                schedule,
                target,
                user,
            ):
                return refused
            if action == "remove":
                if await service.delete(access, target, schedule, active=work, actor_bot=bot):
                    return ToolOutcome({"removed": str(schedule)})
                return refused
        data = args.get("routine")
        if not isinstance(data, dict) or not isinstance(data.get("prompt"), str):
            return refused
        body = BotScheduleBody.model_validate(
            {
                "cron": data.get("cron"),
                "timeZone": data.get("time_zone"),
                "prompt": redact(data["prompt"]),
                "threadMode": data.get("thread_mode", "same_thread"),
                "enabled": data.get("enabled", True),
            },
            strict=True,
        )
        result = (
            await service.update(access, target, schedule, body, active=work, actor_bot=bot)
            if schedule
            else await service.create(access, target, body, active=work, actor_bot=bot)
        )
        if not result:
            return refused
        return ToolOutcome(cast("JsonValue", result.model_dump(mode="json", include=_FIELDS)))
    except ScheduleProblem as exc:
        return ToolOutcome({"error": exc.title}, True)
    except (ValidationError, ValueError):
        return refused
