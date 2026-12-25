"""Chat summaries on the v1 wire."""

from uuid import UUID

from pydantic import BaseModel


class RunFailureLimit(BaseModel):
    kind: str
    used: int
    cap: int


class RunFailure(BaseModel):
    runId: UUID
    cause: str
    reported: str
    limit: RunFailureLimit | None


class ThreadAttention(BaseModel):
    failed: bool
    hasNew: bool
    waitingForYou: bool
    lastFailure: RunFailure | None


class ThreadRunTiming(BaseModel):
    runId: UUID
    status: str
    startedAt: str | None
    finishedAt: str


class SideChatCursor(BaseModel):
    id: UUID
    lastActivityAt: str


class ThreadSummary(SideChatCursor):
    botId: UUID
    title: str | None
    isMain: bool
    isShared: bool
    isYours: bool = False
    activeRunId: UUID | None
    attention: ThreadAttention | None
    lastRunTiming: ThreadRunTiming | None
    projectId: UUID | None
    contextFromPosition: int | None


class SideChatPage(BaseModel):
    chats: list[ThreadSummary]
    older: SideChatCursor | None
