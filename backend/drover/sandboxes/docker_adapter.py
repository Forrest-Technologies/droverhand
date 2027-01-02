"""Docker sandbox adapter that can reach the engine only through the engine-gate service."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import struct
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import wraps
from typing import Any, Protocol, cast
from urllib.parse import quote, urlsplit
from uuid import UUID

import aiohttp

from drover.providers.transport import guarded_connector
from drover.sandboxes import desktop
from drover.sandboxes.desktop import BOT_HEAD_BYTES, DesktopActionError, DesktopScripts
from drover.sandboxes.docker_networks import (
    DockerNetworkSettler,
    NetworkError,
    NetworkTransport,
)
from drover.sandboxes.protocol import (
    Capabilities,
    Command,
    Entry,
    EntryKind,
    Handle,
    HeldButtonsError,
    LetGo,
    Output,
    Picture,
    SandboxFailure,
    SandboxGoneError,
    SandboxInfo,
    SandboxPathMissingError,
    SandboxProviderError,
    SecretPayload,
    Spec,
    TerminalEvent,
    TerminalRequest,
    TerminalSize,
)

_API = "/v1.47"
_MAX_REPLY = 4 * 1024 * 1024
_MAX_FRAME = 1024 * 1024
_PROXY_NAMES = frozenset(
    {"HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "NO_PROXY", "no_proxy"}
)
# Everything in a sandbox runs as the one sandbox user. The held-button scripts and what they
# hold to are in drover.sandboxes.desktop; their markers are in /run/drover, a tmpfs.
_SHELL = ("/bin/bash", "-p", "-c")
_SETSID = "/usr/bin/setsid"
_TOOL_PATH = "PATH=/usr/sbin:/usr/bin:/sbin:/bin\n"
_DESKTOP = DesktopScripts("/run/drover")
# Record this call's process id so that a cancelled call can be killed. The first try is one
# shell builtin. Only when it fails is the folder looked at and put right.
_RECORD_PID = """
drover_pid() {
  [ ! -L /run/drover ] && { echo $$ > "/run/drover/$0.pid"; } 2>/dev/null && return 0
  if [ -L /run/drover ] || { [ -e /run/drover ] && [ ! -d /run/drover ]; }; then
    /usr/bin/rm -f /run/drover
  fi
  /usr/bin/mkdir -p /run/drover && /usr/bin/chmod u+rwx /run/drover \\
    && /usr/bin/rm -rf -- "/run/drover/$0.pid" && echo $$ > "/run/drover/$0.pid"
}
drover_pid || exit 1
"""
_WRAP = _RECORD_PID + '"$@"; code=$?; /usr/bin/rm -f "/run/drover/$0.pid"; exit $code\n'
_KILL = (
    _TOOL_PATH + 'for _ in $(seq 20); do [ -s "/run/drover/$0.pid" ] && break; sleep 0.1; done; '
    'p=$(cat "/run/drover/$0.pid" 2>/dev/null) && [ -n "$p" ] || exit 0; '
    'case "$p" in *[!0-9]*|0|1) exit 0;; esac; '
    'kill -s KILL -- "-$p" 2>/dev/null; rm -f "/run/drover/$0.pid"; exit 0'
)
# A bot's call lets go of what a person holds inside its own command (desktop.py). The process
# id is written first, as in _WRAP, so a cancelled call is killed while it lets go and never
# goes on to run its command.
_WRAP_FOR_BOT = (
    _RECORD_PID
    + _DESKTOP.let_go_for_bot
    + """if [ "$held" = 2 ]; then /usr/bin/rm -f "/run/drover/$0.pid"; exit 0; fi
