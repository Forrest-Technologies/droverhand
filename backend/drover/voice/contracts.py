"""Strict wire contracts for voice, avatar, phone and cellular APIs."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, StrictStr


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VoiceChoice(Wire):
    connectionId: UUID
    model: StrictStr | None = None
    voice: StrictStr | None = None


class VoiceSettingsRequest(Wire):
    listen: VoiceChoice | None = None
    speak: VoiceChoice | None = None
    live: VoiceChoice | None = None


class CellularVoiceRequest(Wire):
    choice: VoiceChoice | None = None


class SpeakRequest(Wire):
    messageId: UUID | None = None
    text: StrictStr | None = None
    voice: StrictStr | None = None
    format: StrictStr | None = None
    connectionId: UUID | None = None
    model: StrictStr | None = None


class LiveSampleRequest(Wire):
    connectionId: UUID
    model: StrictStr
    voice: StrictStr | None = None


class AvatarKeyRequest(Wire):
    apiKey: SecretStr = Field(strict=True)


class PhoneConnectionRequest(Wire):
    kind: StrictStr | None = None
    apiKey: SecretStr | None = Field(default=None, strict=True)


class PhoneKeyRequest(Wire):
    apiKey: SecretStr | None = Field(default=None, strict=True)


class CellularPoll(Wire):
    build: StrictStr
    session: UUID
    wait: StrictBool = False
    announceAsAi: StrictBool | None = None
    askBeforeContinuing: StrictBool | None = None
