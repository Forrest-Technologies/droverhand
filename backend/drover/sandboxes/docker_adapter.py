"""Docker sandbox adapter that can reach the engine only through the engine-gate service."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, cast
from urllib.parse import quote, urlsplit
from uuid import UUID

import aiohttp

from drover.providers.transport import guarded_connector
from drover.sandboxes.docker_networks import (
    DockerNetworkSettler,
    NetworkError,
    NetworkTransport,
)
from drover.sandboxes.protocol import (
    Capabilities,
    Command,
    Handle,
    HeldButtonsError,
    Output,
    Picture,
    ProviderState,
    SandboxGoneError,
    SecretPayload,
    Spec,
)

_API = "/v1.47"
_MAX_REPLY = 4 * 1024 * 1024
_MAX_FRAME = 1024 * 1024
_PROXY_NAMES = frozenset(
    {"HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "NO_PROXY", "no_proxy"}
)
# Everything in a sandbox runs as the one sandbox user: a person's input, a bot's command and
# these scripts. The container profile (no new privileges, every capability dropped, a gate that
# refuses any other exec user) leaves no second account to keep state under, so nothing in
# /run/drover is proof against the sandbox itself. What the scripts below do hold to:
#   - they name their tools by full path or set PATH themselves, and bash runs with -p, so a
#     program or start-up file planted in the home folder is never run in their place;
#   - anything standing where a marker or the folder should be, whatever its kind or mode, is
#     cleared instead of failing every later call;
#   - a lock somebody else keeps is waited for briefly and then passed, so it delays and
#     never blocks.
_SHELL = ("/bin/bash", "-p", "-c")
_SETSID = "/usr/bin/setsid"
_XDOTOOL = "/usr/bin/xdotool"
_TOOL_PATH = "PATH=/usr/sbin:/usr/bin:/sbin:/bin\n"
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
# The independent watchdog cannot take the server's advisory lock. Serialize
# marker checks and X11 events on the runtime directory inode inside the guest.
# A marker is a regular file. `held` is true for anything at its path, `real` only for a
# marker, and `gone` removes whatever is there: a folder, a link, a tree without permissions.
_POINTER_LOCK = (
    _TOOL_PATH
    + """
held() { [ -e "$1" ] || [ -L "$1" ]; }
real() { [ -f "$1" ] && [ ! -L "$1" ]; }
gone() {
  rm -rf -- "$1" 2>/dev/null && return 0
  chmod -R u+rwx -- "$1" 2>/dev/null
  rm -rf -- "$1" 2>/dev/null && return 0
  mv -T -- "$1" "/run/drover/.junk-$$-$RANDOM" 2>/dev/null
}
exec 9</run/drover || exit 1
flock -w 2 9 || :
"""
)
_RELEASE_HELD = (
    _POINTER_LOCK
    + """
for button in 1 2 3; do
  file="/run/drover/pointer-$button.pid"
  held "$file" || continue
  timeout -k 1 2 xdotool mouseup "$button" || exit 1
  gone "$file" || exit 1
done
"""
)
# A bot's call lets go of what a person holds inside its own command, so it costs no second
# round trip and needs no record in this process: bots run in the worker, presses are noted
# in the API. The check without the lock is safe because every press is sent under the
# sandbox's server gate, which the caller holds; only the watchdog runs beside it, and the
# lock covers that. The first bytes of stdout say what happened, before the command can
# write anything: 0 nothing was held, 1 it was let go of, 2 it could not be and nothing ran.
# The process id is written first, as in _WRAP, so a cancelled call is killed while it
# lets go and never goes on to run its command.
# The head is the sandbox's own account of itself. It keeps an ordinary bot's call from landing
# on a person's drag. It is not evidence against a bot that works against it: earlier commands
# of that bot ran as the same user, and could have removed a marker or pressed a button
# themselves. Nothing that needs to be true whatever the bot does may rest on it.
_HELD_HEAD = b"\x1edrover-held "
_WRAP_FOR_BOT = (
    _RECORD_PID
    + """
