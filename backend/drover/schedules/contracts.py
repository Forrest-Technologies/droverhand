from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer

from drover.memory.contracts import PlanEntryBody
from drover.schedules.budget import BudgetStop
from drover.timestamps import format_offset


def _uuid(value: object) -> object:
    return UUID(value) if isinstance(value, str) else value


def _datetime(value: object) -> object:
    return datetime.fromisoformat(value) if isinstance(value, str) else value


_DECIMAL_TEXT = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")


def _decimal(value: object) -> object:
    """A JSON number, or the contract's decimal string, as the Decimal that was written."""
    if type(value) is float:
        return Decimal(str(value))
    if type(value) is int:
        value = str(value)
    # The length bound keeps every accepted amount within what the numeric answer can hold.
    if isinstance(value, str) and len(value) <= 64 and _DECIMAL_TEXT.fullmatch(value):
        return Decimal(value)
    return value


WireCost = Annotated[
    Decimal,
    BeforeValidator(_decimal),
    PlainSerializer(float, return_type=float, when_used="json"),
]
WireUuid = Annotated[UUID, BeforeValidator(_uuid)]
WireDatetime = Annotated[
    datetime,
    BeforeValidator(_datetime),
    PlainSerializer(format_offset, return_type=str, when_used="json"),
]


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class RoutineCallAuthRequest(WireModel):
    secret: str | None = None
    preset: str | None = None
    scheme: str | None = None
    signatureHeader: str | None = None
    prefix: str | None = None
    encoding: str | None = None
    signedContent: str | None = None
    timestampHeader: str | None = None
    toleranceSeconds: int | None = None
    deliveryIdHeader: str | None = None
    eventHeader: str | None = None
    repositoryPointer: str | None = None
    labelPointer: str | None = None
    keyEncoding: str | None = None


class RoutineCallAuth(WireModel):
    preset: str | None = None
    scheme: str | None = None
    signatureHeader: str | None = None
    prefix: str | None = None
    encoding: str | None = None
    signedContent: str | None = None
    timestampHeader: str | None = None
    toleranceSeconds: int | None = None
    deliveryIdHeader: str | None = None
    eventHeader: str | None = None
    repositoryPointer: str | None = None
    labelPointer: str | None = None
    keyEncoding: str | None = None


class EventField(WireModel):
    pointer: str
    values: list[str | None]


class RoutineEventFilter(WireModel):
    kinds: list[str | None] | None = None
    repositories: list[str | None] | None = None
    labels: list[str | None] | None = None
    fields: list[EventField] | None = None
    contains: list[str | None] | None = None


class BotScheduleBody(WireModel):
    cron: str | None = None
    timeZone: str | None = None
    prompt: str | None = None
    threadMode: str | None = None
    enabled: bool = False
    trigger: str | None = None
    callAuth: RoutineCallAuthRequest | None = None
    eventFilter: RoutineEventFilter | None = None
    maxCallsPerDay: int | None = None
    clearMaxCallsPerDay: bool = False


class RoutineCallRefusal(WireModel):
    at: WireDatetime
    reason: str


class BotScheduleResponse(WireModel):
    id: WireUuid
    botId: WireUuid
    ownerUserId: WireUuid
    cron: str
    timeZone: str
    prompt: str
    threadMode: str
    enabled: bool
    nextRunAt: WireDatetime | None
    lastRunId: WireUuid | None = None
    lastRunAt: WireDatetime | None = None
    lastOutcome: str | None = None
    lastThreadId: WireUuid | None = None
    lastReason: str | None = None
    trigger: str = "time"
    callPath: str | None = None
    callsDay: date | None = None
    callsToday: int = 0
    callsRefusedToday: int = 0
    callSecret: str | None = None
    callAuth: RoutineCallAuth | None = None
    eventFilter: RoutineEventFilter | None = None
    acceptingCalls: bool = True
    maxCallsPerDay: int | None = None
    callsADayCap: int | None = None
    callsStartedToday: int = 0
    callsFilteredToday: int = 0
    callsRepeatedToday: int = 0
    lastRefusal: RoutineCallRefusal | None = None


class ScheduleCheckBody(WireModel):
    cron: str | None = None
    timeZone: str | None = None
    scheduleId: WireUuid | None = None
    enabled: bool | None = None


class ScheduleCheckResponse(WireModel):
    problem: str | None
    next: list[WireDatetime]


class SchedulePage(WireModel):
    schedules: list[BotScheduleResponse]
    next: WireUuid | None


class ScheduleRunOnceResponse(WireModel):
    threadId: WireUuid
    runId: WireUuid | None


class RoutineOptionsResponse(WireModel):
    allowCalls: bool
    maxCallBodyBytes: int | None
    maxCallsPerHour: int | None
    callsADayCap: int | None = None


class ScheduleAcceptingCallsBody(WireModel):
    acceptingCalls: bool


class SpaceRoutineCallLimitBody(WireModel):
    maxCallsPerDay: int | None


