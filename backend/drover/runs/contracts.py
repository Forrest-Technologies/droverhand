"""Wire contracts for durable run reads."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, PlainSerializer, field_serializer

from drover.timestamps import format_offset

Offset = Annotated[datetime, PlainSerializer(format_offset, return_type=str, when_used="json")]


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True)


class RunProblem(WireModel):
    kind: str
    message: str


class UsageTotals(WireModel):
    input: int
    output: int
    cached: int
    cost: Decimal

    @field_serializer("cost", when_used="json")
    def serialize_cost(self, value: Decimal) -> float:
        return float(value)


class RunSummary(WireModel):
    id: UUID
    threadId: UUID
    botId: UUID
    rootRunId: UUID
    status: str
    statusReason: str | None
    error: RunProblem | None
    attempt: int
    lastEventSeq: int
    usage: UsageTotals
    startedAt: Offset | None
    finishedAt: Offset | None


class RunRow(WireModel):
    id: UUID
    threadId: UUID
    botId: UUID
    botName: str
    status: str
    statusReason: str | None
    error: RunProblem | None
    started: str
    scheduleId: UUID | None
    asked: str | None
    startedAt: Offset | None
    finishedAt: Offset | None
    waitingForCaller: bool


class RunPage(WireModel):
    runs: list[RunRow]
    next: UUID | None


class WaitingOnCaller(WireModel):
    id: UUID
    runId: UUID
    rootRunId: UUID
    threadId: UUID
    botId: UUID
    botName: str
    toolName: str
    toolTitle: str | None
    arguments: str
    kind: Literal["approval", "takeover", "secret"]
    since: Offset | None


class WaitingPage(WireModel):
    calls: list[WaitingOnCaller]
    next: str | None


class RunEvent(WireModel):
    seq: int
    runId: UUID
    type: str
    data: str
    createdAt: Offset


class UserSignal(WireModel):
    kind: str
    threadId: UUID | None = None
    runId: UUID | None = None
    messageId: UUID | None = None


class QuotaWindow(WireModel):
    label: str
    checkedAt: str
    resetsAt: str | None
    remainingPercent: float | None
    remaining: int | None
    maximum: int | None


class ProviderLimits(WireModel):
    id: UUID
    provider: str
    connection: str
    personal: bool
    model: str | None
    windows: list[QuotaWindow]
    refresh: Literal["live", "partial", "runs", "unavailable"]
