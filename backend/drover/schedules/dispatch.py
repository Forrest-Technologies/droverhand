from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.policy import DEFAULT, Policy
from drover.schedules.cron import CronProblem, next_occurrences
from drover.schedules.service import Schedules, _next_brief, _queue


def _quiet_end(quiet: dict[str, object], now: datetime) -> datetime | None:
    try:
        selected = ZoneInfo(str(quiet.get("time_zone", "UTC")))
        start = time.fromisoformat(str(quiet.get("start", "21:00")))
        end = time.fromisoformat(str(quiet.get("end", "07:00")))
    except (ValueError, TypeError):
        return None
    if start == end:
        return None
    local = now.astimezone(selected)
    inside = (
        local.time() >= start or local.time() < end if start > end else start <= local.time() < end
    )
    if not inside:
        return None
    ends_tomorrow = start > end and local.time() >= start
    return datetime.combine(
        local.date() + timedelta(days=1 if ends_tomorrow else 0), end, selected
    ).astimezone(UTC)


class ScheduleDispatcher:
    """Claims globally, then executes each schedule only inside its tenant scope."""

    def __init__(self, pool: DatabasePool, policy: Policy = DEFAULT) -> None:
        self.pool = pool
        self.policy = policy

    async def run_due(self, *, limit: int = 50) -> int:
        now = datetime.now(UTC)
        claim_until = now + timedelta(minutes=5)
        async with TenantScope(self.pool.raw_pool, TenantContext()).begin() as work:
            claims = await work.connection.fetch(
                "SELECT * FROM sys.claim_due_schedules($1,$2,$3)", now, claim_until, limit
            )
            await work.commit()
        completed = 0
        for claim in claims:
            if await self._dispatch(
                claim["space_id"],
                claim["schedule_id"],
                claim["owner_user_id"],
                now,
                claim_until,
            ):
                completed += 1
        return completed

    async def _dispatch(
        self,
        space_id: UUID,
        schedule_id: UUID,
        owner_id: UUID,
        now: datetime,
        claim_until: datetime,
    ) -> bool:
        async with TenantScope(
            self.pool.raw_pool, TenantContext(space_id, owner_id)
        ).begin() as work:
            db = work.connection
            schedule = await db.fetchrow(
                "SELECT * FROM bot_schedules WHERE id=$1 FOR UPDATE", schedule_id
            )
            if (
                not schedule
                or not schedule["enabled"]
                or schedule["trigger"] != "time"
                or schedule["next_run_at"] != claim_until
            ):
                return False
            try:
                next_run = next_occurrences(schedule["cron"], schedule["time_zone"], now, count=1)[
                    0
                ]
            except CronProblem:
                await db.execute(
                    """UPDATE bot_schedules SET enabled=false,next_run_at=NULL,last_outcome='no_future_time',
                       failed_attempts=failed_attempts+1 WHERE id=$1""",
                    schedule_id,
                )
                await work.commit()
                return False
            if await Schedules(self.pool, self.policy)._interval_problem(
                db,
                schedule["bot_id"],
                schedule_id,
                schedule["cron"],
                schedule["time_zone"],
                True,
                now,
            ):
                await db.execute(
                    "UPDATE bot_schedules SET enabled=false,next_run_at=NULL WHERE id=$1",
                    schedule_id,
                )
                await work.commit()
                return False
            bot_status = await db.fetchval(
                "SELECT status FROM bots WHERE id=$1", schedule["bot_id"]
            )
            role = await db.fetchval(
                "SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2", space_id, owner_id
            )
            if role not in {"admin", "owner"}:
                await db.execute(
                    "UPDATE bot_schedules SET enabled=false,next_run_at=NULL,last_outcome='owner_not_admin' WHERE id=$1",
                    schedule_id,
                )
            elif bot_status != "active":
                await db.execute(
                    "UPDATE bot_schedules SET next_run_at=$2,last_outcome=$3 WHERE id=$1",
                    schedule_id,
                    next_run,
                    "bot_removed" if bot_status is None else "bot_paused",
                )
            else:
                _, run_id = await _queue(db, space_id, owner_id, schedule, "schedule")
                await db.execute(
                    """UPDATE bot_schedules SET next_run_at=$2,last_run_id=$3,last_run_at=$4,
                       last_outcome=$5,failed_attempts=0 WHERE id=$1""",
                    schedule_id,
                    next_run,
                    run_id,
                    now,
                    "started" if run_id else "waiting_for_reply",
                )
            await work.commit()
            return True