held=0
for file in /run/drover/pointer-[123].pid; do
  [ -e "$file" ] || [ -L "$file" ] || continue
  held=2
  if (
    export DISPLAY=:0
"""
    + _RELEASE_HELD
    + """
  ) </dev/null >/dev/null 2>&1; then held=1; fi
  break
done
printf '\\036drover-held %s\\n' "$held"
if [ "$held" = 2 ]; then /usr/bin/rm -f "/run/drover/$0.pid"; exit 0; fi
unset held file
unset -f drover_pid
"$@"; code=$?; /usr/bin/rm -f "/run/drover/$0.pid"; exit $code
"""
)
# Succeeds only when the sandbox records no press of the button: a record of one in this
# process is then out of date, because a bot's call let go of it from another process.
_POINTER_FREE = (
    _POINTER_LOCK
    + """
! real "/run/drover/pointer-$1.pid"
"""
)
# Start the independent release before sending input. Keep the marker on a
# failed lift so handback can retry. A replaced marker disarms an old timer.
# The server lets go first, 10 seconds after the pressing session last moved and
# 60 after the press. This timer is the fallback for a server that is gone: it
# waits 15 seconds from the last time a move of that session touched the marker,
# and never past 75 seconds from the press.
_POINTER_DOWN = (
    _POINTER_LOCK
    + """
file="/run/drover/pointer-$3.pid"
real "$file" || gone "$file" || exit 1
setsid bash -p -c '
  PATH=/usr/sbin:/usr/bin:/sbin:/bin
  born=$(date +%s)
  sleep 15
  while :; do
    exec 9</run/drover || exit 1
    flock -w 5 9 || :
    [ "$(cat "$2" 2>/dev/null)" = "$$" ] || exit 0
    now=$(date +%s)
    kept=$(stat -c %Y "$2") || exit 1
    left=$((kept + 15 - now))
    if [ "$left" -le 0 ] || [ $((now - born)) -ge 75 ]; then break; fi
    if [ $((born + 75 - now)) -lt "$left" ]; then left=$((born + 75 - now)); fi
    exec 9<&-
    sleep "$left"
  done
  DISPLAY=:0 timeout -k 1 2 xdotool mouseup "$1" && rm -f -- "$2"
' bash "$3" "$file" 9<&- </dev/null >/dev/null 2>&1 &
printf '%s' "$!" > "$file" || exit 1
exec timeout -k 1 2 xdotool mousemove "$1" "$2" mousedown "$3"
"""
)
# A move by the session that pressed keeps its buttons: touching a marker moves
# its watchdog's deadline. A marker that is gone is never made here.
_POINTER_MOVE = (
    _POINTER_LOCK
    + """
x=$1
y=$2
shift 2
timeout -k 1 2 xdotool mousemove "$x" "$y" || exit 1
for button in "$@"; do
  file="/run/drover/pointer-$button.pid"
  real "$file" && touch -- "$file"
done
exit 0
"""
)
_POINTER_UP = (
    _POINTER_LOCK
    + """
file="/run/drover/pointer-$1.pid"
shift
timeout -k 1 2 xdotool "$@" && gone "$file"
"""
)
# A deadline's release: it lifts only a button the sandbox still records as pressed. A bot's
# call may have let go of it already from another process, and the bot may be using that
# button now, so a lift that nothing calls for is never sent.
_POINTER_LET_GO = (
    _POINTER_LOCK
    + """
