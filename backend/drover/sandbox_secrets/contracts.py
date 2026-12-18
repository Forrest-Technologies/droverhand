"""Wire contracts for sandbox secrets; values are input-only and redact their repr."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, StrictStr


class SecretInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateSandboxSecret(SecretInput):
    name: StrictStr = ""
    description: StrictStr | None = None
    value: SecretStr = Field(default_factory=lambda: SecretStr(""), strict=True)
    mode: StrictStr = ""
    hosts: list[StrictStr] | None = None
    allowInQuery: StrictBool = False
    allowInBody: StrictBool = False
    scope: StrictStr = ""
    botIds: list[UUID] | None = None
    projectId: UUID | None = None
    confirmRawMode: StrictBool = False


class RotateSandboxSecret(SecretInput):
    value: SecretStr = Field(default_factory=lambda: SecretStr(""), strict=True)


class ChangeSandboxSecretScope(SecretInput):
    scope: StrictStr = ""
    botIds: list[UUID] | None = None
    projectId: UUID | None = None
    confirmRawMode: StrictBool = False


class ChangeSandboxSecretBinding(SecretInput):
    mode: StrictStr = ""
    hosts: list[StrictStr] | None = None
    allowInQuery: StrictBool = False
    allowInBody: StrictBool = False
    confirmRawMode: StrictBool = False


class ChangeSandboxSecretDescription(SecretInput):
    description: StrictStr | None = None
