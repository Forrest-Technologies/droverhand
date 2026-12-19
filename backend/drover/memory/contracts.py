from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict


def _uuid(value: object) -> object:
    return UUID(value) if isinstance(value, str) else value


def _datetime(value: object) -> object:
    return datetime.fromisoformat(value) if isinstance(value, str) else value


WireUuid = Annotated[UUID, BeforeValidator(_uuid)]
WireDatetime = Annotated[datetime, BeforeValidator(_datetime)]


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class MemoryNoteOrigin(WireModel):
    threadId: WireUuid
    messageId: WireUuid
    isMain: bool


class MemoryNoteResponse(WireModel):
    id: WireUuid
    text: str
    writtenBy: Literal["bot", "person"]
    changedAt: WireDatetime
    origin: MemoryNoteOrigin | None = None


class BotMemoryResponse(WireModel):
    enabled: bool
    nearlyFull: bool
    notes: list[MemoryNoteResponse]


class WriteNoteRequest(WireModel):
    text: str | None = None


class ForgetNoteRequest(WireModel):
    text: str | None = None


class RestoreNoteRequest(WireModel):
    undo: str | None = None


class RemovedNoteResponse(WireModel):
    id: WireUuid
    undo: str
    undoUntil: WireDatetime


class PlanEntryBody(WireModel):
    id: WireUuid
    list: Literal["goals", "upcoming", "loops", "ideas"]
    text: str
    due: WireDatetime | None
    source: str
    sourceRef: str | None
    updatedAt: WireDatetime


class AddPlanEntryRequest(WireModel):
    list: str
    text: str
    due: WireDatetime | None = None


class ChangePlanEntryRequest(AddPlanEntryRequest):
    clearDue: bool = False
