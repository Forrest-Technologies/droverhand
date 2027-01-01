"""Provider-neutral contracts for voice and phone integrations."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from drover.connectors.auth import ConnectorIdentity


@dataclass(frozen=True, slots=True)
class VoiceOption:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class SpeechRequest:
    model: str
    voice: str | None
    format: str
    text: str = field(repr=False)


class SpeechProvider(Protocol):
    async def voices(self, model: str) -> tuple[VoiceOption, ...]: ...

    async def transcribe(self, audio: bytes, media_type: str, model: str) -> str: ...

    def speak(self, request: SpeechRequest) -> AsyncGenerator[bytes]: ...

    async def live_sample(self, model: str, voice: str | None) -> bytes: ...

    async def close(self) -> None: ...


class AvatarProvider(Protocol):
    async def check_key(self, key: str) -> str | None: ...


class SimliProvider(AvatarProvider, Protocol):
    async def faces(self, key: str) -> tuple[tuple[UUID, str], ...]: ...


@dataclass(frozen=True, slots=True)
class PhoneTest:
    succeeded: bool
    failure: str | None
    message: str


@dataclass(frozen=True, slots=True)
class PhoneCallRequest:
    phone_number: str
    task: str
    voice: str | None
    max_duration_minutes: int
    first_sentence: str | None


@dataclass(frozen=True, slots=True)
class PhoneCallTurn:
    speaker: str
    text: str
    spoken_at: str | None = None


@dataclass(frozen=True, slots=True)
class PhoneCallDetails:
    call_id: str
    status: str
    completed: bool
    duration_seconds: int | None
    answered_by: str | None
    summary: str | None
    transcript: tuple[PhoneCallTurn, ...]
    connected_at: str | None = None
    end_reason: str | None = None


@dataclass(frozen=True, slots=True)
class PlacedPhoneCall:
    call_id: str
    status: str


class PhoneProvider(Protocol):
    kind: str
    display_name: str
    key_hint: str
    capabilities: tuple[str, ...]
    tools: tuple[str, ...]

    async def test(self, key: str) -> PhoneTest: ...

    async def place_call(self, key: str, request: PhoneCallRequest) -> PlacedPhoneCall: ...

    async def get_call(self, key: str, call_id: str) -> PhoneCallDetails: ...


@dataclass(frozen=True, slots=True)
class CellularOffer:
    request_id: UUID
    connector_id: UUID
    space_id: UUID
    connection_id: UUID
    model: str
    voice: str
    destination: str
    verified_build: str
    expires_at: str


class CellularSession(Protocol):
    def connect(
        self,
        identity: ConnectorIdentity,
        offer: CellularOffer,
        incoming: AsyncIterator[bytes],
    ) -> AsyncIterator[bytes]: ...


type LiveCallInput = bytes | dict[str, object]
type LiveCallOutput = bytes | dict[str, object]


class LiveCallProvider(Protocol):
    def voices(self, kind: str, model: str) -> tuple[VoiceOption, ...]: ...

    async def sample(
        self,
        space_id: UUID,
        user_id: UUID,
        connection_id: UUID,
        model: str,
        voice: str | None,
    ) -> bytes: ...

    def connect(
        self,
        space_id: UUID,
        user_id: UUID,
        thread_id: UUID,
        incoming: AsyncIterator[LiveCallInput],
    ) -> AsyncIterator[LiveCallOutput]: ...