unset held
unset -f drover_pid
"$@"; code=$?; /usr/bin/rm -f "/run/drover/$0.pid"; exit $code
"""
)


# DockerFailures.cs: the words the status page shows when the engine does not answer.
UNREACHABLE = (
    "Docker could not be reached. Check that the docker-gate and docker-proxy services are "
    "running: docker compose ps."
)
NO_SOCKET = (
    "The Docker socket was not found. If Docker's socket is not at /var/run/docker.sock, set "
    "DOCKER_SOCKET in .env and run docker compose up again."
)
_READINESS_MEMORY = 30.0
_READINESS_WAIT = 5.0


def _ping_problem(status: int) -> str:
    """DockerFailures.FromStatus for the statuses a ping can answer with."""
    if status in {502, 504}:
        return NO_SOCKET
    if status == 403:
        return (
            "The docker gate or docker-proxy refused this request. It only allows the calls the "
            "sandbox adapter makes."
        )
    if status >= 500:
        return "Docker failed on its side. Try again shortly."
    return f"Docker refused the request (HTTP {status})."


class DockerAdapterError(SandboxProviderError):
    """Fixed adapter failure that never includes an engine body or a credential."""


@dataclass
class _DockerTerminal:
    exec_id: str
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    listeners: list[asyncio.Queue[bytes | None]]
    exit_code: int | None = None

    def __init__(
        self,
        exec_id: str,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self.exec_id = exec_id
        self.reader = reader
        self.writer = writer
        self.listeners = []
        self.exit_code = None


class DockerSandboxGoneError(DockerAdapterError, SandboxGoneError):
    """The engine has no container of that name."""

    def __init__(self, message: str) -> None:
        super().__init__(message, SandboxFailure.NOT_FOUND)


class DockerPathMissingError(DockerAdapterError, SandboxPathMissingError):
    """The container is there, but not the file or folder."""

    def __init__(self, message: str) -> None:
        super().__init__(message, SandboxFailure.NOT_FOUND)


# DockerFailures.cs: the refusals the sandbox suite tells apart by kind.
def _not_supported(message: str) -> DockerAdapterError:
    return DockerAdapterError(message, SandboxFailure.NOT_SUPPORTED)


def _not_running() -> DockerAdapterError:
    return DockerAdapterError("The sandbox is not running.", SandboxFailure.NOT_RUNNING)


def _handle_mismatch() -> DockerAdapterError:
    return DockerAdapterError(
        "The sandbox identity did not match its provider record.", SandboxFailure.HANDLE_MISMATCH
    )


def _unauthorized() -> DockerAdapterError:
    return DockerAdapterError(
        "The sandbox refused the access token, so nothing was done.", SandboxFailure.UNAUTHORIZED
    )


# Scripts.cs and SandboxFiles.cs: fixed programs that take the path as an argument, never as
# script text, so nothing a bot or a model wrote is parsed as shell.
_HOME = "/home/user"
_MISSING_EXIT = 44
_WRONG_KIND_EXIT = 45
_WRITE_SCRIPT = 'mkdir -p -- "$(dirname -- "$1")" && cat > "$1"'
_READ_SCRIPT = (
    f'[ -e "$1" ] || exit {_MISSING_EXIT}; [ -d "$1" ] && exit {_WRONG_KIND_EXIT}; exec cat -- "$1"'
)
_LIST_SCRIPT = (
    f'[ -d "$1" ] || {{ [ -e "$1" ] && exit {_WRONG_KIND_EXIT}; exit {_MISSING_EXIT}; }}; '
    "exec find \"$1\" -mindepth 1 -maxdepth 1 -printf '%f\\0%y\\0%s\\0%T@\\0'"
)
_MAX_LISTING = 16 * 1024 * 1024
_MAX_ERROR = 4096
_EXIT_POLLS = 40
_EXIT_POLL_EVERY = 0.05
# How long a container seen running is taken to be running still, and how many are remembered.
# Every change this process makes, and every command of its that fails, forgets it at once. A
# change another process makes shows when a command cannot start, or after this long.
_SEEN_SECONDS = 5.0
_SEEN_LIMIT = 512
_KINDS: dict[str, EntryKind] = {"f": "file", "d": "directory", "l": "symlink"}


def _resolve(path: str | None) -> str:
    """Paths.Resolve: absolute as given, otherwise under the home folder; nothing is the home."""
    if path is None or not path.strip():
        return _HOME
    return path if path.startswith("/") else f"{_HOME}/{path}"


def _unless_done(exit_code: int, wrong_kind: str, otherwise: str) -> None:
    if exit_code == 0:
        return
    if exit_code == _MISSING_EXIT:
        raise DockerPathMissingError("The sandbox has no such file or folder.")
    raise DockerAdapterError(wrong_kind if exit_code == _WRONG_KIND_EXIT else otherwise)


def _entries(output: bytes, folder: str) -> list[Entry]:
    """Entries as ``name NUL type NUL size NUL modified NUL``, the format the list script asks of find."""
    fields = output.decode("utf-8", errors="replace").split("\0")
    entries = []
    for index in range(0, len(fields) - 3, 4):
        name, kind, size, modified = fields[index : index + 4]
        try:
            entries.append(
                Entry(
                    name,
                    f"{folder.rstrip('/')}/{name}",
                    _KINDS.get(kind, "other"),
                    int(size),
                    datetime.fromtimestamp(int(float(modified) * 1000) / 1000, UTC),
                )
            )
        except (ValueError, OverflowError) as error:
            raise DockerAdapterError("The sandbox engine returned an invalid listing.") from error
    return entries


@dataclass(frozen=True, slots=True)
class EngineReply:
    status: int
    body: bytes

    def json(self) -> dict[str, Any]:
        if not 200 <= self.status < 300 or len(self.body) > _MAX_REPLY:
            raise DockerAdapterError("The sandbox engine refused the request.")
        try:
            value = json.loads(self.body)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DockerAdapterError("The sandbox engine returned an invalid answer.") from error
        if not isinstance(value, dict):
            raise DockerAdapterError("The sandbox engine returned an invalid answer.")
        return value


class EngineTransport(Protocol):
    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply: ...

    def hijack(
        self, path: str, body: Mapping[str, object], stdin: bytes | None
    ) -> AsyncIterator[bytes]: ...


_LOG = logging.getLogger(__name__)


def _engine_failure_reason(body: bytearray) -> str:
    # Engine responses may echo tenant data. Only emit fixed categories.
    message = body[:4096].lower()
    for marker, reason in (
        (b"no such image", "image missing"),
        (b"no such volume", "volume missing"),
        (b"no such container", "container missing"),
        (b"no space left", "storage full"),
        (b"overlap", "subnet overlap"),
        (b"already exists", "already exists"),
        (b"already in use", "name in use"),
        (b"not manually attachable", "network not attachable"),
        (b"network", "network failure"),
        (b"permission denied", "permission denied"),
        (b"mount", "mount failure"),
    ):
        if marker in message:
            return reason
    return "refused"


class EngineGateTransport:
    """HTTP and Docker-upgrade transport whose only endpoint is the engine gate."""

    def __init__(self, address: str) -> None:
        parsed = urlsplit(address)
        if parsed.scheme != "http" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError(
                "DROVER_ENGINE_GATE_URL must be an http host and port without credentials."
            )
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise ValueError("DROVER_ENGINE_GATE_URL must not contain a path, query, or fragment.")
        self._host = parsed.hostname
        self._port = parsed.port or 80
        self._authority = parsed.netloc
        self._address = f"http://{self._authority}"
        self._client: aiohttp.ClientSession | None = None

    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply:
        try:
            content = bytearray()
            async with self._session().request(
                method,
                path,
                json=body,
                allow_redirects=False,
            ) as response:
                async for part in response.content.iter_chunked(64 * 1024):
                    if len(content) + len(part) > _MAX_REPLY:
                        raise DockerAdapterError("The sandbox engine answer was too large.")
                    content.extend(part)
                status = response.status
        except (aiohttp.ClientError, OSError, TimeoutError) as error:
            raise DockerAdapterError("The sandbox engine is unavailable.") from error
        if status >= 400 and not (status == 404 and method in {"GET", "DELETE"}):
            _LOG.warning("Sandbox engine HTTP %d (%s)", status, _engine_failure_reason(content))
        return EngineReply(status, bytes(content))

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()

    def _session(self) -> aiohttp.ClientSession:
        if self._client is None or self._client.closed:
            self._client = aiohttp.ClientSession(
                base_url=self._address,
                # The gate is a sidecar on the deployment's own private network and its address
                # comes only from the operator's environment, so private addresses are allowed.
                # The shared connector is still used: one place builds every connector.
                connector=guarded_connector(True, limit=32, limit_per_host=32),
                cookie_jar=aiohttp.DummyCookieJar(),
                timeout=aiohttp.ClientTimeout(total=120),
                trust_env=False,
            )
        return self._client

    async def hijack(
        self, path: str, body: Mapping[str, object], stdin: bytes | None
    ) -> AsyncIterator[bytes]:
        encoded = json.dumps(body, separators=(",", ":"), ensure_ascii=True).encode()
        if len(encoded) > 4096:
            raise DockerAdapterError("The sandbox command request is too large.")
        reader: asyncio.StreamReader
        writer: asyncio.StreamWriter
        try:
            # A raw stream to the same operator-configured gate as `request`: the engine's
            # exec stream is an HTTP upgrade that the HTTP client cannot carry.
            reader, writer = await asyncio.open_connection(self._host, self._port)
            request = (
                f"POST {path} HTTP/1.1\r\nHost: {self._authority}\r\n"
                "Connection: Upgrade\r\nUpgrade: tcp\r\nContent-Type: application/json\r\n"
                f"Content-Length: {len(encoded)}\r\n\r\n"
            ).encode("ascii")
            writer.write(request + encoded)
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=30)
            if len(head) > 16 * 1024 or not head.startswith(b"HTTP/1.1 101"):
                raise DockerAdapterError("The sandbox engine refused the command stream.")
            if stdin:
                writer.write(stdin)
                await writer.drain()
            if writer.can_write_eof():
                writer.write_eof()
            while part := await reader.read(64 * 1024):
                yield part
        except (OSError, asyncio.IncompleteReadError, TimeoutError) as error:
            raise DockerAdapterError("The sandbox command stream ended unexpectedly.") from error
        finally:
            if "writer" in locals():
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    pass

    async def open_exec(
        self, path: str, body: Mapping[str, object]
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        encoded = json.dumps(body, separators=(",", ":"), ensure_ascii=True).encode()
        if len(encoded) > 4096:
            raise DockerAdapterError("The sandbox command request is too large.")
        try:
            reader, writer = await asyncio.open_connection(self._host, self._port)
            request = (
                f"POST {path} HTTP/1.1\r\nHost: {self._authority}\r\n"
                "Connection: Upgrade\r\nUpgrade: tcp\r\nContent-Type: application/json\r\n"
                f"Content-Length: {len(encoded)}\r\n\r\n"
            ).encode("ascii")
            writer.write(request + encoded)
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=30)
            if len(head) > 16 * 1024 or not head.startswith(b"HTTP/1.1 101"):
                writer.close()
                raise DockerAdapterError("The sandbox engine refused the command stream.")
            return reader, writer
        except (OSError, asyncio.IncompleteReadError, TimeoutError) as error:
            raise DockerAdapterError("The sandbox command stream ended unexpectedly.") from error


@dataclass(frozen=True, slots=True)
class DockerSettings:
    image: str = "drover-sandbox:local"
    desktop_image: str = "drover-sandbox-desktop:local"
    runtime: str | None = None
    user: str = "user"
    memory_mb: int = 2048
    desktop_memory_mb: int = 4096
    desktop_shared_memory_mb: int = 512
    cpus: int = 2
    pids: int = 1024
    egress_port: int = 0
    server_container: str = "drover"
    subnet: str = "10.213.0.0/16"

    def __post_init__(self) -> None:
        if (
            not self.image
            or self.memory_mb < 64
            or self.desktop_memory_mb < 64
            or self.desktop_shared_memory_mb < 64
            or self.cpus < 1
            or self.pids < 16
            or not self.user
            or not 0 <= self.egress_port <= 65535
        ):
            raise ValueError("The Docker sandbox resource settings are invalid.")


type EgressIssuer = Callable[[UUID], str]


def _changes_the_container[M: Callable[..., Awaitable[object]]](method: M) -> M:
    """Run a method that changes a container with nothing remembered of it, before or after."""

    @wraps(method)
    async def changing(
        provider: DockerSandboxProvider, handle: Handle, *rest: object, **named: object
    ) -> object:
        provider._forget(handle.provider_id)
        try:
            return await method(provider, handle, *rest, **named)
        except Exception as error:
            # Identify the failing check without logging exceptions, paths or request data.
            cause = error.__cause__ or error
            trace = cause.__traceback__
            while trace and trace.tb_next:
                trace = trace.tb_next
            _LOG.warning(
                "Sandbox %s failed (%s in %s at line %d)",
                method.__name__,
                type(cause).__name__,
                trace.tb_frame.f_code.co_name if trace else "unknown",
                trace.tb_lineno if trace else 0,
            )
            raise
        finally:
            provider._forget(handle.provider_id)

    return cast(M, changing)


class DockerSandboxProvider:
    kind = "docker"

    def __init__(
        self,
        transport: EngineTransport,
        settings: DockerSettings,
        issue_egress: EgressIssuer | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._engine = transport
        self._clock = clock
        self._readiness: tuple[str | None, float] | None = None
        self._settings = settings
        self._issue_egress = issue_egress
        self._networks = DockerNetworkSettler(
            cast("NetworkTransport", transport),
            server_container=settings.server_container,
            subnet=settings.subnet,
            egress_port=settings.egress_port,
        )
        self.capabilities = self._capabilities(False)
        self._create_lock = asyncio.Lock()
        self._recent: dict[str, str] = {}
        self._displays = desktop.Displays(clock)
        # The inspect answer of each container last seen running, and until when it is used.
        self._seen: dict[str, tuple[Mapping[str, Any], float]] = {}
        self._changes = 0
        self._terminals: dict[str, dict[str, _DockerTerminal]] = {}

    def _capabilities(self, networked: bool) -> Capabilities:
        return Capabilities(
            desktop=bool(self._settings.desktop_image),
            networks=(frozenset({"off", "allowlist", "open"}) if networked else frozenset({"off"})),
            pause_keeps_processes=False,
            pauses_on_own=False,
            hard_boundary=False,
            cpu_at_create=True,
            memory_at_create=True,
            can_lock_egress=networked,
            terminal=callable(getattr(self._engine, "open_exec", None)),
        )

    async def settle(self) -> bool:
        try:
            networked = self._issue_egress is not None and await self._networks.settle()
        except NetworkError as failure:
            self.capabilities = self._capabilities(False)
            raise DockerAdapterError(
                "The sandbox egress networks could not be settled."
            ) from failure
        self.capabilities = self._capabilities(networked)
        return networked

    async def problem(self) -> str | None:
        """Why a sandbox cannot be made right now, in words a person can act on, or None.

        Port of DockerSandboxProvider.Problem: never asked at start, so the server starts without
        Docker, and answered from a 30-second memory so the status page costs at most one ping per
        process every 30 seconds. Sandboxes come back with the gate: nothing here is a latch.
        The image is not looked for: this server's engine gate forwards no image route.
        """
        now = self._clock()
        known = self._readiness
        if known is not None and now - known[1] < _READINESS_MEMORY:
            return known[0]
        try:
            # Bounded well under the engine call limit: a status page waits on this.
            async with asyncio.timeout(_READINESS_WAIT):
                reply = await self._engine.request("GET", "/_ping")
            found = None if reply.status == 200 else _ping_problem(reply.status)
        except (DockerAdapterError, TimeoutError):
            found = UNREACHABLE
        self._readiness = (found, self._clock())
        return found

    async def close(self) -> None:
        close = getattr(self._engine, "close", None)
        if close is not None:
            await close()

    async def create(self, spec: Spec) -> Handle:
        if spec.network not in self.capabilities.networks:
            raise _not_supported("This Docker adapter cannot provide that network setting.")
        if spec.desktop and not self._settings.desktop_image:
            raise _not_supported("This server has no desktop sandbox image.")
        name = _name(spec.idempotency_key)
        async with self._create_lock:
            network, _ = await self._prepare_network(name, spec.idempotency_key, spec.network)
            existing = await self._inspect(name)
            if existing is not None:
                token = self._recent.get(name)
                if (
                    token
                    and _matches(existing, spec.space_id, spec.group_id, token)
                    and _network_mode(existing) == (network or "none")
                ):
                    return Handle(name, spec.space_id, spec.group_id, token)
                raise DockerAdapterError("A sandbox with this creation key already exists.")
            token = secrets.token_urlsafe(32)
            labels = _labels(spec, token)
            await self._ensure_volume(name, spec, token, labels)
            try:
                await self._ensure_container(name, spec, token, labels, network)
            except BaseException:
                if network is not None:
                    await self._networks.remove(name)
                raise
            handle = Handle(name, spec.space_id, spec.group_id, token)
            await self._ensure_started(handle)
            self._recent[name] = token
            return handle

    @_changes_the_container
    async def pause(self, handle: Handle) -> None:
        self._displays.forget(handle.provider_id)
        try:
            await self._verified(handle)
        except DockerSandboxGoneError:
            # A prune takes a stopped container and leaves its home folder: that is a paused
            # sandbox, and only one whose folder went too is gone.
            if await self._home(handle) is None:
                raise
            return
        await self._expect(
            await self._engine.request(
                "POST", f"{_API}/containers/{_segment(handle.provider_id)}/stop?t=10"
            ),
            {204, 304},
        )

    async def needs_wake(self, handle: Handle) -> bool:
        # Another process may have stopped it since the last exec. Check before sending work.
        try:
            await self._look(handle)
        except DockerSandboxGoneError:
            return True
        except DockerAdapterError as error:
            if error.failure != SandboxFailure.NOT_RUNNING:
                raise
            return True
        return False

    @_changes_the_container
    async def resume(self, handle: Handle, idle_seconds: int) -> Handle:
        del idle_seconds
        try:
            found = await self._verified(handle)
        except DockerSandboxGoneError:
            found = await self._restore_stopped(handle)
        else:
            # A stopped container can outlive its isolated network.
            spec = handle.recovery_spec
            if not _running(found) and spec is not None and spec.network != "off":
                await self.set_network_policy(handle, spec.network, spec.allowed_hosts)
        running = _running(found)
        self._displays.forget(handle.provider_id)
        if not running:
            path = f"{_API}/containers/{_segment(handle.provider_id)}/start"
            reply = await self._engine.request("POST", path)
            # A prune can race the inspection. Retry once, only for a missing container.
            if (
                reply.status == 404
                and handle.recovery_spec is not None
                and await self._inspect(handle.provider_id) is None
            ):
                await self._restore_stopped(handle)
                reply = await self._engine.request("POST", path)
            await self._expect(reply, {204, 304})
        return Handle(
            handle.provider_id,
            handle.space_id,
            handle.group_id,
            handle.access_token,
            was_paused=not running,
            stored_key=handle.stored_key,
        )

    @_changes_the_container
    async def restart(self, handle: Handle, idle_seconds: int) -> Handle:
        try:
            found = await self._verified(handle)
        except DockerSandboxGoneError:
            return await self.resume(handle, idle_seconds)
        if not _running(found):
            return await self.resume(handle, idle_seconds)
        self._displays.forget(handle.provider_id)
        # Stop, then start: the two calls the engine gate and the socket proxy allow. The engine's
        # own restart call is not on either list.
        container = f"{_API}/containers/{_segment(handle.provider_id)}"
        await self._expect(await self._engine.request("POST", f"{container}/stop?t=10"), {204, 304})
        await self._expect(await self._engine.request("POST", f"{container}/start"), {204, 304})
        return handle

    async def _recovery_settings(self, handle: Handle) -> tuple[Spec, dict[str, str]]:
        spec = handle.recovery_spec
        if spec is None:
            raise DockerSandboxGoneError("The sandbox container is missing.")
        if (
            spec.space_id != handle.space_id
            or spec.group_id != handle.group_id
            or _name(spec.idempotency_key) != handle.provider_id
        ):
            raise _handle_mismatch()
        home = await self._home(handle)
        if home is None:
            raise DockerSandboxGoneError("The sandbox no longer exists.")
        labels = _labels(spec, handle.access_token)
        # _home has checked the token when present or verified the legacy volume identity.
        if any(
            home["Labels"].get(key) != value
            for key, value in labels.items()
            if key != "drover.token"
        ):
            raise _handle_mismatch()
        if spec.network not in self.capabilities.networks:
            raise _not_supported("This Docker adapter cannot provide that network setting.")
        return spec, labels

    async def _restore_stopped(self, handle: Handle) -> dict[str, Any]:
        """Recover a sandbox without ever rolling back its existing home."""
        spec, labels = await self._recovery_settings(handle)
        network, _ = await self._prepare_network(
            handle.provider_id, spec.idempotency_key, spec.network
        )
        # Initial provisioning may delete its new volume on failure. This one holds user data.
        reply = await self._engine.request(
            "POST",
            f"{_API}/containers/create?name={handle.provider_id}",
            self._profile(spec, handle.provider_id, labels, network),
        )
        await self._expect(reply, {201})
        return await self._verified(handle)

    async def describe(self, handle: Handle) -> SandboxInfo:
        # A container has no end time of its own: the sweeper pauses it when it goes idle.
        found = await self._inspect(handle.provider_id)
        if found is None:
            return SandboxInfo("stopped" if await self._home(handle) is not None else "gone")
        _check(found, handle)
        return SandboxInfo("running" if _running(found) else "stopped")

    @_changes_the_container
    async def destroy(self, handle: Handle) -> None:
        found = await self._inspect(handle.provider_id)
        if found is not None:
            _check(found, handle)
        self._displays.forget(handle.provider_id)
        reply = await self._engine.request(
            "DELETE", f"{_API}/containers/{_segment(handle.provider_id)}?force=true"
        )
        await self._expect(reply, {204, 404})
        await self._home(handle)
        await self._remove_volume(handle.provider_id)
        await self._networks.remove(handle.provider_id)
        self._recent.pop(handle.provider_id, None)

    @_changes_the_container
    async def set_network_policy(
        self,
        handle: Handle,
        network: str,
        allowed_hosts: tuple[str, ...],
    ) -> Handle:
        del allowed_hosts  # The broker reads the current tenant policy on every connection.
        # SetNetworkPolicy: the handle is checked first (a read), then the setting, so a foreign
        # or gone handle is refused as such whatever it asks for.
        try:
            found = await self._verified(handle)
        except DockerSandboxGoneError:
            if (
                handle.recovery_spec is not None
                and network == handle.recovery_spec.network
                and network in self.capabilities.networks
                and await self._home(handle) is not None
            ):
                # Resume creates the container under the sandbox operation lock.
                return handle
            raise
        if network not in self.capabilities.networks:
            raise _not_supported("This Docker adapter cannot provide that network setting.")
        current = _network_mode(found)
        key = _container_key(found)
        desired, network_id = await self._prepare_network(handle.provider_id, key, network)
        if current == (desired or "none"):
            # Reusing the name does not rebind a stopped container to a new bridge.
            if not desired or _running(found) or _endpoint_id(found, desired) in (None, network_id):
                return handle
            spec, labels = await self._recovery_settings(handle)
            body = self._profile(spec, handle.provider_id, labels, desired)
        else:
            body = self._rebuild_profile(found, key, desired)
        await self._recreate_for_network(handle, found, body)
        if desired is None:
            await self._networks.remove(handle.provider_id)
        return handle

    async def _prepare_network(
        self, name: str, key: UUID, network: str
    ) -> tuple[str | None, str | None]:
        if network == "off":
            return None, None
        if self._issue_egress is None:
            raise DockerAdapterError("The sandbox egress broker is unavailable.")
        try:
            return await self._networks.ensure(name, key)
        except NetworkError as failure:
            raise DockerAdapterError(
                "The sandbox egress network could not be prepared."
            ) from failure

    async def _recreate_for_network(
        self,
        handle: Handle,
        old: Mapping[str, Any],
        body: Mapping[str, object],
    ) -> None:
        name = handle.provider_id
        parked = f"drover-{secrets.token_hex(16)}"
        running = _running(old)
        if running:
            await self._expect(
                await self._engine.request("POST", f"{_API}/containers/{_segment(name)}/stop?t=10"),
                {204, 304},
            )
        await self._expect(
            await self._engine.request(
                "POST",
                f"{_API}/containers/{_segment(name)}/rename?name={_segment(parked)}",
            ),
            {204},
        )
        try:
            created = await self._engine.request(
                "POST", f"{_API}/containers/create?name={_segment(name)}", body
            )
            if created.status != 201:
                raise DockerAdapterError("The sandbox network change was refused.")
            if running:
                await self._expect(
                    await self._engine.request("POST", f"{_API}/containers/{_segment(name)}/start"),
                    {204, 304},
                )
        except BaseException as failure:
            await self._engine.request("DELETE", f"{_API}/containers/{_segment(name)}?force=true")
            await self._engine.request(
                "POST",
                f"{_API}/containers/{_segment(parked)}/rename?name={_segment(name)}",
            )
            if running:
                await self._engine.request("POST", f"{_API}/containers/{_segment(name)}/start")
            raise DockerAdapterError(
                "The sandbox network could not be changed; its prior container was restored."
            ) from failure
        await self._expect(
            await self._engine.request(
                "DELETE", f"{_API}/containers/{_segment(parked)}?force=true"
            ),
            {204, 404},
        )

    def _rebuild_profile(
        self,
        old: Mapping[str, Any],
        identifier: UUID,
        network: str | None,
    ) -> dict[str, object]:
        config = old.get("Config")
        host = old.get("HostConfig")
        if not isinstance(config, dict) or not isinstance(host, dict):
            raise DockerAdapterError("The sandbox container profile was invalid.")
        profile_host = self._rebuild_host(host, f"drover-{identifier.hex}", network)
        raw_environment = config.get("Env")
        environment = (
            [
                item
                for item in raw_environment
                if isinstance(item, str) and item.partition("=")[0] not in _PROXY_NAMES
            ]
            if isinstance(raw_environment, list)
            else ["HOME=/home/user"]
        )
        if network is not None:
            if self._issue_egress is None:
                raise DockerAdapterError("The sandbox egress broker is unavailable.")
            environment.extend(
                _proxy_environment(
                    identifier, self._issue_egress(identifier), self._settings.egress_port
                )
            )
        image, user, command, labels = (
            config.get("Image"),
            config.get("User"),
            config.get("Cmd"),
            config.get("Labels"),
        )
        if (
            not isinstance(image, str)
            or not isinstance(user, str)
            or not isinstance(command, list)
            or not all(isinstance(item, str) for item in command)
            or not isinstance(labels, dict)
        ):
            raise DockerAdapterError("The sandbox container profile was invalid.")
        return {
            "Image": image,
            "User": user,
            "Cmd": command,
            "Env": environment,
            "Labels": _owned_labels(labels),
            "HostConfig": profile_host,
        }

    def _rebuild_host(
        self, host: Mapping[str, Any], name: str, network: str | None
    ) -> dict[str, object]:
        """The create profile for a rebuilt container, without inspect-only Docker fields.

        Inspect fills Runtime, RestartPolicy.MaximumRetryCount and similar defaults that the
        gate refuses. Size, desktop shared memory and the home volume stay as they were.
        """
        memory = host.get("Memory")
        nano = host.get("NanoCpus")
        pids = host.get("PidsLimit")
        if type(memory) is not int or type(nano) is not int or type(pids) is not int:
            raise DockerAdapterError("The sandbox container profile was invalid.")
        rebuilt: dict[str, object] = {
            "Memory": memory,
            "MemorySwap": host["MemorySwap"] if type(host.get("MemorySwap")) is int else memory,
            "NanoCpus": nano,
            "PidsLimit": pids,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges"],
            "ReadonlyRootfs": True,
            "NetworkMode": network or "none",
            "Init": True,
            "Privileged": False,
            "Tmpfs": {
                "/tmp": "rw,exec,nosuid,nodev,size=512m,mode=1777",  # noqa: S108
                "/run": "rw,nosuid,nodev,size=16m,mode=1777",
            },
            "Mounts": [{"Type": "volume", "Source": name, "Target": "/home/user"}],
            "RestartPolicy": {"Name": "no"},
        }
        if self._settings.runtime:
            rebuilt["Runtime"] = self._settings.runtime
        shm = host.get("ShmSize")
        if type(shm) is int:
            rebuilt["ShmSize"] = shm
        return rebuilt

    async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        remembered = self._seen_running(handle)
        if not remembered:
            await self._look(handle)
        run_token = secrets.token_hex(16)
        wrapped = (
            _SETSID,
            "-w",
            *_SHELL,
            _WRAP_FOR_BOT if handle.for_bot else _WRAP,
            run_token,
            command.program,
            *command.arguments,
        )
        try:
            exec_id = await self._create_exec(handle, wrapped, command)
        except Exception:
            self._forget(handle.provider_id)
            if remembered:
                # Another process may have stopped or removed it: say so as a fresh look would.
                await self._verified(handle, running=True)
            raise
        # CommandRun.Next: past the time limit the command is killed and the call says so.
        deadline = (
            asyncio.get_running_loop().time() + command.timeout_seconds
            if command.timeout_seconds > 0
            else None
        )
        complete = False
        head = bytearray() if handle.for_bot else None
        refused = False
        frames = _frames(
            self._engine.hijack(
                f"{_API}/exec/{exec_id}/start",
                {"Detach": False, "Tty": False},
                command.stdin,
            )
        )
        try:
            while (frame := await _within(deadline, anext(frames, None))) is not None:
                if head is None or frame.stream != "stdout":
                    yield frame
                    continue
                head.extend(frame.data)
                if len(head) < BOT_HEAD_BYTES:
                    continue
                let_go = _bot_head(bytes(head[:BOT_HEAD_BYTES]))
                rest = bytes(head[BOT_HEAD_BYTES:])
                head = None
                if let_go is None:
                    refused = True
                    continue
                if let_go:
                    yield Output("let_go", buttons=let_go)
                if rest:
                    yield Output("stdout", rest)
            if head is not None:
                raise DockerAdapterError("The sandbox command did not say what was held.")
            if refused:
                complete = True
                raise HeldButtonsError
            exit_code = await _within(deadline, self._exit_code(exec_id))
            complete = True
            if exit_code != 0:
                self._forget(handle.provider_id)
            yield Output("exit", exit_code=exit_code)
        except _PastTheLimit:
            self._forget(handle.provider_id)
            await frames.aclose()
            await self._kill_quietly(handle, run_token)
            complete = True
            yield Output("exit", timed_out=True)
        except BaseException:
            self._forget(handle.provider_id)
            raise
        finally:
            if not complete:
                await self._kill_quietly(handle, run_token)

    async def screen(self, handle: Handle) -> Picture:
        await self._ensure_display(handle)
        output, error, exit_code, let_go = await self._collect(
            handle, desktop.screenshot(), 16 * 1024 * 1024
        )
        if exit_code != 0 or error or len(output) < 24:
            raise DockerAdapterError("The sandbox screen could not be captured.")
        width, height = struct.unpack(">II", output[16:24])
        return Picture(output, width, height, let_go)

    async def input(self, handle: Handle, action: Mapping[str, object]) -> LetGo:
        command = _desktop_command(action)
        if desktop.needs_display(action):
            await self._ensure_display(handle)
        output, _, exit_code, let_go = await self._collect(handle, command, 64 * 1024)
        if exit_code != 0:
            raise DockerAdapterError("The sandbox desktop action was refused.")
        if action.get("recorded") and output:
            # The deadline's lift printed the button's number: the sandbox still recorded it.
            try:
                return (*let_go, desktop.button_named(output))
            except ValueError as failure:
                raise DockerAdapterError(str(failure)) from None
        return let_go

    async def secret_input(self, handle: Handle, payload: SecretPayload) -> None:
        await self._ensure_display(handle)
        _, _, exit_code, _ = await self._collect(handle, desktop.type_secret(payload), 64 * 1024)
        if exit_code != 0:
            raise DockerAdapterError("The secret could not be confirmed typed.")

    async def open_terminal(
        self, handle: Handle, request: TerminalRequest
    ) -> AsyncIterator[TerminalEvent]:
        opener = getattr(self._engine, "open_exec", None)
        if not callable(opener):
            raise DockerAdapterError(
                "This server's sandbox provider has no terminals.", SandboxFailure.NOT_SUPPORTED
            )
        await self._verified(handle, running=True)
        terminal_id = secrets.token_hex(16)
        command = Command(
            "/bin/bash",
            ("-i", "-l"),
            0,
            working_directory=request.working_directory,
            environment={"TERM": "xterm-256color", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
        )
        exec_id = await self._create_tty_exec(handle, ("/bin/bash", "-i", "-l"), command)
        reader, writer = await opener(
            f"{_API}/exec/{exec_id}/start", {"Detach": False, "Tty": True}
        )
        live = _DockerTerminal(exec_id, reader, writer)
        self._terminals.setdefault(handle.provider_id, {})[terminal_id] = live
        await self.resize_terminal(handle, terminal_id, request.size)
        yield TerminalEvent("started", terminal_id)
        try:
            while part := await reader.read(64 * 1024):
                for queue in list(live.listeners):
                    queue.put_nowait(part)
                yield TerminalEvent("data", terminal_id, part)
            code = await self._exit_code(exec_id)
            live.exit_code = code
            yield TerminalEvent("exit", terminal_id, exit_code=code)
        finally:
            await self._drop_terminal(handle.provider_id, terminal_id)

    async def attach_terminal(
        self, handle: Handle, terminal_id: str
    ) -> AsyncIterator[TerminalEvent]:
        await self._verified(handle, running=True)
        live = self._terminals.get(handle.provider_id, {}).get(terminal_id)
        if live is None:
            raise DockerAdapterError(
                "The terminal or the sandbox is gone.", SandboxFailure.NOT_FOUND
            )
        yield TerminalEvent("started", terminal_id)
        queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        live.listeners.append(queue)
        try:
            while True:
                part = await queue.get()
                if part is None:
                    break
                yield TerminalEvent("data", terminal_id, part)
            yield TerminalEvent("exit", terminal_id, exit_code=live.exit_code or 0)
        finally:
            if queue in live.listeners:
                live.listeners.remove(queue)

    async def write_terminal(self, handle: Handle, terminal_id: str, data: bytes) -> None:
        live = await self._terminal(handle, terminal_id)
        live.writer.write(data)
        await live.writer.drain()

    async def resize_terminal(self, handle: Handle, terminal_id: str, size: TerminalSize) -> None:
        live = await self._terminal(handle, terminal_id)
        reply = await self._engine.request(
            "POST",
            f"{_API}/exec/{_segment(live.exec_id)}/resize?h={size.rows}&w={size.columns}",
        )
        if reply.status not in {200, 201}:
            raise DockerAdapterError("The sandbox terminal could not be resized.")

    async def close_terminal(self, handle: Handle, terminal_id: str) -> None:
        await self._verified(handle)
        live = self._terminals.get(handle.provider_id, {}).get(terminal_id)
        if live is None:
            return
        await self._drop_terminal(handle.provider_id, terminal_id)
        try:
            reply = await self._engine.request("GET", f"{_API}/exec/{_segment(live.exec_id)}/json")
            pid = reply.json().get("Pid")
            if type(pid) is int and pid > 1:
                async for _output in self._exec(handle, ("/bin/kill", "-KILL", f"-{pid}")):
                    pass
        except DockerAdapterError:
            return

    async def list_terminals(self, handle: Handle) -> list[str]:
        await self._verified(handle, running=True)
        held = self._terminals.get(handle.provider_id, {})
        living: list[str] = []
        for terminal_id, live in list(held.items()):
            reply = await self._engine.request("GET", f"{_API}/exec/{_segment(live.exec_id)}/json")
            if reply.status == 200 and reply.json().get("Running") is True:
                living.append(terminal_id)
        return living

    async def _terminal(self, handle: Handle, terminal_id: str) -> _DockerTerminal:
        await self._verified(handle, running=True)
        live = self._terminals.get(handle.provider_id, {}).get(terminal_id)
        if live is None:
            raise DockerAdapterError(
                "The terminal or the sandbox is gone.", SandboxFailure.NOT_FOUND
            )
        return live

    async def _drop_terminal(self, provider_id: str, terminal_id: str) -> None:
        live = self._terminals.get(provider_id, {}).pop(terminal_id, None)
        if live is None:
            return
        live.writer.close()
        try:
            await live.writer.wait_closed()
        except OSError:
            pass
        for queue in live.listeners:
            queue.put_nowait(None)

    async def _create_tty_exec(
        self, handle: Handle, arguments: tuple[str, ...], command: Command
    ) -> str:
        body: dict[str, object] = {
            "AttachStdin": True,
            "AttachStdout": True,
            "AttachStderr": True,
            "Tty": True,
            "Privileged": False,
            "User": self._settings.user,
            "Cmd": list(arguments),
            "Env": [f"{name}={value}" for name, value in command.environment.items()],
        }
        if command.working_directory:
            body["WorkingDir"] = command.working_directory
        reply = await self._engine.request(
            "POST", f"{_API}/containers/{_segment(handle.provider_id)}/exec", body
        )
        identifier = reply.json().get("Id")
        if not isinstance(identifier, str) or len(identifier) != 64:
            raise DockerAdapterError("The sandbox engine returned an invalid command id.")
        return identifier

    async def _ensure_display(self, handle: Handle) -> None:
        """EnsureDisplay: the display and desktop session are started when they are not running,
        and a display found running is not asked about again for 30 seconds."""
        await desktop.ensure_display(self._displays, handle, self.run, DockerAdapterError)

    # region Files and keep-alive (DockerSandboxProvider.cs, SandboxFiles.cs)

    async def keep_alive(self, handle: Handle, idle_seconds: int) -> None:
        """Only the check. Docker has no idle timer: the sandbox row holds the deadline, and the
        sweep stops a sandbox whose time has run out."""
        del idle_seconds
        await self._verified(handle)

    async def read_file(self, handle: Handle, path: str) -> AsyncIterator[bytes]:
        await self._verified(handle, running=True)
        exit_code = 0
        async for output in self._exec(
            handle, ("bash", "-c", _READ_SCRIPT, "bash", _resolve(path))
        ):
            if output.stream == "stdout" and output.data:
                yield output.data
            elif output.stream == "exit" and output.exit_code is not None:
                exit_code = output.exit_code
        _unless_done(
            exit_code, "That path is a folder, not a file.", "The sandbox could not read the file."
        )

    async def write_file(self, handle: Handle, path: str, content: bytes) -> None:
        await self._verified(handle, running=True)
        errors = bytearray()
        exit_code = 0
        arguments = ("bash", "-c", _WRITE_SCRIPT, "bash", _resolve(path))
        async for output in self._exec(handle, arguments, content):
            if output.stream == "stderr" and len(errors) < _MAX_ERROR:
                errors.extend(output.data)
            elif output.stream == "exit" and output.exit_code is not None:
                exit_code = output.exit_code
        if exit_code != 0:
            if b"No space left" in errors or b"File too large" in errors:
                raise DockerAdapterError("The sandbox's disk is full, so the file was not written.")
            raise DockerAdapterError("The sandbox could not write the file there.")

    async def list_files(self, handle: Handle, path: str) -> list[Entry]:
        await self._verified(handle, running=True)
        folder = _resolve(path)
        listing = bytearray()
        exit_code = 0
        async for output in self._exec(handle, ("bash", "-c", _LIST_SCRIPT, "bash", folder)):
            if output.stream == "stdout":
                listing.extend(output.data)
                if len(listing) > _MAX_LISTING:
                    raise DockerAdapterError("The folder has more entries than can be listed.")
            elif output.stream == "exit" and output.exit_code is not None:
                exit_code = output.exit_code
        _unless_done(
            exit_code,
            "That path is a file, not a folder.",
            "The sandbox could not list the folder.",
        )
        return _entries(bytes(listing), folder)

    async def _exec(
        self, handle: Handle, arguments: tuple[str, ...], stdin: bytes | None = None
    ) -> AsyncIterator[Output]:
        """A short exec of a fixed script: its output, then its exit once the engine records it."""
        exec_id = await self._create_exec(
            handle, arguments, Command(arguments[0], arguments[1:], 0, stdin=stdin)
        )
        async for frame in _frames(
            self._engine.hijack(
                f"{_API}/exec/{exec_id}/start", {"Detach": False, "Tty": False}, stdin
            )
        ):
            yield frame
        yield Output("exit", exit_code=await self._exit_code(exec_id))

    async def _exit_code(self, exec_id: str) -> int:
        """ExecChannel.Exit: after the output ends the engine may need a moment to record the
        exit, so it is asked up to 40 times, 50 ms apart."""
        for _ in range(_EXIT_POLLS):
            reply = (
                await self._engine.request("GET", f"{_API}/exec/{_segment(exec_id)}/json")
            ).json()
            code = reply.get("ExitCode")
            if not reply.get("Running") and type(code) is int:
                return code
            await asyncio.sleep(_EXIT_POLL_EVERY)
        raise DockerAdapterError("The sandbox command returned no exit status.")

    # endregion

    async def _verified(self, handle: Handle, *, running: bool = False) -> dict[str, Any]:
        found = await self._inspect(handle.provider_id)
        if found is None:
            raise DockerSandboxGoneError("The sandbox no longer exists.")
        _check(found, handle)
        if running and not _running(found):
            raise _not_running()
        return found

    def _seen_running(self, handle: Handle) -> bool:
        """Whether the container was seen running lately, checked against this handle."""
        seen = self._seen.get(handle.provider_id)
        if seen is None or self._clock() >= seen[1]:
            return False
        _check(seen[0], handle)
        return True

    async def _look(self, handle: Handle) -> None:
        """Ask the engine for a running container, and remember it unless a container was
        changed or forgotten while the engine answered."""
        changes, asked = self._changes, self._clock()
        found = await self._verified(handle, running=True)
        if changes != self._changes:
            return
        self._seen.pop(handle.provider_id, None)
        while len(self._seen) >= _SEEN_LIMIT:
            del self._seen[next(iter(self._seen))]
        self._seen[handle.provider_id] = (found, asked + _SEEN_SECONDS)

    def _forget(self, name: str) -> None:
        self._changes += 1
        self._seen.pop(name, None)

    async def _inspect(self, name: str) -> dict[str, Any] | None:
        reply = await self._engine.request("GET", f"{_API}/containers/{_segment(name)}/json")
        return None if reply.status == 404 else reply.json()

    async def _inspect_volume(self, name: str) -> dict[str, Any] | None:
        reply = await self._engine.request("GET", f"{_API}/volumes/{_segment(name)}")
        return None if reply.status == 404 else reply.json()

    async def _home(self, handle: Handle) -> dict[str, Any] | None:
        """The volume of the sandbox's home folder, refused when it is another sandbox's."""
        volume = await self._inspect_volume(handle.provider_id)
        if volume is None:
            return None
        if _volume_matches(volume, handle.space_id, handle.group_id, handle.access_token):
            return volume
        if _legacy_home_matches(volume, handle):
            return volume
        raise DockerAdapterError("The sandbox volume identity did not match its record.")

    async def _ensure_volume(
        self,
        name: str,
        spec: Spec,
        token: str,
        labels: Mapping[str, str],
    ) -> None:
        try:
            reply = await self._engine.request(
                "POST", f"{_API}/volumes/create", {"Name": name, "Labels": labels}
            )
        except BaseException:
            volume = await self._inspect_volume(name)
            if volume is not None and _volume_matches(volume, spec.space_id, spec.group_id, token):
                return
            raise
        if reply.status == 201:
            return
        volume = await self._inspect_volume(name)
        if volume is None or not _volume_matches(volume, spec.space_id, spec.group_id, token):
            raise DockerAdapterError("The sandbox volume could not be created.")

    async def _ensure_container(
        self,
        name: str,
        spec: Spec,
        token: str,
        labels: Mapping[str, str],
        network: str | None,
    ) -> None:
        try:
            created = await self._engine.request(
                "POST",
                f"{_API}/containers/create?name={name}",
                self._profile(spec, name, labels, network),
            )
        except BaseException:
            found = await self._inspect(name)
            if found is not None and _matches(found, spec.space_id, spec.group_id, token):
                return
            if found is None:
                await self._remove_owned_volume(name, spec.space_id, spec.group_id, token)
            raise
        if created.status == 201:
            return
        found = await self._inspect(name)
        if found is not None and _matches(found, spec.space_id, spec.group_id, token):
            return
        if found is None:
            await self._remove_owned_volume(name, spec.space_id, spec.group_id, token)
        raise DockerAdapterError("The sandbox container could not be created.")

    async def _ensure_started(self, handle: Handle) -> None:
        failure: BaseException | None = None
        try:
            reply = await self._engine.request(
                "POST", f"{_API}/containers/{handle.provider_id}/start"
            )
            if reply.status in {204, 304}:
                return
            failure = DockerAdapterError("The sandbox container could not be started.")
        except BaseException as error:  # noqa: BLE001 - reconcile an ambiguous engine outcome.
            failure = error
        found = await self._inspect(handle.provider_id)
        if (
            found is not None
            and _matches(found, handle.space_id, handle.group_id, handle.access_token)
            and _running(found)
        ):
            return
        try:
            await self.destroy(handle)
        except BaseException as cleanup:  # noqa: BLE001 - preserve the original start failure.
            failure.add_note(f"Provider cleanup also failed with {type(cleanup).__name__}.")
        if failure is not None:
            raise failure

    async def _remove_owned_volume(self, name: str, space: UUID, group: UUID, token: str) -> None:
        volume = await self._inspect_volume(name)
        if volume is not None and _volume_matches(volume, space, group, token):
            await self._remove_volume(name)

    async def _create_exec(
        self, handle: Handle, arguments: tuple[str, ...], command: Command
    ) -> str:
        body: dict[str, object] = {
            "AttachStdin": command.stdin is not None,
            "AttachStdout": True,
            "AttachStderr": True,
            "Tty": False,
            "Privileged": False,
            "User": self._settings.user,
            "Cmd": list(arguments),
            "Env": [f"{name}={value}" for name, value in command.environment.items()],
        }
        if command.working_directory:
            body["WorkingDir"] = command.working_directory
        reply = await self._engine.request(
            "POST", f"{_API}/containers/{_segment(handle.provider_id)}/exec", body
        )
        identifier = reply.json().get("Id")
        if not isinstance(identifier, str) or len(identifier) != 64:
            raise DockerAdapterError("The sandbox engine returned an invalid command id.")
        return identifier

    async def _collect(
        self, handle: Handle, command: Command, limit: int
    ) -> tuple[bytes, bytes, int | None, LetGo]:
        stdout, stderr = bytearray(), bytearray()
        exit_code: int | None = None
        let_go: LetGo = ()
        async for output in self.run(handle, command):
            target = stdout if output.stream == "stdout" else stderr
            if output.stream in {"stdout", "stderr"}:
                remaining = limit - len(target)
                if len(output.data) > remaining:
                    raise DockerAdapterError("The sandbox command returned too much output.")
                target.extend(output.data)
            elif output.stream == "exit":
                exit_code = output.exit_code
            elif output.stream == "let_go":
                let_go = output.buttons
        return bytes(stdout), bytes(stderr), exit_code, let_go

    async def _kill_quietly(self, handle: Handle, token: str) -> None:
        try:
            async with asyncio.timeout(10):
                command = Command(_SHELL[0], (*_SHELL[1:], _KILL, token), 10)
                exec_id = await self._create_exec(handle, (*_SHELL, _KILL, token), command)
                async for _ in self._engine.hijack(
                    f"{_API}/exec/{exec_id}/start", {"Detach": False, "Tty": False}, None
                ):
                    pass
        except (DockerAdapterError, OSError, TimeoutError):
            return

    async def _remove_volume(self, name: str) -> None:
        await self._expect(
            await self._engine.request("DELETE", f"{_API}/volumes/{_segment(name)}"),
            {204, 404},
        )

    @staticmethod
    async def _expect(reply: EngineReply, allowed: set[int]) -> None:
        if reply.status not in allowed:
            raise DockerAdapterError("The sandbox engine refused the request.")

    def _profile(
        self,
        spec: Spec,
        name: str,
        labels: Mapping[str, str],
        network: str | None,
    ) -> dict[str, object]:
        memory_mb = spec.memory_mb or self._settings.memory_mb
        if spec.desktop:
            memory_mb = max(memory_mb, self._settings.desktop_memory_mb)
        host: dict[str, object] = {
            "Memory": memory_mb * 1024 * 1024,
            "MemorySwap": memory_mb * 1024 * 1024,
            "NanoCpus": (spec.cpu or self._settings.cpus) * 1_000_000_000,
            "PidsLimit": self._settings.pids,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges"],
            "ReadonlyRootfs": True,
            "NetworkMode": network or "none",
            "Init": True,
            "Privileged": False,
            "Tmpfs": {
                "/tmp": "rw,exec,nosuid,nodev,size=512m,mode=1777",  # noqa: S108
                "/run": "rw,nosuid,nodev,size=16m,mode=1777",
            },
            "Mounts": [{"Type": "volume", "Source": name, "Target": "/home/user"}],
            "RestartPolicy": {"Name": "no"},
        }
        if self._settings.runtime:
            host["Runtime"] = self._settings.runtime
        if spec.desktop:
            host["ShmSize"] = self._settings.desktop_shared_memory_mb * 1024 * 1024
        environment = [
            f"{key}={value}"
            for key, value in spec.environment.items()
            if key not in _PROXY_NAMES and key != "HOME"
        ]
        if network is not None:
            if self._issue_egress is None:
                raise DockerAdapterError("The sandbox egress broker is unavailable.")
            environment.extend(
                _proxy_environment(
                    spec.idempotency_key,
                    self._issue_egress(spec.idempotency_key),
                    self._settings.egress_port,
                )
            )
        return {
            "Image": spec.image
            or (self._settings.desktop_image if spec.desktop else self._settings.image),
            "User": self._settings.user,
            "Cmd": ["tail", "-f", "/dev/null"],
            "Env": [
                "HOME=/home/user",
                *environment,
            ],
            "Labels": dict(labels),
            "HostConfig": host,
        }


def _bot_head(head: bytes) -> LetGo | None:
    """What a bot's command let go of, or None when it ran nothing because a held button stayed
    down. Whatever comes first must be the wrapper's word: a command cannot pass for it."""
    try:
        return desktop.read_bot_head(head)
    except ValueError as failure:
        raise DockerAdapterError(str(failure)) from None


