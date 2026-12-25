"""Wire shapes for pages."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _uuid(value: object) -> object:
    return UUID(value) if isinstance(value, str) else value


WireUuid = Annotated[UUID, BeforeValidator(_uuid)]


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class PageListed(WireModel):
    id: WireUuid
    title: str
    kind: Literal["markdown", "board"]
    botId: WireUuid
    botName: str
    threadId: WireUuid
    version: int
    changedAt: datetime


class PageVersionListed(WireModel):
    version: int
    changedAt: datetime


class PageDetail(PageListed):
    kept: bool
    body: dict[str, Any]
    refreshNote: str | None = None
    versions: list[PageVersionListed]


class KeepPage(WireModel):
    kept: bool


class AskPage(WireModel):
    text: str | None = Field(None, max_length=4000)


class AskOpened(WireModel):
    threadId: WireUuid
    runId: WireUuid
