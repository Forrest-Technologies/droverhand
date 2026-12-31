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


class CreateBotRequest(WireModel):
    name: str | None = None
    instructions: str | None = None
    modelConnectionId: WireUuid = UUID(int=0)
    model: str | None = None
    parentBotId: WireUuid | None = None
    requestId: WireUuid | None = None


class SpriteFrameBody(WireModel):
    frame: int
    milliseconds: int
    x: float | None = 0.0
    y: float | None = 0.0
    turn: float | None = 0.0
    zoom: float | None = 1.0


class SpriteSheetBody(WireModel):
    frameWidth: int
    frameHeight: int
    states: dict[str, list[SpriteFrameBody]]


class BotCharacter(WireModel):
    family: Literal["beacon", "fox", "orbit", "sprout"]
    color: Literal["amber", "coral", "rose", "iris", "sky", "jade"]
    expression: Literal["bright", "curious", "happy", "wink"]
    tilt: Literal["left", "level", "right"]


class BotAvatarBody(WireModel):
    character: BotCharacter | None = Field(default=None, exclude_if=lambda value: value is None)
    emoji: str | None = None
    fileId: WireUuid | None = None
    sheetFileId: WireUuid | None = None
    sheet: SpriteSheetBody | None = None
    liveFace: bool = False


class ModelFallbackBody(WireModel):
    connectionId: WireUuid
    model: str


class ModelSettingsBody(WireModel):
    temperature: float | None = None
    maxOutputTokens: int | None = None
    reasoningEffort: str | None = None
    webSearch: Literal["off", "automatic", "on"] = "off"
    structuredOutput: bool = False
    imageReader: ModelFallbackBody | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    fallbacks: list[ModelFallbackBody] | None = None
    useSpaceFallbacks: bool = True


class MemorySettingsBody(WireModel):
    enabled: bool = False
    compaction: str = "summarization"
    compactAtTokens: int | None = None
    keepRecentMessages: int | None = None
    maxNoteCharacters: int | None = None
    maxNotesCharacters: int | None = None
    compactAtPercent: int | None = None
    useMemoryService: bool = True
    maxSearchResults: int | None = None
    maxSearchCharacters: int | None = None
    skillReviewMinutes: int | None = None
    skillReviewTurns: int | None = None


class MemoryServiceBody(WireModel):
    """The memory service this server uses, by the name people see, and whether it answers."""

    name: str
    working: bool
    waiting: bool = False
    """It answers and has no models to learn with, which the server owner chooses."""

    leadRecalls: bool = False
    """What it learns with this bot is given to the person's lead too, unless they keep it private."""


class ScreenReaderBody(WireModel):
    modelConnectionId: WireUuid
    model: str


class SandboxSettingsBody(WireModel):
    network: Literal["off", "allowlist", "open"] = "off"
    allowedHosts: list[str] = Field(default_factory=list)
    idleTimeoutMinutes: int | None = None
    desktop: bool = False
    screenReader: ScreenReaderBody | None = None
    size: Literal["small", "standard", "large", "custom"] | None = None
    cpu: int | None = None
    memoryMb: int | None = None


class BuildLimitsBody(WireModel):
    maxChildren: int | None = None
    maxDepthBelow: int | None = None


class RunLimitsBody(WireModel):
    maxSteps: int | None = None
    maxTokens: int | None = None
    maxDelegations: int | None = None
    maxJudgedChecks: int | None = Field(default=None, exclude_if=lambda value: value is None)


class VoiceChoiceBody(WireModel):
    connectionId: WireUuid
    model: str
    voice: str | None = None


class BotVoiceBody(WireModel):
    speak: VoiceChoiceBody | None = None
    live: VoiceChoiceBody | None = None


class BotFields(WireModel):
    id: WireUuid
    name: str
    handle: str
    instructions: str
    modelConnectionId: WireUuid
    model: str
    status: str
    parentBotId: WireUuid | None = None
    avatar: BotAvatarBody = Field(default_factory=BotAvatarBody)


class SetBotPin(WireModel):
    pinned: bool


class BotPin(WireModel):
    pinnedAt: datetime | None


class BotSummary(BotFields):
    pinnedAt: datetime | None = Field(default=None, exclude_if=lambda value: value is None)
    descriptionForBots: str
    madeByBotId: WireUuid | None = None


class BotDetail(BotFields):
    simliFaceId: WireUuid | None = Field(default=None, exclude_if=lambda value: value is None)
    talkingAvatarId: str | None = None
    descriptionForBots: str
    modelSettings: ModelSettingsBody
    memorySettings: MemorySettingsBody
    memoryService: MemoryServiceBody | None
    sandboxPolicy: str
    sandboxSettings: SandboxSettingsBody
    sandboxSharedWith: list[WireUuid]
    depth: int
    buildLimits: BuildLimitsBody
    runLimits: RunLimitsBody
    createdByUserId: WireUuid | None
    createdByBotId: WireUuid | None
    handleChosen: bool
    acceptsBotRequests: bool
    suggestRules: bool
    initiativeAllowed: bool
    voice: BotVoiceBody | None
    ignoresSpaceInstructions: bool
    approvalLevel: str


class UpdateBotRequest(WireModel):
    simliFaceId: str | None = None
    talkingAvatarId: str | None = None
    name: str | None = None
    handle: str | None = None
    avatar: BotAvatarBody | None = None
    descriptionForBots: str | None = None
    instructions: str | None = None
    modelConnectionId: WireUuid | None = None
    model: str | None = None
    modelSettings: ModelSettingsBody | None = None
    memorySettings: MemorySettingsBody | None = None
    sandboxPolicy: str | None = None
    sandboxSettings: SandboxSettingsBody | None = None
    sandboxSharedWith: list[WireUuid] | None = None
    buildLimits: BuildLimitsBody | None = None
    runLimits: RunLimitsBody | None = None
    handleFollowsName: bool | None = None
    acceptsBotRequests: bool | None = None
    suggestRules: bool | None = None
    initiativeAllowed: bool | None = None
    voice: BotVoiceBody | None = None
    ignoresSpaceInstructions: bool | None = None
    approvalLevel: str | None = None


class MoveBotRequest(WireModel):
    parentBotId: WireUuid | None = None


class SetToolGrantRequest(WireModel):
    grant: Literal["off", "ask", "allow"] | None = None


class ToolGrantChange(WireModel):
    toolId: WireUuid
    grant: Literal["off", "ask", "allow"] | None = None


class SetToolGrantsRequest(WireModel):
    grants: list[ToolGrantChange] = Field(default_factory=list)


class ToolDefinitionSnapshot(WireModel):
    title: str | None
    description: str
    inputSchema: str
    # Absent on snapshots taken before the hint was kept. Never guess it.
    serverHint: str | None = Field(default=None, exclude_if=lambda value: value is None)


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


class StarterListing(WireModel):
    id: str
    name: str
    purpose: str


class StarterSkill(WireModel):
    name: str
    description: str
    steps: str


class StarterRoutine(WireModel):
    cron: str
    timeZone: str
    prompt: str
    threadMode: str
    enabled: bool


class StarterPreview(StarterListing):
    instructions: str
    skill: StarterSkill
    routine: StarterRoutine


class CreateFromTemplate(WireModel):
    name: str | None = None
    modelConnectionId: WireUuid = UUID(int=0)
    model: str | None = None
    timeZone: str | None = None
    parentBotId: WireUuid | None = None
    requestId: WireUuid | None = None


class CreateFromTemplateResult(WireModel):
    bot: BotSummary
    skillId: WireUuid
    scheduleId: WireUuid
    scheduleEnabled: bool
