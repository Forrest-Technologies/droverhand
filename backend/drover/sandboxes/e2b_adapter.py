"""Sandboxes at E2B: the control plane for their life, the sandbox's own daemon for commands.

Ported from src/Drover.Adapters.E2B (E2BSandboxProvider.cs, ControlPlaneClient.cs, EnvdClient.cs,
ConnectEnvelope.cs, ProcessEvents.cs, NetworkRules.cs, FailureMapping.cs, ProviderErrors.cs,
CheckedRecords.cs, E2BOptions.cs) and the E2B part of SandboxServiceExtensions.cs. Every E2B wire
shape stays in this module; callers see the provider protocol's own types.

Every operation on an existing sandbox first reads the provider's record and refuses a sandbox
whose metadata names another space or sharing group. A record found running is kept for five
seconds, so a burst of commands reads it once. All connections go through ``guarded_connector``.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import random
import re
import secrets
import struct
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

import aiohttp
from yarl import URL

from drover.egress.policy import TRUSTED_HOSTS
from drover.providers.resilience import (
    BASE_DELAY,
    MAX_RETRIES,
    BrokenCircuit,
    CircuitBreaker,
    decorrelated_jitter,
)
from drover.providers.transport import OutboundBlockedError, guarded_connector
from drover.sandboxes import desktop
from drover.sandboxes.desktop import BOT_HEAD_BYTES, DesktopActionError, DesktopScripts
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
    ProviderState,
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

KIND: Final = "e2b"
HARD_BOUNDARY: Final = True
KEY_SETTING: Final = "Drover__Sandbox__E2B__ApiKey"
KEY_FILE_SETTING: Final = "Drover__Sandbox__E2B__ApiKeyFile"
_SECTION: Final = "drover__sandbox__e2b__"
SMALL_DESKTOP_TEMPLATE: Final = "drover-desktop"
LARGE_DESKTOP_TEMPLATE: Final = "desktop"
SPACE_METADATA: Final = "drover.space"
GROUP_METADATA: Final = "drover.group"
DAEMON_PORT: Final = 49983
_USER: Final = "user"
_BASIC_USER: Final = "Basic " + base64.b64encode(f"{_USER}:".encode()).decode()
_GUEST_UNRESPONSIVE: Final = "sandbox_snapshot_guest_agent_unresponsive"
_VERIFIED_DAEMON: Final = (0, 10, 2)
_SANDBOX_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,56}")
_DOMAIN_NAME = re.compile(r"(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_HOST_NAME = re.compile(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_ALL_IPV4: Final = "0.0.0.0/0"
# SandboxNetworkRanges.PrivateIPv4 in the other server: the blocks an open network still refuses.
# Python has no shared copy yet, so the one list lives here.
_PRIVATE_IPV4: Final = (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.0.0.0/24",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "224.0.0.0/3",
)
_CONNECT_JSON: Final = "application/connect+json"
_COMPRESSED: Final = 0x01
_END_STREAM: Final = 0x02
_MAX_FRAME: Final = 16 * 1024 * 1024
_MAX_CONTROL_ANSWER: Final = 1024 * 1024
_MAX_ERROR: Final = 16 * 1024
_ANSWER_SECONDS: Final = 60.0
_ERROR_BODY_SECONDS: Final = 5.0
_UPLOAD_IDLE: Final = 30.0
_UPLOAD_CEILING: Final = 30 * 60.0
# The desktop's guest scripts (desktop.py) keep their markers here. /run is not the sandbox
# user's to write at E2B.
_DESKTOP: Final = DesktopScripts("/tmp/drover")  # noqa: S108 - inside the sandbox, not here
# A bot's call lets go of what a person holds inside its own command (desktop.py): no second
# round trip. When a held button stays down the command does not run.
_WRAP_FOR_BOT: Final = (
    _DESKTOP.let_go_for_bot
    + """if [ "$held" = 2 ]; then exit 0; fi
