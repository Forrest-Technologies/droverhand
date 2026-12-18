"""Wire contracts for durable run reads."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_serializer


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
    startedAt: datetime | None
    finishedAt: datetime | None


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
    startedAt: datetime | None
    finishedAt: datetime | None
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
    since: datetime | None


class WaitingPage(WireModel):
    calls: list[WaitingOnCaller]
    next: str | None


class RunEvent(WireModel):
    seq: int
    runId: UUID
    type: str
    data: str
    createdAt: datetime


class UserSignal(WireModel):
    kind: str
    threadId: UUID | None = None
    runId: UUID | None = None
    messageId: UUID | None = None
