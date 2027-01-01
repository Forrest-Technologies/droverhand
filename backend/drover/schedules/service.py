from __future__ import annotations

import base64
import hashlib
import hmac
import itertools
import json
import secrets
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import cast
from uuid import UUID

import asyncpg

from drover import audit
from drover.awareness import items
from drover.awareness.events import SUMMARY_CHARACTERS, Event, record_event
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.ids import uuid7
from drover.memory.service import MemoryPlans
from drover.policy import Policy
from drover.schedules import budget
from drover.schedules import lead as leads
from drover.schedules.contracts import (
    BotInitiativeResponse,
    BotScheduleBody,
    BotScheduleResponse,
    DailyBudgetBody,
    FeedChoiceBody,
    InitiativeKindsBody,
    InitiativeLeadBody,
    InitiativeSpendBody,
    PersonInitiativeResponse,
    QuietHoursBody,
    RoutineCallAuth,
    RoutineCallRefusal,
    RoutineDeliveryCursor,
    RoutineDeliveryPage,
    RoutineDeliveryResponse,
    RoutineEventFilter,
    ScheduleCheckBody,
    ScheduleCheckResponse,
    SchedulePage,
    SetInitiativeLeadRequest,
    UpdateInitiativeRequest,
    WatchedSourceBody,
    WatchSourceRequest,
)
from drover.schedules.cron import CronProblem, next_occurrences, zone
from drover.schedules.initiative import device_zone, first_brief, next_brief, zone_of
from drover.vault import Vault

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


@dataclass(frozen=True, slots=True)
class VerifiedCall:
    delivery_id: str
    event_kind: str | None
    signed_body_hash: str | None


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
        callAuth=(
            RoutineCallAuth.model_validate(call_auth, strict=False, extra="ignore")
            if call_auth
            else None
        ),
        eventFilter=(
            RoutineEventFilter.model_validate(event_filter, strict=False, extra="ignore")
            if event_filter
            else None
        ),
        acceptingCalls=row["accepting_calls"],
        maxCallsPerDay=row["max_calls_per_day"],
        callsADayCap=cap,
        callsStartedToday=row["calls_started_today"],
        callsFilteredToday=row["calls_filtered_today"],
        callsRepeatedToday=row["calls_repeated_today"],
        lastRefusal=(
            RoutineCallRefusal.model_validate(last_refusal, strict=False, extra="ignore")
            if last_refusal
            else None
        ),
    )


_SCHEDULE_SELECT = """
SELECT s.*,s.call_auth::text call_auth_text,s.event_filter::text event_filter_text,
       s.last_refusal::text last_refusal_text,r.thread_id last_thread_id,r.status_reason last_reason,
       (p.settings->>'max_call_deliveries_per_routine_per_day')::int space_call_cap
FROM bot_schedules s JOIN spaces p ON p.id=s.space_id LEFT JOIN runs r ON r.id=s.last_run_id
"""


def _snapshot(row: asyncpg.Record) -> dict[str, object]:
    """A schedule as the audit log keeps it. Never the call address, the secret or its hash."""
    return {
        "trigger": row["trigger"],
        "cron": row["cron"],
        "time_zone": row["time_zone"],
        "prompt": row["prompt"],
        "thread_mode": row["thread_mode"],
        "enabled": row["enabled"],
        "accepting_calls": row["accepting_calls"],
        "max_calls_per_day": row["max_calls_per_day"],
    }


_NO_FILTER = RoutineEventFilter().model_dump()


def _filter_of(stored: object) -> object:
    """A stored event filter for comparison. One that filters nothing is no filter."""
    value = json.loads(stored) if isinstance(stored, str) else stored
    return None if value == _NO_FILTER else value


def _clean_text(value: str | None) -> str:
    return " ".join((value or "").split())


def _validate_body(
    body: BotScheduleBody,
    policy: Policy,
    now: datetime,
    *,
    signed_calls: bool,
    existing_auth: RoutineCallAuth | None = None,
) -> tuple[str, list[datetime], RoutineCallAuth | None]:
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
        auth = _resolve_call_auth(body, existing_auth)
        if auth is not None and not signed_calls:
            raise ScheduleProblem("Signed call routines require a configured signing-key vault.")
        if body.maxCallsPerDay is not None and body.maxCallsPerDay < 1:
            raise ScheduleProblem("Choose a positive daily call limit.")
        return trigger, [], auth
    cron, time_zone = (body.cron or "").strip(), (body.timeZone or "").strip()
    if len(cron) > 100:
        raise ScheduleProblem("Write the time in up to 100 characters.")
    try:
        occurrences = next_occurrences(cron, time_zone, now)
    except CronProblem as error:
        raise ScheduleProblem(str(error)) from error
    if body.callAuth is not None or body.eventFilter is not None or body.maxCallsPerDay is not None:
        raise ScheduleProblem(
            "Only a routine started by a call can verify, filter, or limit deliveries."
        )
    return trigger, occurrences, None


def _resolve_call_auth(
    body: BotScheduleBody, existing: RoutineCallAuth | None = None
) -> RoutineCallAuth | None:
    request = body.callAuth
    if request is None:
        if body.eventFilter is not None and existing is None:
            raise ScheduleProblem(
                "Choose signed delivery verification before adding an event filter."
            )
        return existing
    if not any(value is not None for key, value in request.model_dump().items() if key != "secret"):
        return None
    preset = request.preset or "custom"
    if preset == "standard_webhooks":
        auth = RoutineCallAuth(
            preset=preset,
            scheme="hmac_sha256",
            signatureHeader="webhook-signature",
            prefix="v1,",
            encoding="base64",
            signedContent="id.timestamp.body",
            timestampHeader="webhook-timestamp",
            toleranceSeconds=300,
            deliveryIdHeader="webhook-id",
            eventHeader=request.eventHeader,
            repositoryPointer=request.repositoryPointer,
            labelPointer=request.labelPointer,
            keyEncoding="whsec_base64",
        )
    elif preset == "custom":
        auth = RoutineCallAuth(
            preset=preset,
            scheme=request.scheme or "hmac_sha256",
            signatureHeader=request.signatureHeader,
            prefix=request.prefix or "",
            encoding=request.encoding or "hex",
            signedContent=request.signedContent or "body",
            timestampHeader=request.timestampHeader,
            toleranceSeconds=request.toleranceSeconds,
            deliveryIdHeader=request.deliveryIdHeader,
            eventHeader=request.eventHeader,
            repositoryPointer=request.repositoryPointer,
            labelPointer=request.labelPointer,
            keyEncoding=request.keyEncoding or "utf8",
        )
    else:
        raise ScheduleProblem("Choose a known call preset.")
    if (
        auth.scheme != "hmac_sha256"
        or auth.encoding not in {"hex", "base64"}
        or auth.keyEncoding not in {"utf8", "whsec_base64"}
        or auth.signedContent not in {"body", "id.timestamp.body"}
        or not auth.signatureHeader
        or (
            auth.signedContent == "id.timestamp.body"
            and (
                not auth.timestampHeader
                or not auth.deliveryIdHeader
                or auth.toleranceSeconds is None
                or auth.toleranceSeconds <= 0
            )
        )
    ):
        raise ScheduleProblem("Choose a valid signature header, format, and signed content.")
    if body.eventFilter is not None and (
        body.eventFilter.kinds
        and not auth.eventHeader
        or body.eventFilter.repositories
        and not auth.repositoryPointer
        or body.eventFilter.labels
        and not auth.labelPointer
    ):
        raise ScheduleProblem("The selected signature preset cannot provide every filtered field.")
    return auth