unset held
exec "$@"
"""
)
_MAX_PICTURE: Final = 16 * 1024 * 1024
_MAX_DESKTOP_OUTPUT: Final = 64 * 1024
_FILE_CHUNK: Final = 81_920
_DEADLINE_GRACE: Final = 5.0
_KILL_SECONDS: Final = 10.0
_STOP_EVERYTHING: Final = Command("/bin/bash", ("-c", "kill -KILL -1"), 10)
_FRESH_FOR: Final = 5.0
_MAX_RECORDS: Final = 1024
_CONNECT_CODES: Final = frozenset(
    {
        "canceled",
        "unknown",
        "invalid_argument",
        "deadline_exceeded",
        "not_found",
        "already_exists",
        "permission_denied",
        "resource_exhausted",
        "failed_precondition",
        "aborted",
        "out_of_range",
        "unimplemented",
        "internal",
        "unavailable",
        "data_loss",
        "unauthenticated",
    }
)
_log = logging.getLogger(__name__)


# The provider-neutral kinds (SandboxFailure.cs). E2B uses every one of them.
E2BFailure = SandboxFailure


class E2BError(SandboxProviderError):
    """The provider refused or failed. The message is for people and never holds a token."""

    def __init__(
        self,
        failure: E2BFailure,
        message: str,
        retry_after: float | None = None,
        *,
        not_started: bool = False,
    ) -> None:
        super().__init__(message, failure)
        self.retry_after = retry_after
        self.not_started = not_started


class E2BSandboxGoneError(E2BError, SandboxGoneError):
    """The provider has no such sandbox."""


class E2BSettingError(ValueError):
    """An E2B setting the server cannot start with. The message names settings, never values."""


def _error(
    failure: E2BFailure,
    message: str,
    retry_after: float | None = None,
    *,
    not_started: bool = False,
) -> E2BError:
    kind = E2BSandboxGoneError if failure is E2BFailure.NOT_FOUND else E2BError
    return kind(failure, message, retry_after, not_started=not_started)


# region Failure mapping (FailureMapping.cs, ProviderErrors.cs)


def _from_status(status: int, sandbox_plane: bool, retry_after: float | None = None) -> E2BError:
    if status == 401 and not sandbox_plane:
        return _error(
            E2BFailure.INVALID_KEY,
            "The sandbox provider rejected the server's API key. Check the key in the server's "
            "sandbox settings.",
        )
    if status == 403 and not sandbox_plane:
        return _error(
            E2BFailure.FORBIDDEN, "The server's sandbox account is not allowed to do this."
        )
    if status in (401, 403):
        return _error(
            E2BFailure.UNAUTHORIZED, "The sandbox refused the access token, so nothing was done."
        )
    known = {
        402: (
            E2BFailure.QUOTA_EXCEEDED,
            "The sandbox provider account is at a plan or spend limit.",
        ),
        408: (
            E2BFailure.RETRY_LATER,
            "The sandbox provider did not answer in time. Try again shortly.",
        ),
        409: (E2BFailure.CONFLICT, "The sandbox is changing state. Try again shortly."),
        404: (E2BFailure.NOT_FOUND, "The sandbox provider has no such sandbox, file, or folder."),
        413: (E2BFailure.TOO_LARGE, "The content is larger than the sandbox accepts."),
        507: (E2BFailure.TOO_LARGE, "The content is larger than the sandbox accepts."),
        429: (
            E2BFailure.RATE_LIMITED,
            "The sandbox provider is limiting requests right now. Try again in a moment.",
        ),
        503: (
            E2BFailure.RETRY_LATER,
            "The sandbox provider cannot do this right now. Try again shortly.",
        ),
    }
    if status in known:
        failure, message = known[status]
        keeps_wait = failure in (
            E2BFailure.RETRY_LATER,
            E2BFailure.CONFLICT,
            E2BFailure.RATE_LIMITED,
        )
        return _error(failure, message, retry_after if keeps_wait else None)
    if status <= 0 or status >= 500:
        return _unreachable()
    return _error(E2BFailure.REJECTED, f"The sandbox provider refused the request (HTTP {status}).")


def _from_connect_code(code: str | None) -> E2BError:
    if code == "deadline_exceeded":
        return _timed_out()
    status = {
        "invalid_argument": 400,
        "failed_precondition": 400,
        "out_of_range": 400,
        "unauthenticated": 401,
        "permission_denied": 403,
        "not_found": 404,
        "already_exists": 409,
        "aborted": 409,
        "resource_exhausted": 429,
        "unavailable": 503,
    }.get(code or "", 500)
    return _from_status(status, True)


def _from_answer(
    status: int,
    code: str | None,
    should_retry: bool | None,
    retry_after: float | None,
    sandbox_plane: bool,
) -> E2BError:
    if sandbox_plane and code in _CONNECT_CODES:
        return _from_connect_code(code)
    if code == "idempotency_in_progress" or (should_retry is True and 400 <= status < 500):
        return _error(
            E2BFailure.RETRY_LATER,
            "The sandbox provider is busy with this request. Try again shortly.",
            retry_after,
        )
    return _from_status(status, sandbox_plane, retry_after)


def _unreachable() -> E2BError:
    return _error(
        E2BFailure.UNAVAILABLE,
        "The sandbox provider could not be reached or failed on its side. Try again shortly.",
    )


def _malformed() -> E2BError:
    return _error(
        E2BFailure.UNAVAILABLE, "The sandbox provider answered in a form DroverHand does not read."
    )


def _ended_early() -> E2BError:
    return _error(E2BFailure.UNAVAILABLE, "The sandbox's answer ended before it was complete.")


def _timed_out() -> E2BError:
    return _error(
        E2BFailure.TIMED_OUT, "The command was still running at its time limit, so it was stopped."
    )


def _handle_mismatch() -> E2BError:
    return _error(
        E2BFailure.HANDLE_MISMATCH,
        "The provider's record of this sandbox names another space or sharing group, so nothing "
        "was done.",
    )


def _paused() -> E2BError:
    return _error(
        E2BFailure.NOT_RUNNING,
        "The sandbox is paused. Resume it before using it.",
        not_started=True,
    )


class E2BPathMissingError(E2BError, SandboxPathMissingError):
    """The sandbox is there, but not the file or folder."""


def _path_missing() -> E2BError:
    return E2BPathMissingError(
        E2BFailure.NOT_FOUND, "The sandbox provider has no such sandbox, file, or folder."
    )


_ENTRY_KINDS: Final[dict[str, EntryKind]] = {
    "FILE_TYPE_FILE": "file",
    "FILE_TYPE_DIRECTORY": "directory",
    "FILE_TYPE_SYMLINK": "symlink",
}
_EXTRA_FRACTION = re.compile(r"(\.\d{6})\d+")


def _proto_time(value: object) -> datetime | None:
    """ProtoTime.Parse: RFC 3339 with up to nine fraction digits, or None."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(_EXTRA_FRACTION.sub(r"\1", value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _entry(entry: object) -> Entry:
    """filesystem.EntryInfo. Size is an int64, which proto3 JSON sends as a string."""
    if not isinstance(entry, dict):
        raise _malformed()
    name, path, size = entry.get("name"), entry.get("path"), entry.get("size", 0)
    if not isinstance(name, str) or not isinstance(path, str):
        raise _malformed()
    try:
        bytes_ = int(size) if isinstance(size, int | str) and not isinstance(size, bool) else None
    except ValueError:
        bytes_ = None
    if bytes_ is None:
        raise _malformed()
    kind = entry.get("type")
    return Entry(
        name,
        path,
        _ENTRY_KINDS.get(kind, "other") if isinstance(kind, str) else "other",
        bytes_,
        _proto_time(entry.get("modifiedTime")),
    )


async def _idle_timed(content: bytes, limit: asyncio.Timeout) -> AsyncGenerator[bytes]:
    """IdleTimedContent: bytes must keep moving, the daemon must answer within a minute of the
    last one, and the caller's ``limit`` (the ceiling) bounds it all."""
    ceiling = limit.when()
    loop = asyncio.get_running_loop()

    def within(seconds: float) -> float:
        wanted = loop.time() + seconds
        return wanted if ceiling is None else min(wanted, ceiling)

    limit.reschedule(within(_UPLOAD_IDLE))
    for start in range(0, len(content), _FILE_CHUNK):
        yield content[start : start + _FILE_CHUNK]
        limit.reschedule(within(_UPLOAD_IDLE))
    limit.reschedule(within(_ANSWER_SECONDS))


def _missing_key() -> E2BError:
    return _error(
        E2BFailure.INVALID_KEY,
        "No sandbox provider key is set. Add one in the server's sandbox settings.",
    )


def _bot_head(head: bytes) -> LetGo | None:
    try:
        return desktop.read_bot_head(head)
    except ValueError as failure:
        raise _error(E2BFailure.UNAVAILABLE, str(failure)) from None


def _no_desktop() -> E2BError:
    return _error(
        E2BFailure.NOT_SUPPORTED,
        "No desktop template is set, so this server cannot make a sandbox with a screen.",
    )


def _missing_template(template: str) -> E2BError:
    if template == SMALL_DESKTOP_TEMPLATE:
        message = (
            f"The sandbox account has no template named {template}. Build it once with "
            "scripts/e2b-build-desktop-template.py, or set the desktop template to "
            f"{LARGE_DESKTOP_TEMPLATE} to use the larger, costlier machine."
        )
    else:
        message = (
            f"The sandbox account has no template named {template}. Check the template names in "
            "the server's sandbox settings."
        )
    return _error(E2BFailure.NOT_SUPPORTED, message)


def _transport(failure: BaseException) -> E2BError | None:
    """What a failed connection means, or None for something that is not a transport failure."""
    seen: BaseException | None = failure
    for _ in range(8):
        if seen is None:
            break
        if isinstance(seen, E2BError):
            return seen
        blocked = (
            seen if isinstance(seen, OutboundBlockedError) else getattr(seen, "os_error", None)
        )
        if isinstance(blocked, OutboundBlockedError):
            return _error(
                E2BFailure.REJECTED,
                "This server does not allow connections to the sandbox provider's address.",
            )
        seen = seen.__cause__ or seen.__context__
    if isinstance(failure, aiohttp.ClientError | OSError | asyncio.IncompleteReadError):
        return _unreachable()
    return None


async def _answer_error(response: aiohttp.ClientResponse, sandbox_plane: bool) -> E2BError:
    return _from_answer(*await _answer_parts(response), sandbox_plane)


async def _answer_parts(
    response: aiohttp.ClientResponse,
) -> tuple[int, str | None, bool | None, float | None]:
    """A failed answer's status, error code, Should-Retry and Retry-After, read once."""
    code: str | None = None
    try:
        root = json.loads(await _error_body(response))
        if isinstance(root, dict):
            found = root.get("error_code")
            found = found if isinstance(found, str) else root.get("code")
            code = found if isinstance(found, str) else None
    except (ValueError, UnicodeDecodeError, aiohttp.ClientError, asyncio.IncompleteReadError):
        _log.debug("The sandbox provider sent an error answer that is not JSON")
    retry = response.headers.get("Should-Retry", "").strip().lower()
    return response.status, code, {"true": True, "false": False}.get(retry), _retry_after(response)


