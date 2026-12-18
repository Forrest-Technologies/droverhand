from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import cast
from uuid import UUID
from zoneinfo import ZoneInfo

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.memory.contracts import PlanEntryBody
from drover.policy import Policy
from drover.schedules.contracts import (
    BotInitiativeResponse,
    BotScheduleBody,
    BotScheduleResponse,
    DailyBudgetBody,
    FeedChoiceBody,
    InitiativeKindsBody,
    InitiativeSpendBody,
    QuietHoursBody,
    RoutineCallAuth,
    RoutineCallRefusal,
    RoutineDeliveryCursor,
    RoutineDeliveryPage,
    RoutineDeliveryResponse,
    RoutineEventFilter,
    ScheduleCheckBody,
    ScheduleCheckResponse,
    UpdateInitiativeRequest,
)
from drover.schedules.cron import CronProblem, next_occurrences, zone

EVERYONE = UUID(int=0)
type DbConnection = asyncpg.pool.PoolConnectionProxy[asyncpg.Record]


class ScheduleProblem(Exception):
    def __init__(self, title: str, status: int = 400) -> None:
        super().__init__(title)
        self.title = title
        self.status = status


@dataclass(frozen=True, slots=True)
class Access:
    space_id: UUID
    user_id: UUID
    role: str


def _json(raw: str | None, default: object) -> object:
    return json.loads(raw) if raw else default


def _schedule(
    row: asyncpg.Record, secret: str | None = None, cap: int | None = None
) -> BotScheduleResponse:
    last_refusal = cast(dict[str, object] | None, _json(row["last_refusal_text"], None))
    call_auth = cast(dict[str, object] | None, _json(row["call_auth_text"], None))
    event_filter = cast(dict[str, object] | None, _json(row["event_filter_text"], None))
    call_key = cast(str | None, row["call_key"])
    return BotScheduleResponse(
        id=row["id"],
        botId=row["bot_id"],
        ownerUserId=row["owner_user_id"],
        cron=row["cron"],
        timeZone=row["time_zone"],
        prompt=row["prompt"],
        threadMode=row["thread_mode"],
        enabled=row["enabled"],
        nextRunAt=row["next_run_at"],
        lastRunId=row["last_run_id"],
        lastRunAt=row["last_run_at"],
        lastOutcome=row["last_outcome"],
        lastThreadId=row["last_thread_id"],
        lastReason=row["last_reason"],
        trigger=row["trigger"],
        callPath=f"/api/calls/{call_key}" if call_key else None,
        callsDay=row["calls_day"],
        callsToday=row["calls_today"],
        callsRefusedToday=row["calls_refused_today"],
        callSecret=secret,
        callAuth=RoutineCallAuth.model_validate(call_auth) if call_auth else None,
        eventFilter=RoutineEventFilter.model_validate(event_filter) if event_filter else None,
        maxCallsPerDay=row["max_calls_per_day"],
        callsADayCap=cap,
        callsStartedToday=row["calls_started_today"],
        callsFilteredToday=row["calls_filtered_today"],
        callsRepeatedToday=row["calls_repeated_today"],
        lastRefusal=(RoutineCallRefusal.model_validate(last_refusal) if last_refusal else None),
    )


_SCHEDULE_SELECT = """
SELECT s.*,s.call_auth::text call_auth_text,s.event_filter::text event_filter_text,
       s.last_refusal::text last_refusal_text,r.thread_id last_thread_id,r.status_reason last_reason,
       (p.settings->>'max_call_deliveries_per_routine_per_day')::int space_call_cap
FROM bot_schedules s JOIN spaces p ON p.id=s.space_id LEFT JOIN runs r ON r.id=s.last_run_id
"""


def _clean_text(value: str | None) -> str:
    return " ".join((value or "").split())


