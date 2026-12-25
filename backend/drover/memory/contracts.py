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


class BotMemoryNote(MemoryNoteResponse):
    given: bool
    """Whether the bot's next run is given this note, or it is one of those that do not fit."""


class BotMemoryResponse(WireModel):
    enabled: bool
    nearlyFull: bool
    givenCharacters: int
    allowanceCharacters: int
    notes: list[BotMemoryNote]
    keptPrivate: bool = False
    """The person's other bots are not told what is open from conversations with this one."""


class KeepPrivateRequest(WireModel):
    private: bool
    removeShared: bool = False
    """Also remove what this bot already told the person's other bots."""


class ChatNotePreference(WireModel):
    savesChatNotesWithoutAsking: bool


class SharedNote(MemoryNoteResponse):
    tainted: bool


class SharedMemoryResponse(ChatNotePreference):
    notes: list[SharedNote]
    used: int
    limit: int


class ChangeSharedNoteRequest(WireModel):
    text: str
    expectedUpdatedAt: WireDatetime


class ImportCandidate(WireModel):
    text: str
    fits: bool


class ImportProposalResponse(WireModel):
    candidates: list[ImportCandidate]
    maxNoteCharacters: int | None
    """The most characters one note may hold here, or none for no limit."""


class SaveImportRequest(WireModel):
    target: str
    texts: list[str]


class RefusedImport(WireModel):
    text: str
    reason: str


class SaveImportResponse(WireModel):
    saved: list[MemoryNoteResponse]
    refused: list[RefusedImport]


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