async def _error_body(response: aiohttp.ClientResponse) -> bytes:
    """What a failed answer said, without waiting long for a body the provider never ends."""
    body = bytearray()
    try:
        async with asyncio.timeout(_ERROR_BODY_SECONDS):
            async for chunk in response.content.iter_chunked(64 * 1024):
                body.extend(chunk)
                if len(body) > _MAX_ERROR:
                    break
    except TimeoutError:
        _log.debug("The sandbox provider did not end its error answer")
    return bytes(body)


def _retry_after(response: aiohttp.ClientResponse) -> float | None:
    value = response.headers.get("Retry-After", "").strip()
    return float(value) if value.isdigit() else None


# endregion
# region Control-plane resilience (ServiceCollectionExtensions.cs, RetryRules.cs)

# The standard resilience handler's defaults, widened as the other server widens them: creating
# and resuming a sandbox takes seconds.
_MAX_RETRIES: Final = MAX_RETRIES
_BASE_DELAY: Final = BASE_DELAY
_ATTEMPT_SECONDS: Final = 60.0
_TOTAL_SECONDS: Final = 180.0


def _transient_status(status: int) -> bool:
    return status >= 500 or status in (408, 429)


def _retry_wait(response: aiohttp.ClientResponse, now: float) -> float | None:
    """The wait a Retry-After asks for, as seconds or as a date, or None for none."""
    value = response.headers.get("Retry-After", "").strip()
    if not value:
        return None
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, when.timestamp() - now)


class _Breaker(CircuitBreaker):
    """The shared standard-handler circuit breaker, refusing in the sandbox provider's terms."""

    def enter(self) -> None:
        try:
            super().enter()
        except BrokenCircuit:
            raise _error(
                E2BFailure.RETRY_LATER,
                "Calls to the sandbox provider are paused for a moment after repeated failures. "
                "Try again shortly.",
            ) from None


class ControlResilience:
    """Retries, timeouts and a circuit breaker for control-plane calls, as the other server's
    standard resilience handler gives its E2B client. The daemon's calls get none: a command's
    output streams for as long as it runs, and a started command is never sent again.

    ``clock``, ``sleep`` and ``jitter`` replace time and chance in tests.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._wall = wall
        self._sleep = sleep
        self._jitter = jitter
        self.breaker = _Breaker(clock)

    def backoff(self, attempt: int, previous: float) -> tuple[float, float]:
        """Polly's decorrelated jitter (V2) from a 2-second base: the wait and the new ``previous``."""
        return decorrelated_jitter(attempt, previous, self._jitter(), _BASE_DELAY)

    async def send(
        self, attempt_once: Callable[[], Awaitable[aiohttp.ClientResponse]]
    ) -> aiohttp.ClientResponse:
        """The first answer that should not be retried, or the last one. Raises the last failure."""
        previous = 0.0
        async with asyncio.timeout(_TOTAL_SECONDS) as total:
            for attempt in range(_MAX_RETRIES + 1):
                self.breaker.enter()
                last = attempt == _MAX_RETRIES
                try:
                    async with asyncio.timeout(_ATTEMPT_SECONDS):
                        response = await attempt_once()
                except OutboundBlockedError:
                    self.breaker.record(False)
                    raise
                except (aiohttp.ClientError, OSError, TimeoutError) as failure:
                    if isinstance(failure, TimeoutError) and total.expired():
                        raise
                    blocked = _transport(failure)
                    if blocked is not None and blocked.failure is E2BFailure.REJECTED:
                        self.breaker.record(False)
                        raise
                    self.breaker.record(True)
                    if last:
                        raise
                    wait, previous = self.backoff(attempt, previous)
                except BaseException:
                    # Polly's breaker does not handle a cancelled call or any other unexpected
                    # exception: it counts an unhandled outcome, a success, which also closes a
                    # half-open circuit (CircuitBreakerResilienceStrategy.cs:37-47).
                    self.breaker.record(False)
                    raise
                else:
                    status = response.status
                    transient = _transient_status(status)
                    self.breaker.record(transient and status != 429)
                    says_no = response.headers.get("Should-Retry", "").strip().lower() == "false"
                    if not transient or says_no or last:
                        return response
                    asked = _retry_wait(response, self._wall())
                    response.release()
                    # The backoff state advances on every retry, also when Retry-After sets the wait
                    # (Polly 8.4.2 RetryResilienceStrategy.cs:75-83).
                    wait, previous = self.backoff(attempt, previous)
                    if asked is not None:
                        wait = asked
                await self._sleep(wait)
        raise AssertionError("unreachable")  # pragma: no cover


# endregion
# region Network rules (NetworkRules.cs)


def network_rules(network: str, allowed_hosts: tuple[str, ...], *, create: bool) -> dict[str, Any]:
    """The provider's network shape for a setting. Creation also turns off inbound public traffic."""
    if network == "off":
        rules: dict[str, Any] = {"denyOut": [_ALL_IPV4]}
    elif network == "allowlist":
        domains = [host.strip().lower() for host in allowed_hosts]
        if any(not _DOMAIN_NAME.fullmatch(domain) for domain in domains):
            raise _error(
                E2BFailure.REJECTED,
                "Allowed sandbox hosts must be domain names such as example.com or *.example.com.",
            )
        rules = {
            "allowOut": list(dict.fromkeys([*domains, *TRUSTED_HOSTS])),
            "denyOut": [_ALL_IPV4],
        }
    elif network == "open":
        rules = {"denyOut": list(_PRIVATE_IPV4)}
    else:
        raise _error(
            E2BFailure.REJECTED, "The sandbox network setting is not one DroverHand knows."
        )
    if create:
        rules["allowPublicTraffic"] = False
    return rules


# endregion
# region Connect streams (ConnectEnvelope.cs, ProcessEvents.cs)


def frame(message: bytes) -> bytes:
    """One uncompressed Connect message: a flag byte, a big-endian length, the message."""
    return struct.pack(">BI", 0, len(message)) + message


async def read_frames(content: aiohttp.StreamReader) -> AsyncIterator[Any]:
    """The messages of a Connect stream, until its end frame, whose error becomes the failure."""
    while True:
        try:
            header = await content.readexactly(5)
        except asyncio.IncompleteReadError as error:
            raise _ended_early() from error
        flags, length = struct.unpack(">BI", header)
        if flags & _COMPRESSED or length > _MAX_FRAME:
            raise _malformed()
        try:
            body = await content.readexactly(length)
        except asyncio.IncompleteReadError as error:
            raise _ended_early() from error
        try:
            message = json.loads(body)
        except (ValueError, UnicodeDecodeError) as error:
            raise _malformed() from error
        if flags & _END_STREAM:
            if isinstance(message, dict) and "error" in message:
                fault = message["error"]
                code = fault.get("code") if isinstance(fault, dict) else None
                raise _from_connect_code(code if isinstance(code, str) else None)
            return
        yield message


@dataclass(frozen=True, slots=True)
class _Started:
    pid: int


@dataclass
class _E2BTerminal:
    tag: str
    listeners: list[asyncio.Queue[TerminalEvent | None]]
    exit_code: int | None = None

    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.listeners = []
        self.exit_code = None