class _PastTheLimit(Exception):
    """The command was still running at its time limit. Raised and caught inside run()."""


async def _within[T](deadline: float | None, step: Awaitable[T]) -> T:
    """Awaits ``step`` until ``deadline`` (loop time, None for none). Only the deadline's own
    expiry is _PastTheLimit; any other timeout is the step's failure."""
    try:
        async with asyncio.timeout_at(deadline):
            return await step
    except TimeoutError:
        if deadline is not None and asyncio.get_running_loop().time() >= deadline:
            raise _PastTheLimit from None
        raise


async def _frames(source: AsyncIterator[bytes]) -> AsyncGenerator[Output]:
    # RUST CANDIDATE: extract this byte parser only if profiling shows sustained output is CPU-bound.
    buffer = bytearray()
    async for part in source:
        buffer.extend(part)
        while len(buffer) >= 8:
            stream = buffer[0]
            length = int.from_bytes(buffer[4:8], "big")
            if stream not in {1, 2} or length > _MAX_FRAME:
                raise DockerAdapterError("The sandbox command stream was malformed.")
            if len(buffer) < 8 + length:
                break
            data = bytes(buffer[8 : 8 + length])
            del buffer[: 8 + length]
            yield Output("stdout" if stream == 1 else "stderr", data)
    if buffer:
        raise DockerAdapterError("The sandbox command stream ended inside an output frame.")


