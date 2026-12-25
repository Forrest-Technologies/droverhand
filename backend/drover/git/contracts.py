from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _uuid(value: object) -> object:
    return UUID(value) if isinstance(value, str) else value


WireUuid = Annotated[UUID, BeforeValidator(_uuid)]


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class StartGitSignInRequest(WireModel):
    host: str | None = None


class CheckGitTokenRequest(WireModel):
    host: str | None = None
    token: str | None = Field(default=None, max_length=255, repr=False)


class ConnectGitAccountRequest(WireModel):
    attemptId: WireUuid
    accountId: str | None
    label: str | None = None


class GitBotAccessRequest(WireModel):
    botId: WireUuid
    access: Literal["read", "write"] | None
    repositories: list[str] | None


class SetGitAccessRequest(WireModel):
    bots: list[GitBotAccessRequest] | None


class GitSignInAccount(WireModel):
    id: str
    login: str
    kind: Literal["user", "organization"]
    connected: bool


class GitSignInStarted(WireModel):
    attemptId: WireUuid
    verificationAddress: str
    userCode: str
    expiresAt: datetime
    intervalSeconds: int


class GitSignInProgress(WireModel):
    state: Literal["waiting", "done", "refused", "expired"]
    accounts: list[GitSignInAccount]
    problem: str | None


class GitTokenChecked(WireModel):
    attemptId: WireUuid
    accounts: list[GitSignInAccount]


class GitHostSummary(WireModel):
    kind: str
    displayName: str
    gitHost: str
    setupProblem: str | None
    installAddress: str | None
    acceptsPersonalAccess: bool


class GitBotAccessResponse(WireModel):
    botId: WireUuid
    botName: str
    access: Literal["read", "write"]
    repositories: list[str]


class GitAccountResponse(WireModel):
    id: WireUuid
    host: str
    hostName: str
    login: str
    kind: Literal["user", "organization"]
    usesPersonalAccess: bool
    label: str | None
    isPersonal: bool
    connectedBy: str | None
    connectedAt: datetime
    bots: list[GitBotAccessResponse]


class GitOverview(WireModel):
    hosts: list[GitHostSummary]
    accounts: list[GitAccountResponse]
    personalAccessIsPrivate: bool = False


class GitRepositoryResponse(WireModel):
    name: str
    isPrivate: bool


class BotGitAccessResponse(WireModel):
    host: str
    hostName: str
    login: str
    access: Literal["read", "write"]
    repositories: list[str]


class FileResponse(WireModel):
    id: WireUuid
    name: str
    contentType: str
    kind: Literal["image", "text", "other"]
    size: int
    width: int | None = None
    height: int | None = None
    preview: str | None = None
    caption: str | None = None


class ExchangedFileResponse(WireModel):
    file: FileResponse
    threadId: WireUuid
    messageId: WireUuid
    inMainConversation: bool
    fromBot: bool
    sharedAt: datetime
    versionCount: int = 1
    botId: WireUuid | None = None
    botName: str | None = None


class ExchangedFilePage(WireModel):
    entries: list[ExchangedFileResponse]
    next: str | None = None


class FileVersionResponse(WireModel):
    fileId: WireUuid
    version: int
    size: int
    sha256: str
    sharedAt: datetime
    messageId: WireUuid | None = None