def _within_floor(left: list[datetime], right: list[datetime], floor: timedelta) -> bool:
    i = j = 0
    while i < len(left) and j < len(right):
        difference = left[i] - right[j]
        if abs(difference) < floor:
            return True
        if difference.total_seconds() < 0:
            i += 1
        else:
            j += 1
    return False


def _new_call_secret(auth: RoutineCallAuth | None) -> str:
    raw = secrets.token_bytes(32)
    if auth is not None and auth.keyEncoding == "whsec_base64":
        return "whsec_" + base64.b64encode(raw).decode("ascii")
    return secrets.token_urlsafe(32)


def _header(headers: Mapping[str, str], name: object) -> str | None:
    if not isinstance(name, str):
        return None
    value = headers.get(name.lower())
    return value.strip() if value and value.strip() else None


def _verify_hmac(
    auth: dict[str, object],
    secret: str,
    body: bytes,
    headers: Mapping[str, str],
    now: datetime,
    call_key: str,
) -> VerifiedCall | None:
    signature_text = _header(headers, auth.get("signatureHeader"))
    if signature_text is None:
        return None
    delivery_id = _header(headers, auth.get("deliveryIdHeader"))
    timestamp = _header(headers, auth.get("timestampHeader"))
    if auth.get("signedContent") == "id.timestamp.body":
        if delivery_id is None or timestamp is None:
            return None
        try:
            moment = datetime.fromtimestamp(int(timestamp), UTC)
        except (OverflowError, ValueError):
            return None
        tolerance = auth.get("toleranceSeconds")
        if not isinstance(tolerance, int) or abs((now - moment).total_seconds()) > tolerance:
            return None
        signed = delivery_id.encode() + b"." + timestamp.encode() + b"." + body
    elif auth.get("signedContent") == "body":
        signed = body
    else:
        return None
    if auth.get("keyEncoding") == "whsec_base64":
        if not secret.startswith("whsec_"):
            return None
        try:
            key = base64.b64decode(secret[6:], validate=True)
        except ValueError:
            return None
    else:
        key = secret.encode()
    expected = hmac.digest(key, signed, "sha256")
    prefix_value = auth.get("prefix")
    prefix = prefix_value if isinstance(prefix_value, str) else ""
    candidates: list[bytes] = []
    texts: list[str] = []
    if prefix:
        start = 0
        while (found := signature_text.find(prefix, start)) >= 0:
            start = found + len(prefix)
            if found and signature_text[found - 1] not in {",", " ", "\t"}:
                continue
            end = start
            while end < len(signature_text) and signature_text[end] not in {",", " ", "\t"}:
                end += 1
            if end > start:
                texts.append(signature_text[start:end])
    else:
        texts = signature_text.replace("\t", " ").replace(",", " ").split()
    for digest in texts:
        try:
            decoded = (
                bytes.fromhex(digest)
                if auth.get("encoding") == "hex"
                else base64.b64decode(digest, validate=True)
            )
        except ValueError:
            continue
        if len(decoded) == 32:
            candidates.append(decoded)
    matched = False
    for candidate in candidates:
        matched |= hmac.compare_digest(expected, candidate)
    if not matched:
        return None
    authenticated_hash = hashlib.sha256(signed).hexdigest()
    delivery = delivery_id or authenticated_hash
    if len(delivery) > 100 or call_key in delivery or secret in delivery:
        delivery = hashlib.sha256(delivery.encode()).hexdigest()
    event_kind = _header(headers, auth.get("eventHeader"))
    if event_kind is not None:
        event_kind = event_kind.replace(call_key, "[redacted]").replace(secret, "[redacted]")[:128]
    return VerifiedCall(delivery, event_kind, authenticated_hash)


def _at_pointer(value: object, pointer: str | None) -> object:
    if pointer is None or (pointer and not pointer.startswith("/")):
        raise KeyError
    current = value
    for encoded in pointer[1:].split("/") if pointer else []:
        segment = encoded.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            current = current[segment]
        elif (
            isinstance(current, list)
            and segment.isdigit()
            and (segment == "0" or not segment.startswith("0"))
        ):
            current = current[int(segment)]
        else:
            raise KeyError
    return current


def _matches_value(value: object, expected: list[object]) -> bool:
    values = value if isinstance(value, list) else [value]
    return any(str(item) in {str(choice) for choice in expected} for item in values)


def _call_event(
    schedule: asyncpg.Record, verified: VerifiedCall, body: bytes, now: datetime
) -> Event:
    """An accepted call as something that happened to the routine's owner. Its words are the caller's."""
    said = " ".join(
        part
        for part in (
            verified.event_kind,
            body[: SUMMARY_CHARACTERS * 4].decode("utf-8", "replace"),
        )
        if part
    )
    return Event(
        source=f"call:{schedule['id']}",
        kind="signed_call",
        key=hashlib.sha256(verified.delivery_id.encode()).hexdigest(),
        occurred_at=now,
        reference=f"routine:{schedule['id']}",
        summary=said,
        bot=schedule["bot_id"],
    )


def _event_matches(
    event_filter: dict[str, object],
    kind: str | None,
    repository_pointer: str | None,
    label_pointer: str | None,
    body: bytes,
) -> bool:
    kinds = event_filter.get("kinds")
    if isinstance(kinds, list) and kinds and kind not in kinds:
        return False
    needs_json = any(event_filter.get(key) for key in ("repositories", "labels", "fields"))
    document: object = None
    if needs_json:
        try:
            document = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False
    try:
        for key, pointer in (("repositories", repository_pointer), ("labels", label_pointer)):
            expected = event_filter.get(key)
            if (
                isinstance(expected, list)
                and expected
                and not _matches_value(_at_pointer(document, pointer), expected)
            ):
                return False
        fields = event_filter.get("fields")
        if isinstance(fields, list):
            for field in fields:
                if not isinstance(field, dict) or not _matches_value(
                    _at_pointer(document, cast(str | None, field.get("pointer"))),
                    cast(list[object], field.get("values", [])),
                ):
                    return False
    except (IndexError, KeyError):
        return False
    contains = event_filter.get("contains")
    if isinstance(contains, list) and contains:
        try:
            text = body.decode()
        except UnicodeDecodeError:
            return False
        if not any(isinstance(value, str) and value in text for value in contains):
            return False
    return True