file="/run/drover/pointer-$1.pid"
held "$file" || exit 0
timeout -k 1 2 xdotool mouseup "$1" && gone "$file"
"""
)
_KEY_SYMBOLS = {
    "alt": "Alt_L",
    "alt_left": "Alt_L",
    "alt_right": "Alt_R",
    "backspace": "BackSpace",
    "caps_lock": "Caps_Lock",
    "ctrl": "Control_L",
    "control": "Control_L",
    "ctrl_left": "Control_L",
    "ctrl_right": "Control_R",
    "delete": "Delete",
    "down": "Down",
    "end": "End",
    "enter": "Return",
    "escape": "Escape",
    "esc": "Escape",
    "home": "Home",
    "insert": "Insert",
    "left": "Left",
    "menu": "Menu",
    "page_down": "Page_Down",
    "page_up": "Page_Up",
    "right": "Right",
    "shift": "Shift_L",
    "shift_left": "Shift_L",
    "shift_right": "Shift_R",
    "space": "space",
    "super": "Super_L",
    "tab": "Tab",
    "up": "Up",
    "minus": "minus",
    "equal": "equal",
    "period": "period",
    "comma": "comma",
    "slash": "slash",
    **{f"f{number}": f"F{number}" for number in range(1, 13)},
    **{character: character for character in "abcdefghijklmnopqrstuvwxyz0123456789"},
}


class DockerAdapterError(RuntimeError):
    """Fixed adapter failure that never includes an engine body or a credential."""


class DockerSandboxGoneError(DockerAdapterError, SandboxGoneError):
    """The engine has no container of that name."""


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


class DockerSandboxProvider:
    kind = "docker"

    def __init__(
        self,
        transport: EngineTransport,
        settings: DockerSettings,
        issue_egress: EgressIssuer | None = None,
    ) -> None:
        self._engine = transport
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

    async def check(self) -> None:
        await self._expect(await self._engine.request("GET", "/_ping"), {200})

    async def close(self) -> None:
        close = getattr(self._engine, "close", None)
        if close is not None:
            await close()

    async def create(self, spec: Spec) -> Handle:
        if spec.network not in self.capabilities.networks:
            raise DockerAdapterError("This Docker adapter cannot provide that network setting.")
        if spec.desktop and not self._settings.desktop_image:
            raise DockerAdapterError("This server has no desktop sandbox image.")
        name = _name(spec.idempotency_key)
        async with self._create_lock:
            network = None
            if spec.network != "off":
                if self._issue_egress is None:
                    raise DockerAdapterError("The sandbox egress broker is unavailable.")
                try:
                    network = await self._networks.ensure(name, spec.idempotency_key)
                except NetworkError as failure:
                    raise DockerAdapterError(
                        "The sandbox egress network could not be prepared."
                    ) from failure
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

    async def pause(self, handle: Handle) -> None:
        await self._verified(handle)
        await self._expect(
            await self._engine.request(
                "POST", f"{_API}/containers/{_segment(handle.provider_id)}/stop?t=10"
            ),
            {204, 304},
        )

    async def resume(self, handle: Handle, idle_seconds: int) -> Handle:
        del idle_seconds
        found = await self._verified(handle)
        running = _running(found)
        if not running:
            await self._expect(
                await self._engine.request(
                    "POST", f"{_API}/containers/{_segment(handle.provider_id)}/start"
                ),
                {204, 304},
            )
        return Handle(
            handle.provider_id,
            handle.space_id,
            handle.group_id,
            handle.access_token,
            was_paused=not running,
        )

    async def restart(self, handle: Handle, idle_seconds: int) -> Handle:
        del idle_seconds
        await self._verified(handle)
        # Stop, then start: the two calls the engine gate and the socket proxy allow. The engine's
        # own restart call is not on either list.
        container = f"{_API}/containers/{_segment(handle.provider_id)}"
        await self._expect(await self._engine.request("POST", f"{container}/stop?t=10"), {204, 304})
        await self._expect(await self._engine.request("POST", f"{container}/start"), {204, 304})
        return handle

    async def describe(self, handle: Handle) -> ProviderState:
        found = await self._inspect(handle.provider_id)
        if found is None:
            return "gone"
        if not _matches(found, handle.space_id, handle.group_id, handle.access_token):
            raise DockerAdapterError("The sandbox identity did not match its provider record.")
        return "running" if _running(found) else "stopped"

    async def destroy(self, handle: Handle) -> None:
        found = await self._inspect(handle.provider_id)
        if found is not None and not _matches(
            found, handle.space_id, handle.group_id, handle.access_token
        ):
            raise DockerAdapterError("The sandbox identity did not match its provider record.")
        reply = await self._engine.request(
            "DELETE", f"{_API}/containers/{_segment(handle.provider_id)}?force=true"
        )
        await self._expect(reply, {204, 404})
        volume = await self._inspect_volume(handle.provider_id)
        if volume is not None and not _volume_matches(
            volume,
            handle.space_id,
            handle.group_id,
            handle.access_token,
        ):
            raise DockerAdapterError("The sandbox volume identity did not match its record.")
        await self._remove_volume(handle.provider_id)
        await self._networks.remove(handle.provider_id)
        self._recent.pop(handle.provider_id, None)

    async def set_network_policy(
        self,
        handle: Handle,
        network: str,
        allowed_hosts: tuple[str, ...],
    ) -> Handle:
        del allowed_hosts  # The broker reads the current tenant policy on every connection.
        if network not in self.capabilities.networks:
            raise DockerAdapterError("This Docker adapter cannot provide that network setting.")
        found = await self._verified(handle)
        current = _network_mode(found)
        desired: str | None = None
        if network != "off":
            if self._issue_egress is None:
                raise DockerAdapterError("The sandbox egress broker is unavailable.")
            try:
                desired = await self._networks.ensure(handle.provider_id, _container_key(found))
            except NetworkError as failure:
                raise DockerAdapterError(
                    "The sandbox egress network could not be prepared."
                ) from failure
        if current == (desired or "none"):
            return handle
        await self._recreate_for_network(handle, found, desired)
        if desired is None:
            await self._networks.remove(handle.provider_id)
        return handle

    async def _recreate_for_network(
        self,
        handle: Handle,
        old: Mapping[str, Any],
        network: str | None,
    ) -> None:
        name = handle.provider_id
        parked = f"drover-{secrets.token_hex(16)}"
        running = _running(old)
        body = self._rebuild_profile(old, _container_key(old), network)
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
        profile_host = {
            key: host[key]
            for key in (
                "Memory",
                "MemorySwap",
                "NanoCpus",
                "PidsLimit",
                "CapDrop",
                "SecurityOpt",
                "ReadonlyRootfs",
                "Init",
                "Privileged",
                "Runtime",
                "Tmpfs",
                "Mounts",
                "RestartPolicy",
                "ShmSize",
            )
            if key in host
        }
        profile_host["NetworkMode"] = network or "none"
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
            "Labels": labels,
            "HostConfig": profile_host,
        }

    async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        await self._verified(handle, running=True)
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
        exec_id = await self._create_exec(handle, wrapped, command)
        complete = False
        head = bytearray() if handle.for_bot else None
        refused = False
        try:
            async for frame in _frames(
                self._engine.hijack(
                    f"{_API}/exec/{exec_id}/start",
                    {"Detach": False, "Tty": False},
                    command.stdin,
                )
            ):
                if head is None or frame.stream != "stdout":
                    yield frame
                    continue
                head.extend(frame.data)
                if len(head) < _HELD_HEAD_BYTES:
                    continue
                refused = _held_refused(bytes(head[:_HELD_HEAD_BYTES]))
                rest = bytes(head[_HELD_HEAD_BYTES:])
                head = None
                if rest:
                    yield Output("stdout", rest)
            if head is not None:
                raise DockerAdapterError("The sandbox command did not say what was held.")
            if refused:
                complete = True
                raise HeldButtonsError
            inspected = (
                await self._engine.request("GET", f"{_API}/exec/{_segment(exec_id)}/json")
            ).json()
            exit_code = inspected.get("ExitCode")
            if type(exit_code) is not int:
                raise DockerAdapterError("The sandbox command returned no exit status.")
            complete = True
            yield Output("exit", exit_code=exit_code)
        finally:
            if not complete:
                await self._kill_quietly(handle, run_token)

    async def screen(self, handle: Handle) -> Picture:
        output, error, exit_code = await self._collect(
            handle,
            Command(
                "/bin/bash",
                (
                    "-p",
                    "-c",
                    _TOOL_PATH
                    + "export DISPLAY=:0; scrot --pointer /tmp/drover-screen.png && cat /tmp/drover-screen.png; rm -f /tmp/drover-screen.png",
                ),
                30,
            ),
            16 * 1024 * 1024,
        )
        if exit_code != 0 or error or len(output) < 24:
            raise DockerAdapterError("The sandbox screen could not be captured.")
        width, height = struct.unpack(">II", output[16:24])
        return Picture(output, width, height)

    async def input(self, handle: Handle, action: Mapping[str, object]) -> None:
        command = _desktop_command(action)
        _, _, exit_code = await self._collect(handle, command, 64 * 1024)
        if exit_code != 0:
            raise DockerAdapterError("The sandbox desktop action was refused.")

    async def secret_input(self, handle: Handle, payload: SecretPayload) -> None:
        arguments = (
            "-p",
            "-c",
            (
                _TOOL_PATH + 'export DISPLAY=:0; xdotool mousemove "$1" "$2" click 1; '
                "xdotool type --clearmodifiers --delay 12 --file -; "
                '[ "$3" = 1 ] && xdotool key Return || true'
            ),
            "bash",
            str(payload.x),
            str(payload.y),
            "1" if payload.submit else "0",
        )
        _, _, exit_code = await self._collect(
            handle,
            Command("/bin/bash", arguments, 30, stdin=payload.value.encode()),
            64 * 1024,
        )
        if exit_code != 0:
            raise DockerAdapterError("The secret could not be confirmed typed.")

    async def _verified(self, handle: Handle, *, running: bool = False) -> dict[str, Any]:
        found = await self._inspect(handle.provider_id)
        if found is None:
            raise DockerSandboxGoneError("The sandbox no longer exists.")
        if not _matches(found, handle.space_id, handle.group_id, handle.access_token):
            raise DockerAdapterError("The sandbox identity did not match its provider record.")
        if running and not _running(found):
            raise DockerAdapterError("The sandbox is not running.")
        return found

    async def _inspect(self, name: str) -> dict[str, Any] | None:
        reply = await self._engine.request("GET", f"{_API}/containers/{_segment(name)}/json")
        return None if reply.status == 404 else reply.json()

    async def _inspect_volume(self, name: str) -> dict[str, Any] | None:
        reply = await self._engine.request("GET", f"{_API}/volumes/{_segment(name)}")
        return None if reply.status == 404 else reply.json()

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
    ) -> tuple[bytes, bytes, int | None]:
        stdout, stderr = bytearray(), bytearray()
        exit_code: int | None = None
        async for output in self.run(handle, command):
            target = stdout if output.stream == "stdout" else stderr
            if output.stream in {"stdout", "stderr"}:
                remaining = limit - len(target)
                if len(output.data) > remaining:
                    raise DockerAdapterError("The sandbox command returned too much output.")
                target.extend(output.data)
            elif output.stream == "exit":
                exit_code = output.exit_code
        return bytes(stdout), bytes(stderr), exit_code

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


_HELD_HEAD_BYTES = len(_HELD_HEAD) + 2


def _held_refused(head: bytes) -> bool:
    """Whether a bot's command ran nothing because a held button stayed down."""
    state = head[len(_HELD_HEAD) : len(_HELD_HEAD) + 1]
    if not head.startswith(_HELD_HEAD) or not head.endswith(b"\n") or state not in b"012":
        raise DockerAdapterError("The sandbox command did not say what was held.")
    return state == b"2"