def _name(identifier: UUID) -> str:
    return "drover-" + identifier.hex


def _segment(value: str) -> str:
    return quote(value, safe="")


def _labels(spec: Spec, token: str) -> dict[str, str]:
    return {
        "drover.space": str(spec.space_id),
        "drover.group": str(spec.group_id),
        "drover.key": str(spec.idempotency_key),
        "drover.token": hashlib.sha256(token.encode()).hexdigest(),
        "drover.managed": "true",
    }


def _owned_labels(labels: Mapping[str, object]) -> dict[str, str]:
    """The labels this adapter owns. Image and Compose labels stay on the inspect reply only."""
    owned = {
        key: value
        for key, value in labels.items()
        if isinstance(key, str) and key.startswith("drover.") and isinstance(value, str)
    }
    if not owned:
        raise DockerAdapterError("The sandbox container profile was invalid.")
    return owned


def _matches(container: Mapping[str, Any], space: UUID, group: UUID, token: str) -> bool:
    config = container.get("Config")
    labels = config.get("Labels") if isinstance(config, dict) else None
    if not isinstance(labels, dict):
        return False
    expected = hashlib.sha256(token.encode()).hexdigest()
    found = labels.get("drover.token")
    return (
        labels.get("drover.space") == str(space)
        and labels.get("drover.group") == str(group)
        and isinstance(found, str)
        and hmac.compare_digest(found, expected)
    )


