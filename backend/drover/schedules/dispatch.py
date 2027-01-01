from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, cast
from uuid import UUID
from zoneinfo import ZoneInfo

import asyncpg

from drover.awareness import checks, events, sources
from drover.awareness.items import plan_sql
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.ids import uuid7
from drover.mcp.client import McpClient, McpEndpoint, McpError, McpFailure
from drover.mcp.execution import GovernedMcp, McpAuthorizationError, McpRunContext, _sensitivity
from drover.mcp.service import KeptToolTokens
from drover.mcp.source import tool_sessions
from drover.memory import dreams
from drover.policy import DEFAULT, Policy
from drover.push.jobs import PushQueue, Wake
from drover.schedules import budget, lead, outreach
from drover.schedules import initiative as words
from drover.schedules.cron import CronProblem, UnknownTimeZone, next_occurrences
from drover.schedules.service import Schedules, _queue
from drover.skills import reviews as skill_reviews
from drover.threads.handoff import dotnet_json, dotnet_json_string
from drover.vault import Vault
from drover.worker.ledger import Claim

_LOG = logging.getLogger(__name__)


class ScheduleDispatcher:
    """Claims globally, then executes each schedule only inside its tenant scope."""

    CLAIM_FOR = timedelta(minutes=5)
    LOOK_AGAIN = timedelta(hours=1)
    MAX_ATTEMPTS = 3
    # One pass stops claiming after this many claims, or once it has run this long. The loop
    # starts the next pass 30 s after this one ends, and it takes up the rest.
    MAX_BATCHES = 10
    PASS_SECONDS = 20.0

    def __init__(self, pool: DatabasePool, policy: Policy = DEFAULT) -> None:
        self.pool = pool
        self.policy = policy

    async def run_due(self, *, limit: int = 50) -> int:
        """Send what is due, a claim of ``limit`` at a time while a claim comes back full.

        A claim takes the longest due first, over all spaces together, so a schedule waits only
        for those that were due before it, however many of them one space holds.
        """
        clock = asyncio.get_running_loop()
        ends = clock.time() + self.PASS_SECONDS
        completed = 0
        for _ in range(self.MAX_BATCHES):
            claimed, sent = await self._run_claim(limit)
            completed += sent
            if claimed < limit or clock.time() >= ends:
                break
        return completed

    async def _run_claim(self, limit: int) -> tuple[int, int]:
        """One claim and its schedules: how many were claimed, and how many sent."""
        now = datetime.now(UTC)
        claim_until = now + self.CLAIM_FOR
        async with TenantScope(self.pool.raw_pool, TenantContext()).begin() as work:
            claims = await work.connection.fetch(
                "SELECT * FROM sys.claim_due_schedules($1,$2,$3)", now, claim_until, limit
            )
            await work.commit()
        completed = 0
        for claim in claims:
            space, schedule, owner = claim["space_id"], claim["schedule_id"], claim["owner_user_id"]
            try:
                completed += await self._dispatch(space, schedule, owner, now, claim_until)
            except Exception as failure:  # noqa: BLE001 - one schedule never ends the pass.
                # Only the type: the text of a failure can hold the prompt.
                _LOG.warning("Schedule %s was not sent (%s)", schedule, type(failure).__name__)
                try:
                    await self._record_failure(space, schedule, owner, now, claim_until)
                except Exception as unrecorded:  # noqa: BLE001 - nor does recording that.
                    # The claim still runs out, and the schedule is then due again.
                    _LOG.warning(
                        "That schedule %s failed was not recorded (%s)",
                        schedule,
                        type(unrecorded).__name__,
                    )
        return len(claims), completed

    async def _record_failure(
        self,
        space_id: UUID,
        schedule_id: UUID,
        owner_id: UUID,
        now: datetime,
        claim_until: datetime,
    ) -> None:
        """Count a failed try. It is tried again when its claim runs out; the last try of a due
        time moves on to the next one."""
        async with TenantScope(
            self.pool.raw_pool, TenantContext(space_id, owner_id)
        ).begin() as work:
            schedule = await work.connection.fetchrow(
                """SELECT cron,time_zone,failed_attempts FROM bot_schedules
                    WHERE id=$1 AND next_run_at=$2 FOR UPDATE""",
                schedule_id,
                claim_until,
            )
            if schedule is None:
                return
            attempts, next_run = schedule["failed_attempts"] + 1, claim_until
            if attempts >= self.MAX_ATTEMPTS:
                attempts = 0
                [next_run] = next_occurrences(schedule["cron"], schedule["time_zone"], now, count=1)
            await work.connection.execute(
                """UPDATE bot_schedules SET last_outcome='send_failed',last_run_at=$2,
                   last_run_id=NULL,failed_attempts=$3,next_run_at=$4 WHERE id=$1""",
                schedule_id,
                now,
                attempts,
                next_run,
            )
            await work.commit()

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
            except UnknownTimeZone:
                # This host may learn the name; the schedule stays on and is looked at again.
                await db.execute(
                    """UPDATE bot_schedules SET next_run_at=$2,last_outcome='time_zone_unknown'
                       WHERE id=$1""",
                    schedule_id,
                    now + self.LOOK_AGAIN,
                )
                await work.commit()
                return False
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