def terminal_event(message: object, terminal_id: str) -> TerminalEvent | _Started | None:
    """A process event as a terminal frame, a start, or None."""
    if not isinstance(message, dict) or not isinstance(event := message.get("event"), dict):
        raise _malformed()
    if "start" in event:
        return _Started(_read_int(event["start"], "pid"))
    if "data" in event:
        data = event["data"]
        if not isinstance(data, dict):
            raise _malformed()
        if "pty" in data:
            piece = _read_bytes(data["pty"])
            if len(piece) > _MAX_FRAME:
                raise _malformed()
            return TerminalEvent("data", terminal_id, piece)
        return None
    if "end" in event:
        return TerminalEvent("exit", terminal_id, exit_code=_read_int(event["end"], "exitCode"))
    return None


def process_event(message: object) -> Output | _Started | None:
    """A process event as an output, a start, or None for one this server does not read."""
    if not isinstance(message, dict) or not isinstance(event := message.get("event"), dict):
        raise _malformed()
    if "start" in event:
        return _Started(_read_int(event["start"], "pid"))
    if "data" in event:
        data = event["data"]
        if not isinstance(data, dict):
            raise _malformed()
        for name, stream in (("stdout", "stdout"), ("stderr", "stderr"), ("pty", "stdout")):
            if name in data:
                return Output(stream, _read_bytes(data[name]))
        return None
    if "end" in event:
        return Output("exit", exit_code=_read_int(event["end"], "exitCode"))
    return None


def _read_int(owner: object, name: str) -> int:
    if not isinstance(owner, dict) or name not in owner:
        return 0
    value = owner[name]
    if type(value) is not int or not -(2**31) <= value < 2**31:
        raise _malformed()
    return value


def _read_bytes(value: object) -> bytes:
    if not isinstance(value, str):
        raise _malformed()
    try:
        return base64.b64decode(value, validate=True)
    except ValueError as error:
        raise _malformed() from error


# endregion
# region Checked records (CheckedRecords.cs)


class _CheckedRecords:
    """Provider records read in the last five seconds, keyed by sandbox, space and group.

    ``forget`` advances a fence, so a check that started before it cannot store its stale answer.
    """

    def __init__(self) -> None:
        self._records: dict[tuple[str, Any, Any], tuple[ProviderState, float]] = {}
        self.fence = 0

    def get(self, handle: Handle) -> ProviderState | None:
        key = (handle.provider_id, handle.space_id, handle.group_id)
        found = self._records.get(key)
        if found is None:
            return None
        if time.monotonic() - found[1] < _FRESH_FOR:
            return found[0]
        del self._records[key]
        return None

    def store(self, handle: Handle, state: ProviderState, fence: int) -> None:
        if fence != self.fence:
            return
        key = (handle.provider_id, handle.space_id, handle.group_id)
        if key not in self._records and len(self._records) >= _MAX_RECORDS:
            # Insertion order is age order: a refreshed key is deleted and stored again.
            del self._records[next(iter(self._records))]
        self._records.pop(key, None)
        self._records[key] = (state, time.monotonic())

    def update(self, handle: Handle, state: ProviderState, fence: int) -> None:
        key = (handle.provider_id, handle.space_id, handle.group_id)
        if fence == self.fence and key in self._records:
            self._records[key] = (state, self._records[key][1])

    def forget(self, sandbox_id: str) -> None:
        self.fence += 1
        for key in [key for key in self._records if key[0] == sandbox_id]:
            del self._records[key]


# endregion
# region Settings (E2BOptions.cs, SandboxServiceExtensions.cs)


@dataclass(frozen=True, slots=True)
class E2BSettings:
    api_key: str
    domain: str = "e2b.app"
    template: str = "base"
    desktop_template: str = SMALL_DESKTOP_TEMPLATE

    def __repr__(self) -> str:
        return f"E2BSettings(domain={self.domain!r}, template={self.template!r})"


def has_key(env: Mapping[str, str]) -> bool:
    settings = {key.lower(): value for key, value in env.items()}
    return any(
        (settings.get(name.lower()) or "").strip() for name in (KEY_SETTING, KEY_FILE_SETTING)
    )


def e2b_settings(env: Mapping[str, str]) -> E2BSettings:
    """Read the key and the optional domain and templates. Messages name settings, never values."""
    settings = {key.lower(): value for key, value in env.items()}
    value = (settings.get(KEY_SETTING.lower()) or "").strip()
    path = (settings.get(KEY_FILE_SETTING.lower()) or "").strip()
    if value and path:
        raise E2BSettingError(
            f"Both {KEY_SETTING} and {KEY_FILE_SETTING} are set. Give the sandbox provider key "
            "one way only."
        )
    if value:
        key = value
    else:
        try:
            key = Path(path).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as error:
            raise E2BSettingError(
                f"{KEY_FILE_SETTING} must name a readable file holding the sandbox provider key."
            ) from error
    if not key.startswith("e2b_") or len(key) <= 4:
        raise E2BSettingError(
            f"{KEY_SETTING if value else KEY_FILE_SETTING} does not hold an E2B API key, which "
            "starts with e2b_. Correct the setting, or remove it to run without sandboxes."
        )
    domain = (settings.get(_SECTION + "domain") or "").strip().lower() or "e2b.app"
    if not _HOST_NAME.fullmatch(domain):
        raise E2BSettingError("Drover__Sandbox__E2B__Domain must be a host name such as e2b.app.")
    return E2BSettings(
        key,
        domain,
        (settings.get(_SECTION + "template") or "").strip() or "base",
        (settings.get(_SECTION + "desktoptemplate") or "").strip() or SMALL_DESKTOP_TEMPLATE,
    )


# endregion