def _check(container: Mapping[str, Any], handle: Handle) -> None:
    """The record must name the handle's space and group (HandleMismatch), then hold the hash of
    the handle's token (Unauthorized), as DockerSandboxProvider.Find and FindRunning check."""
    config = container.get("Config")
    labels = config.get("Labels") if isinstance(config, dict) else None
    if not (
        isinstance(labels, dict)
        and labels.get("drover.space") == str(handle.space_id)
        and labels.get("drover.group") == str(handle.group_id)
    ):
        raise _handle_mismatch()
    if not _matches(container, handle.space_id, handle.group_id, handle.access_token):
        raise _unauthorized()


def _running(container: Mapping[str, Any]) -> bool:
    state = container.get("State")
    return isinstance(state, dict) and state.get("Running") is True


def _network_mode(container: Mapping[str, Any]) -> str | None:
    host = container.get("HostConfig")
    value = host.get("NetworkMode") if isinstance(host, dict) else None
    return value if isinstance(value, str) else None


def _endpoint_id(container: Mapping[str, Any], network: str) -> str | None:
    settings = container.get("NetworkSettings")
    endpoints = settings.get("Networks") if isinstance(settings, dict) else None
    endpoint = endpoints.get(network) if isinstance(endpoints, dict) else None
    value = endpoint.get("NetworkID") if isinstance(endpoint, dict) else None
    return value if isinstance(value, str) and value else None


