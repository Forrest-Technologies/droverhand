from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.policy import DEFAULT, Policy
from drover.schedules.cron import CronProblem, next_occurrences
from drover.schedules.service import _next_brief, _queue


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