def _validate_body(
    body: BotScheduleBody, policy: Policy, now: datetime
) -> tuple[str, list[datetime]]:
    trigger = (body.trigger or "time").strip().lower()
    if trigger not in {"time", "call"}:
        raise ScheduleProblem("Choose whether the routine starts on time or by a call.")
    if not (prompt := (body.prompt or "").strip()) or len(prompt) > 8_000:
        raise ScheduleProblem("Write instructions of up to 8000 characters.")
    if body.threadMode not in {"new_thread", "same_thread", "only_when_needed", "daily_review"}:
        raise ScheduleProblem("Choose how the routine uses a conversation.")
    if trigger == "call":
        if not policy.enabled("AllowCallRoutines"):
            raise ScheduleProblem("Routines started by a call are turned off on this server.")
        if body.callAuth and any(
            value is not None
            for key, value in body.callAuth.model_dump().items()
            if key != "secret"
        ):
            raise ScheduleProblem("Signed call routines require a configured signing-key vault.")
        if body.maxCallsPerDay is not None and body.maxCallsPerDay < 1:
            raise ScheduleProblem("Choose a positive daily call limit.")
        return trigger, []
    cron, time_zone = (body.cron or "").strip(), (body.timeZone or "").strip()
    if len(cron) > 100:
        raise ScheduleProblem("Write the time in up to 100 characters.")
    try:
        occurrences = next_occurrences(cron, time_zone, now)
    except CronProblem as error:
        raise ScheduleProblem(str(error)) from error
    return trigger, occurrences