class Schedules:
    def __init__(self, pool: DatabasePool, policy: Policy, vault: Vault | None = None) -> None:
        self.pool = pool
        self.policy = policy
        self.vault = vault

    def _scope(self, access: Access) -> TenantScope:
        return TenantScope(self.pool.raw_pool, TenantContext(access.space_id, access.user_id))

    @staticmethod
    async def _audit(
        db: DbConnection,
        access: Access,
        actor_bot: UUID | None,
        action: str,
        schedule: asyncpg.Record,
        before: dict[str, object] | None = None,
        after: dict[str, object] | None = None,
    ) -> None:
        await audit.record(
            db,
            access.space_id,
            access.user_id,
            action,
            "bot",
            schedule["bot_id"],
            before,
            after,
            {"schedule_id": str(schedule["id"])},
            bot=actor_bot,
        )

    async def _bot(self, db: DbConnection, bot_id: UUID) -> bool:
        return bool(
            await db.fetchval(
                "SELECT true FROM bots WHERE NOT is_chat_host AND id=$1 AND status<>'removed'",
                bot_id,
            )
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
            order = "s.id" if mine else "s.enabled DESC,s.next_run_at NULLS LAST,s.id"
            rows = await work.connection.fetch(
                _SCHEDULE_SELECT
                + f" JOIN bots b ON b.id=s.bot_id WHERE b.status<>'removed'{clause} "
                f"ORDER BY {order}",
                *([access.user_id] if mine else []),
            )
        return [_schedule(row, cap=self._daily_cap(row)) for row in rows]

    async def list_page(self, access: Access, after: UUID | None) -> SchedulePage:
        async with self._scope(access).begin() as work:
            rows = await work.connection.fetch(
                _SCHEDULE_SELECT + " JOIN bots b ON b.id=s.bot_id WHERE b.status<>'removed' "
                "AND ($1::uuid IS NULL OR s.id>$1) ORDER BY s.id LIMIT 31",
                after,
            )
        shown = rows[:30]
        return SchedulePage(
            schedules=[_schedule(row, cap=self._daily_cap(row)) for row in shown],
            next=shown[-1]["id"] if len(rows) > 30 else None,
        )

    async def check(
        self, access: Access, bot_id: UUID, body: ScheduleCheckBody
    ) -> ScheduleCheckResponse:
        cron = body.cron or ""
        time_zone = body.timeZone or ""
        try:
            found = next_occurrences(cron, time_zone, datetime.now(UTC))
            async with self._scope(access).begin() as work:
                problem = await self._interval_problem(
                    work.connection,
                    bot_id,
                    body.scheduleId,
                    cron,
                    time_zone,
                    body.enabled is not False,
                    datetime.now(UTC),
                )
            if problem:
                return ScheduleCheckResponse(problem=problem, next=[])
            return ScheduleCheckResponse(problem=None, next=found)
        except CronProblem as error:
            return ScheduleCheckResponse(problem=str(error), next=[])

    async def _interval_problem(
        self,
        db: DbConnection,
        bot_id: UUID,
        schedule_id: UUID | None,
        cron: str,
        time_zone: str,
        enabled: bool,
        now: datetime,
    ) -> str | None:
        minutes = self.policy.limit("MinScheduleIntervalMinutes")
        if minutes <= 1 or not enabled:
            return None
        floor = timedelta(minutes=minutes)
        own = next_occurrences(cron, time_zone, now, count=512)
        if any(right - left < floor for left, right in itertools.pairwise(own)):
            return f"Schedules on this server run at most once every {minutes} minutes. Choose a time that repeats less often."
        rows = await db.fetch(
            """SELECT cron,time_zone FROM bot_schedules WHERE bot_id=$1 AND enabled
               AND trigger='time' AND ($2::uuid IS NULL OR id<>$2)""",
            bot_id,
            schedule_id,
        )
        for row in rows:
            try:
                other = next_occurrences(row["cron"], row["time_zone"], now, count=512)
            except CronProblem:
                continue
            if _within_floor(own, other, floor):
                return f"With this bot's other routines it would run more often than once every {minutes} minutes, which this server does not allow. Choose a time further from the others."
        return None

    def _daily_cap(self, row: asyncpg.Record) -> int | None:
        own = cast(int | None, row["max_calls_per_day"])
        deployment = self.policy.limit("MaxCallDeliveriesPerRoutinePerDay")
        space = cast(int | None, row.get("space_call_cap"))
        limits = [value for value in (own, space) if value is not None]
        if deployment < 2_147_483_647:
            limits.append(deployment)
        return min(limits) if limits else None

    async def set_space_call_limit(self, access: Access, limit: int | None) -> bool:
        if limit is not None and limit < 1:
            raise ScheduleProblem("Set a positive number of calls a day or use the server's limit.")
        async with self._scope(access).begin() as work:
            # The earlier limit comes back with the update, so the entry costs no read of its own.
            changed = await work.connection.fetchrow(
                """WITH old AS (SELECT id,(settings->>'max_call_deliveries_per_routine_per_day')::int
                   AS was FROM spaces WHERE id=$1 FOR UPDATE)
                   UPDATE spaces s SET settings=jsonb_set(s.settings,
                   '{max_call_deliveries_per_routine_per_day}',$2::jsonb,true)
                   FROM old WHERE s.id=old.id RETURNING old.was""",
                access.space_id,
                json.dumps(limit),
            )
            if changed is not None:
                await audit.record(
                    work.connection,
                    access.space_id,
                    access.user_id,
                    "space.routine_call_limit_changed",
                    "space",
                    access.space_id,
                    {"max_calls_per_day": changed["was"]},
                    {"max_calls_per_day": limit},
                )
            await work.commit()
        return changed is not None

    async def create(
        self,
        access: Access,
        bot_id: UUID,
        body: BotScheduleBody,
        *,
        active: TenantWork | None = None,
        actor_bot: UUID | None = None,
    ) -> BotScheduleResponse | None:
        now = datetime.now(UTC)
        trigger, occurrences, auth = _validate_body(
            body, self.policy, now, signed_calls=self.vault is not None
        )
        secret = _new_call_secret(auth) if trigger == "call" else None
        call_key = secrets.token_urlsafe(18) if trigger == "call" else None
        schedule_id = uuid7()
        async with (
            nullcontext(active) if active is not None else self._scope(access).begin()
        ) as work:
            db = work.connection
            if not await self._bot(db, bot_id):
                return None
            await db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1,0))", str(access.space_id)
            )
            if trigger == "time" and (
                problem := await self._interval_problem(
                    db,
                    bot_id,
                    None,
                    (body.cron or "").strip(),
                    (body.timeZone or "").strip(),
                    body.enabled,
                    now,
                )
            ):
                raise ScheduleProblem(problem)
            counts = await db.fetchrow(
                "SELECT count(*) space_count,count(*) FILTER (WHERE bot_id=$1) bot_count FROM bot_schedules",
                bot_id,
            )
            if counts is None:
                raise RuntimeError("Schedule counts were not returned.")
            space_count, bot_count = counts["space_count"], counts["bot_count"]
            if space_count >= self.policy.limit("MaxSchedulesPerSpace"):
                raise ScheduleProblem("This space has reached its schedule limit.")
            if bot_count >= self.policy.limit("MaxSchedulesPerBot"):
                raise ScheduleProblem("This bot has reached its schedule limit.")
            signing_secret_id = None
            if auth is not None:
                if self.vault is None or secret is None:
                    raise ScheduleProblem(
                        "Signed call routines require a configured signing-key vault."
                    )
                secret = body.callAuth.secret if body.callAuth and body.callAuth.secret else secret
                signing_secret_id = await self.vault.store(
                    work, access.space_id, access.user_id, "routine_call_signing", secret
                )
            await db.execute(
                """INSERT INTO bot_schedules(id,space_id,bot_id,owner_user_id,cron,time_zone,prompt,
                   thread_mode,enabled,next_run_at,trigger,call_key,call_secret_hash,call_auth,
                   call_signing_secret_id,event_filter,max_calls_per_day)
                   VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14::jsonb,$15,$16::jsonb,$17)""",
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
                hashlib.sha256(secret.encode()).digest() if secret and auth is None else None,
                json.dumps(auth.model_dump(exclude_none=True)) if auth else None,
                signing_secret_id,
                json.dumps(body.eventFilter.model_dump()) if body.eventFilter else None,
                body.maxCallsPerDay,
            )
            row = await db.fetchrow(_SCHEDULE_SELECT + " WHERE s.id=$1", schedule_id)
            if row is None:
                raise RuntimeError("The inserted schedule could not be read.")
            if _filter_of(row["event_filter_text"]) is not None:
                await self._audit(db, access, actor_bot, "routine.filter_changed", row)
            await self._audit(
                db, access, actor_bot, "bot.schedule_added", row, None, _snapshot(row)
            )
            if active is None:
                await work.commit()
        shown_secret = None if body.callAuth and body.callAuth.secret is not None else secret
        return _schedule(row, shown_secret, self._daily_cap(row))

    async def update(
        self,
        access: Access,
        bot_id: UUID,
        schedule_id: UUID,
        body: BotScheduleBody,
        *,
        active: TenantWork | None = None,
        actor_bot: UUID | None = None,
    ) -> BotScheduleResponse | None:
        now = datetime.now(UTC)
        async with (
            nullcontext(active) if active is not None else self._scope(access).begin()
        ) as work:
            db = work.connection
            row = await db.fetchrow(
                "SELECT * FROM bot_schedules WHERE id=$1 AND bot_id=$2 FOR UPDATE",
                schedule_id,
                bot_id,
            )
            if not row:
                return None
            owner = row["owner_user_id"] == access.user_id
            stored_auth = _json(
                json.dumps(row["call_auth"])
                if row["call_auth"] is not None and not isinstance(row["call_auth"], str)
                else row["call_auth"],
                None,
            )
            stored_filter = _json(
                json.dumps(row["event_filter"])
                if row["event_filter"] is not None and not isinstance(row["event_filter"], str)
                else row["event_filter"],
                None,
            )
            existing_auth = (
                RoutineCallAuth.model_validate(stored_auth, strict=False, extra="ignore")
                if stored_auth is not None
                else None
            )
            trigger, occurrences, auth = _validate_body(
                body,
                self.policy,
                now,
                signed_calls=self.vault is not None,
                existing_auth=existing_auth,
            )
            if not owner:
                changes_auth = body.callAuth is not None and (
                    body.callAuth.secret is not None
                    or stored_auth != (auth.model_dump(exclude_none=True) if auth else None)
                )
                changes_filter = body.eventFilter is not None and (
                    stored_filter != body.eventFilter.model_dump()
                )
                rewrites = any(
                    (
                        changes_auth,
                        changes_filter,
                        trigger != row["trigger"],
                        trigger == "time" and (body.cron or "").strip() != row["cron"],
                        trigger == "time" and (body.timeZone or "").strip() != row["time_zone"],
                        (body.prompt or "").strip() != row["prompt"],
                        body.threadMode != row["thread_mode"],
                    )
                )
                if rewrites or (body.enabled and not row["enabled"]):
                    raise ScheduleProblem(
                        "Only the person who made this schedule can change what it sends or when, or turn it back on, because it runs as them. You can turn it off or remove it."
                    )
                if row["enabled"] and not body.enabled:
                    await db.execute(
                        "UPDATE bot_schedules SET enabled=false,next_run_at=NULL WHERE id=$1",
                        schedule_id,
                    )
                changed = await db.fetchrow(_SCHEDULE_SELECT + " WHERE s.id=$1", schedule_id)
                if changed is None:
                    raise RuntimeError("The updated schedule could not be read.")
                await self._audit(
                    db,
                    access,
                    actor_bot,
                    "bot.schedule_changed",
                    changed,
                    _snapshot(row),
                    _snapshot(changed),
                )
                if active is None:
                    await work.commit()
                return _schedule(changed, cap=self._daily_cap(changed))
            if trigger != row["trigger"]:
                raise ScheduleProblem(
                    "Remove this routine and add it again to change how it starts."
                )
            if trigger == "time" and (
                problem := await self._interval_problem(
                    db,
                    bot_id,
                    schedule_id,
                    (body.cron or "").strip(),
                    (body.timeZone or "").strip(),
                    body.enabled,
                    now,
                )
            ):
                raise ScheduleProblem(problem)
            if (
                trigger == "call"
                and auth is not None
                and stored_auth != auth.model_dump(exclude_none=True)
            ):
                raise ScheduleProblem(
                    "Change signed delivery verification by replacing this routine."
                )
            maximum = (
                None
                if body.clearMaxCallsPerDay
                else body.maxCallsPerDay
                if body.maxCallsPerDay is not None
                else row["max_calls_per_day"]
            )
            event_filter = (
                body.eventFilter.model_dump() if body.eventFilter is not None else stored_filter
            )
            await db.execute(
                """UPDATE bot_schedules SET cron=$2,time_zone=$3,prompt=$4,thread_mode=$5,enabled=$6,
                   next_run_at=$7,event_filter=$8::jsonb,max_calls_per_day=$9,failed_attempts=0
                   WHERE id=$1""",
                schedule_id,
                (body.cron or "").strip() if trigger == "time" else "",
                (body.timeZone or "").strip() if trigger == "time" else "",
                (body.prompt or "").strip(),
                body.threadMode,
                body.enabled,
                occurrences[0] if body.enabled and occurrences else None,
                json.dumps(event_filter) if event_filter is not None else None,
                maximum,
            )
            changed = await db.fetchrow(_SCHEDULE_SELECT + " WHERE s.id=$1", schedule_id)
            if changed is None:
                raise RuntimeError("The updated schedule could not be read.")
            if _filter_of(stored_filter) != _filter_of(changed["event_filter_text"]):
                await self._audit(db, access, actor_bot, "routine.filter_changed", changed)
            await self._audit(
                db,
                access,
                actor_bot,
                "bot.schedule_changed",
                changed,
                _snapshot(row),
                _snapshot(changed),
            )
            if active is None:
                await work.commit()
        return _schedule(changed, cap=self._daily_cap(changed))

    async def delete(
        self,
        access: Access,
        bot_id: UUID,
        schedule_id: UUID,
        *,
        active: TenantWork | None = None,
        actor_bot: UUID | None = None,
    ) -> bool:
        async with (
            nullcontext(active) if active is not None else self._scope(access).begin()
        ) as work:
            removed = await work.connection.fetchrow(
                "DELETE FROM bot_schedules WHERE id=$1 AND bot_id=$2 RETURNING *",
                schedule_id,
                bot_id,
            )
            if removed is not None:
                await self._audit(
                    work.connection,
                    access,
                    actor_bot,
                    "bot.schedule_removed",
                    removed,
                    _snapshot(removed),
                    None,
                )
            if active is None:
                await work.commit()
        return removed is not None

    async def turn_off(self, access: Access, schedule_id: UUID) -> BotScheduleResponse | None:
        async with self._scope(access).begin() as work:
            # The row as it was comes back with the update: the entry needs what changed.
            row = await work.connection.fetchrow(
                """WITH old AS (SELECT * FROM bot_schedules WHERE id=$1 AND owner_user_id=$2
                   FOR UPDATE)
                   UPDATE bot_schedules s SET enabled=false,next_run_at=NULL FROM old
                   WHERE s.id=old.id RETURNING old.*""",
                schedule_id,
                access.user_id,
            )
            if not row:
                return None
            found = await work.connection.fetchrow(_SCHEDULE_SELECT + " WHERE s.id=$1", schedule_id)
            if found is None:
                raise RuntimeError("The disabled schedule could not be read.")
            await self._audit(
                work.connection,
                access,
                None,
                "bot.schedule_changed",
                found,
                _snapshot(row),
                _snapshot(found),
            )
            await work.commit()
        return _schedule(found, cap=self._daily_cap(found))

    async def accepting(
        self, access: Access, bot_id: UUID, schedule_id: UUID, accepting: bool
    ) -> BotScheduleResponse | None:
        async with self._scope(access).begin() as work:
            row = await work.connection.fetchrow(
                """WITH old AS (SELECT * FROM bot_schedules WHERE id=$1 AND bot_id=$2
                   AND trigger='call' AND (owner_user_id=$3 OR NOT $4) FOR UPDATE)
                   UPDATE bot_schedules s SET accepting_calls=$4 FROM old
                   WHERE s.id=old.id RETURNING old.*""",
                schedule_id,
                bot_id,
                access.user_id,
                accepting,
            )
            if not row:
                return None
            found = await work.connection.fetchrow(_SCHEDULE_SELECT + " WHERE s.id=$1", schedule_id)
            if found is None:
                raise RuntimeError("The call routine could not be read.")
            await self._audit(
                work.connection,
                access,
                None,
                "routine.accepting_calls_changed",
                found,
                _snapshot(row),
                _snapshot(found),
            )
            await work.commit()
        return _schedule(found, cap=self._daily_cap(found))

    async def replace_secret(
        self, access: Access, bot_id: UUID, schedule_id: UUID
    ) -> BotScheduleResponse | None:
        async with self._scope(access).begin() as work:
            db = work.connection
            current = await db.fetchrow(
                """SELECT * FROM bot_schedules WHERE id=$1 AND bot_id=$2
                   AND owner_user_id=$3 FOR UPDATE""",
                schedule_id,
                bot_id,
                access.user_id,
            )
            if not current:
                return None
            if current["trigger"] != "call":
                raise ScheduleProblem("Only a routine started by a call has a secret.", 409)
            if not self.policy.enabled("AllowCallRoutines"):
                raise ScheduleProblem(
                    "Routines started by a call are turned off on this server.", 409
                )
            raw_auth = current["call_auth"]
            auth_data = cast(
                dict[str, object] | None,
                _json(
                    json.dumps(raw_auth)
                    if raw_auth is not None and not isinstance(raw_auth, str)
                    else raw_auth,
                    None,
                ),
            )
            auth = (
                RoutineCallAuth.model_validate(auth_data, strict=False, extra="ignore")
                if auth_data
                else None
            )
            secret = _new_call_secret(auth)
            if auth is None:
                await db.execute(
                    "UPDATE bot_schedules SET call_secret_hash=$2 WHERE id=$1",
                    schedule_id,
                    hashlib.sha256(secret.encode()).digest(),
                )
            else:
                if self.vault is None:
                    raise ScheduleProblem(
                        "Signed call routines require a configured signing-key vault.", 409
                    )
                old = current["call_signing_secret_id"]
                new = await self.vault.store(
                    work, access.space_id, access.user_id, "routine_call_signing", secret
                )
                await db.execute(
                    "UPDATE bot_schedules SET call_signing_secret_id=$2 WHERE id=$1",
                    schedule_id,
                    new,
                )
                if old is not None:
                    await db.execute("DELETE FROM secrets WHERE id=$1", old)
            found = await db.fetchrow(_SCHEDULE_SELECT + " WHERE s.id=$1", schedule_id)
            if found is None:
                raise RuntimeError("The call routine could not be read.")
            await self._audit(
                db,
                access,
                None,
                "bot.schedule_secret_replaced" if auth is None else "routine.secret_replaced",
                found,
            )
            await work.commit()
        return _schedule(found, secret, self._daily_cap(found))

    async def deliveries(
        self,
        access: Access,
        bot_id: UUID,
        schedule_id: UUID,
        before: datetime | None,
        before_id: UUID | None,
    ) -> RoutineDeliveryPage | None:
        if (before is None) != (before_id is None):
            raise ScheduleProblem("The delivery cursor needs both a time and an id.")
        async with self._scope(access).begin() as work:
            if not await work.connection.fetchval(
                """SELECT true FROM bot_schedules s JOIN bots b ON b.id=s.bot_id
                   WHERE s.id=$1 AND s.bot_id=$2 AND s.trigger='call' AND b.status<>'removed'""",
                schedule_id,
                bot_id,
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
            retentionDays=self.policy.limit("RoutineDeliveryLogDays"),
            next=cursor,
        )

    async def run_once(
        self, access: Access, bot_id: UUID, schedule_id: UUID
    ) -> tuple[UUID, UUID | None] | None:
        async with self._scope(access).begin() as work:
            schedule = await work.connection.fetchrow(
                """SELECT s.*,b.name bot_name,b.status bot_status FROM bot_schedules s
                   JOIN bots b ON b.id=s.bot_id WHERE s.id=$1 AND s.bot_id=$2
                   AND b.status<>'removed'""",
                schedule_id,
                bot_id,
            )
            if not schedule:
                return None
            if schedule["bot_status"] == "paused":
                raise ScheduleProblem(
                    f"{schedule['bot_name']} is paused, so its routines do not run. Resume it first.",
                    409,
                )
            thread, run = await _queue(
                work.connection, access.space_id, access.user_id, schedule, "schedule"
            )
            await work.commit()
        return thread, run

    async def receive_call(
        self,
        call_key: str,
        supplied_secret: str | None,
        body: bytes,
        headers: Mapping[str, str] | None = None,
    ) -> bool:
        if (
            not self.policy.enabled("AllowCallRoutines")
            or not 0 < len(call_key) <= 64
            or len(body) > min(self.policy.limit("MaxCallBodyBytes"), 16 * 1024 * 1024)
        ):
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
            role = await db.fetchval(
                "SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2",
                space_id,
                owner,
            )
            bot_status = await db.fetchval(
                "SELECT status FROM bots WHERE NOT is_chat_host AND id=$1", schedule["bot_id"]
            )
            if role is None or bot_status in {None, "removed"}:
                await db.execute(
                    "UPDATE bot_schedules SET enabled=false,last_outcome=$2 WHERE id=$1",
                    schedule_id,
                    "owner_left" if role is None else "bot_removed",
                )
                await work.commit()
                return False
            if role not in {"admin", "owner"} or bot_status != "active":
                await db.execute(
                    "UPDATE bot_schedules SET last_outcome=$2,last_run_at=now() WHERE id=$1",
                    schedule_id,
                    "owner_not_admin" if role not in {"admin", "owner"} else "bot_paused",
                )
                await work.commit()
                return False
            verified = await self._verify_call(work, schedule, supplied_secret, body, headers or {})
            if verified is None:
                return False
            today, now = datetime.now(UTC).date(), datetime.now(UTC)
            retention = self.policy.limit("RoutineDeliveryLogDays")
            if retention < now.toordinal():
                await db.execute(
                    "DELETE FROM routine_deliveries WHERE schedule_id=$1 AND received_at<$2",
                    schedule_id,
                    now - timedelta(days=retention),
                )
            calls_today = schedule["calls_today"] if schedule["calls_day"] == today else 0
            started_today = schedule["calls_started_today"] if schedule["calls_day"] == today else 0
            hour_count = (
                schedule["calls_this_hour"]
                if schedule["call_hour_started_at"]
                and now - schedule["call_hour_started_at"] < timedelta(hours=1)
                else 0
            )
            cap = self._daily_cap(schedule)
            event_filter = cast(
                dict[str, object] | None,
                _json(
                    json.dumps(schedule["event_filter"])
                    if schedule["event_filter"] is not None
                    and not isinstance(schedule["event_filter"], str)
                    else schedule["event_filter"],
                    None,
                ),
            )
            auth = cast(
                dict[str, object] | None,
                _json(
                    json.dumps(schedule["call_auth"])
                    if schedule["call_auth"] is not None
                    and not isinstance(schedule["call_auth"], str)
                    else schedule["call_auth"],
                    None,
                ),
            )
            signed_body_hash = (
                verified.signed_body_hash
                if auth is not None and auth.get("signedContent") == "body"
                else None
            )
            repeated = None
            if signed_body_hash is not None:
                repeated = await db.fetchrow(
                    """SELECT id FROM routine_deliveries WHERE schedule_id=$1
                       AND signed_body_hash=$2 AND outcome IN ('started','filtered') LIMIT 1""",
                    schedule_id,
                    signed_body_hash,
                )
            if repeated is None:
                repeated = await db.fetchrow(
                    """SELECT id FROM routine_deliveries WHERE schedule_id=$1
                       AND delivery_id=$2 AND outcome IN ('started','filtered') LIMIT 1""",
                    schedule_id,
                    verified.delivery_id,
                )
            if repeated is not None:
                repeated_today = (
                    schedule["calls_repeated_today"] if schedule["calls_day"] == today else 0
                )
                await db.execute(
                    """UPDATE routine_deliveries SET repeat_count=repeat_count+1,last_repeated_at=$2
                       WHERE id=$1""",
                    repeated["id"],
                    now,
                )
                await db.execute(
                    """UPDATE bot_schedules SET calls_day=$2,calls_today=$3,
                       calls_repeated_today=$4 WHERE id=$1""",
                    schedule_id,
                    today,
                    calls_today + 1,
                    repeated_today + 1,
                )
                await work.commit()
                return True
            if event_filter is not None and not _event_matches(
                event_filter,
                verified.event_kind,
                cast(str | None, auth.get("repositoryPointer")) if auth else None,
                cast(str | None, auth.get("labelPointer")) if auth else None,
                body,
            ):
                filtered = schedule["calls_filtered_today"] if schedule["calls_day"] == today else 0
                await db.execute(
                    """UPDATE bot_schedules SET calls_day=$2,calls_today=$3,calls_filtered_today=$4
                       WHERE id=$1""",
                    schedule_id,
                    today,
                    calls_today + 1,
                    filtered + 1,
                )
                await db.execute(
                    """INSERT INTO routine_deliveries(id,space_id,schedule_id,delivery_id,outcome,
                       body_bytes,event_kind,signed_body_hash)
                       VALUES($1,$2,$3,$4,'filtered',$5,$6,$7)""",
                    uuid7(),
                    space_id,
                    schedule_id,
                    verified.delivery_id,
                    len(body),
                    verified.event_kind,
                    signed_body_hash,
                )
                await work.commit()
                return True
            if hour_count >= self.policy.limit("MaxCallsPerRoutinePerHour"):
                await self._refusal(
                    db, schedule, len(body), "rate_limited", "Too many calls arrived this hour."
                )
                accepted = False
            elif cap is not None and started_today >= cap:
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
                    started_today + 1,
                    now,
                    hour_count + 1,
                    run,
                    "started" if run else "waiting_for_reply",
                )
                await db.execute(
                    """INSERT INTO routine_deliveries(id,space_id,schedule_id,delivery_id,outcome,
                       body_bytes,run_id,event_kind,signed_body_hash)
                       VALUES($1,$2,$3,$4,'started',$5,$6,$7,$8)""",
                    uuid7(),
                    space_id,
                    schedule_id,
                    verified.delivery_id,
                    len(body),
                    run,
                    verified.event_kind,
                    signed_body_hash,
                )
                if self.policy.enabled("AllowInitiative"):
                    await record_event(
                        db, space_id, owner, _call_event(schedule, verified, body, now)
                    )
                accepted = True
            await work.commit()
        return accepted

    async def _verify_call(
        self,
        work: TenantWork,
        schedule: asyncpg.Record,
        supplied_secret: str | None,
        body: bytes,
        headers: Mapping[str, str],
    ) -> VerifiedCall | None:
        auth_raw = schedule["call_auth"]
        auth = cast(
            dict[str, object] | None,
            _json(
                json.dumps(auth_raw)
                if auth_raw is not None and not isinstance(auth_raw, str)
                else auth_raw,
                None,
            ),
        )
        if auth is None:
            expected = schedule["call_secret_hash"]
            actual = hashlib.sha256((supplied_secret or "").encode()).digest()
            return (
                VerifiedCall(str(uuid7()), None, None)
                if expected is not None and hmac.compare_digest(expected, actual)
                else None
            )
        if self.vault is None or schedule["call_signing_secret_id"] is None:
            return None
        try:
            secret = await self.vault.reveal(
                work,
                schedule["space_id"],
                schedule["call_signing_secret_id"],
                "routine_call_signing",
            )
        except ValueError:
            return None
        return _verify_hmac(
            auth,
            secret,
            body,
            headers,
            datetime.now(UTC),
            cast(str, schedule["call_key"]),
        )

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
        # A body is any bytes, and PostgreSQL text holds no NUL.
        text = call_body.decode("utf-8", "replace").replace("\0", "\ufffd")
        parts.append({"type": "call_body", "text": text})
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
        """The person's settings as a bot's page of an installed app asks for them."""
        async with self._scope(access).begin() as work:
            db = work.connection
            allowed = await db.fetchval(
                "SELECT initiative_allowed FROM bots WHERE NOT is_chat_host AND id=$1 AND status<>'removed'",
                bot_id,
            )
            if allowed is None:
                return None
            row, plan, day = await self._read(db, access.user_id, requested_zone)
        return self._response(allowed, row, requested_zone, plan, day)

    async def get_person(self, access: Access, requested_zone: str) -> PersonInitiativeResponse:
        async with self._scope(access).begin() as work:
            row, plan, day = await self._read(work.connection, access.user_id, requested_zone)
        leads = row is not None and row["lead_name"] is not None
        found = self._response(
            row["lead_allowed"] if row and leads else True, row, requested_zone, plan, day
        )
        return PersonInitiativeResponse(
            **dict(found),
            lead=InitiativeLeadBody(botId=row["lead_bot_id"], name=row["lead_name"])
            if row and leads
            else None,
            watched=[
                WatchedSourceBody.model_validate(source)
                for source in cast(list[object], _json(row["watched_text"] if row else None, []))
            ],
        )

    async def watch(
        self, access: Access, kind: str, body: WatchSourceRequest
    ) -> PersonInitiativeResponse | None:
        """Stops looking at the person's calendar or mail for changes, or goes on. None when the lead
        never looked at it. A stop forgets what the last read left and what no pass was given yet."""
        async with self._scope(access).begin() as work:
            db = work.connection
            # A check that is under way writes behind the same lock, and reads the stop.
            await db.execute(
                "SELECT FROM person_initiative WHERE audience_user_id=$1 FOR UPDATE", access.user_id
            )
            known = await db.fetchval(
                """UPDATE watched_sources SET seen=CASE WHEN $3 THEN seen ELSE '{}' END,
                     stopped_at=CASE WHEN NOT $3 THEN coalesce(stopped_at,now()) END
                   WHERE audience_user_id=$1 AND kind=$2 RETURNING true""",
                access.user_id,
                kind,
                body.on,
            )
            if known is None:
                return None
            if not body.on:
                await db.execute(
                    """DELETE FROM awareness_events
                       WHERE audience_user_id=$1 AND source=$2 AND handled_at IS NULL""",
                    access.user_id,
                    kind,
                )
            await work.commit()
        return await self.get_person(access, body.timeZone or "UTC")

    async def _read(
        self,
        db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        user_id: UUID,
        requested_zone: str,
    ) -> tuple[asyncpg.Record | None, items.Plan | None, budget.Day]:
        row = await db.fetchrow(
            """SELECT i.*,i.sources::text sources_text,i.quiet_hours::text quiet_text,
                 i.daily_budget::text budget_text,i.muted_topics::text muted_text,i.kinds::text kinds_text,
                 i.change_feeds::text feeds_text,
                 (SELECT jsonb_agg(jsonb_build_object('kind',w.kind,'on',w.stopped_at IS NULL) ORDER BY w.kind)
                   FROM watched_sources w WHERE w.audience_user_id=$1)::text watched_text,b.name lead_name,b.initiative_allowed lead_allowed
               FROM person_initiative i LEFT JOIN bots b ON b.id=i.lead_bot_id AND b.status<>'removed'
               WHERE i.audience_user_id=$1""",
            user_id,
        )
        plan, _ = await items.read_plan(db, user_id)
        quiet = (
            cast(dict[str, str], _json(row["quiet_text"], {})) if row and row["zone_known"] else {}
        )
        day = await budget.today(
            db,
            self.policy,
            user_id,
            row["budget_text"] if row else None,
            zone_of(quiet.get("time_zone", requested_zone)),
            datetime.now(UTC),
        )
        return row, plan, day

    def _response(
        self,
        allowed: bool,
        row: asyncpg.Record | None,
        requested_zone: str,
        stored_plan: items.Plan | None,
        day: budget.Day,
    ) -> BotInitiativeResponse:
        selected_zone = requested_zone if requested_zone else "UTC"
        try:
            selected_zone = zone(selected_zone).key
        except CronProblem:
            selected_zone = "UTC"
        quiet = {"start": "21:00", "end": "07:00", "timeZone": selected_zone}
        level, sources, muted = "draft", ["conversations", "notes", "tool_reads"], []
        kinds, feeds = {"morningBrief": True, "headsUp": True, "readyDraft": True}, []
        if row:
            level = row["level"]
            sources = cast(list[str], _json(row["sources_text"], []))
            raw_quiet = cast(dict[str, str], _json(row["quiet_text"], quiet))
            quiet = {
                "start": raw_quiet.get("start", "21:00")[:5],
                "end": raw_quiet.get("end", "07:00")[:5],
                # Until a device or the person gave a zone, the row holds only the default one.
                "timeZone": raw_quiet.get("time_zone", selected_zone)
                if row["zone_known"]
                else selected_zone,
            }
            muted = cast(list[str], _json(row["muted_text"], []))
            stored_kinds = cast(dict[str, bool], _json(row["kinds_text"], {}))
            kinds = {
                "morningBrief": stored_kinds.get("morning_brief", True),
                "headsUp": stored_kinds.get("heads_up", True),
                "readyDraft": stored_kinds.get("ready_draft", True),
                "morningOnly": stored_kinds.get("morning_only", False),
            }
            feeds = cast(list[str], _json(row["feeds_text"], []))
        plan = MemoryPlans._plan_entries(stored_plan or {})
        stop = day.stop_reason
        return BotInitiativeResponse(
            botAllowed=allowed,
            deploymentAllowed=self.policy.enabled("AllowInitiative"),
            level=level,
            sources=sources,
            quietHours=QuietHoursBody.model_validate(quiet, strict=False, extra="ignore"),
            briefTime=str(row["brief_time"])[:5] if row else "08:00",
            dailyBudget=_budget_body(day.limit),
            budgetSpent=stop is not None,
            budgetResetsAt=day.ends_at if stop is not None else None,
            budgetStopReason=stop,
            spend=InitiativeSpendBody(
                cost=day.cost,
                currency=day.currency,
                inputTokens=day.input_tokens,
                outputTokens=day.output_tokens,
                hasUnpricedCalls=day.unpriced,
                hasZeroCostCalls=day.free,
                costByCurrency=day.cost_by_currency,
            ),
            actAfterUntrusted=row["act_after_untrusted"] if row else "ask",
            mutedTopics=muted,
            kinds=InitiativeKindsBody.model_validate(kinds, strict=False, extra="ignore"),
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
        saved = await self._save(access, bot_id, body)
        return await self.get(access, bot_id, saved) if saved else None

    async def set_person(
        self, access: Access, body: UpdateInitiativeRequest
    ) -> PersonInitiativeResponse:
        saved = await self._save(access, None, body)
        return await self.get_person(access, saved or "UTC")

    async def _save(
        self, access: Access, bot_id: UUID | None, body: UpdateInitiativeRequest
    ) -> str | None:
        """Saves what the person chose, and answers their zone, or None for an unknown bot. A first
        save from a bot's page makes that bot the lead when it may be."""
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
        if body.kinds.morningOnly and not body.kinds.morningBrief:
            raise ScheduleProblem("Turn on the morning brief to get reminders only in the morning.")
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
            else now + timedelta(minutes=self.policy.limit("InitiativeCheckMinutes"))
        )
        brief_at = None if level == "off" else next_brief(brief, zone_of(quiet.timeZone), now)
        async with self._scope(access).begin() as work:
            db = work.connection
            if bot_id is not None and not await db.fetchval(
                "SELECT true FROM bots WHERE NOT is_chat_host AND id=$1 AND status<>'removed'",
                bot_id,
            ):
                return None
            self._check_limit(
                body.dailyBudget,
                await db.fetchval(
                    """SELECT settings->'max_initiative_daily_cost_cents' FROM spaces
                       WHERE id=sys.current_space()"""
                ),
            )
            await db.execute(
                """WITH forgotten AS (
                     DELETE FROM awareness_events WHERE audience_user_id=$3 AND $4='off'),
                   unseen AS (UPDATE watched_sources SET seen='{}' WHERE audience_user_id=$3 AND $4='off')
                   INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,level,sources,quiet_hours,
                   brief_time,daily_budget,next_check_at,next_brief_at,act_after_untrusted,muted_topics,kinds,dream_apply,change_feeds,
                   zone_known)
                   VALUES($1,(SELECT id FROM bots WHERE id=$2 AND status='active' AND initiative_allowed),
                   $3,$4,$5::jsonb,$6::jsonb,$7,$8::jsonb,$9,$10,$11,$12::jsonb,$13::jsonb,$14,$15::jsonb,true)
                   ON CONFLICT(space_id,audience_user_id) DO UPDATE SET level=excluded.level,
                   sources=excluded.sources,quiet_hours=excluded.quiet_hours,brief_time=excluded.brief_time,
                   daily_budget=excluded.daily_budget,next_check_at=excluded.next_check_at,next_brief_at=excluded.next_brief_at,
                   act_after_untrusted=excluded.act_after_untrusted,muted_topics=excluded.muted_topics,kinds=excluded.kinds,
                   dream_apply=excluded.dream_apply,change_feeds=excluded.change_feeds,zone_known=true,
                   events_seen_at=CASE WHEN excluded.level<>'off' THEN person_initiative.events_seen_at END,
                   updated_at=now()""",
                access.space_id,
                bot_id,
                access.user_id,
                level,
                json.dumps(sources),
                json.dumps({"start": quiet.start, "end": quiet.end, "time_zone": quiet.timeZone}),
                brief,
                _budget_json(body.dailyBudget),
                next_check,
                brief_at,
                body.actAfterUntrusted,
                json.dumps(muted),
                json.dumps(
                    {
                        "morning_brief": body.kinds.morningBrief,
                        "heads_up": body.kinds.headsUp,
                        "ready_draft": body.kinds.readyDraft,
                        "morning_only": body.kinds.morningOnly,
                    }
                ),
                body.dreamApply,
                json.dumps([str(value) for value in body.changeFeeds or []]),
            )
            await work.commit()
        return quiet.timeZone

    def _check_limit(self, chosen: DailyBudgetBody, space_most: str | None) -> None:
        highest = budget.most(self.policy, space_most)
        if highest is None or chosen.tokens is not None:
            return
        if chosen.cost is None or chosen.cost > highest:
            raise ScheduleProblem(
                f"The highest daily limit allowed here is {highest:.2f} in the price list's currency."
            )

    async def lead(
        self, access: Access, body: SetInitiativeLeadRequest
    ) -> PersonInitiativeResponse | None:
        """Makes one bot the person's lead, in place of the one that is. The next check is its."""
        if not self.policy.enabled("AllowInitiative"):
            raise ScheduleProblem("Initiative is off on this server.")
        async with self._scope(access).begin() as work:
            db = work.connection
            bot = await db.fetchrow(
                "SELECT status,initiative_allowed FROM bots WHERE NOT is_chat_host AND id=$1 AND status<>'removed'",
                body.botId,
            )
            if bot is None:
                return None
            if bot["status"] != "active":
                raise ScheduleProblem("This bot is paused. Resume it before you make it your lead.")
            if not bot["initiative_allowed"]:
                raise ScheduleProblem(
                    "Initiative is turned off for this bot, so it can't be your lead."
                )
            await db.execute(
                """INSERT INTO person_initiative(space_id,audience_user_id,next_check_at)
                   VALUES($1,$2,$3) ON CONFLICT(space_id,audience_user_id) DO NOTHING""",
                access.space_id,
                access.user_id,
                datetime.now(UTC) + timedelta(minutes=self.policy.limit("InitiativeCheckMinutes")),
            )
            if await leads.is_private(db, access.user_id, body.botId):
                raise ScheduleProblem(
                    "You keep this bot's conversations private, so it can't be your lead. "
                    "Change that on its Memory page first."
                )
            await leads.give(db, access.user_id, body.botId)
            await _take_zone(db, access.user_id, body.timeZone)
            await work.commit()
        return await self.get_person(access, body.timeZone or "UTC")

    async def pause(
        self, access: Access, bot_id: UUID, paused: bool, time_zone: str | None
    ) -> BotInitiativeResponse | None:
        existing = await self.get(access, bot_id, time_zone or "UTC")
        if existing is None:
            return None
        selected = await self._pause(access, bot_id, existing, paused, time_zone)
        return await self.get(access, bot_id, selected)

    async def pause_person(
        self, access: Access, paused: bool, time_zone: str | None
    ) -> PersonInitiativeResponse:
        existing = await self.get_person(access, time_zone or "UTC")
        return await self.get_person(
            access, await self._pause(access, None, existing, paused, time_zone)
        )

    async def _pause(
        self,
        access: Access,
        bot_id: UUID | None,
        existing: BotInitiativeResponse,
        paused: bool,
        time_zone: str | None,
    ) -> str:
        """Pauses until midnight or goes on again, and answers the zone that ends the day."""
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
                """INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,paused_until,
                   next_check_at)
                   VALUES($1,(SELECT id FROM bots WHERE id=$2 AND status='active' AND initiative_allowed),
                   $3,$4,$5) ON CONFLICT(space_id,audience_user_id)
                   DO UPDATE SET paused_until=excluded.paused_until,updated_at=now(),
                   next_check_at=CASE WHEN person_initiative.level <> 'off'
                       THEN coalesce(person_initiative.next_check_at,excluded.next_check_at)
                       ELSE person_initiative.next_check_at END""",
                access.space_id,
                bot_id,
                access.user_id,
                paused_until,
                now + timedelta(minutes=self.policy.limit("InitiativeCheckMinutes")),
            )
            await _take_zone(work.connection, access.user_id, time_zone)
            await work.commit()
        return selected


async def _take_zone(
    db: asyncpg.pool.PoolConnectionProxy[asyncpg.Record], user_id: UUID, named: str | None
) -> None:
    """Keeps the device's zone, with the first brief in it, until a device or the person gave one."""
    known = device_zone(named)
    if known is not None:
        await db.execute(
            """UPDATE person_initiative SET zone_known=true,next_brief_at=$3,
               quiet_hours=quiet_hours||jsonb_build_object('time_zone',$2::text)
               WHERE audience_user_id=$1 AND NOT zone_known""",
            user_id,
            known,
            first_brief(known, datetime.now(UTC)),
        )


def _budget_json(chosen: DailyBudgetBody) -> str:
    """The stored budget, with the cost as a JSON number that keeps every digit. Two empty amounts
    are the person's choice of no limit."""
    cost = "null" if chosen.cost is None else format(chosen.cost, "f")
    return f'{{"cost": {cost}, "tokens": {json.dumps(chosen.tokens)}}}'


def _budget_body(limit: budget.DailyLimit) -> DailyBudgetBody:
    """What holds today. A limit in tokens is shown alone, also under a highest cost."""
    return DailyBudgetBody(cost=limit.cost if limit.tokens is None else None, tokens=limit.tokens)
