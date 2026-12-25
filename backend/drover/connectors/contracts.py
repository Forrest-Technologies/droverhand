from __future__ import annotations

import binascii
from base64 import b64decode
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool


def _uuid(value: object) -> object:
    return UUID(value) if isinstance(value, str) else value


WireUuid = Annotated[UUID, BeforeValidator(_uuid)]


def _bytes(value: object) -> object:
    if not isinstance(value, str):
        return value
    if len(value) > 5_600_000:
        raise ValueError("The picture is too large.")
    try:
        return b64decode(value, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("The picture is not valid base64.") from error


WireBytes = Annotated[bytes, BeforeValidator(_bytes)]


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class ConnectorFolder(WireModel):
    name: str
    path: str


class ConnectorScreen(WireModel):
    width: int
    height: int
    platform: Literal["windows", "macos", "linux", "android"]


class ConnectorBot(WireModel):
    id: WireUuid
    name: str


class ConnectorSummary(WireModel):
    id: WireUuid
    name: str
    platform: str
    version: str | None
    folders: list[ConnectorFolder]
    agents: list[str]
    allowRoutines: bool
    allowShared: bool
    connected: bool
    lastSeenAt: datetime | None
    pairedAt: datetime
    screen: ConnectorScreen | None = None
    onlyChosenBots: bool = False
    chosenBots: list[ConnectorBot] = Field(default_factory=list)


class ConnectorBotsRequest(WireModel):
    onlyChosenBots: StrictBool
    botIds: list[WireUuid]


class ConnectorPairingResponse(WireModel):
    connectorId: WireUuid
    code: str = Field(repr=False)
    expiresAt: datetime


class PairConnectorRequest(WireModel):
    code: str = Field(max_length=64, repr=False)
    name: str
    platform: str
    version: str | None = None


class ConnectorRefreshRequest(WireModel):
    refreshToken: str = Field(max_length=4096, repr=False)


class ConnectorStateRequest(WireModel):
    folders: list[ConnectorFolder]
    agents: list[str]
    version: str | None
    allowRoutines: StrictBool
    allowShared: StrictBool
    screen: ConnectorScreen | None = None
    browserEnabled: StrictBool = False


class ConnectorJobAssignment(WireModel):
    id: WireUuid
    claimId: WireUuid
    kind: str
    request: object
    unattended: bool
    shared: bool
    leaseExpiresAt: datetime


class ConnectorJobHeartbeatRequest(WireModel):
    claimId: WireUuid


class ConnectorJobHeartbeatResponse(WireModel):
    cancel: bool


class ConnectorJobOutputRequest(WireModel):
    claimId: WireUuid
    stream: str
    text: str


class ConnectorJobResultRequest(WireModel):
    claimId: WireUuid
    result: object
    isError: StrictBool = False
    picture: WireBytes | None = None


class ConnectorJobFrameRequest(WireModel):
    claimId: WireUuid
    picture: WireBytes


class FastComputerUseSetting(WireModel):
    enabled: StrictBool


class ToolHandbackRequest(WireModel):
    done: StrictBool
    note: str | None = None