class Schedules:
    def __init__(self, pool: DatabasePool, policy: Policy) -> None:
        self.pool = pool
        self.policy = policy

    def _scope(self, access: Access) -> TenantScope:
        return TenantScope(self.pool.raw_pool, TenantContext(access.space_id, access.user_id))

    async def _bot(self, db: DbConnection, bot_id: UUID) -> bool:
        return bool(
            await db.fetchval("SELECT true FROM bots WHERE id=$1 AND status<>'removed'", bot_id)
        )

    async def list_bot(self, access: Access, bot_id: UUID) -> list[BotScheduleResponse] | None:
        async with self._scope(access).begin() as work:
            if not await self._bot(work.connection, bot_id):
                return None
            rows = await work.connection.fetch(
                _SCHEDULE_SELECT + " WHERE s.bot_id=$1 ORDER BY s.id", bot_id
            )
        return [_schedule(row, cap=self._daily_cap(row)) for row in rows]

    async def list_space(self, access: Access, *, mine: bool = False) -> list[BotScheduleResponse]:
        async with self._scope(access).begin() as work:
            clause = " AND s.owner_user_id=$1" if mine else ""
            rows = await work.connection.fetch(
                _SCHEDULE_SELECT
                + f" JOIN bots b ON b.id=s.bot_id WHERE b.status<>'removed'{clause} "
                "ORDER BY s.next_run_at NULLS LAST,s.id",
                *([access.user_id] if mine else []),
            )
        return [_schedule(row, cap=self._daily_cap(row)) for row in rows]

    async def check(self, body: ScheduleCheckBody) -> ScheduleCheckResponse:
        cron = body.cron or ""
        time_zone = body.timeZone or ""
        try:
            found = next_occurrences(cron, time_zone, datetime.now(UTC))
            minimum = int(self.policy.values["MinScheduleIntervalMinutes"])
            if len(found) > 1 and found[1] - found[0] < timedelta(minutes=minimum):
                return ScheduleCheckResponse(
                    problem=f"Leave at least {minimum} minutes between runs.", next=[]
                )
            return ScheduleCheckResponse(problem=None, next=found)
        except CronProblem as error:
            return ScheduleCheckResponse(problem=str(error), next=[])

    def _daily_cap(self, row: asyncpg.Record) -> int | None:
        own = cast(int | None, row["max_calls_per_day"])
        deployment = int(self.policy.values["MaxCallDeliveriesPerRoutinePerDay"])
        space = cast(int | None, row.get("space_call_cap"))
        return min(value for value in (own, space, deployment) if value is not None)

    async def set_space_call_limit(self, access: Access, limit: int | None) -> bool:
        if limit is not None and limit < 1:
            raise ScheduleProblem("Set a positive number of calls a day or use the server's limit.")
        async with self._scope(access).begin() as work:
            changed = await work.connection.fetchval(
                """UPDATE spaces SET settings=jsonb_set(settings,'{max_call_deliveries_per_routine_per_day}',
                   $2::jsonb,true) WHERE id=$1 RETURNING true""",
                access.space_id,
                json.dumps(limit),
            )
            await work.commit()
        return bool(changed)

    async def create(
        self, access: Access, bot_id: UUID, body: BotScheduleBody
    ) -> BotScheduleResponse | None:
        now = datetime.now(UTC)
        trigger, occurrences = _validate_body(body, self.policy, now)
        secret = secrets.token_urlsafe(32) if trigger == "call" else None
        call_key = secrets.token_urlsafe(18) if trigger == "call" else None
        schedule_id = uuid7()
        async with self._scope(access).begin() as work:
            db = work.connection
            if not await self._bot(db, bot_id):
                return None
            await db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1,0))", str(access.space_id)
            )
            counts = await db.fetchrow(
                "SELECT count(*) space_count,count(*) FILTER (WHERE bot_id=$1) bot_count FROM bot_schedules",
                bot_id,
            )
            if counts is None:
                raise RuntimeError("Schedule counts were not returned.")
            space_count, bot_count = counts["space_count"], counts["bot_count"]
            if space_count >= int(self.policy.values["MaxSchedulesPerSpace"]):
                raise ScheduleProblem("This space has reached its schedule limit.")
            if bot_count >= int(self.policy.values["MaxSchedulesPerBot"]):
                raise ScheduleProblem("This bot has reached its schedule limit.")
            await db.execute(
                """INSERT INTO bot_schedules(id,space_id,bot_id,owner_user_id,cron,time_zone,prompt,
                   thread_mode,enabled,next_run_at,trigger,call_key,call_secret_hash,event_filter,max_calls_per_day)
                   VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14::jsonb,$15)""",
                schedule_id,
                access.space_id,
                bot_id,
                access.user_id,
                (body.cron or "").strip() if trigger == "time" else "",
                (body.timeZone or "").strip() if trigger == "time" else "",
                (body.prompt or "").strip(),
                body.threadMode,
                body.enabled,
                occurrences[0] if body.enabled and occurrences else None,
                trigger,
                call_key,
                hashlib.sha256(secret.encode()).digest() if secret else None,
                json.dumps(body.eventFilter.model_dump()) if body.eventFilter else None,
                body.maxCallsPerDay,
            )
            row = await db.fetchrow(_SCHEDULE_SELECT + " WHERE s.id=$1", schedule_id)
            await work.commit()
        if row is None:
            raise RuntimeError("The inserted schedule could not be read.")
        return _schedule(row, secret, self._daily_cap(row))

    async def update(
        self, access: Access, bot_id: UUID, schedule_id: UUID, body: BotScheduleBody
    ) -> BotScheduleResponse | None:
        now = datetime.now(UTC)
        trigger, occurrences = _validate_body(body, self.policy, now)
        async with self._scope(access).begin() as work:
            db = work.connection
            row = await db.fetchrow(
                "SELECT * FROM bot_schedules WHERE id=$1 AND bot_id=$2 FOR UPDATE",
                schedule_id,
                bot_id,
            )
            if not row:
                return None
            owner = row["owner_user_id"] == access.user_id
            if not owner and (
                body.enabled
                or any(
                    (
                        body.prompt != row["prompt"],
                        body.threadMode != row["thread_mode"],
                        trigger != row["trigger"],
                    )
                )
            ):
                raise ScheduleProblem(
                    "Only the person who made this schedule can change what it sends or when, or turn it back on, because it runs as them. You can turn it off or remove it.",
                    403,
                )
            if trigger != row["trigger"]:
                raise ScheduleProblem(
                    "Remove this routine and add it again to change how it starts."
                )
            maximum = None if body.clearMaxCallsPerDay else body.maxCallsPerDay
            await db.execute(
                """UPDATE bot_schedules SET cron=$2,time_zone=$3,prompt=$4,thread_mode=$5,enabled=$6,
                   next_run_at=$7,event_filter=$8::jsonb,max_calls_per_day=$9 WHERE id=$1""",
                schedule_id,
                (body.cron or "").strip() if trigger == "time" else "",
                (body.timeZone or "").strip() if trigger == "time" else "",
                (body.prompt or "").strip(),
                body.threadMode,
                body.enabled,
                occurrences[0] if body.enabled and occurrences else None,
                json.dumps(body.eventFilter.model_dump()) if body.eventFilter else None,
                maximum,
            )
            changed = await db.fetchrow(_SCHEDULE_SELECT + " WHERE s.id=$1", schedule_id)
            await work.commit()
        if changed is None:
            raise RuntimeError("The updated schedule could not be read.")
        return _schedule(changed, cap=self._daily_cap(changed))

    async def delete(self, access: Access, bot_id: UUID, schedule_id: UUID) -> bool:
        async with self._scope(access).begin() as work:
            result = await work.connection.execute(
                "DELETE FROM bot_schedules WHERE id=$1 AND bot_id=$2", schedule_id, bot_id
            )
            await work.commit()
        return result == "DELETE 1"

    async def turn_off(self, access: Access, schedule_id: UUID) -> BotScheduleResponse | None:
        async with self._scope(access).begin() as work:
            row = await work.connection.fetchrow(
                "UPDATE bot_schedules SET enabled=false,next_run_at=NULL WHERE id=$1 AND owner_user_id=$2 RETURNING id",
                schedule_id,
                access.user_id,
            )
            if not row:
                return None
            found = await work.connection.fetchrow(_SCHEDULE_SELECT + " WHERE s.id=$1", schedule_id)
            await work.commit()
        if found is None:
            raise RuntimeError("The disabled schedule could not be read.")
        return _schedule(found, cap=self._daily_cap(found))

    async def accepting(
        self, access: Access, bot_id: UUID, schedule_id: UUID, accepting: bool
    ) -> BotScheduleResponse | None:
        async with self._scope(access).begin() as work:
            row = await work.connection.fetchrow(
                """UPDATE bot_schedules SET accepting_calls=$4 WHERE id=$1 AND bot_id=$2
                   AND trigger='call' AND owner_user_id=$3 RETURNING id""",
                schedule_id,
                bot_id,
                access.user_id,
                accepting,
            )
            if not row:
                return None
            found = await work.connection.fetchrow(_SCHEDULE_SELECT + " WHERE s.id=$1", schedule_id)
            await work.commit()
        if found is None:
            raise RuntimeError("The call routine could not be read.")
        return _schedule(found, cap=self._daily_cap(found))

    async def replace_secret(
        self, access: Access, bot_id: UUID, schedule_id: UUID
    ) -> BotScheduleResponse | None:
        secret = secrets.token_urlsafe(32)
        async with self._scope(access).begin() as work:
            row = await work.connection.fetchrow(
                """UPDATE bot_schedules SET call_secret_hash=$4 WHERE id=$1 AND bot_id=$2
                   AND trigger='call' AND owner_user_id=$3 AND call_secret_hash IS NOT NULL RETURNING id""",
                schedule_id,
                bot_id,
                access.user_id,
                hashlib.sha256(secret.encode()).digest(),
            )
            if not row:
                return None
            found = await work.connection.fetchrow(_SCHEDULE_SELECT + " WHERE s.id=$1", schedule_id)
            await work.commit()
        if found is None:
            raise RuntimeError("The call routine could not be read.")
        return _schedule(found, secret, self._daily_cap(found))

    async def deliveries(
        self, access: Access, schedule_id: UUID, before: datetime | None, before_id: UUID | None
    ) -> RoutineDeliveryPage | None:
        if (before is None) != (before_id is None):
            raise ScheduleProblem("Use both delivery cursor values together.")
        async with self._scope(access).begin() as work:
            if not await work.connection.fetchval(
                "SELECT true FROM bot_schedules WHERE id=$1", schedule_id
            ):
                return None
            rows = await work.connection.fetch(
                """SELECT * FROM routine_deliveries WHERE schedule_id=$1
                   AND ($2::timestamptz IS NULL OR (received_at,id)<($2,$3))
                   ORDER BY received_at DESC,id DESC LIMIT 31""",
                schedule_id,
                before,
                before_id,
            )
        shown = rows[:30]
        deliveries = [
            RoutineDeliveryResponse(
                id=r["id"],
                receivedAt=r["received_at"],
                eventKind=r["event_kind"],
                deliveryId=r["delivery_id"],
                outcome=r["outcome"],
                reason=r["reason"],
                bodyBytes=r["body_bytes"],
                runId=r["run_id"],
                repeatCount=r["repeat_count"],
                lastRepeatedAt=r["last_repeated_at"],
            )
            for r in shown
        ]
        cursor: RoutineDeliveryCursor | None = None
        if len(rows) > 30 and shown:
            cursor = RoutineDeliveryCursor(receivedAt=shown[-1]["received_at"], id=shown[-1]["id"])
        return RoutineDeliveryPage(
            deliveries=deliveries,
            retentionDays=int(self.policy.values["RoutineDeliveryLogDays"]),
            next=cursor,
        )

    async def run_once(
        self, access: Access, bot_id: UUID, schedule_id: UUID
    ) -> tuple[UUID, UUID | None] | None:
        async with self._scope(access).begin() as work:
            schedule = await work.connection.fetchrow(
                "SELECT * FROM bot_schedules WHERE id=$1 AND bot_id=$2", schedule_id, bot_id
            )
            if not schedule:
                return None
            thread, run = await _queue(
                work.connection, access.space_id, access.user_id, schedule, "schedule"
            )
            await work.commit()
        return thread, run

    async def receive_call(self, call_key: str, supplied_secret: str | None, body: bytes) -> bool:
        if not 0 < len(call_key) <= 64 or len(body) > int(self.policy.values["MaxCallBodyBytes"]):
            return False
        async with TenantScope(self.pool.raw_pool, TenantContext()).begin() as work:
            found = await work.connection.fetchrow(
                "SELECT * FROM sys.find_call_routine($1)", call_key
            )
            await work.commit()
        if not found:
            return False
        space_id, schedule_id, owner = (
            found["space_id"],
            found["schedule_id"],
            found["owner_user_id"],
        )
        access = Access(space_id, owner, "owner")
        async with self._scope(access).begin() as work:
            db = work.connection
            schedule = await db.fetchrow(
                """SELECT s.*,(p.settings->>'max_call_deliveries_per_routine_per_day')::int space_call_cap
                   FROM bot_schedules s JOIN spaces p ON p.id=s.space_id WHERE s.id=$1 FOR UPDATE OF s""",
                schedule_id,
            )
            if not schedule or not schedule["enabled"] or not schedule["accepting_calls"]:
                return False
            expected = schedule["call_secret_hash"]
            actual = hashlib.sha256((supplied_secret or "").encode()).digest()
            if expected is None or not hmac.compare_digest(expected, actual):
                await self._refusal(
                    db, schedule, len(body), "refused", "The call secret was not accepted."
                )
                await work.commit()
                return False
            today, now = datetime.now(UTC).date(), datetime.now(UTC)
            calls_today = schedule["calls_today"] if schedule["calls_day"] == today else 0
            hour_count = (
                schedule["calls_this_hour"]
                if schedule["call_hour_started_at"]
                and now - schedule["call_hour_started_at"] < timedelta(hours=1)
                else 0
            )
            cap = self._daily_cap(schedule)
            if hour_count >= int(self.policy.values["MaxCallsPerRoutinePerHour"]):
                await self._refusal(
                    db, schedule, len(body), "rate_limited", "Too many calls arrived this hour."
                )
                accepted = False
            elif cap is not None and calls_today >= cap:
                await self._refusal(
                    db, schedule, len(body), "capped", "The daily call limit was reached."
                )
                accepted = False
            else:
                thread, run = await _queue(
                    db, space_id, owner, schedule, "schedule", call_body=body
                )
                del thread
                await db.execute(
                    """UPDATE bot_schedules SET calls_day=$2,calls_today=$3,calls_started_today=$4,
                       call_hour_started_at=CASE WHEN call_hour_started_at IS NULL OR $5-call_hour_started_at>=interval '1 hour' THEN $5 ELSE call_hour_started_at END,
                       calls_this_hour=$6,last_run_id=$7,last_run_at=$5,last_outcome=$8 WHERE id=$1""",
                    schedule_id,
                    today,
                    calls_today + 1,
                    (schedule["calls_started_today"] if schedule["calls_day"] == today else 0) + 1,
                    now,
                    hour_count + 1,
                    run,
                    "started" if run else "waiting_for_reply",
                )
                await db.execute(
                    """INSERT INTO routine_deliveries(id,space_id,schedule_id,delivery_id,outcome,body_bytes,run_id)
                       VALUES($1,$2,$3,$4,'started',$5,$6)""",
                    uuid7(),
                    space_id,
                    schedule_id,
                    str(uuid7()),
                    len(body),
                    run,
                )
                accepted = True
            await work.commit()
        return accepted

    async def _refusal(
        self, db: DbConnection, schedule: asyncpg.Record, size: int, outcome: str, reason: str
    ) -> None:
        now, today = datetime.now(UTC), datetime.now(UTC).date()
        refused = schedule["calls_refused_today"] if schedule["calls_day"] == today else 0
        await db.execute(
            """UPDATE bot_schedules SET calls_day=$2,calls_refused_today=$3,last_refusal=$4::jsonb WHERE id=$1""",
            schedule["id"],
            today,
            refused + 1,
            json.dumps({"at": now.isoformat(), "reason": reason}),
        )
        await db.execute(
            """INSERT INTO routine_deliveries(id,space_id,schedule_id,delivery_id,outcome,body_bytes,reason)
               VALUES($1,$2,$3,$4,$5,$6,$7)""",
            uuid7(),
            schedule["space_id"],
            schedule["id"],
            str(uuid7()),
            outcome,
            size,
            reason,
        )


