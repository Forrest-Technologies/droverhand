"""Wire contracts for the bot sandbox controls."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, StrictInt, StrictStr


class SandboxInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: StrictStr
    x: StrictInt | None = None
    y: StrictInt | None = None
    button: StrictStr | None = None
    twice: StrictBool = False
    text: StrictStr | None = None
    keys: list[StrictStr] | None = None
    direction: StrictStr | None = None
    amount: StrictInt | None = None
    x2: StrictInt | None = None
    y2: StrictInt | None = None


class SandboxCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: StrictStr = ""


class SandboxTerminalOpen(BaseModel):
    model_config = ConfigDict(extra="forbid")
    columns: StrictInt = 120
    rows: StrictInt = 30


class SecretCardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    toolCallId: UUID


class SecretInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    toolCallId: UUID
    value: SecretStr = Field(strict=True)
    x: StrictInt
    y: StrictInt