class InitiativeDispatcher:
    """Claims due personal planning passes and writes durable queued runs."""

    def __init__(self, pool: DatabasePool, policy: Policy = DEFAULT) -> None:
        self.pool = pool
        self.policy = policy

    async def recheck_before_inference(
        self, space_id: UUID, bot_id: UUID, user_id: UUID, *, brief: bool = False
    ) -> bool:
        """Recheck mutable initiative gates immediately before a worker calls a model."""
        if not self.policy.enabled("AllowInitiative"):
            return False
        async with TenantScope(
            self.pool.raw_pool, TenantContext(space_id, user_id)
        ).begin() as work:
            settings = await work.connection.fetchrow(
                "SELECT * FROM bot_initiative WHERE bot_id=$1 AND audience_user_id=$2",
                bot_id,
                user_id,
            )
            return bool(
                settings
                and await self._may_infer(
                    work.connection, settings, bot_id, user_id, brief, datetime.now(UTC)
                )
            )

    async def _may_infer(
        self,
        db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        settings: asyncpg.Record,
        bot_id: UUID,
        user_id: UUID,
        brief: bool,
        now: datetime,
    ) -> bool:
        bot = await db.fetchrow("SELECT status,initiative_allowed FROM bots WHERE id=$1", bot_id)
        role = await db.fetchval(
            "SELECT role FROM memberships WHERE space_id=sys.current_space() AND user_id=$1",
            user_id,
        )
        if (
            not bot
            or bot["status"] != "active"
            or not bot["initiative_allowed"]
            or role is None
            or settings["level"] == "off"
            or settings["paused_until"]
            and settings["paused_until"] > now
        ):
            return False
        quiet = json.loads(
            settings["quiet_hours"]
            if isinstance(settings["quiet_hours"], str)
            else json.dumps(settings["quiet_hours"])
        )
        if _quiet_end(quiet, now) is not None:
            return False
        kinds = json.loads(
            settings["kinds"]
            if isinstance(settings["kinds"], str)
            else json.dumps(settings["kinds"])
        )
        if brief and not kinds.get("morning_brief", True):
            return False
        budget = json.loads(
            settings["daily_budget"]
            if isinstance(settings["daily_budget"], str)
            else json.dumps(settings["daily_budget"])
        )
        if not budget:
            return True
        selected = ZoneInfo(str(quiet.get("time_zone", "UTC")))
        local = now.astimezone(selected)
        day_start = datetime.combine(local.date(), time.min, selected).astimezone(UTC)
        spend = await db.fetchrow(
            """SELECT coalesce(sum(u.cost),0) cost,coalesce(sum(u.input_tokens+u.output_tokens),0) tokens
               FROM usage_records u JOIN runs r ON r.id=u.run_id
               WHERE u.bot_id=$1 AND r.principal_user_id=$2 AND u.created_at>=$3""",
            bot_id,
            user_id,
            day_start,
        )
        if spend is None:
            return True
        cost = budget.get("cost")
        tokens = budget.get("tokens")
        return not (
            cost is not None
            and Decimal(spend["cost"]) >= Decimal(str(cost))
            or tokens is not None
            and int(spend["tokens"]) >= int(tokens)
        )

    async def run_due(self, *, limit: int = 50) -> int:
        if not self.policy.enabled("AllowInitiative"):
            return 0
        now = datetime.now(UTC)
        claim_until = now + timedelta(minutes=5)
        async with TenantScope(self.pool.raw_pool, TenantContext()).begin() as work:
            claims = await work.connection.fetch(
                "SELECT * FROM sys.claim_due_initiative($1,$2,$3)", now, claim_until, limit
            )
            await work.commit()
        completed = 0
        for claim in claims:
            if await self._dispatch(
                claim["space_id"],
                claim["bot_id"],
                claim["audience_user_id"],
                claim["brief_due"],
                now,
                claim_until,
            ):
                completed += 1
        return completed

    async def _dispatch(
        self,
        space_id: UUID,
        bot_id: UUID,
        user_id: UUID,
        brief_due: bool,
        now: datetime,
        claim_until: datetime,
    ) -> bool:
        async with TenantScope(
            self.pool.raw_pool, TenantContext(space_id, user_id)
        ).begin() as work:
            db = work.connection
            settings = await db.fetchrow(
                """SELECT * FROM bot_initiative WHERE bot_id=$1 AND audience_user_id=$2 FOR UPDATE""",
                bot_id,
                user_id,
            )
            bot = await db.fetchrow(
                "SELECT status,initiative_allowed FROM bots WHERE id=$1", bot_id
            )
            if (
                not settings
                or not bot
                or bot["status"] != "active"
                or not bot["initiative_allowed"]
                or settings["level"] == "off"
                or (settings["paused_until"] and settings["paused_until"] > now)
                or settings["next_check_at"] != claim_until
                and settings["next_brief_at"] != claim_until
            ):
                return False
            holds_check = settings["next_check_at"] == claim_until
            holds_brief = brief_due and settings["next_brief_at"] == claim_until
            quiet = json.loads(
                settings["quiet_hours"]
                if isinstance(settings["quiet_hours"], str)
                else json.dumps(settings["quiet_hours"])
            )
            next_check = (
                now + timedelta(minutes=int(self.policy.values["InitiativeCheckMinutes"]))
                if holds_check
                else settings["next_check_at"]
            )
            next_brief = (
                _next_brief(quiet.get("time_zone", "UTC"), settings["brief_time"], now)
                if holds_brief
                else settings["next_brief_at"]
            )
            quiet_until = _quiet_end(quiet, now)
            if quiet_until is not None and holds_check:
                next_check = max(next_check, quiet_until)
            if not await self._may_infer(db, settings, bot_id, user_id, holds_brief, now):
                await db.execute(
                    """UPDATE bot_initiative SET next_check_at=$3,next_brief_at=$4,
                       last_brief_at=CASE WHEN $5 THEN $6 ELSE last_brief_at END
                       WHERE bot_id=$1 AND audience_user_id=$2""",
                    bot_id,
                    user_id,
                    next_check,
                    next_brief,
                    holds_brief,
                    now,
                )
                await work.commit()
                return False
            newest = await db.fetchval(
                """SELECT max(m.created_at) FROM messages m JOIN threads t ON t.id=m.thread_id
                   WHERE t.bot_id=$1 AND t.audience_user_id=$2""",
                bot_id,
                user_id,
            )
            plan_at = await db.fetchval(
                "SELECT updated_at FROM bot_plans WHERE bot_id=$1 AND audience_user_id=$2",
                bot_id,
                user_id,
            )
            fingerprint = hashlib.sha256(str(newest or "").encode()).hexdigest().upper()
            changed = settings["fingerprint"] is not None and (
                settings["fingerprint"] != fingerprint or settings["plan_seen_at"] != plan_at
            )
            waited = settings["last_pass_at"] is None or now - settings[
                "last_pass_at"
            ] >= timedelta(minutes=int(self.policy.values["InitiativePassMinutes"]))
            active = await db.fetchval(
                """SELECT true FROM runs r JOIN threads t ON t.id=r.thread_id
                   WHERE t.bot_id=$1 AND t.audience_user_id=$2 AND t.origin='initiative'
                   AND r.status IN ('queued','running','waiting') LIMIT 1""",
                bot_id,
                user_id,
            )
            if not holds_brief and (not changed or not waited or active):
                await db.execute(
                    """UPDATE bot_initiative SET next_check_at=$3,next_brief_at=$4,
                       fingerprint=coalesce(fingerprint,$5),plan_seen_at=coalesce(plan_seen_at,$6)
                       WHERE bot_id=$1 AND audience_user_id=$2""",
                    bot_id,
                    user_id,
                    next_check,
                    next_brief,
                    fingerprint,
                    plan_at,
                )
                await work.commit()
                return False
            thread_id, message_id, run_id = uuid7(), uuid7(), uuid7()
            prompt = (
                "Prepare the scheduled morning brief."
                if brief_due
                else "Run the initiative planning pass."
            )
            await db.execute(
                """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,title,origin)
                   VALUES($1,$2,$3,$4,$3,$5,'initiative')""",
                thread_id,
                space_id,
                user_id,
                bot_id,
                "Morning brief" if brief_due else "Initiative planning pass",
            )
            await db.execute(
                """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts)
                   VALUES($1,$2,$3,$4,1,'user',$3,$5::jsonb)""",
                message_id,
                space_id,
                user_id,
                thread_id,
                json.dumps([{"type": "text", "text": prompt}]),
            )
            await db.execute(
                """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,trigger_message_id,
                   root_run_id,depth,status,tainted,attempt,last_event_seq)
                   VALUES($1,$2,$3,$4,$5,'initiative',$6,$1,0,'queued',false,0,1)""",
                run_id,
                space_id,
                thread_id,
                bot_id,
                user_id,
                message_id,
            )
            await db.execute(
                """INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
                   VALUES($1,$2,1,$2,$3,$4,'run.queued',$5::jsonb)""",
                space_id,
                run_id,
                thread_id,
                user_id,
                json.dumps(
                    {"status": "queued", "reason": None, "error": None, "attempt": 0, "usage": None}
                ),
            )
            await db.execute(
                """UPDATE bot_initiative SET next_check_at=$3,next_brief_at=$4,last_pass_at=$5,
                   fingerprint=$6,plan_seen_at=$7,last_brief_at=CASE WHEN $8 THEN $5 ELSE last_brief_at END
                   WHERE bot_id=$1 AND audience_user_id=$2""",
                bot_id,
                user_id,
                next_check,
                next_brief,
                now,
                fingerprint,
                plan_at,
                holds_brief,
            )
            await db.execute("SELECT pg_notify('drover_runs','')")
            await work.commit()
            return True
