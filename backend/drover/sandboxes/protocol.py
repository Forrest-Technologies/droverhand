"""Provider-neutral sandbox transport. Concrete adapters remain outside the API process."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Literal, Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class Capabilities:
    desktop: bool
    networks: frozenset[str] = frozenset({"off"})
    pause_keeps_processes: bool = True
    pauses_on_own: bool = False
    hard_boundary: bool = True
    cpu_at_create: bool = False
    memory_at_create: bool = False
    can_lock_egress: bool = False


@dataclass(frozen=True, slots=True)
class Handle:
    provider_id: str
    space_id: UUID
    group_id: UUID
    access_token: str = field(repr=False)
    was_paused: bool = False
    # The call is a bot's own work. Before it does anything, the provider lets go of every
    # mouse button the sandbox itself records as held, inside the same call, and raises
    # ``HeldButtonsError`` without doing the work when one cannot be let go of. Bots run in
    # another process than the one that noted the press, so only the sandbox knows.
    for_bot: bool = False


@dataclass(frozen=True, slots=True)
class Spec:
    space_id: UUID
    group_id: UUID
    idempotency_key: UUID
    network: str
    allowed_hosts: tuple[str, ...]
    image: str | None
    desktop: bool
    cpu: int | None
    memory_mb: int | None
    idle_seconds: int
    environment: Mapping[str, str] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class Command:
    program: str
    arguments: tuple[str, ...]
    timeout_seconds: int
    stdin: bytes | None = field(default=None, repr=False)
    working_directory: str | None = None
    environment: Mapping[str, str] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class Output:
    stream: str
    data: bytes = b""
    exit_code: int | None = None
    timed_out: bool = False


@dataclass(frozen=True, slots=True)
class Picture:
    png: bytes = field(repr=False)
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class SecretPayload:
    value: str = field(repr=False)
    x: int = 0
    y: int = 0
    submit: bool = False


class HeldButtonsError(RuntimeError):
    """A call made for a bot did nothing: a held mouse button could not be let go of first."""

    def __init__(self) -> None:
        super().__init__("A held mouse button could not be let go of.")


class SandboxGoneError(RuntimeError):
    """The provider no longer has the sandbox the handle names, so its display is gone too."""


ProviderState = Literal["running", "stopped", "gone"]


class SandboxProvider(Protocol):
    kind: str
    capabilities: Capabilities

    async def create(self, spec: Spec) -> Handle: ...

    async def pause(self, handle: Handle) -> None: ...

    async def resume(self, handle: Handle, idle_seconds: int) -> Handle: ...

    async def restart(self, handle: Handle, idle_seconds: int) -> Handle: ...

    async def destroy(self, handle: Handle) -> None: ...

    async def set_network_policy(
        self,
        handle: Handle,
        network: str,
        allowed_hosts: tuple[str, ...],
    ) -> Handle: ...

    async def describe(self, handle: Handle) -> ProviderState:
        """What the provider says of this exact sandbox now. It wakes nothing and changes nothing."""
        ...

    def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]: ...

    async def screen(self, handle: Handle) -> Picture: ...

    async def input(self, handle: Handle, action: Mapping[str, object]) -> None: ...

    async def secret_input(self, handle: Handle, payload: SecretPayload) -> None: ...