def _container_key(container: Mapping[str, Any]) -> UUID:
    config = container.get("Config")
    labels = config.get("Labels") if isinstance(config, dict) else None
    raw = labels.get("drover.key") if isinstance(labels, dict) else None
    try:
        return UUID(str(raw))
    except (ValueError, TypeError) as failure:
        raise DockerAdapterError(
            "The sandbox identity did not match its provider record."
        ) from failure


def _legacy_home_matches(volume: Mapping[str, Any], handle: Handle) -> bool:
    """The .NET adapter put the token hash on the container only."""
    labels = volume.get("Labels")
    key = handle.stored_key
    return (
        key is not None
        and _name(key) == handle.provider_id == volume.get("Name")
        and isinstance(labels, dict)
        and "drover.token" not in labels
        and labels.get("drover.managed") == "true"
        and labels.get("drover.key") == str(key)
        and labels.get("drover.space") == str(handle.space_id)
        and labels.get("drover.group") == str(handle.group_id)
    )


def _volume_matches(volume: Mapping[str, Any], space: UUID, group: UUID, token: str) -> bool:
    labels = volume.get("Labels")
    expected = hashlib.sha256(token.encode()).hexdigest()
    found = labels.get("drover.token") if isinstance(labels, dict) else None
    return (
        isinstance(labels, dict)
        and labels.get("drover.space") == str(space)
        and labels.get("drover.group") == str(group)
        and isinstance(found, str)
        and hmac.compare_digest(found, expected)
    )


