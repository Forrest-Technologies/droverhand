from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _uuid(value: object) -> object:
    return UUID(value) if isinstance(value, str) else value


WireUuid = Annotated[UUID, BeforeValidator(_uuid)]


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class CreateBotRequest(WireModel):
    name: str | None = None
    instructions: str | None = None
    modelConnectionId: WireUuid
    model: str | None = None
    parentBotId: WireUuid | None = None
    requestId: WireUuid | None = None


class BotSummary(WireModel):
    id: WireUuid
    name: str
    handle: str
    instructions: str
    modelConnectionId: WireUuid
    model: str
    status: str
    parentBotId: WireUuid | None = None
    madeByBotId: WireUuid | None = None
    avatar: dict[str, object] = Field(default_factory=dict)


class BotDetail(BotSummary):
    descriptionForBots: str
    modelSettings: dict[str, object]
    memorySettings: dict[str, object]
    sandboxPolicy: str
    sandboxSettings: dict[str, object]
    sandboxSharedWith: list[WireUuid]
    depth: int
    buildLimits: dict[str, object]
    runLimits: dict[str, object]
    createdByUserId: WireUuid | None
    createdByBotId: WireUuid | None
    handleChosen: bool
    acceptsBotRequests: bool
    suggestRules: bool
    initiativeAllowed: bool
    voice: dict[str, object] | None
    ignoresSpaceInstructions: bool
    approvalLevel: str


class UpdateBotRequest(WireModel):
    name: str | None = None
    handle: str | None = None
    avatar: dict[str, object] | None = None
    descriptionForBots: str | None = None
    instructions: str | None = None
    modelConnectionId: WireUuid | None = None
    model: str | None = None
    modelSettings: dict[str, object] | None = None
    memorySettings: dict[str, object] | None = None
    sandboxPolicy: str | None = None
    sandboxSettings: dict[str, object] | None = None
    sandboxSharedWith: list[WireUuid] | None = None
    buildLimits: dict[str, object] | None = None
    runLimits: dict[str, object] | None = None
    handleFollowsName: bool | None = None
    acceptsBotRequests: bool | None = None
    suggestRules: bool | None = None
    initiativeAllowed: bool | None = None
    voice: dict[str, object] | None = None
    ignoresSpaceInstructions: bool | None = None
    approvalLevel: str | None = None


class MoveBotRequest(WireModel):
    parentBotId: WireUuid | None = None


class SetToolGrantRequest(WireModel):
    grant: Literal["off", "ask", "allow"] | None


class ToolGrantChange(WireModel):
    toolId: WireUuid
    grant: Literal["off", "ask", "allow"] | None


class SetToolGrantsRequest(WireModel):
    grants: list[ToolGrantChange]


class ToolDefinitionSnapshot(WireModel):
    title: str | None
    description: str
    inputSchema: dict[str, object]


class BotToolEntry(WireModel):
    toolId: WireUuid
    name: str
    title: str
    description: str
    source: Literal["builtin", "connection"]
    connectionId: WireUuid | None
    connectionName: str | None
    sensitivity: str
    grant: Literal["off", "ask", "allow"]
    ceiling: Literal["off", "ask", "allow"]
    ceilingBotName: str | None
    state: str
    alwaysAsks: bool = False
    needsReview: bool = False
    definitionHash: str = ""
    reviewed: ToolDefinitionSnapshot | None = None
    setup: str | None = None