class E2BSandboxProvider:
    """The E2B adapter. One pooled session serves the control plane and every sandbox daemon."""

    kind = KIND

    def __init__(
        self,
        settings: E2BSettings,
        *,
        api_address: str | None = None,
        daemon_address: str | None = None,
        allow_private_network: bool = False,
        resilience: ControlResilience | None = None,
    ) -> None:
        """``api_address`` and ``daemon_address`` (with ``{id}``) replace the provider's hosts in tests,
        and ``resilience`` the control plane's clock and waits."""
        self._settings = settings
        self._resilience = resilience or ControlResilience()
        self._api = URL(api_address or f"https://api.{settings.domain}/")
        self._daemon = daemon_address or f"https://{DAEMON_PORT}-{{id}}.{settings.domain}/"
        self._allow_private_network = allow_private_network
        self._session: aiohttp.ClientSession | None = None
        self._checked = _CheckedRecords()
        self._warned: set[str] = set()
        self._displays = desktop.Displays()
        # E2BSandboxProvider.cs: a desktop is claimed while a desktop template is set.
        self.capabilities = Capabilities(
            desktop=bool(settings.desktop_template),
            networks=frozenset({"off", "allowlist", "open"}),
            pause_keeps_processes=True,
            pauses_on_own=True,
            hard_boundary=HARD_BOUNDARY,
            cpu_at_create=True,
            memory_at_create=False,
            can_lock_egress=True,
            terminal=True,
        )
        self._terminals: dict[tuple[str, str], _E2BTerminal] = {}

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    # region Life

    async def create(self, spec: Spec) -> Handle:
        if spec.desktop and not self.capabilities.desktop:
            raise _no_desktop()
        if spec.memory_mb is not None:
            raise _error(
                E2BFailure.NOT_SUPPORTED,
                "E2B sets a sandbox's memory in the template, not when the sandbox is made, so a "
                "memory size cannot be asked for.",
            )
        template = spec.image or (
            self._settings.desktop_template if spec.desktop else self._settings.template
        )
        body: dict[str, Any] = {
            "templateID": template,
            "timeout": max(1, spec.idle_seconds),
            "autoPause": True,
            "autoPauseMemory": True,
            "metadata": _metadata(spec.space_id, spec.group_id),
            "network": network_rules(spec.network, spec.allowed_hosts, create=True),
        }
        if spec.environment:
            body["envVars"] = dict(spec.environment)
        if spec.cpu is not None:
            body["cpuCount"] = spec.cpu
        try:
            created = await self._control(
                "POST",
                "v2/sandboxes",
                body,
                headers={"Idempotency-Key": str(spec.idempotency_key)},
            )
        except E2BSandboxGoneError as missing:
            raise _missing_template(template) from missing
        sandbox_id = created.get("sandboxID") if isinstance(created, dict) else None
        if not isinstance(sandbox_id, str) or not _SANDBOX_ID.fullmatch(sandbox_id):
            _log.warning(
                "The provider answered a creation with an id of length %s DroverHand does not "
                "read; nothing can be cleaned up by that id",
                len(sandbox_id) if isinstance(sandbox_id, str) else 0,
            )
            raise _malformed()
        token = created.get("envdAccessToken")
        if not isinstance(token, str) or not token:
            _log.warning("Sandbox %s came without an access token and is killed", sandbox_id)
            await self._control("DELETE", _sandbox_path(sandbox_id), allow={404})
            raise _malformed()
        self._warn_if_older(sandbox_id, created.get("envdVersion"))
        _log.info("Created sandbox %s for sharing group %s", sandbox_id, spec.group_id)
        return Handle(sandbox_id, spec.space_id, spec.group_id, token)

    async def describe(self, handle: Handle) -> SandboxInfo:
        try:
            detail = await self._find(handle)
        except BaseException:
            self._checked.forget(handle.provider_id)
            raise
        if detail is None:
            self._checked.forget(handle.provider_id)
            return SandboxInfo("gone")
        state = _state(detail)
        if state != "running":
            self._checked.forget(handle.provider_id)
        return SandboxInfo(state, _proto_time(detail.get("endAt")))

    async def pause(self, handle: Handle) -> None:
        self._displays.forget(handle.provider_id)
        try:
            if await self._check(handle) == "running":
                try:
                    await self._control("POST", f"{_sandbox_path(handle.provider_id)}/pause", {})
                except E2BError as failure:
                    if failure.failure is not E2BFailure.CONFLICT:
                        raise
                    # A pause that meets a pause in progress, or the provider's own, is done
                    # when the sandbox is paused now.
                    self._checked.forget(handle.provider_id)
                    if await self._check(handle) != "stopped":
                        raise
        finally:
            self._checked.forget(handle.provider_id)

    async def resume(self, handle: Handle, idle_seconds: int) -> Handle:
        self._displays.forget(handle.provider_id)
        try:
            await self._check(handle)
            fence = self._checked.fence
            path = f"v2/{_sandbox_path(handle.provider_id)}/connect"
            seconds = max(1, idle_seconds)
            connected = await self._connect(path, {"timeout": seconds})
            if connected is None:
                _log.warning(
                    "Sandbox %s was paused unresponsive and resumes from disk", handle.provider_id
                )
                connected = await self._connect(
                    path, {"timeout": seconds, "memory": False}, from_disk=True
                )
                if connected is None:
                    raise _malformed()
                connected = (201, connected[1])
            status, resumed = connected
            self._warn_if_older(handle.provider_id, resumed.get("envdVersion"))
            self._checked.update(handle, "running", fence)
        except BaseException:
            self._checked.forget(handle.provider_id)
            raise
        token = resumed.get("envdAccessToken")
        return replace(
            handle,
            access_token=token if isinstance(token, str) and token else handle.access_token,
            was_paused=status == 201,
        )

    async def restart(self, handle: Handle, idle_seconds: int) -> Handle:
        """Wake the sandbox and end every process of its user; the files stay (SandboxBroker.Restart)."""
        running = await self.resume(handle, idle_seconds)
        try:
            async for _ in self.run(replace(running, for_bot=False), _STOP_EVERYTHING):
                pass
        except E2BError as failure:
            # The stop ends its own shell with the rest, so its answer means nothing.
            _log.info("The sandbox stop ended with %s", failure.failure)
        self._displays.forget(handle.provider_id)
        return running

    async def destroy(self, handle: Handle) -> None:
        self._displays.forget(handle.provider_id)
        try:
            if await self._find(handle) is not None:
                await self._control("DELETE", _sandbox_path(handle.provider_id), allow={404})
                _log.info("Destroyed sandbox %s", handle.provider_id)
        finally:
            self._checked.forget(handle.provider_id)

    async def set_network_policy(
        self, handle: Handle, network: str, allowed_hosts: tuple[str, ...]
    ) -> Handle:
        rules = network_rules(network, allowed_hosts, create=False)
        try:
            await self._check(handle)
            await self._control("PUT", f"{_sandbox_path(handle.provider_id)}/network", rules)
        except BaseException:
            self._checked.forget(handle.provider_id)
            raise
        return handle

    # endregion
    # region Commands (EnvdClient.cs)

    async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        """Stream a command's output and end with its exit, or a timed-out exit at its limit.

        A command closed early (cancelled, or the caller stopped reading) is killed by its pid.
        """
        completed = False
        try:
            if await self._check(handle) != "running":
                raise _paused()
            if handle.for_bot and self.capabilities.desktop:
                async for output in self._for_bot(handle, command):
                    yield output
            else:
                async for output in self._start(handle, command):
                    yield output
            completed = True
        finally:
            if not completed:
                self._checked.forget(handle.provider_id)

    async def _for_bot(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        """A bot's command behind the wrapper that lets go of held buttons. The wrapper's head
        comes first on stdout and says what it let go of; a command cannot pass for it."""
        wrapped = replace(
            command,
            program="/bin/bash",
            arguments=("-p", "-c", _WRAP_FOR_BOT, "drover", command.program, *command.arguments),
        )
        head: bytearray | None = bytearray()
        async for output in self._start(handle, wrapped):
            if head is None or output.stream == "stderr":
                yield output
                continue
            if output.stream == "exit":
                # The command ended before its head was whole.
                raise _error(
                    E2BFailure.UNAVAILABLE, "The sandbox command did not say what was held."
                )
            head.extend(output.data)
            if len(head) < BOT_HEAD_BYTES:
                continue
            let_go = _bot_head(bytes(head[:BOT_HEAD_BYTES]))
            if let_go is None:
                # Nothing ran: the wrapper exits on its own and its answer means nothing more.
                raise HeldButtonsError
            rest = bytes(head[BOT_HEAD_BYTES:])
            head = None
            if let_go:
                yield Output("let_go", buttons=let_go)
            if rest:
                yield Output("stdout", rest)

    async def _start(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        process: dict[str, Any] = {
            "cmd": command.program,
            "args": list(command.arguments),
            "envs": dict(command.environment),
        }
        if command.working_directory is not None:
            process["cwd"] = command.working_directory
        start = json.dumps(
            {"process": process, "stdin": command.stdin is not None}, separators=(",", ":")
        ).encode()
        headers = {
            **self._daemon_headers(handle),
            "Connect-Timeout-Ms": str(command.timeout_seconds * 1000),
            "Keepalive-Ping-Interval": "50",
            "Content-Type": _CONNECT_JSON,
        }
        deadline = asyncio.get_running_loop().time() + command.timeout_seconds + _DEADLINE_GRACE
        pid: int | None = None
        exited = False
        try:
            async with asyncio.timeout(_ANSWER_SECONDS):
                response = await self._send(
                    "POST",
                    self._daemon_url(handle, "process.Process/Start"),
                    data=frame(start),
                    headers=headers,
                    sandbox_plane=True,
                )
            async with response:
                frames = read_frames(response.content)
                while True:
                    try:
                        async with asyncio.timeout_at(deadline):
                            message = await anext(frames, None)
                    except TimeoutError:
                        message = _timed_out()
                    except E2BError as failure:
                        if failure.failure is not E2BFailure.TIMED_OUT:
                            raise
                        message = failure
                    except (aiohttp.ClientError, OSError) as failure:
                        raise _transport(failure) or _unreachable() from failure
                    if message is None:
                        raise _ended_early()
                    if isinstance(message, E2BError):
                        # The daemon or this server's clock stopped the command at its limit.
                        if pid is not None:
                            await self._kill(handle, pid)
                            pid = None
                        exited = True
                        yield Output("exit", timed_out=True)
                        return
                    event = process_event(message)
                    if isinstance(event, _Started):
                        pid = event.pid
                        if command.stdin is not None:
                            await self._send_input(handle, pid, command.stdin)
                        continue
                    if event is None:
                        continue
                    exited = event.stream == "exit"
                    yield event
                    if exited:
                        return
        finally:
            if not exited and pid is not None:
                await self._kill(handle, pid)

    async def _send_input(self, handle: Handle, pid: int, stdin: bytes) -> None:
        selector = {"pid": pid}
        await self._unary(
            handle,
            "process.Process/SendInput",
            {"process": selector, "input": {"stdin": base64.b64encode(stdin).decode()}},
        )
        await self._unary(handle, "process.Process/CloseStdin", {"process": selector})

    async def _kill(self, handle: Handle, pid: int) -> None:
        try:
            async with asyncio.timeout(_KILL_SECONDS):
                await self._unary(
                    handle,
                    "process.Process/SendSignal",
                    {"process": {"pid": pid}, "signal": "SIGNAL_SIGKILL"},
                )
        except (E2BError, TimeoutError) as failure:
            _log.warning(
                "Could not stop process %s in sandbox %s: %s",
                pid,
                handle.provider_id,
                failure.failure if isinstance(failure, E2BError) else "timed out",
            )

    async def _unary(self, handle: Handle, method: str, body: Mapping[str, Any]) -> None:
        async with asyncio.timeout(_ANSWER_SECONDS):
            response = await self._send(
                "POST",
                self._daemon_url(handle, method),
                json_body=body,
                headers=self._daemon_headers(handle),
                sandbox_plane=True,
            )
            async with response:
                await response.read()

    # endregion
    # region Files and keep-alive (E2BSandboxProvider.cs, EnvdClient.cs, IdleTimedContent.cs)

    async def keep_alive(self, handle: Handle, idle_seconds: int) -> None:
        try:
            await self._check(handle)
            await self._control(
                "POST",
                f"{_sandbox_path(handle.provider_id)}/timeout",
                {"timeout": max(1, idle_seconds)},
            )
        except BaseException:
            self._checked.forget(handle.provider_id)
            raise

    async def read_file(self, handle: Handle, path: str) -> AsyncIterator[bytes]:
        """The bytes as they arrive. Closing the iterator early releases the connection."""
        completed = False
        try:
            await self._check_running(handle)
            response = await self._file_call(handle, "GET", path, self._daemon_headers(handle))
            async with response:
                try:
                    async for chunk in response.content.iter_chunked(_FILE_CHUNK):
                        yield chunk
                except (aiohttp.ClientError, OSError, asyncio.IncompleteReadError) as failure:
                    mapped = _transport(failure) or _unreachable()
                    _log.warning(
                        "Reading a file from sandbox %s failed with %s",
                        handle.provider_id,
                        mapped.failure,
                    )
                    raise mapped from failure
            completed = True
        finally:
            if not completed:
                self._checked.forget(handle.provider_id)

    async def write_file(self, handle: Handle, path: str, content: bytes) -> None:
        headers = {**self._daemon_headers(handle), "Content-Type": "application/octet-stream"}
        try:
            await self._check_running(handle)
            try:
                async with asyncio.timeout(_UPLOAD_CEILING) as limit:
                    response = await self._file_call(
                        handle, "POST", path, headers, data=_idle_timed(content, limit)
                    )
                    async with response:
                        await response.read()
            except TimeoutError as failure:
                _log.warning("The sandbox daemon for %s did not answer in time", handle.provider_id)
                raise _unreachable() from failure
        except BaseException:
            self._checked.forget(handle.provider_id)
            raise

    async def list_files(self, handle: Handle, path: str) -> list[Entry]:
        try:
            await self._check_running(handle)
            async with asyncio.timeout(_ANSWER_SECONDS):
                try:
                    response = await self._send(
                        "POST",
                        self._daemon_url(handle, "filesystem.Filesystem/ListDir"),
                        json_body={"path": path, "depth": 1},
                        headers=self._daemon_headers(handle),
                        sandbox_plane=True,
                    )
                except E2BError as failure:
                    if failure.failure is E2BFailure.NOT_FOUND:
                        raise _path_missing() from failure
                    raise
                async with response:
                    reply = await _read_json(response)
        except BaseException:
            self._checked.forget(handle.provider_id)
            raise
        entries = reply.get("entries") if isinstance(reply, dict) else None
        if reply is not None and not isinstance(reply, dict):
            raise _malformed()
        return [_entry(entry) for entry in entries or []]

    async def _check_running(self, handle: Handle) -> None:
        if await self._check(handle) != "running":
            raise _paused()

    async def _file_call(
        self,
        handle: Handle,
        method: str,
        path: str,
        headers: dict[str, str],
        *,
        data: Any = None,
    ) -> aiohttp.ClientResponse:
        # Uri.EscapeDataString, as the other server writes it.
        url = self._daemon_url(handle, f"files?path={quote(path, safe='')}&username={_USER}")
        try:
            return await self._send(method, url, data=data, headers=headers, sandbox_plane=True)
        except E2BError as failure:
            if failure.failure is E2BFailure.NOT_FOUND:
                raise _path_missing() from failure
            raise

    # endregion
    # region Desktop

    # DesktopCommands.cs through this adapter's own command call, as the broker runs them.

    async def screen(self, handle: Handle) -> Picture:
        await self._ensure_display(handle)
        output, error, exit_code, let_go = await self._collect(
            handle, desktop.screenshot(), _MAX_PICTURE
        )
        if exit_code != 0 or error or len(output) < 24:
            raise _error(E2BFailure.UNAVAILABLE, "The sandbox screen could not be captured.")
        width, height = struct.unpack(">II", output[16:24])
        return Picture(output, width, height, let_go)

    async def input(self, handle: Handle, action: Mapping[str, object]) -> LetGo:
        try:
            command = _DESKTOP.command(action)
        except DesktopActionError as failure:
            raise _error(E2BFailure.NOT_SUPPORTED, str(failure)) from None
        if desktop.needs_display(action):
            await self._ensure_display(handle)
        output, _, exit_code, let_go = await self._collect(handle, command, _MAX_DESKTOP_OUTPUT)
        if exit_code != 0:
            raise _error(E2BFailure.UNAVAILABLE, "The sandbox desktop action was refused.")
        if action.get("recorded") and output:
            # The deadline's lift printed the button's number: the sandbox still recorded it.
            try:
                return (*let_go, desktop.button_named(output))
            except ValueError as failure:
                raise _error(E2BFailure.UNAVAILABLE, str(failure)) from None
        return let_go

    async def secret_input(self, handle: Handle, payload: SecretPayload) -> None:
        await self._ensure_display(handle)
        _, _, exit_code, _ = await self._collect(
            handle, desktop.type_secret(payload), _MAX_DESKTOP_OUTPUT
        )
        if exit_code != 0:
            raise _error(E2BFailure.UNAVAILABLE, "The secret could not be confirmed typed.")

    async def open_terminal(
        self, handle: Handle, request: TerminalRequest
    ) -> AsyncIterator[TerminalEvent]:
        if await self._check(handle) != "running":
            raise _paused()
        terminal_id = secrets.token_hex(16)
        tag = f"drover-term-{terminal_id}"
        process: dict[str, Any] = {
            "cmd": "/bin/bash",
            "args": ["-i", "-l"],
            "envs": {"TERM": "xterm-256color", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
        }
        if request.working_directory is not None:
            process["cwd"] = request.working_directory
        start = json.dumps(
            {
                "process": process,
                "pty": {"size": {"cols": request.size.columns, "rows": request.size.rows}},
                "tag": tag,
            },
            separators=(",", ":"),
        ).encode()
        headers = {
            **self._daemon_headers(handle),
            "Keepalive-Ping-Interval": "50",
            "Content-Type": _CONNECT_JSON,
        }
        live = _E2BTerminal(tag)
        self._terminals[(handle.provider_id, terminal_id)] = live
        started = False
        try:
            async with asyncio.timeout(_ANSWER_SECONDS):
                response = await self._send(
                    "POST",
                    self._daemon_url(handle, "process.Process/Start"),
                    data=frame(start),
                    headers=headers,
                    sandbox_plane=True,
                )
            async with response:
                async for message in read_frames(response.content):
                    event = terminal_event(message, terminal_id)
                    if isinstance(event, _Started):
                        if not started:
                            started = True
                            yield TerminalEvent("started", terminal_id)
                        continue
                    if event is None:
                        continue
                    for queue in list(live.listeners):
                        queue.put_nowait(event)
                    yield event
                    if event.kind == "exit":
                        live.exit_code = event.exit_code
                        return
            if not started:
                raise _error(E2BFailure.UNAVAILABLE, "The sandbox did not start a terminal.")
        finally:
            self._terminals.pop((handle.provider_id, terminal_id), None)
            for queue in live.listeners:
                queue.put_nowait(None)

    async def attach_terminal(
        self, handle: Handle, terminal_id: str
    ) -> AsyncIterator[TerminalEvent]:
        if await self._check(handle) != "running":
            raise _paused()
        live = self._terminals.get((handle.provider_id, terminal_id))
        tag = f"drover-term-{terminal_id}"
        if live is not None:
            yield TerminalEvent("started", terminal_id)
            queue: asyncio.Queue[TerminalEvent | None] = asyncio.Queue()
            live.listeners.append(queue)
            try:
                while True:
                    event = await queue.get()
                    if event is None:
                        break
                    yield event
            finally:
                if queue in live.listeners:
                    live.listeners.remove(queue)
            return
        headers = {
            **self._daemon_headers(handle),
            "Keepalive-Ping-Interval": "50",
            "Content-Type": _CONNECT_JSON,
        }
        body = frame(json.dumps({"process": {"tag": tag}}, separators=(",", ":")).encode())
        try:
            async with asyncio.timeout(_ANSWER_SECONDS):
                response = await self._send(
                    "POST",
                    self._daemon_url(handle, "process.Process/Connect"),
                    data=body,
                    headers=headers,
                    sandbox_plane=True,
                )
        except E2BError as failure:
            if failure.failure is E2BFailure.NOT_FOUND:
                raise _error(
                    E2BFailure.NOT_FOUND, "The terminal or the sandbox is gone."
                ) from failure
            raise
        started = False
        async with response:
            async for message in read_frames(response.content):
                attached = terminal_event(message, terminal_id)
                if isinstance(attached, _Started):
                    if not started:
                        started = True
                        yield TerminalEvent("started", terminal_id)
                    continue
                if attached is None:
                    continue
                if not started:
                    started = True
                    yield TerminalEvent("started", terminal_id)
                yield attached
                if attached.kind == "exit":
                    return
        if not started:
            raise _error(E2BFailure.NOT_FOUND, "The terminal or the sandbox is gone.")

    async def write_terminal(self, handle: Handle, terminal_id: str, data: bytes) -> None:
        await self._check_running(handle)
        await self._unary(
            handle,
            "process.Process/SendInput",
            {
                "process": {"tag": f"drover-term-{terminal_id}"},
                "input": {"pty": base64.b64encode(data).decode()},
            },
        )

    async def resize_terminal(self, handle: Handle, terminal_id: str, size: TerminalSize) -> None:
        await self._check_running(handle)
        await self._unary(
            handle,
            "process.Process/Update",
            {
                "process": {"tag": f"drover-term-{terminal_id}"},
                "pty": {"size": {"cols": size.columns, "rows": size.rows}},
            },
        )

    async def close_terminal(self, handle: Handle, terminal_id: str) -> None:
        await self._check(handle)
        try:
            await self._unary(
                handle,
                "process.Process/SendSignal",
                {
                    "process": {"tag": f"drover-term-{terminal_id}"},
                    "signal": "SIGNAL_SIGKILL",
                },
            )
        except E2BError as failure:
            if failure.failure is not E2BFailure.NOT_FOUND:
                raise

    async def list_terminals(self, handle: Handle) -> list[str]:
        await self._check_running(handle)
        answer = await self._unary_json(handle, "process.Process/List", {})
        found: list[str] = []
        processes = answer.get("processes") if isinstance(answer, dict) else None
        if not isinstance(processes, list):
            return [
                terminal_id
                for provider_id, terminal_id in self._terminals
                if provider_id == handle.provider_id
            ]
        for item in processes:
            if not isinstance(item, dict):
                continue
            tag = item.get("tag")
            if isinstance(tag, str) and tag.startswith("drover-term-"):
                found.append(tag.removeprefix("drover-term-"))
        return found

    async def _unary_json(self, handle: Handle, method: str, body: Mapping[str, Any]) -> Any:
        async with asyncio.timeout(_ANSWER_SECONDS):
            response = await self._send(
                "POST",
                self._daemon_url(handle, method),
                json_body=body,
                headers=self._daemon_headers(handle),
                sandbox_plane=True,
            )
            async with response:
                return await _read_json(response)

    async def _ensure_display(self, handle: Handle) -> None:
        await desktop.ensure_display(
            self._displays, handle, self.run, lambda text: _error(E2BFailure.UNAVAILABLE, text)
        )

    async def _collect(
        self, handle: Handle, command: Command, limit: int
    ) -> tuple[bytes, bytes, int | None, LetGo]:
        stdout, stderr = bytearray(), bytearray()
        exit_code: int | None = None
        let_go: LetGo = ()
        async for output in self.run(handle, command):
            if output.stream in {"stdout", "stderr"}:
                target = stdout if output.stream == "stdout" else stderr
                if len(output.data) > limit - len(target):
                    raise _error(
                        E2BFailure.UNAVAILABLE, "The sandbox command returned too much output."
                    )
                target.extend(output.data)
            elif output.stream == "exit":
                exit_code = None if output.timed_out else output.exit_code
            elif output.stream == "let_go":
                let_go = output.buttons
        return bytes(stdout), bytes(stderr), exit_code, let_go

    # endregion
    # region Provider records

    async def _check(self, handle: Handle) -> ProviderState:
        cached = self._checked.get(handle)
        if cached is not None:
            return cached
        fence = self._checked.fence
        detail = await self._find(handle)
        if detail is None:
            raise _error(
                E2BFailure.NOT_FOUND,
                "The sandbox provider has no such sandbox, file, or folder.",
                not_started=True,
            )
        state = _state(detail)
        self._checked.store(handle, state, fence)
        return state

    async def _find(self, handle: Handle) -> dict[str, Any] | None:
        if not _SANDBOX_ID.fullmatch(handle.provider_id):
            raise _handle_mismatch()
        detail = await self._control("GET", _sandbox_path(handle.provider_id), allow={404})
        if detail is None:
            return None
        metadata = detail.get("metadata") if isinstance(detail, dict) else None
        if (
            not isinstance(detail, dict)
            or detail.get("sandboxID") != handle.provider_id
            or not isinstance(metadata, dict)
            or metadata.get(SPACE_METADATA) != str(handle.space_id)
            or metadata.get(GROUP_METADATA) != str(handle.group_id)
        ):
            _log.warning(
                "Refused sandbox %s: the provider's metadata does not match the handle for space %s",
                handle.provider_id,
                handle.space_id,
            )
            raise _handle_mismatch()
        return detail

    def _warn_if_older(self, sandbox_id: str, version: object) -> None:
        if not isinstance(version, str) or sandbox_id in self._warned:
            return
        try:
            parts = tuple(int(part) for part in version.split("."))
        except ValueError:
            return
        if parts >= _VERIFIED_DAEMON:
            return
        self._warned.add(sandbox_id)
        _log.warning(
            "Sandbox %s uses daemon %s, older than verified version %s",
            sandbox_id,
            version,
            ".".join(map(str, _VERIFIED_DAEMON)),
        )

    # endregion
    # region HTTP (ControlPlaneClient.cs)

    async def _control(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        headers: Mapping[str, str] | None = None,
        allow: frozenset[int] | set[int] = frozenset(),
    ) -> Any:
        """One control-plane call. None for an allowed failure status or an empty answer."""
        if not self._settings.api_key:
            raise _missing_key()
        response = await self._send(
            method,
            self._api.join(URL(path, encoded=True)),
            json_body=body,
            headers={"X-API-Key": self._settings.api_key, **(headers or {})},
            sandbox_plane=False,
            allow=allow,
        )
        async with asyncio.timeout(_ANSWER_SECONDS):
            async with response:
                if response.status in allow:
                    return None
                return await _read_json(response)

    async def _connect(
        self, path: str, body: Mapping[str, Any], *, from_disk: bool = False
    ) -> tuple[int, dict[str, Any]] | None:
        """Connect, or None when the guest did not answer and the resume must be from disk."""
        if not self._settings.api_key:
            raise _missing_key()
        response = await self._send(
            "POST",
            self._api.join(URL(path, encoded=True)),
            json_body=body,
            headers={"X-API-Key": self._settings.api_key},
            sandbox_plane=False,
            allow=None,
        )
        async with asyncio.timeout(_ANSWER_SECONDS):
            async with response:
                if 200 <= response.status < 300:
                    answer = await _read_json(response)
                    if not isinstance(answer, dict):
                        raise _malformed()
                    return response.status, answer
                status, code, should_retry, retry_after = await _answer_parts(response)
                if code == _GUEST_UNRESPONSIVE and not from_disk:
                    return None
                raise _from_answer(status, code, should_retry, retry_after, False)

    async def _send(
        self,
        method: str,
        url: URL,
        *,
        data: bytes | None = None,
        json_body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str],
        sandbox_plane: bool,
        allow: frozenset[int] | set[int] | None = frozenset(),
    ) -> aiohttp.ClientResponse:
        """Send and return a successful (or allowed) answer; any other becomes its failure.

        ``allow=None`` returns every answer unread, for a caller that reads the error itself.
        """
        if json_body is not None:
            data = json.dumps(json_body, separators=(",", ":")).encode()
            headers = {"Content-Type": "application/json", **headers}

        def attempt() -> Awaitable[aiohttp.ClientResponse]:
            return self._client().request(
                method, url, data=data, headers=headers, allow_redirects=False
            )

        try:
            response = await (attempt() if sandbox_plane else self._resilience.send(attempt))
        except (aiohttp.ClientError, OSError) as failure:
            mapped = _transport(failure) or _unreachable()
            _log.warning("The sandbox provider failed with %s", mapped.failure)
            raise mapped from failure
        if allow is None:
            return response
        if 200 <= response.status < 300 or response.status in allow:
            return response
        async with response:
            raise await _answer_error(response, sandbox_plane)

    def _client(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                connector=guarded_connector(self._allow_private_network),
                cookie_jar=aiohttp.DummyCookieJar(),
                trust_env=False,
                auto_decompress=False,
            )
        return self._session

    def _daemon_url(self, handle: Handle, method: str) -> URL:
        return URL(self._daemon.format(id=handle.provider_id)).join(URL(method, encoded=True))

    @staticmethod
    def _daemon_headers(handle: Handle) -> dict[str, str]:
        return {
            "X-Access-Token": handle.access_token,
            "Authorization": _BASIC_USER,
            "Connect-Protocol-Version": "1",
        }

    # endregion


async def _read_up_to(response: aiohttp.ClientResponse, limit: int) -> bytes:
    """The whole body, or only enough of a longer one to show that it is over ``limit``."""
    body = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        body.extend(chunk)
        if len(body) > limit:
            break
    return bytes(body)


async def _read_json(response: aiohttp.ClientResponse) -> Any:
    length = response.content_length
    if length is not None and length > _MAX_CONTROL_ANSWER:
        raise _malformed()
    try:
        body = await _read_up_to(response, _MAX_CONTROL_ANSWER)
    except (aiohttp.ClientError, asyncio.IncompleteReadError) as failure:
        raise _transport(failure) or _unreachable() from failure
    if len(body) > _MAX_CONTROL_ANSWER:
        raise _malformed()
    if not body.strip():
        return None
    try:
        return json.loads(body)
    except (ValueError, UnicodeDecodeError) as error:
        raise _malformed() from error


def _sandbox_path(sandbox_id: str) -> str:
    return f"sandboxes/{sandbox_id}"


def _metadata(space_id: object, group_id: object) -> dict[str, str]:
    return {SPACE_METADATA: str(space_id), GROUP_METADATA: str(group_id)}


def _state(detail: Mapping[str, Any]) -> ProviderState:
    state = detail.get("state")
    if state == "paused":
        return "stopped"
    if state != "running":
        _log.debug("The provider reported sandbox state %s", state)
    return "running"


def e2b_provider_from_environment(env: Mapping[str, str]) -> E2BSandboxProvider:
    return E2BSandboxProvider(e2b_settings(env))