async def _queue(
    db: DbConnection,
    space_id: UUID,
    user_id: UUID,
    schedule: asyncpg.Record,
    trigger: str,
    *,
    call_body: bytes | None = None,
) -> tuple[UUID, UUID | None]:
    mode = schedule["thread_mode"]
    origin = (
        "daily_review"
        if mode == "daily_review"
        else "routine_check"
        if mode == "only_when_needed"
        else "schedule"
    )
    quiet = mode in {"only_when_needed", "daily_review"}
    thread = None
    if mode == "same_thread":
        thread = await db.fetchrow(
            """SELECT * FROM threads WHERE bot_id=$1 AND owner_user_id=$2 AND is_main FOR UPDATE""",
            schedule["bot_id"],
            user_id,
        )
    thread_id = thread["id"] if thread else uuid7()
    if thread is None:
        title = "Daily review" if mode == "daily_review" else schedule["prompt"].strip()[:80]
        await db.execute(
            """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,title,origin,
               archived_at,is_main) VALUES($1,$2,$3,$4,$3,$5,$6,$7,$8)""",
            thread_id,
            space_id,
            user_id,
            schedule["bot_id"],
            title,
            origin,
            datetime.now(UTC) if quiet else None,
            mode == "same_thread",
        )
    active = await db.fetchval(
        "SELECT true FROM runs WHERE thread_id=$1 AND status IN ('queued','running','waiting') LIMIT 1",
        thread_id,
    )
    if active and await db.fetchval(
        "SELECT true FROM messages WHERE thread_id=$1 AND schedule_id=$2 AND position IS NULL LIMIT 1",
        thread_id,
        schedule["id"],
    ):
        return thread_id, None
    message_id, run_id = uuid7(), uuid7()
    parts: list[dict[str, str]] = [{"type": "text", "text": schedule["prompt"]}]
    if call_body is not None:
        parts.append({"type": "call_body", "text": call_body.decode("utf-8", "replace")})
    position = (
        None
        if active
        else await db.fetchval(
            "SELECT coalesce(max(position),0)+1 FROM messages WHERE thread_id=$1", thread_id
        )
    )
    await db.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts,schedule_id)
           VALUES($1,$2,$3,$4,$5,'user',$3,$6::jsonb,$7)""",
        message_id,
        space_id,
        user_id,
        thread_id,
        position,
        json.dumps(parts),
        schedule["id"],
    )
    await db.execute("UPDATE threads SET last_activity_at=now() WHERE id=$1", thread_id)
    if active:
        return thread_id, None
    await db.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,trigger_message_id,
           root_run_id,depth,status,tainted,attempt,last_event_seq,requires_call_approval)
           VALUES($1,$2,$3,$4,$5,$6,$7,$1,0,'queued',$8,0,1,$8)""",
        run_id,
        space_id,
        thread_id,
        schedule["bot_id"],
        user_id,
        trigger,
        message_id,
        call_body is not None,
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
    await db.execute("SELECT pg_notify('drover_runs','')")
    return thread_id, run_id