async def _frames(source: AsyncIterator[bytes]) -> AsyncIterator[Output]:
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


def _running(container: Mapping[str, Any]) -> bool:
    state = container.get("State")
    return isinstance(state, dict) and state.get("Running") is True


def _network_mode(container: Mapping[str, Any]) -> str | None:
    host = container.get("HostConfig")
    value = host.get("NetworkMode") if isinstance(host, dict) else None
    return value if isinstance(value, str) else None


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
    kind = action["kind"]
    display = {"DISPLAY": ":0"}
    if kind == "release_held":
        return Command("/bin/bash", ("-p", "-c", _RELEASE_HELD), 10, environment=display)
    if kind == "free":
        return Command(
            "/bin/bash",
            ("-p", "-c", _POINTER_FREE, "bash", _button(action.get("button"))),
            10,
            environment=display,
        )
    if kind == "click":
        repeat = ("--repeat", "2") if action.get("twice") else ()
        args = (
            "mousemove",
            str(action["x"]),
            str(action["y"]),
            "click",
            *repeat,
            _button(action.get("button")),
        )
    elif kind == "down":
        button = _button(action.get("button"))
        return Command(
            "/bin/bash",
            (
                "-p",
                "-c",
                _POINTER_DOWN,
                "bash",
                str(action["x"]),
                str(action["y"]),
                button,
            ),
            30,
            environment=display,
        )
    elif kind == "up":
        button = _button(action.get("button"))
        if action.get("recorded"):
            return Command(
                "/bin/bash", ("-p", "-c", _POINTER_LET_GO, "bash", button), 10, environment=display
            )
        move = (
            ("mousemove", str(action["x"]), str(action["y"]))
            if "x" in action and "y" in action
            else ()
        )
        return Command(
            "/bin/bash",
            ("-p", "-c", _POINTER_UP, "bash", button, *move, "mouseup", button),
            10,
            environment=display,
        )
    elif kind == "move":
        held = action.get("held", [])
        if not isinstance(held, list):
            raise DockerAdapterError("The desktop pointer action was invalid.")
        if held:
            return Command(
                "/bin/bash",
                (
                    "-p",
                    "-c",
                    _POINTER_MOVE,
                    "bash",
                    str(action["x"]),
                    str(action["y"]),
                    *(_button(button) for button in held),
                ),
                10,
                environment=display,
            )
        args = ("mousemove", str(action["x"]), str(action["y"]))
    elif kind == "drag":
        start_x, start_y = _coordinate(action, "x"), _coordinate(action, "y")
        end_x, end_y = _coordinate(action, "x2"), _coordinate(action, "y2")
        args = (
            "mousemove",
            str(start_x),
            str(start_y),
            "mousedown",
            _button(action.get("button")),
            "sleep",
            "0.02",
            *(
                item
                for step in range(1, 9)
                for item in (
                    "mousemove",
                    str(start_x + (end_x - start_x) * step // 9),
                    str(start_y + (end_y - start_y) * step // 9),
                    "sleep",
                    "0.02",
                )
            ),
            "mousemove",
            str(end_x),
            str(end_y),
            "sleep",
            "0.02",
            "mouseup",
            _button(action.get("button")),
        )
    elif kind == "type":
        args = ("type", "--delay", "12", "--", str(action.get("text", "")))
    elif kind == "key":
        keys = action.get("keys")
        if not isinstance(keys, list):
            raise DockerAdapterError("The desktop key action was invalid.")
        try:
            symbols = [_KEY_SYMBOLS[str(key)] for key in keys]
        except KeyError as error:
            raise DockerAdapterError("The desktop key action was invalid.") from error
        args = ("key", "+".join(symbols))
    elif kind == "scroll":
        amount = action.get("amount", 3)
        if type(amount) is not int:
            raise DockerAdapterError("The desktop scroll action was invalid.")
        clicks = amount
        button = {"up": "4", "down": "5", "left": "6", "right": "7"}[str(action["direction"])]
        move = (
            ("mousemove", str(action["x"]), str(action["y"]))
            if "x" in action and "y" in action
            else ()
        )
        args = (*move, "click", "--repeat", str(clicks), button)
    elif kind == "open_terminal":
        return Command(
            "/bin/bash",
            (
                "-p",
                "-c",
                _TOOL_PATH
                + 'terminal=$(command -v xfce4-terminal || command -v x-terminal-emulator) || exit 127; setsid -f "$terminal" </dev/null >/dev/null 2>&1',
            ),
            30,
            environment=display,
        )
    else:
        raise DockerAdapterError("The desktop adapter does not support this action.")
    return Command(_XDOTOOL, args, 30, environment=display)


def _button(value: object) -> str:
    if value == "middle":
        return "2"
    if value == "right":
        return "3"
    return "1"


def _coordinate(action: Mapping[str, object], name: str) -> int:
    value = action.get(name)
    if type(value) is not int:
        raise DockerAdapterError("The desktop pointer action was invalid.")
    return value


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