class RoutineDeliveryResponse(WireModel):
    id: WireUuid
    receivedAt: WireDatetime
    eventKind: str | None
    deliveryId: str | None
    outcome: str
    reason: str | None
    bodyBytes: int
    runId: WireUuid | None
    repeatCount: int
    lastRepeatedAt: WireDatetime | None


class RoutineDeliveryCursor(WireModel):
    receivedAt: WireDatetime
    id: WireUuid


class RoutineDeliveryPage(WireModel):
    deliveries: list[RoutineDeliveryResponse]
    retentionDays: int
    next: RoutineDeliveryCursor | None


class QuietHoursBody(WireModel):
    start: str
    end: str
    timeZone: str


def _token_count(value: object) -> object:
    if isinstance(value, str) and len(value) <= 19 and re.fullmatch(r"[1-9][0-9]*", value):
        return int(value)
    return value


class DailyBudgetBody(WireModel):
    cost: WireCost | None = None
    tokens: Annotated[int, BeforeValidator(_token_count), Field(le=2**63 - 1)] | None = None


class InitiativeKindsBody(WireModel):
    morningBrief: bool = True
    headsUp: bool = True
    readyDraft: bool = True
    morningOnly: bool = False


class InitiativeSpendBody(WireModel):
    cost: WireCost | None
    currency: str
    inputTokens: int
    outputTokens: int
    hasUnpricedCalls: bool
    hasZeroCostCalls: bool = False
    costByCurrency: dict[str, WireCost] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class FeedChoiceBody(WireModel):
    toolId: WireUuid
    name: str
    connection: str
    selected: bool


class BotInitiativeResponse(WireModel):
    botAllowed: bool
    deploymentAllowed: bool
    level: str
    sources: list[str]
    quietHours: QuietHoursBody
    briefTime: str
    dailyBudget: DailyBudgetBody
    budgetSpent: bool
    spend: InitiativeSpendBody
    actAfterUntrusted: str
    mutedTopics: list[str]
    kinds: InitiativeKindsBody
    dreamApply: str
    plan: list[PlanEntryBody]
    nextCheckAt: WireDatetime | None = None
    nextBriefAt: WireDatetime | None = None
    pausedUntil: WireDatetime | None = None
    lastPassAt: WireDatetime | None = None
    changeFeeds: list[FeedChoiceBody] | None = None
    lastBriefAt: WireDatetime | None = None
    lastBriefSent: bool | None = None
    budgetResetsAt: WireDatetime | None = None
    budgetStopReason: BudgetStop | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class InitiativeLeadBody(WireModel):
    botId: WireUuid
    name: str


class WatchedSourceBody(WireModel):
    kind: str
    on: bool


class PersonInitiativeResponse(BotInitiativeResponse):
    """What the person chose for all their bots. ``lead`` is null when no bot thinks ahead for them,
    and ``botAllowed`` is about the lead. ``watched`` lists their calendar and mail when the lead looks
    at them for changes, or did until the person stopped it."""

    lead: InitiativeLeadBody | None = None
    watched: list[WatchedSourceBody] | None = None


class WatchSourceRequest(WireModel):
    on: bool
    timeZone: str | None = None


class SetInitiativeLeadRequest(WireModel):
    botId: WireUuid
    timeZone: str | None = None


class UpdateInitiativeRequest(WireModel):
    level: str | None = None
    sources: list[str | None] | None = None
    quietHours: QuietHoursBody | None = None
    briefTime: str | None = None
    dailyBudget: DailyBudgetBody | None = None
    actAfterUntrusted: str | None = None
    mutedTopics: list[str | None] | None = None
    kinds: InitiativeKindsBody | None = None
    dreamApply: str | None = None
    changeFeeds: list[WireUuid] | None = None


class PauseInitiativeRequest(WireModel):
    paused: bool = False
    timeZone: str | None = None


class TimeZoneChoice(WireModel):
    id: str
    offsetMinutes: int


class RoutineCallPreset(WireModel):
    id: str
    name: str
    auth: RoutineCallAuth


class CallBody(WireModel):
    body: bytes = Field(repr=False)


class ActivitySource(WireModel):
    label: str
    threadId: UUID | None
    messageId: UUID | None


class TrackedItem(WireModel):
    id: UUID
    title: str
    kind: str
    state: str
    due: WireDatetime | None
    nextCheckAt: WireDatetime | None
    noticedBy: str | None
    sources: list[ActivitySource]


class ActivityCost(WireModel):
    currency: str
    amount: WireCost
    unpriced: bool


class ActivityLine(WireModel):
    id: UUID
    at: WireDatetime
    kind: str
    reason: str
    bot: str | None
    costs: list[ActivityCost]
    items: list[TrackedItem]
    dreamId: UUID | None
    messageId: UUID | None
    threadId: UUID | None


class LeadActivity(WireModel):
    items: list[TrackedItem]
    activity: list[ActivityLine]