def _proxy_environment(identifier: UUID, token: str, port: int) -> tuple[str, ...]:
    if re.fullmatch(r"[A-Za-z0-9_-]{1,4096}", token, re.ASCII) is None or not 1 <= port <= 65535:
        raise DockerAdapterError("The sandbox egress credential was invalid.")
    proxy = f"http://sbx-{identifier}:{token}@drover-egress:{port}"
    return (
        f"HTTPS_PROXY={proxy}",
        f"HTTP_PROXY={proxy}",
        f"https_proxy={proxy}",
        f"http_proxy={proxy}",
        "NO_PROXY=localhost,127.0.0.1",
        "no_proxy=localhost,127.0.0.1",
    )


def _desktop_command(action: Mapping[str, object]) -> Command:
    try:
        return _DESKTOP.command(action)
    except DesktopActionError as failure:
        raise DockerAdapterError(str(failure)) from None


def docker_provider_from_environment(
    read: Callable[[str], str | None] = os.environ.get,
    transport: EngineTransport | None = None,
    issue_egress: EgressIssuer | None = None,
) -> DockerSandboxProvider | None:
    address = read("DROVER_ENGINE_GATE_URL")
    if transport is None and (address is None or not address.strip()):
        return None
    desktop_image = read("DROVER_SANDBOX_DESKTOP_IMAGE")
    settings = DockerSettings(
        image=read("DROVER_SANDBOX_IMAGE") or "drover-sandbox:local",
        desktop_image=(
            desktop_image if desktop_image is not None else "drover-sandbox-desktop:local"
        ),
        runtime=(read("DROVER_SANDBOX_RUNTIME") or "").strip() or None,
        memory_mb=_integer(read("DROVER_SANDBOX_MEMORY_MB"), 2048),
        desktop_memory_mb=_integer(read("DROVER_SANDBOX_DESKTOP_MEMORY_MB"), 4096),
        desktop_shared_memory_mb=_integer(read("DROVER_SANDBOX_DESKTOP_SHM_MB"), 512),
        cpus=_integer(read("DROVER_SANDBOX_CPUS"), 2),
        pids=_integer(read("DROVER_SANDBOX_PIDS"), 1024),
        egress_port=_port(read("DROVER_EGRESS_PORT")),
        server_container=(read("DROVER_SERVER_CONTAINER") or "drover").strip(),
        subnet=(read("DROVER_SANDBOX_SUBNET") or "10.213.0.0/16").strip(),
    )
    return DockerSandboxProvider(
        transport or EngineGateTransport(address or ""),
        settings,
        issue_egress,
    )


def _integer(value: str | None, fallback: int) -> int:
    if value is None or not value.isascii() or not value.isdigit():
        return fallback
    parsed = int(value)
    return parsed if parsed > 0 else fallback


def _port(value: str | None) -> int:
    if value is None or not value.isascii() or not value.isdigit():
        return 0
    parsed = int(value)
    return parsed if 1 <= parsed <= 65535 else 0
