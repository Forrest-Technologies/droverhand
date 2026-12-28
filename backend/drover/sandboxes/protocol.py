"""Provider-neutral sandbox transport. Concrete adapters remain outside the API process."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable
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
    terminal: bool = False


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
    # another process than the one that noted the press, so only the sandbox knows. The call
    # reports the buttons it let go of (see ``LetGo``), and nothing else counts as let go.
    for_bot: bool = False
    # Recomputed from the owner's current policy when acquiring an existing sandbox.
    recovery_spec: Spec | None = field(default=None, repr=False, compare=False)
    # Only populated when loading an existing sandbox and its token from tenant storage.
    stored_key: UUID | None = field(default=None, repr=False, compare=False)


Button = Literal["left", "middle", "right"]
LetGo = tuple[Button, ...]
"""The mouse buttons a call let go of because the sandbox recorded them as held. A bot's call
reports what its wrapper lifted before the work; a lift with ``recorded`` reports the button
when the sandbox still recorded it. The server strikes out its own record of those presses only.
"""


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
    """One frame of a command: ``stdout``, ``stderr``, ``exit``, or, first and only for a bot's
    call that let go of held buttons, ``let_go`` with those ``buttons``."""

    stream: str
    data: bytes = b""
    exit_code: int | None = None
    timed_out: bool = False
    buttons: LetGo = ()


@dataclass(frozen=True, slots=True)
class Picture:
    png: bytes = field(repr=False)
    width: int
    height: int
    let_go: LetGo = ()


@dataclass(frozen=True, slots=True)
class SecretPayload:
    value: str = field(repr=False)
    x: int = 0
    y: int = 0
    submit: bool = False


@dataclass(frozen=True, slots=True)
class TerminalSize:
    columns: int
    rows: int


@dataclass(frozen=True, slots=True)
class TerminalRequest:
    """A shell on a pseudo-terminal. The program is the provider's login shell."""

    size: TerminalSize
    working_directory: str | None = None


@dataclass(frozen=True, slots=True)
class TerminalEvent:
    """One frame of a terminal: ``started``, ``data``, or ``exit``."""

    kind: str
    terminal_id: str = ""
    data: bytes = b""
    exit_code: int | None = None


class SandboxFailure(StrEnum):
    """SandboxFailure.cs: why a provider refused or failed, in terms every adapter shares."""

    INVALID_KEY = "invalid_key"
    NOT_FOUND = "not_found"
    HANDLE_MISMATCH = "handle_mismatch"
    UNAUTHORIZED = "unauthorized"
    NOT_RUNNING = "not_running"
    CONFLICT = "conflict"
    FORBIDDEN = "forbidden"
    RETRY_LATER = "retry_later"
    RATE_LIMITED = "rate_limited"
    QUOTA_EXCEEDED = "quota_exceeded"
    REJECTED = "rejected"
    NOT_SUPPORTED = "not_supported"
    TOO_LARGE = "too_large"
    TIMED_OUT = "timed_out"
    UNAVAILABLE = "unavailable"


class SandboxProviderError(RuntimeError):
    """SandboxProviderException: a provider's refusal or failure and its kind. The message is for
    people and never holds a token."""

    def __init__(self, message: str, failure: SandboxFailure = SandboxFailure.UNAVAILABLE) -> None:
        super().__init__(message)
        self.failure = failure


class HeldButtonsError(RuntimeError):
    """A call made for a bot did nothing: a held mouse button could not be let go of first."""

    def __init__(self) -> None:
        super().__init__("A held mouse button could not be let go of.")


class SandboxGoneError(RuntimeError):
    """The provider no longer has the sandbox the handle names, so its display is gone too."""


class SandboxPathMissingError(RuntimeError):
    """The sandbox is there, but the file or folder a file call named is not."""


ProviderState = Literal["running", "stopped", "gone"]


@dataclass(frozen=True, slots=True)
class SandboxInfo:
    """ProviderSandboxInfo: the state of one sandbox at the provider, and when the provider will
    pause or stop it on its own, when it says (``None`` for a provider with no timer)."""

    state: ProviderState
    ends_at: datetime | None = None


EntryKind = Literal["file", "directory", "symlink", "other"]


@dataclass(frozen=True, slots=True)
class Entry:
    """SandboxEntry: one entry directly inside a folder."""

    name: str
    path: str
    kind: EntryKind
    size: int
    modified_at: datetime | None


@runtime_checkable
class SandboxReadiness(Protocol):
    """ISandboxReadiness: a provider that can say, without making a sandbox, why it cannot be
    used right now. A provider whose only dependency is a remote service with a key has nothing
    to add and does not implement it."""

    async def problem(self) -> str | None: ...


@runtime_checkable
class SandboxWakeCheck(Protocol):
    """Providers whose containers can stop independently of the recorded power state."""

    async def needs_wake(self, handle: Handle) -> bool: ...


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

    async def describe(self, handle: Handle) -> SandboxInfo:
        """What the provider says of this exact sandbox now. It wakes nothing and changes nothing."""
        ...

    def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]: ...

    async def keep_alive(self, handle: Handle, idle_seconds: int) -> None:
        """Keeps a running sandbox for ``idle_seconds`` from now; after that it may be paused."""
        ...

    def read_file(self, handle: Handle, path: str) -> AsyncIterator[bytes]:
        """The file's bytes as they arrive; the caller limits how much it reads. A relative path is
        under the sandbox user's home. A missing one raises ``SandboxPathMissingError``."""
        ...

    async def write_file(self, handle: Handle, path: str, content: bytes) -> None:
        """Writes the file, creating parent folders and replacing a file already there."""
        ...

    async def list_files(self, handle: Handle, path: str) -> list[Entry]:
        """The entries directly inside a folder."""
        ...

    async def screen(self, handle: Handle) -> Picture: ...

    async def input(self, handle: Handle, action: Mapping[str, object]) -> LetGo | None:
        """Sends one desktop action. Returns the buttons it let go of that the sandbox recorded as
        held (see ``LetGo``); ``None`` or empty when it let go of none."""
        ...

    async def secret_input(self, handle: Handle, payload: SecretPayload) -> None: ...


@runtime_checkable
class TerminalProvider(Protocol):
    """A sandbox provider that can run a person's interactive shell on a pseudo-terminal.

    Stopping a read does not stop the shell. The shell ends at ``close_terminal``, its own
    exit, or when the sandbox pauses. A provider whose ``Capabilities.terminal`` is false
    does not implement this protocol.
    """

    def open_terminal(
        self, handle: Handle, request: TerminalRequest
    ) -> AsyncIterator[TerminalEvent]: ...

    def attach_terminal(self, handle: Handle, terminal_id: str) -> AsyncIterator[TerminalEvent]: ...

    async def write_terminal(self, handle: Handle, terminal_id: str, data: bytes) -> None: ...

    async def resize_terminal(
        self, handle: Handle, terminal_id: str, size: TerminalSize
    ) -> None: ...

    async def close_terminal(self, handle: Handle, terminal_id: str) -> None: ...

    async def list_terminals(self, handle: Handle) -> list[str]: ...
