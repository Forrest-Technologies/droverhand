"""Wire shapes for the files library."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict


def _uuid(value: object) -> object:
    return UUID(value) if isinstance(value, str) else value


WireUuid = Annotated[UUID, BeforeValidator(_uuid)]


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class LibraryFileResponse(WireModel):
    id: WireUuid
    name: str
    contentType: str
    kind: Literal["image", "text", "other"]
    size: int
    width: int | None = None
    height: int | None = None
    preview: str | None = None
    caption: str | None = None


class LibraryEntryResponse(WireModel):
    file: LibraryFileResponse
    versionCount: int
    threadId: WireUuid
    messageId: WireUuid
    inMainConversation: bool
    botId: WireUuid
    botName: str
    fromBot: bool
    sharedAt: datetime


class LibraryPageResponse(WireModel):
    entries: list[LibraryEntryResponse]
    next: str | None = None


class FileVersionResponse(WireModel):
    fileId: WireUuid
    version: int
    size: int
    sha256: str
    sharedAt: datetime
    messageId: WireUuid | None = None