class Initiative:
    def __init__(self, pool: DatabasePool, policy: Policy) -> None:
        self.pool, self.policy = pool, policy

    def _scope(self, access: Access) -> TenantScope:
        return TenantScope(self.pool.raw_pool, TenantContext(access.space_id, access.user_id))

    async def get(
        self, access: Access, bot_id: UUID, requested_zone: str
    ) -> BotInitiativeResponse | None:
        async with self._scope(access).begin() as work:
            db = work.connection
            bot = await db.fetchrow(
                "SELECT initiative_allowed FROM bots WHERE id=$1 AND status<>'removed'", bot_id
            )
            if not bot:
                return None
            row = await db.fetchrow(
                """SELECT *,sources::text sources_text,quiet_hours::text quiet_text,daily_budget::text budget_text,
                   muted_topics::text muted_text,kinds::text kinds_text,change_feeds::text feeds_text
                   FROM bot_initiative WHERE bot_id=$1 AND audience_user_id=$2""",
                bot_id,
                access.user_id,
            )
            plan = await db.fetchval(
                "SELECT content::text FROM bot_plans WHERE bot_id=$1 AND audience_user_id=$2",
                bot_id,
                access.user_id,
            )
        return self._response(bool(bot["initiative_allowed"]), row, requested_zone, plan)

    def _response(
        self, allowed: bool, row: asyncpg.Record | None, requested_zone: str, plan_raw: str | None
    ) -> BotInitiativeResponse:
        selected_zone = requested_zone if requested_zone else "UTC"
        try:
            selected_zone = zone(selected_zone).key
        except CronProblem:
            selected_zone = "UTC"
        quiet = {"start": "21:00", "end": "07:00", "timeZone": selected_zone}
        level, sources, budget, muted = "draft", ["conversations", "notes", "tool_reads"], {}, []
        kinds, feeds = {"morningBrief": True, "headsUp": True, "readyDraft": True}, []
        if row:
            level = row["level"]
            sources = cast(list[str], _json(row["sources_text"], []))
            raw_quiet = cast(dict[str, str], _json(row["quiet_text"], quiet))
            quiet = {
                "start": raw_quiet.get("start", "21:00")[:5],
                "end": raw_quiet.get("end", "07:00")[:5],
                "timeZone": raw_quiet.get("time_zone", selected_zone),
            }
            budget = cast(dict[str, object], _json(row["budget_text"], {}))
            muted = cast(list[str], _json(row["muted_text"], []))
            stored_kinds = cast(dict[str, bool], _json(row["kinds_text"], {}))
            kinds = {
                "morningBrief": stored_kinds.get("morning_brief", True),
                "headsUp": stored_kinds.get("heads_up", True),
                "readyDraft": stored_kinds.get("ready_draft", True),
            }
            feeds = cast(list[str], _json(row["feeds_text"], []))
        plan: list[PlanEntryBody] = []
        content = cast(dict[str, list[dict[str, object]]], _json(plan_raw, {}))
        for list_name, entries in content.items():
            for entry in entries:
                plan.append(PlanEntryBody.model_validate({**entry, "list": list_name}))
        return BotInitiativeResponse(
            botAllowed=allowed,
            deploymentAllowed=self.policy.enabled("AllowInitiative"),
            level=level,
            sources=sources,
            quietHours=QuietHoursBody.model_validate(quiet),
            briefTime=str(row["brief_time"])[:5] if row else "08:00",
            dailyBudget=DailyBudgetBody.model_validate(budget),
            budgetSpent=False,
            spend=InitiativeSpendBody(
                cost=Decimal(0),
                currency="USD",
                inputTokens=0,
                outputTokens=0,
                hasUnpricedCalls=False,
            ),
            actAfterUntrusted=row["act_after_untrusted"] if row else "ask",
            mutedTopics=muted,
            kinds=InitiativeKindsBody.model_validate(kinds),
            dreamApply=row["dream_apply"] if row else "review",
            plan=plan,
            nextCheckAt=row["next_check_at"] if row else None,
            nextBriefAt=row["next_brief_at"] if row else None,
            pausedUntil=row["paused_until"] if row else None,
            lastPassAt=row["last_pass_at"] if row else None,
            changeFeeds=[
                FeedChoiceBody(toolId=UUID(value), name="", connection="", selected=True)
                for value in feeds
            ],
            lastBriefAt=row["last_brief_at"] if row else None,
            lastBriefSent=row["last_brief_sent"] if row else None,
        )

    async def set(
        self, access: Access, bot_id: UUID, body: UpdateInitiativeRequest
    ) -> BotInitiativeResponse | None:
        level = body.level or ""
        sources = list(dict.fromkeys(value for value in (body.sources or []) if value))
        if (
            level not in {"off", "suggest", "draft", "act"}
            or body.actAfterUntrusted not in {"ask", "allow"}
            or body.dreamApply not in {"review", "auto"}
        ):
            raise ScheduleProblem("Choose valid initiative settings.")
        if not sources:
            raise ScheduleProblem("Choose at least one thing the planning pass may read.")
        if any(
            value not in {"conversations", "notes", "tool_reads", "change_feeds"}
            for value in sources
        ):
            raise ScheduleProblem("Choose valid initiative settings.")
        quiet = body.quietHours
        if (
            quiet is None
            or body.briefTime is None
            or body.dailyBudget is None
            or body.kinds is None
        ):
            raise ScheduleProblem("Choose valid initiative settings.")
        try:
            zone(quiet.timeZone)
            time.fromisoformat(quiet.start)
            time.fromisoformat(quiet.end)
            brief = time.fromisoformat(body.briefTime)
        except (CronProblem, ValueError) as error:
            raise ScheduleProblem("Choose a known time zone for quiet hours.") from error
        if body.dailyBudget.cost is not None and body.dailyBudget.tokens is not None:
            raise ScheduleProblem("Choose a daily budget in cost or tokens, not both.")
        if (body.dailyBudget.cost is not None and body.dailyBudget.cost <= 0) or (
            body.dailyBudget.tokens is not None and body.dailyBudget.tokens <= 0
        ):
            raise ScheduleProblem("Write a positive daily budget, or choose no limit.")
        muted = list(
            dict.fromkeys(
                text for value in (body.mutedTopics or []) if (text := _clean_text(value))
            )
        )
        now = datetime.now(UTC)
        next_check = (
            None
            if level == "off"
            else now + timedelta(minutes=int(self.policy.values["InitiativeCheckMinutes"]))
        )
        next_brief = None if level == "off" else _next_brief(quiet.timeZone, brief, now)
        async with self._scope(access).begin() as work:
            db = work.connection
            if not await db.fetchval(
                "SELECT true FROM bots WHERE id=$1 AND status<>'removed'", bot_id
            ):
                return None
            await db.execute(
                """INSERT INTO bot_initiative(space_id,bot_id,audience_user_id,level,sources,quiet_hours,
                   brief_time,daily_budget,next_check_at,next_brief_at,act_after_untrusted,muted_topics,kinds,dream_apply,change_feeds)
                   VALUES($1,$2,$3,$4,$5::jsonb,$6::jsonb,$7,$8::jsonb,$9,$10,$11,$12::jsonb,$13::jsonb,$14,$15::jsonb)
                   ON CONFLICT(space_id,bot_id,audience_user_id) DO UPDATE SET level=excluded.level,
                   sources=excluded.sources,quiet_hours=excluded.quiet_hours,brief_time=excluded.brief_time,
                   daily_budget=excluded.daily_budget,next_check_at=excluded.next_check_at,next_brief_at=excluded.next_brief_at,
                   act_after_untrusted=excluded.act_after_untrusted,muted_topics=excluded.muted_topics,kinds=excluded.kinds,
                   dream_apply=excluded.dream_apply,change_feeds=excluded.change_feeds,updated_at=now()""",
                access.space_id,
                bot_id,
                access.user_id,
                level,
                json.dumps(sources),
                json.dumps({"start": quiet.start, "end": quiet.end, "time_zone": quiet.timeZone}),
                brief,
                json.dumps(body.dailyBudget.model_dump()),
                next_check,
                next_brief,
                body.actAfterUntrusted,
                json.dumps(muted),
                json.dumps(
                    {
                        "morning_brief": body.kinds.morningBrief,
                        "heads_up": body.kinds.headsUp,
                        "ready_draft": body.kinds.readyDraft,
                    }
                ),
                body.dreamApply,
                json.dumps([str(value) for value in body.changeFeeds or []]),
            )
            await work.commit()
        return await self.get(access, bot_id, quiet.timeZone)

    async def pause(
        self, access: Access, bot_id: UUID, paused: bool, time_zone: str | None
    ) -> BotInitiativeResponse | None:
        existing = await self.get(access, bot_id, time_zone or "UTC")
        if existing is None:
            return None
        selected = existing.quietHours.timeZone
        try:
            selected_zone = zone(selected)
        except CronProblem as error:
            raise ScheduleProblem("Choose a known time zone for quiet hours.") from error
        now = datetime.now(UTC)
        local = now.astimezone(selected_zone)
        paused_until = (
            datetime.combine(local.date() + timedelta(days=1), time.min, selected_zone).astimezone(
                UTC
            )
            if paused
            else None
        )
        async with self._scope(access).begin() as work:
            await work.connection.execute(
                """INSERT INTO bot_initiative(space_id,bot_id,audience_user_id,paused_until)
                   VALUES($1,$2,$3,$4) ON CONFLICT(space_id,bot_id,audience_user_id)
                   DO UPDATE SET paused_until=excluded.paused_until,updated_at=now()""",
                access.space_id,
                bot_id,
                access.user_id,
                paused_until,
            )
            await work.commit()
        return await self.get(access, bot_id, selected)


def _next_brief(time_zone: str, brief: time, after: datetime) -> datetime:
    selected = ZoneInfo(time_zone)
    day = after.astimezone(selected).date()
    while True:
        candidate = datetime.combine(day, brief, selected).astimezone(UTC)
        if candidate > after and day.weekday() < 5:
            return candidate
        day += timedelta(days=1)