@dataclass(frozen=True, slots=True)
class _Feed:
    tool_id: UUID
    tool_name: str
    endpoint: McpEndpoint | None
    tokens: KeptToolTokens | None = None
    reader: sources.SourceReader | None = None
    """Set for a calendar or mailbox, which is looked at item by item."""

    window: sources.Window | None = None


@dataclass(frozen=True, slots=True)
class _Pending:
    space_id: UUID
    bot_id: UUID
    user_id: UUID
    brief_due: bool
    feeds: list[_Feed]
    night: datetime | None


_UNAVAILABLE = "unavailable"
type _Answer = str | sources.Reading
"""A hash of the whole answer, ``_UNAVAILABLE``, or what a calendar or mailbox lists."""


class InitiativeDispatcher:
    """One pass of the initiative loop (InitiativeRunner.cs and InitiativeChecks.cs).

    Posts what bots held for people whose time came, then claims the people whose change check or brief is due and
    checks each in two short transactions as that person, with their change feeds read between them and no model
    or scope open. A planning pass starts only when the inputs changed or the brief time came.
    """

    MAX_OUTREACH_PER_CLAIM = 50
    MAX_OUTREACH_CLAIMS = 20
    MAX_CONCURRENT_CHECKS = 8
    MAX_CHECK_CLAIMS = 1_000 // MAX_CONCURRENT_CHECKS
    CLAIM_FOR = timedelta(minutes=5)
    FEED_TIMEOUT = 60.0

    def __init__(
        self,
        pool: DatabasePool,
        policy: Policy = DEFAULT,
        *,
        vault: Vault | None = None,
        push: PushQueue | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.pool = pool
        self.policy = policy
        self.vault = vault
        self.push = push
        self.clock = clock

    # --- inference gate -------------------------------------------------------------------------

    async def stop_before_inference(
        self, space_id: UUID, bot_id: UUID | None, user_id: UUID
    ) -> Literal["off"] | budget.BudgetStop | None:
        """Why a run the person did not ask for may not call a model now, or None when it may.

        ``bot_id`` is the bot that thinks ahead, and None for a bot it gave work to: that one needs
        no permission of its own to take initiative, and its calls count to the same day's limit.
        Quiet hours hold outreach, never a pass.
        """
        async with TenantScope(
            self.pool.raw_pool, TenantContext(space_id, user_id)
        ).begin() as work:
            db, now = work.connection, self.clock()
            settings = await db.fetchrow(
                "SELECT * FROM person_initiative WHERE audience_user_id=$1", user_id
            )
            if settings is None or (
                bot_id is not None and not await self._allowed(db, settings, bot_id, user_id, now)
            ):
                return "off"
            return await self._budget_stop(db, settings, user_id, now)

    async def _allowed(
        self,
        db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        settings: asyncpg.Record,
        bot_id: UUID,
        user_id: UUID,
        now: datetime,
    ) -> bool:
        """Whether this person lets this bot think ahead now: reads only."""
        paused = settings["paused_until"]
        if (
            not self.policy.enabled("AllowInitiative")
            or settings["level"] == "off"
            or (paused is not None and paused > now)
        ):
            return False
        return bool(
            await db.fetchval(
                """SELECT b.status='active' AND b.initiative_allowed
                   AND EXISTS(SELECT FROM memberships m WHERE m.space_id=b.space_id AND m.user_id=$2)
                   FROM bots b WHERE b.id=$1""",
                bot_id,
                user_id,
            )
        )

    async def _budget_stop(
        self,
        db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        settings: asyncpg.Record,
        user_id: UUID,
        now: datetime,
    ) -> budget.BudgetStop | None:
        """Why the person's bots may no longer spend on initiative today."""
        quiet = words.json_value(settings["quiet_hours"], {})
        zone = words.zone_of(quiet.get("time_zone", "UTC") if isinstance(quiet, dict) else "UTC")
        day = await budget.today(db, self.policy, user_id, settings["daily_budget"], zone, now)
        return day.stop_reason

    async def _eligible(
        self,
        db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        settings: asyncpg.Record,
        bot_id: UUID,
        user_id: UUID,
        now: datetime,
    ) -> bool:
        """Whether this bot may think ahead for this person now, and today's limit is not reached."""
        return (
            await self._allowed(db, settings, bot_id, user_id, now)
            and await self._budget_stop(db, settings, user_id, now) is None
        )

    async def _still_leads(
        self,
        db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        settings: asyncpg.Record,
        bot_id: UUID,
        user_id: UUID,
        now: datetime,
    ) -> bool:
        """Whether the bot this check began for is still the lead: the person may have moved it."""
        return settings["lead_bot_id"] == bot_id and await self._eligible(
            db, settings, bot_id, user_id, now
        )

    # --- the pass -------------------------------------------------------------------------------

    async def run_due(self) -> int:
        """Delivers what is held, then claims the people who are due and checks each. Returns passes started."""
        if not self.policy.enabled("AllowInitiative"):
            return 0
        await self.deliver_due()
        started = 0
        gate = asyncio.Semaphore(self.MAX_CONCURRENT_CHECKS)
        for _ in range(self.MAX_CHECK_CLAIMS):
            now = self.clock()
            claim_until = now + self.CLAIM_FOR
            async with TenantScope(self.pool.raw_pool, TenantContext()).begin() as work:
                due = await work.connection.fetch(
                    "SELECT * FROM sys.claim_due_initiative($1,$2,$3)",
                    now,
                    claim_until,
                    self.MAX_CONCURRENT_CHECKS,
                )
                await work.commit()

            async def bounded(row: asyncpg.Record, until: datetime = claim_until) -> bool:
                async with gate:
                    return await self.check(row, until)

            results = await asyncio.gather(*(bounded(row) for row in due))
            started += sum(results)
            if len(due) < self.MAX_CONCURRENT_CHECKS:
                break
        return started

    async def check(self, due: asyncpg.Record, claim_until: datetime) -> bool:
        """Checks one claimed row and starts a pass when that is worth doing. One failure ends only itself."""
        try:
            pending = await self._begin(due, claim_until)
            if pending is None:
                return False
            answers = {feed.tool_id: await self._read_feed(feed) for feed in pending.feeds}
            started = await self._finish(pending, answers)
            await self._review_skills(pending)
            await self._dream(pending)
            return started
        except asyncio.CancelledError:
            raise
        except Exception as failure:  # noqa: BLE001 - one person never ends the pass; the claim lapses.
            _LOG.warning(
                "Checking initiative for bot %s failed; it is tried again when its claim runs out: %s",
                due["bot_id"],
                type(failure).__name__,
            )
            return False

    async def _begin(self, due: asyncpg.Record, claim_until: datetime) -> _Pending | None:
        space_id, user_id = due["space_id"], due["audience_user_id"]
        async with TenantScope(
            self.pool.raw_pool, TenantContext(space_id, user_id)
        ).begin() as work:
            db = work.connection
            settings = await db.fetchrow(
                "SELECT * FROM person_initiative WHERE audience_user_id=$1 FOR UPDATE", user_id
            )
            if settings is None or (
                settings["next_check_at"] != claim_until
                and settings["next_brief_at"] != claim_until
            ):
                return None
            now = self.clock()
            quiet = words.json_value(settings["quiet_hours"], {})
            zone = words.zone_of(
                quiet.get("time_zone", "UTC") if isinstance(quiet, dict) else "UTC"
            )
            claimed_brief = bool(due["brief_due"]) and settings["next_brief_at"] == claim_until
            holds_brief = claimed_brief and words.is_current_brief(
                settings["brief_time"], zone, settings["last_brief_at"], settings["updated_at"], now
            )
            holds_check = settings["next_check_at"] == claim_until
            await db.execute(
                """WITH events AS (
                     DELETE FROM awareness_events WHERE audience_user_id=$1 AND created_at<$7),
                   log AS (DELETE FROM awareness_log WHERE audience_user_id=$1 AND created_at<$8),
                   closed AS (DELETE FROM awareness_items WHERE audience_user_id=$1
                     AND state IN ('done','dismissed') AND updated_at<$8)
                   UPDATE person_initiative SET
                   next_check_at=CASE WHEN $2 THEN $3 ELSE next_check_at END,
                   next_brief_at=CASE WHEN $4 THEN $5 ELSE next_brief_at END,
                   updated_at=CASE WHEN $4 THEN $6 ELSE updated_at END
                   WHERE audience_user_id=$1""",
                user_id,
                holds_check,
                now + timedelta(minutes=self.policy.limit("InitiativeCheckMinutes")),
                claimed_brief,
                words.next_brief(settings["brief_time"], zone, now),
                now,
                words.days_before(now, self.policy.limit("MaxAwarenessEventDays")),
                words.days_before(now, self.policy.limit("MaxAwarenessLogDays")),
            )
            bot_id = settings["lead_bot_id"]
            if bot_id is not None:
                bot_id, handover = await lead.hand_over(db, user_id, bot_id)
                if handover is not None:
                    await outreach.introduce(db, self.policy, user_id, handover, now)
            if bot_id is None or not await self._eligible(db, settings, bot_id, user_id, now):
                await work.commit()
                return None
            feeds = await self._feeds(work, settings, bot_id, user_id, zone, now)
            await work.commit()
        night = words.night_start(quiet if isinstance(quiet, dict) else {}, zone, now)
        return _Pending(space_id, bot_id, user_id, holds_brief, feeds, night)

    async def _finish(self, pending: _Pending, answers: dict[UUID, _Answer]) -> bool:
        bot_id, user_id = pending.bot_id, pending.user_id
        async with TenantScope(
            self.pool.raw_pool, TenantContext(pending.space_id, user_id)
        ).begin() as work:
            db = work.connection
            settings = await db.fetchrow(
                "SELECT * FROM person_initiative WHERE audience_user_id=$1 FOR UPDATE", user_id
            )
            now = self.clock()
            if settings is None or not await self._still_leads(db, settings, bot_id, user_id, now):
                return False
            seen_at = settings["events_seen_at"]
            await self._notice(db, pending, settings, answers, now)
            await self._watch(db, pending, answers, now)
            # One round trip for the events, the plan and whether a pass is under way.
            facts = await db.fetchrow(
                f"""SELECT
                   EXISTS(SELECT FROM awareness_events e
                     WHERE e.audience_user_id=$1 AND e.handled_at IS NULL) events,
                   EXISTS(SELECT FROM awareness_items i
                     WHERE i.audience_user_id=$1 AND i.next_check_at<=$3) looks,
                   p.updated_at plan_at,{plan_sql("$1")}::text plan,
                   EXISTS(SELECT FROM runs r WHERE r.principal_user_id=$1 AND r.trigger='initiative'
                     AND (r.status IN ('queued','running')
                       OR r.status='waiting' AND coalesce(r.waiting_since>$2,true))) underway
                   FROM (SELECT 1) seed LEFT JOIN person_plans p ON p.audience_user_id=$1""",  # noqa: S608 - joins a module constant; every value is a parameter
                user_id,
                now - events.UNANSWERED,
                now,
            )
            if facts is None:
                return False
            plan_updated = facts["plan_at"]
            plan_at = words.plan_version(
                plan_updated, json.loads(facts["plan"]) if facts["plan"] else None, now
            )
            reasons = words.compare(
                first_check=seen_at is None,
                events=facts["events"],
                plan_changed=plan_at != settings["plan_seen_at"],
                brief_due=pending.brief_due,
            )
            if (
                reasons & words.PassReasons.PLAN
                and plan_at is not None
                and plan_updated is not None
                and plan_at > plan_updated
            ):
                reasons |= words.PassReasons.DEADLINE
            last = settings["last_pass_at"]
            too_soon = (
                not pending.brief_due
                and last is not None
                and now - last < timedelta(minutes=self.policy.limit("InitiativePassMinutes"))
            )
            may_start = not facts["underway"] and not too_soon
            if may_start and facts["looks"]:
                reasons |= await self._look(db, pending, settings, answers, now)
            starts = may_start and reasons != words.PassReasons.NONE
            if starts or seen_at is None:
                await db.execute(
                    """UPDATE person_initiative SET plan_seen_at=$2,
                       last_pass_at=CASE WHEN $4 THEN $3 ELSE last_pass_at END
                       WHERE audience_user_id=$1""",
                    user_id,
                    plan_at,
                    now,
                    starts,
                )
            if starts:
                _LOG.info("A planning pass starts for bot %s because of %s", bot_id, reasons)
                run = await _start_pass(db, pending.space_id, bot_id, user_id, reasons, now)
                await events.hand_over(db, user_id, run, now)
            await work.commit()
            return starts

    async def _look(
        self,
        db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        pending: _Pending,
        settings: asyncpg.Record,
        answers: dict[UUID, _Answer],
        now: datetime,
    ) -> words.PassReasons:
        """The open matters that are due for a look, outside quiet hours."""
        if pending.night is not None:
            return words.PassReasons.NONE
        quiet = words.json_value(settings["quiet_hours"], {})
        zone = words.zone_of(quiet.get("time_zone", "UTC") if isinstance(quiet, dict) else "UTC")
        read = [(feed.reader.kind, answers[feed.tool_id]) for feed in pending.feeds if feed.reader]
        reach = checks.Reach(
            frozenset(kind for kind, _ in read),
            frozenset(kind for kind, answer in read if answer == _UNAVAILABLE),
        )
        found = await checks.take(
            db, self.policy, pending.space_id, pending.user_id, pending.bot_id, zone, reach, now
        )
        reasons = words.PassReasons.NOT_SEEN if found.not_seen else words.PassReasons.NONE
        return reasons | words.PassReasons.LOOK if found.asked else reasons

    async def _notice(
        self,
        db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        pending: _Pending,
        settings: asyncpg.Record,
        answers: dict[UUID, _Answer],
        now: datetime,
    ) -> None:
        """Notes what happened since the last check: in the person's own conversations and runs, and at
        the feeds they marked. The first look, at the person or at a feed, only notes where it began."""
        user_id = pending.user_id
        may_read = words.json_value(settings["sources"], [])
        await events.notice_activity(
            db,
            user_id,
            settings["events_seen_at"],
            now,
            conversations=isinstance(may_read, list) and "conversations" in may_read,
        )
        before = words.json_value(settings["feeds_seen"], {})
        marked = words.json_value(settings["change_feeds"], [])
        seen = (
            {key: value for key, value in before.items() if key in marked}
            if isinstance(before, dict) and isinstance(marked, list)
            else {}
        )
        for feed in pending.feeds:
            key, answer = str(feed.tool_id), answers[feed.tool_id]
            if feed.reader or answer == _UNAVAILABLE:
                continue
            if key in seen and seen[key] != answer:
                await events.record_event(
                    db,
                    pending.space_id,
                    user_id,
                    events.Event(
                        source=f"feed:{key}",
                        kind="feed_changed",
                        key=f"{now.isoformat()} {answer}",
                        occurred_at=now,
                        reference=f"tool:{key}",
                        summary=feed.tool_name,
                        bot=pending.bot_id,
                    ),
                )
            seen[key] = answer
        await db.execute(
            """UPDATE person_initiative SET events_seen_at=$2,feeds_seen=$3::jsonb
               WHERE audience_user_id=$1""",
            user_id,
            now,
            json.dumps(seen),
        )

    async def _watch(
        self,
        db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        pending: _Pending,
        answers: dict[UUID, _Answer],
        now: datetime,
    ) -> None:
        """Notes each item that is new, changed or gone in the person's calendar and mailbox. The first
        read of one says nothing but that it is looked at now, which the person is told once."""
        user_id = pending.user_id
        rows = {
            row["kind"]: row
            for row in await db.fetch(
                """SELECT kind,seen::text,stopped_at FROM watched_sources
                   WHERE audience_user_id=$1 FOR UPDATE""",
                user_id,
            )
        }
        watched: dict[sources.Kind, list[tuple[sources.SourceReader, _Feed]]] = {}
        for feed in pending.feeds:
            if feed.reader:
                watched.setdefault(feed.reader.kind, []).append((feed.reader, feed))
        lost = [
            kind for kind, row in rows.items() if row["stopped_at"] is None and kind not in watched
        ]
        if lost:
            await db.execute(
                "DELETE FROM watched_sources WHERE audience_user_id=$1 AND kind=ANY($2::text[])",
                user_id,
                lost,
            )
        begun: list[sources.Kind] = []
        for kind, feeds in watched.items():
            row = rows.get(kind)
            if row is not None and row["stopped_at"] is not None:
                continue
            stored = json.loads(row["seen"]) if row else {}
            seen: dict[str, object] = {}
            for reader, feed in feeds:
                key, answer = str(feed.tool_id), answers[feed.tool_id]
                if isinstance(answer, str):
                    if key in stored:
                        seen[key] = stored[key]
                    continue
                account = feed.endpoint and feed.endpoint.credential_key
                happened, left = sources.compare(
                    reader,
                    feed.tool_id,
                    str(account) if account else None,
                    sources.Seen.load(stored.get(key)),
                    answer,
                    now,
                )
                for event in happened:
                    await events.record_event(db, pending.space_id, user_id, event)
                seen[key] = left.dump()
            if row is None and not seen:
                continue
            if row is None:
                begun.append(kind)
            if seen != stored:
                await db.execute(
                    """INSERT INTO watched_sources(space_id,audience_user_id,kind,seen)
                       VALUES($1,$2,$3,$4::jsonb)
                       ON CONFLICT(space_id,audience_user_id,kind) DO UPDATE SET seen=excluded.seen""",
                    pending.space_id,
                    user_id,
                    kind,
                    json.dumps(seen),
                )
        if begun:
            await outreach.watching(db, self.policy, user_id, sorted(begun), now)

    async def _review_skills(self, pending: _Pending) -> None:
        """Starts one review of each conversation that went quiet after its bot used tools or skills.
        A review is about one bot's own conversations, so each of the person's bots has its own."""
        if not self.policy.enabled("AllowBotsProposingSkills"):
            return
        space_id, user_id = pending.space_id, pending.user_id
        async with TenantScope(
            self.pool.raw_pool, TenantContext(space_id, user_id)
        ).begin() as work:
            db = work.connection
            settings = await db.fetchrow(
                "SELECT * FROM person_initiative WHERE audience_user_id=$1 FOR UPDATE", user_id
            )
            now = self.clock()
            if settings is None or await self._budget_stop(db, settings, user_id, now):
                return
            bots = await db.fetch(
                """SELECT b.id FROM bots b WHERE b.status='active' AND b.initiative_allowed
                   AND EXISTS(SELECT FROM threads t WHERE t.bot_id=b.id AND t.owner_user_id=$1
                     AND t.audience_user_id=$1 AND t.origin='chat') ORDER BY b.id""",
                user_id,
            )
            for bot in bots:
                if not await self._allowed(db, settings, bot["id"], user_id, now):
                    continue
                for quiet in await skill_reviews.due(db, bot["id"], user_id, now):
                    await _start_hidden(
                        db,
                        space_id,
                        bot["id"],
                        user_id,
                        skill_reviews.TITLE,
                        skill_reviews.START,
                        now,
                        quiet,
                    )
            await work.commit()

    async def _dream(self, pending: _Pending) -> None:
        """Once a night, starts the bot's look over what it keeps about this person, if anything
        between them changed since the last one."""
        if pending.night is None:
            return
        space_id, bot_id, user_id = pending.space_id, pending.bot_id, pending.user_id
        async with TenantScope(
            self.pool.raw_pool, TenantContext(space_id, user_id)
        ).begin() as work:
            db = work.connection
            settings = await db.fetchrow(
                "SELECT * FROM person_initiative WHERE audience_user_id=$1 FOR UPDATE", user_id
            )
            now = self.clock()
            if settings is None or not await self._still_leads(db, settings, bot_id, user_id, now):
                return
            may_read = words.json_value(settings["sources"], [])
            due = await dreams.due(db, bot_id, user_id, pending.night, may_read)
            if due is None:
                return
            if not due:
                await dreams.close_stale(work, space_id, bot_id, user_id, now, self.policy)
                await work.commit()
                return
            run = await _start_hidden(
                db, space_id, bot_id, user_id, dreams.TITLE, dreams.START, now
            )
            await dreams.begin(db, run, now)
            await work.commit()

    # --- change feeds ---------------------------------------------------------------------------

    async def _feeds(
        self,
        work: TenantWork,
        settings: asyncpg.Record,
        bot_id: UUID,
        user_id: UUID,
        zone: ZoneInfo,
        now: datetime,
    ) -> list[_Feed]:
        """The read tools that may be read now, and how to reach each: those the person marked as change
        feeds, and the calendars and mailboxes they signed in to and did not stop."""
        chosen = words.json_value(settings["change_feeds"], [])
        may_read = words.json_value(settings["sources"], [])
        if (
            not isinstance(chosen, list)
            or not isinstance(may_read, list)
            or "tool_reads" not in may_read
            or not self.policy.enabled("AllowToolConnections")
        ):
            return []
        # A sign-in the whole space shares is somebody else's mailbox to everyone but one, so only a
        # person's own is looked at unasked.
        rows = await work.connection.fetch(
            """SELECT t.id,t.name,t.sensitivity,t.annotations,t.reviewed_definition,
                      c.id AS connection_id,c.url,c.auth_kind,c.credential_scope,c.trust,
                      c.protocol_mode,c.transport,c.oauth,s.settings,t.id=ANY($2::uuid[]) AS marked,
                      ARRAY(SELECT w.kind FROM watched_sources w
                        WHERE w.audience_user_id=$3 AND w.stopped_at IS NOT NULL) AS stopped
               FROM effective_grants($1) g
               JOIN tools t ON t.id=g.tool_id
               JOIN tool_connections c ON c.id=t.tool_connection_id AND c.space_id=t.space_id
               JOIN spaces s ON s.id=t.space_id
               WHERE g.effect='allow' AND t.source_kind IN ('mcp', 'openapi')
                 AND (t.id=ANY($2::uuid[]) OR t.source_kind='mcp' AND t.name=ANY($4::text[])
                   AND c.credential_scope='per_user' AND c.auth_kind<>'none')
                 AND t.state='available' AND c.status<>'disabled' AND t.reviewed_definition IS NULL
                 AND NOT EXISTS (
                   SELECT 1 FROM tool_grants review
                   JOIN bot_ancestors ancestor ON ancestor.ancestor_bot_id=review.bot_id
                    AND ancestor.space_id=review.space_id
                   WHERE ancestor.descendant_bot_id=$1 AND review.tool_id=t.id
                     AND review.review_state<>'current')
               ORDER BY t.id""",
            bot_id,
            [UUID(str(value)) for value in chosen],
            user_id,
            [reader.tool for reader in sources.readers()],
        )
        context = McpRunContext(
            UUID(int=0), bot_id, UUID(int=0), settings["space_id"], user_id, "", 0
        )
        # With the pool, a sign-in that ran out is renewed by the read, as in a chat.
        resolver = GovernedMcp(cast(Vault, self.vault), self.policy, self.pool)
        feeds: list[_Feed] = []
        for row in rows:
            if _sensitivity(dict(row)) != "read":
                continue
            reader = (
                sources.reader_of(row["url"], row["name"])
                if row["credential_scope"] == "per_user" and row["auth_kind"] != "none"
                else None
            )
            if reader.kind in row["stopped"] if reader else not row["marked"]:
                continue
            endpoint, tokens = None, None
            # A credential is read only through the vault; without one the feed counts as unavailable.
            if row["auth_kind"] == "none" or self.vault is not None:
                try:
                    endpoint, _, tokens = await resolver._resolve(work, context, row)
                except McpAuthorizationError:
                    endpoint, tokens = None, None
            window = sources.Window.of(reader, zone, now) if reader else None
            feeds.append(_Feed(row["id"], row["name"], endpoint, tokens, reader, window))
        return feeds

    async def _read_feed(self, feed: _Feed) -> _Answer:
        """What a feed answers now, as a hash (InitiativeRunner.ReadFeed), or what a calendar or mailbox
        lists.

        A feed that cannot be reached, or answers with an error, says nothing about what it watches.
        """
        if feed.endpoint is None:
            return _UNAVAILABLE
        try:
            tool_sessions().follow(self.pool.raw_pool)
            async with asyncio.timeout(self.FEED_TIMEOUT), McpClient(feed.endpoint) as client:

                async def call(arguments: dict[str, object]) -> Mapping[str, object]:
                    return await client.call_tool(feed.tool_name, arguments)

                if feed.reader and feed.window:
                    return await sources.read(feed.reader, call, feed.window) or _UNAVAILABLE
                value = await call({})
        except (McpError, OSError, TimeoutError, ValueError) as failure:
            _LOG.info("A change feed could not be read: %s", type(failure).__name__)
            if (
                feed.tokens is not None
                and isinstance(failure, McpError)
                and failure.failure is McpFailure.SIGN_IN_REQUIRED
            ):
                await feed.tokens.needs_reconnect()
            return _UNAVAILABLE
        if value.get("isError") is True:
            return _UNAVAILABLE
        # Rust candidate: none; one SHA-256 over a bounded tool answer (MaxToolResponseBytes).
        return _hash(feed_raw_text(value))

    # --- outreach -------------------------------------------------------------------------------

    async def deliver_due(self) -> int:
        """Posts what the people who are due have been holding, a claim at a time."""
        delivered = 0
        for _ in range(self.MAX_OUTREACH_CLAIMS):
            now = self.clock()
            async with TenantScope(self.pool.raw_pool, TenantContext()).begin() as work:
                due = await work.connection.fetch(
                    "SELECT * FROM sys.claim_due_outreach($1,$2,$3)",
                    now,
                    now + self.CLAIM_FOR,
                    self.MAX_OUTREACH_PER_CLAIM,
                )
                await work.commit()
            for row in due:
                delivered += await self._deliver(row)
            if len(due) < self.MAX_OUTREACH_PER_CLAIM:
                break
        return delivered

    async def _deliver(self, due: asyncpg.Record) -> int:
        try:
            async with TenantScope(
                self.pool.raw_pool, TenantContext(due["space_id"], due["audience_user_id"])
            ).begin() as work:
                delivery = await outreach.deliver_due(
                    work.connection,
                    self.policy,
                    due["audience_user_id"],
                    self.clock(),
                )
                if delivery is not None:
                    await outreach.announce(work.connection, delivery)
                await work.commit()
        except asyncio.CancelledError:
            raise
        except Exception as failure:  # noqa: BLE001 - one person never ends the pass; the claim lapses.
            _LOG.warning(
                "Posting what bot %s held for a person failed; it is tried again when its claim runs out: %s",
                due["bot_id"],
                type(failure).__name__,
            )
            return 0
        if delivery is None:
            return 0
        if delivery.push and delivery.thread_id is not None:
            push_outreach(self.push, delivery)
        return 1


def push_outreach(push: PushQueue | None, delivery: outreach.Delivery | None) -> None:
    """Wakes the person's devices once the posted message has committed (PushNotifier.Outreach)."""
    if push is None or delivery is None or not delivery.push or delivery.thread_id is None:
        return
    claim = Claim(
        delivery.thread_id,
        delivery.space_id,
        delivery.user_id,
        "",
        0,
        delivery.thread_id,
        delivery.bot_id,
        delivery.user_id,
    )
    try:
        push.pending.put_nowait(Wake(claim, "outreach.message"))
    except asyncio.QueueFull:
        _LOG.warning("Push queue full")


async def _start_pass(
    db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    space_id: UUID,
    bot_id: UUID,
    user_id: UUID,
    reasons: words.PassReasons,
    now: datetime,
) -> UUID:
    """A planning pass as an ordinary run as the person."""
    return await _start_hidden(
        db, space_id, bot_id, user_id, words.TITLE, words.start_text(reasons), now
    )


async def _start_hidden(
    db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    space_id: UUID,
    bot_id: UUID,
    user_id: UUID,
    title: str,
    text: str,
    now: datetime,
    reviewed: skill_reviews.Quiet | None = None,
) -> UUID:
    """A run of the bot's own, in a private conversation of this person hidden from the start.
    ``reviewed`` is the conversation it looks back at."""
    thread_id, message_id, run_id = uuid7(), uuid7(), uuid7()
    await db.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,title,origin,
           archived_at,last_activity_at,reviews_thread_id,reviews_through_position)
           VALUES($1,$2,$3,$4,$3,$5,'initiative',$6,$6,$7,$8)""",
        thread_id,
        space_id,
        user_id,
        bot_id,
        title,
        now,
        reviewed.thread if reviewed else None,
        reviewed.through if reviewed else None,
    )
    await db.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts,created_at)
           VALUES($1,$2,$3,$4,1,'user',$3,$5::jsonb,$6)""",
        message_id,
        space_id,
        user_id,
        thread_id,
        json.dumps([{"type": "text", "text": text}]),
        now,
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
    await db.execute("SELECT pg_notify('drover_runs','')")
    return run_id


def feed_raw_text(result: Mapping[str, object]) -> str:
    """The raw JSON text .NET's MCP adapter makes of a tool answer (McpToolSource.ToJson, GetRawText):
    the structured content when sent, otherwise the text blocks joined, as a JSON string."""
    structured = result.get("structuredContent")
    if structured is not None:
        return dotnet_json(structured)
    blocks = result.get("content")
    joined = "\n".join(
        str(block.get("text", ""))
        if block.get("type") == "text"
        else f"[{block.get('type')} content is not shown]"
        for block in (blocks if isinstance(blocks, list) else [])
        if isinstance(block, dict)
    )
    return dotnet_json_string(joined)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest().upper()
