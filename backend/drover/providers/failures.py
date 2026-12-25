"""Provider failures in the run engine's terms, and when a model call may be sent again.

Ports ModelProviderException and ModelFailure (Drover.Domain), ProtocolFailureMapping, PlanFailures,
ProviderRefusalReason and the RetryRules of the OpenAI-compatible, Venice, Anthropic and Gemini adapters. The
provider's own words are never repeated: they can quote the person's input.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal

import aiohttp

from drover.providers.resilience import (
    BASE_DELAY,
    MAX_RETRIES,
    MODEL_ATTEMPT_SECONDS,
    MODEL_TOTAL_SECONDS,
    BrokenCircuit,
    CircuitBreaker,
    decorrelated_jitter,
)
from drover.providers.transport import OutboundBlockedError, SecureTransport

type Kind = Literal[
    "invalid_key", "retry_later", "out_of_credit", "unreachable", "rejected", "too_long"
]

# The most of an error body that is read (MaxErrorBytes, MaxBody, MaxBodyBytes). A longer body says only its status.
MAX_ERROR_BYTES = 64 * 1024


class ProviderError(RuntimeError):
    pass


class ProviderFailure(ProviderError):
    """ModelProviderException: why a provider call failed, in plain words for the person setting it up."""

    def __init__(
        self,
        kind: Kind,
        message: str,
        *,
        retry_after: float | None = None,
        status: int | None = None,
        reason: str | None = None,
    ) -> None:
        super().__init__(message)
        self.kind: Kind = kind
        self.message = message
        self.retry_after = retry_after
        self.status = status
        self.reason = reason

    @property
    def code(self) -> str:
        """The run error's code (RunExecutor: TooLong is context_too_long, the rest ToWireName)."""
        return "context_too_long" if self.kind == "too_long" else self.kind

    def with_reason(self, reason: str | None) -> ProviderFailure:
        if reason is None or not reason.strip():
            return self
        return ProviderFailure(
            self.kind,
            f"{self.message.rstrip('.')}: {reason}",
            retry_after=self.retry_after,
            status=self.status,
            reason=reason,
        )


class ProviderTooLong(ProviderFailure):
    """The provider says the conversation is longer than the model can read (ModelFailure.TooLong)."""

    def __init__(self, *, status: int | None = None) -> None:
        super().__init__(
            "too_long",
            "The provider says this conversation is longer than the model can read.",
            status=status,
        )


def from_status(status: int, retry_after: float | None = None) -> ProviderFailure:
    """ModelProviderException.FromStatus."""
    if status <= 0:
        return from_network()
    if status in (401, 403):
        failure = ProviderFailure(
            "invalid_key",
            "The provider rejected the API key. Check the key on the connection and save it again.",
        )
    elif status == 402:
        failure = ProviderFailure(
            "out_of_credit", "The provider says the account is out of credit."
        )
    elif status == 429:
        failure = ProviderFailure(
            "retry_later",
            "The provider is limiting requests right now. Try again in a moment.",
            retry_after=retry_after,
        )
    elif status >= 500:
        failure = ProviderFailure(
            "unreachable", f"The provider failed on its side (HTTP {status}). Try again shortly."
        )
    else:
        failure = ProviderFailure("rejected", f"The provider refused the request (HTTP {status}).")
    failure.status = status
    return failure


def from_network() -> ProviderFailure:
    return ProviderFailure(
        "unreachable",
        "The provider could not be reached. Check the address and that the server is running.",
    )


def from_timeout() -> ProviderFailure:
    return ProviderFailure(
        "unreachable", "The provider took too long to answer. Try again shortly."
    )


def from_refusal(message: str) -> ProviderFailure:
    """The deployment does not allow this call. Trying again changes nothing."""
    return ProviderFailure("rejected", message)


def from_limit(what: str) -> ProviderFailure:
    return ProviderFailure(
        "rejected", f"The provider's {what} is larger than this server accepts, so it was not used."
    )


def from_malformed() -> ProviderFailure:
    return ProviderFailure(
        "rejected", "The provider answered in a form DroverHand does not understand."
    )


def cut_short() -> ProviderFailure:
    """ResponsesChatClient.CutShort: the stream closed before the provider said the answer ended."""
    return ProviderFailure(
        "unreachable", "The provider's answer stopped before it was finished. Try again."
    )


def transport_failure(error: BaseException, *, malformed: bool) -> ProviderFailure:
    """A failure with no answer. A JSON fault is malformed for Anthropic and Gemini, a network fault for the rest."""
    blocked = _blocked(error)
    if blocked is not None:
        return from_refusal(str(blocked))
    if isinstance(error, TimeoutError):
        return from_timeout()
    if isinstance(error, ValueError) and not isinstance(error, UnicodeDecodeError) and malformed:
        return from_malformed()
    return from_network()


def _blocked(error: BaseException) -> OutboundBlockedError | None:
    seen: BaseException | None = error
    for _ in range(8):
        if seen is None:
            return None
        if isinstance(seen, OutboundBlockedError):
            return seen
        found = getattr(seen, "os_error", None)
        if isinstance(found, OutboundBlockedError):
            return found
        seen = seen.__cause__ or seen.__context__
    return None


# OpenAI-compatible -----------------------------------------------------------------------------------------------

_LIMIT_REACHED = "Your ChatGPT plan has reached its limit for now."
_PLAN_CODES: dict[str, Callable[[], ProviderFailure]] = {
    "subscription_sharing_usage_limit_exceeded": lambda: ProviderFailure(
        "out_of_credit", _LIMIT_REACHED
    ),
    "usage_limit_reached": lambda: ProviderFailure("out_of_credit", _LIMIT_REACHED),
    "usage_not_included": lambda: ProviderFailure("out_of_credit", _LIMIT_REACHED),
    "subscription_sharing_user_not_eligible": lambda: from_refusal(
        "This ChatGPT account cannot be used in other apps. You can add an API key instead."
    ),
    "subscription_sharing_usage_unavailable": lambda: ProviderFailure(
        "retry_later", "ChatGPT could not check your plan just now. Try again shortly."
    ),
    "subscription_sharing_user_unavailable": lambda: ProviderFailure(
        "retry_later", "ChatGPT could not check your plan just now. Try again shortly."
    ),
    "subscription_sharing_unsupported_capability": lambda: from_refusal(
        "ChatGPT does not take part of this request on a personal plan. "
        "Leave out the file, tool or setting and try again."
    ),
    "subscription_sharing_route_not_supported": lambda: from_refusal(
        "ChatGPT does not take this kind of request on a personal plan."
    ),
    "subscription_sharing_invalid_user": lambda: ProviderFailure(
        "invalid_key", "ChatGPT did not accept your sign-in. Sign in again."
    ),
    "chatpass_v2_scope_not_authorized": lambda: from_refusal(
        "ChatGPT did not allow this request for your sign-in. Sign in again and allow plan use."
    ),
    "chatpass_v2_invalid_authorization_context": lambda: from_refusal(
        "ChatGPT did not allow this request for your sign-in. Sign in again and allow plan use."
    ),
}


def plan_failure(code: object) -> ProviderFailure | None:
    """PlanFailures.For."""
    made = _PLAN_CODES.get(code) if isinstance(code, str) else None
    return made() if made is not None else None


def _plan_failure_in(body: object) -> ProviderFailure | None:
    """PlanFailures.Read: error.code, then error.type."""
    error = _object(body).get("error")
    if not isinstance(error, dict):
        return None
    return plan_failure(error.get("code")) or plan_failure(error.get("type"))


def failure_for(code: object) -> ProviderFailure:
    """ResponsesChatClient.FailureFor: an error code inside a Responses answer or stream."""
    plan = plan_failure(code)
    if plan is not None:
        return plan
    word = code.replace("_", "").lower() if isinstance(code, str) else None
    if word in ("ratelimitexceeded", "slowdown", "serverisoverloaded"):
        return from_status(429)
    if word == "insufficientquota":
        return from_status(402)
    if word == "contextlengthexceeded":
        return ProviderTooLong()
    if word == "servererror":
        return ProviderFailure(
            "unreachable", "The provider failed on its side while answering. Try again shortly."
        )
    return ProviderFailure("rejected", "The provider stopped before the reply was finished.")


_CONTEXT_PHRASES = (
    "context length",
    "context window",
    "maximum context",
    "too many tokens",
    "prompt is too long",
)


def says_too_long(status: int, body: object) -> bool:
    """ProviderRefusalReason.IsContextTooLong, for an HTTP 400 answer's body."""
    if status != 400:
        return False
    if isinstance(body, (bytes, bytearray)):
        body = parse_json(body)
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        return error.get("code") == "context_length_exceeded"
    return isinstance(error, str) and any(p in error.lower() for p in _CONTEXT_PHRASES)


def compatible_failure(
    status: int, body: object, headers: Mapping[str, str], retry_after: float | None
) -> ProviderFailure:
    """ProtocolFailureMapping.Describe and Refused for an answer with an error status."""
    plan = _plan_failure_in(body)
    if plan is not None:
        return plan
    if status == 400 and says_too_long(status, body):
        return ProviderTooLong(status=400)
    failure = from_status(status, retry_after)
    if 400 <= status < 500 and status not in (401, 402, 403, 429):
        return failure.with_reason(refusal_reason(body))
    return failure


def compatible_retry_after(headers: Mapping[str, str]) -> float | None:
    """ProtocolFailureMapping.ParseRetryAfter: whole seconds or an HTTP date."""
    value = headers.get("Retry-After")
    if value is None:
        return None
    if value.isascii() and value.isdigit():
        return float(int(value))
    return _until(value)


def venice_retry_after(headers: Mapping[str, str]) -> float | None:
    """VeniceChatClient.WithReset: the quota reset replaces the wait."""
    reset = venice_reset(headers)
    return reset if reset is not None else compatible_retry_after(headers)


_VENICE_RESETS = ("x-ratelimit-resets", "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens")


def venice_reset(headers: Mapping[str, str], now: datetime | None = None) -> float | None:
    """VeniceHeaders.WaitUntilReset: the longest wait of the reset headers, Unix milliseconds."""
    moment = (now or datetime.now(UTC)).timestamp() * 1000
    waits = [
        max(0.0, (int(value) - moment) / 1000)
        for name in _VENICE_RESETS
        if (value := headers.get(name)) is not None and value.isascii() and value.isdigit()
    ]
    return max(waits) if waits else None


# ProviderRefusalReason.Read --------------------------------------------------------------------------------------

_MAX_REASON = 400
_MAX_SUMMARY = 120
_MAX_ISSUE = 160
_MAX_ISSUES = 3
_MAX_DEPTH = 12
_MAX_PART = 64


def refusal_reason(body: object) -> str | None:
    """Why the provider refused, keeping only what cannot repeat the person's input."""
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if isinstance(error, dict):
        reason = _coded(error)
    elif isinstance(error, str):
        reason = _detailed(error, body)
    else:
        reason = None
    return None if reason is None or not reason.strip() else _bound(reason, _MAX_REASON)


def _coded(error: dict[str, Any]) -> str | None:
    code = _identifier(_text(error, "code")) or _identifier(_text(error, "type"))
    param = _path(_text(error, "param"))
    if code is None and param is None:
        return None
    if param is None:
        return code
    if code is None:
        return f"the provider objected to {param}"
    return f"{code} ({param})"


def _detailed(summary: str, root: dict[str, Any]) -> str | None:
    issues: list[str] = []
    if "details" in root:
        _collect(root["details"], [], issues)
    said = _clean(summary, _MAX_SUMMARY)
    if not issues:
        return said
    joined = "; ".join(issues)
    return joined if said is None else f"{said}: {joined}"


def _collect(node: object, path: list[str], issues: list[str]) -> None:
    if len(issues) >= _MAX_ISSUES or len(path) > _MAX_DEPTH:
        return
    if isinstance(node, list):
        for issue in node:
            if len(issues) >= _MAX_ISSUES:
                break
            _collect_listed(issue, issues)
        return
    if not isinstance(node, dict):
        return
    listed = node.get("issues")
    if isinstance(listed, list):
        _collect(listed, path, issues)
        return
    errors = node.get("_errors")
    if isinstance(errors, list):
        for error in errors:
            if len(issues) >= _MAX_ISSUES:
                break
            _add_issue(path, error if isinstance(error, str) else None, issues)
    for name, child in node.items():
        if name == "_errors":
            continue
        if len(issues) >= _MAX_ISSUES:
            return
        _collect(child, [*path, _path_part(name)], issues)


def _collect_listed(issue: object, issues: list[str]) -> None:
    if not isinstance(issue, dict):
        return
    parts = issue.get("path")
    path = (
        [_path_part(_json_text(part)) for part in parts[:_MAX_DEPTH]]
        if isinstance(parts, list)
        else []
    )
    _add_issue(path, _text(issue, "message"), issues)


def _json_text(value: object) -> str:
    """JsonElement.ToString: a string as itself, anything else as its JSON."""
    return value if isinstance(value, str) else json.dumps(value)


def _add_issue(path: list[str], message: str | None, issues: list[str]) -> None:
    where = ".".join(path) if path else None
    said = _clean(message, _MAX_ISSUE)
    if where is None and said is None:
        return
    issue = (
        said
        if where is None
        else f"{where} was not accepted"
        if said is None
        else f"{where}: {said}"
    )
    if issue is not None and issue not in issues:
        issues.append(issue)


def _clean(text: str | None, limit: int) -> str | None:
    """A validator's words end where it repeats the value it received; only the first line is kept."""
    if text is None or not text.strip():
        return None
    line = text.split("\n", 1)[0]
    received = line.lower().find("received")
    if received >= 0:
        line = line[:received].rstrip(" ,:;")
    printable = "".join(c for c in line if not _is_control(c)).strip()
    return _bound(printable, limit) if printable else None


def _is_control(character: str) -> bool:
    point = ord(character)
    return point < 0x20 or 0x7F <= point <= 0x9F


def _identifier(value: str | None) -> str | None:
    if value is not None and 0 < len(value) <= _MAX_PART and all(map(_path_character, value)):
        return value
    return None


def _path(value: str | None) -> str | None:
    if (
        value is not None
        and 0 < len(value) <= _MAX_REASON
        and all(_path_character(c) or c in "[]'" for c in value)
    ):
        return value
    return None


def _path_part(name: str) -> str:
    return name if 0 < len(name) <= _MAX_PART and all(map(_path_character, name)) else "?"


def _path_character(character: str) -> bool:
    return (character.isascii() and character.isalnum()) or character in "_-.$"


def _bound(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"


def _text(element: dict[str, Any], name: str) -> str | None:
    value = element.get(name)
    return value if isinstance(value, str) else None


# Anthropic --------------------------------------------------------------------------------------------------------

_SPEND_LIMIT_CODES = frozenset(
    {
        "enforced_spend_limit_reached",
        "contract_spend_limit_reached",
        "linked_organization_spend_limit_reached",
    }
)
_THIRD_PARTY_EXTRA_USAGE = "third-party apps now draw from your extra usage, not your plan limits."


@dataclass(frozen=True, slots=True)
class AnthropicError:
    """What the provider said went wrong: type, message (never shown), code and request ID."""

    type: str | None = None
    message: str | None = None
    code: str | None = None
    request_id: str | None = None

    @staticmethod
    def of(body: object) -> AnthropicError:
        """AnthropicError.From: `{"error": {...}}` or the error object itself."""
        if not isinstance(body, dict):
            return AnthropicError()
        inner = body.get("error")
        error = inner if isinstance(inner, dict) else body
        details = error.get("details")
        return AnthropicError(
            _text(error, "type"),
            _text(error, "message"),
            _text(details, "error_code") if isinstance(details, dict) else None,
            _text(body, "request_id"),
        )


def anthropic_failure(
    status: int | None, error: AnthropicError, retry_after: float | None
) -> ProviderFailure:
    """AnthropicFailures.FromError."""
    message = (error.message or "").lower()
    if error.code in _SPEND_LIMIT_CODES:
        return ProviderFailure(
            "out_of_credit", "The provider says the account has reached its spend limit."
        )
    if error.type == "billing_error" or "credit balance is too low" in message:
        return from_status(402)
    if "prompt is too long" in message:
        return ProviderTooLong()
    if error.type == "overloaded_error" or status == 529:
        return ProviderFailure(
            "retry_later",
            "The provider is overloaded right now. Try again in a moment.",
            retry_after=retry_after,
        )
    if error.type == "rate_limit_error":
        return from_status(429, retry_after)
    if error.type in ("authentication_error", "permission_error"):
        return ProviderFailure(
            "invalid_key",
            "The provider rejected the API key. Check the key on the connection and save it again.",
            status=status,
        )
    if status == 400:
        return _anthropic_bad_request(error)
    if status is not None:
        return from_status(status, retry_after)
    if error.type in ("api_error", "timeout_error"):
        return from_status(500)
    return ProviderFailure("rejected", "The provider stopped before the reply was finished.")


def _anthropic_bad_request(error: AnthropicError) -> ProviderFailure:
    generic = from_status(400)
    named = {
        "claude_code_version_too_old": "Anthropic requires a newer Claude Code client version "
        "for this request (HTTP 400).",
        "available_tools_limit_exceeded": "Anthropic rejected the number or size of the "
        "available tools (HTTP 400).",
        "organization_on_hold": "Anthropic put the organization on hold (HTTP 400).",
    }
    message = named.get(error.code or "")
    if message is None:
        extra = error.type == "invalid_request_error" and (error.message or "").lower().startswith(
            _THIRD_PARTY_EXTRA_USAGE
        )
        message = (
            "Anthropic requires extra usage for this third-party request (HTTP 400)."
            if extra
            else generic.message
        )
    request = error.request_id
    if (
        request is not None
        and 12 <= len(request) <= 64
        and request.startswith("req_")
        and all(c.isascii() and c.isalnum() for c in request[4:])
    ):
        message = f"{message} Anthropic request ID {request}."
    return ProviderFailure(generic.kind, message, status=generic.status)


def anthropic_retry_after(headers: Mapping[str, str]) -> float | None:
    """AnthropicFailures.ParseRetryAfter: seconds, with a fraction, or an HTTP date."""
    value = headers.get("retry-after")
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return _until(value)
    return seconds if seconds >= 0 and value.replace(".", "", 1).isdigit() else None


# Gemini -----------------------------------------------------------------------------------------------------------


def gemini_failure(status: int, body: object) -> ProviderFailure:
    """GeminiFailures.Describe."""
    inner = _object(body).get("error")
    error = inner if isinstance(inner, dict) else {}
    message = (_text(error, "message") or "").lower()
    details = [d for d in error.get("details") or [] if isinstance(d, dict)]
    if status == 400 and any(d.get("reason") == "API_KEY_INVALID" for d in details):
        return from_status(401)
    if status == 400 and "input token count" in message and "exceeds" in message:
        return ProviderTooLong()
    return from_status(status, _retry_delay(details) if status == 429 else None)


def gemini_stream_failure(error: object) -> ProviderFailure:
    """GeminiFailures.FromStreamError: the error's own code is its status."""
    found = _object(error)
    code = found.get("code")
    status = code if isinstance(code, int) and not isinstance(code, bool) else 500
    small = len(json.dumps(found)) <= MAX_ERROR_BYTES
    return gemini_failure(status, {"error": found} if small else None)


def _retry_delay(details: list[dict[str, Any]]) -> float | None:
    for detail in details:
        kind = _text(detail, "@type") or ""
        delay = _text(detail, "retryDelay")
        if kind.endswith("google.rpc.RetryInfo") and delay is not None and delay.endswith("s"):
            try:
                seconds = float(delay[:-1])
            except ValueError:
                continue
            if seconds >= 0:
                return seconds
    return None


# Retries ----------------------------------------------------------------------------------------------------------

# A rule answers for one failed answer: False sends nothing again, True waits the backoff, a number waits that long.
type Wait = bool | float
type Rule = Callable[[str, int, Mapping[str, str]], Wait]

_READS = ("GET", "HEAD", "OPTIONS")


def _transient(status: int) -> bool:
    """HttpClientResiliencePredicates.IsTransient, for an answer."""
    return status >= 500 or status in (408, 429)


def compatible_rule(*, rate_limits: bool = True) -> Rule:
    """OpenAICompatible RetryRules with the standard handler's Retry-After delay."""

    def rule(method: str, status: int, headers: Mapping[str, str]) -> Wait:
        if method in _READS:
            retry = _transient(status)
        else:
            retry = rate_limits and status == 429
        if not retry:
            return False
        wait = compatible_retry_after(headers)
        return True if wait is None else wait

    return rule


def venice_rule(method: str, status: int, headers: Mapping[str, str]) -> Wait:
    """Venice: a rate limit waits for the quota reset, and one past 30 seconds is not waited out."""
    retry = _transient(status) if method in _READS else status == 429
    if not retry:
        return False
    reset = venice_reset(headers) if status == 429 else None
    if reset is not None and reset > 30:
        return False
    return True if reset is None else reset


def anthropic_rule(method: str, status: int, headers: Mapping[str, str]) -> Wait:
    """Anthropic RetryRules: 529, or 429 with a named wait of at most 30 seconds, after that wait."""
    wait = anthropic_retry_after(headers)
    if method in _READS:
        retry = _transient(status) or status == 529
    else:
        retry = status == 529 or (status == 429 and wait is not None and wait <= 30)
    if not retry:
        return False
    return True if wait is None else wait


def gemini_rule(method: str, status: int, headers: Mapping[str, str]) -> Wait:
    """Gemini: a 429 is never sent again here; the caller gets the wait the body names. A read waits the
    Retry-After the standard handler's delay generator reads (HttpRetryStrategyOptions.cs:59-63)."""
    if not (method in _READS and _transient(status) and status != 429):
        return False
    wait = compatible_retry_after(headers)
    return True if wait is None else wait


def from_paused() -> ProviderFailure:
    """ProtocolFailureMapping.FromCircuitOpen: a BrokenCircuitException, which is never sent again."""
    return ProviderFailure(
        "retry_later",
        "Calls to this provider are paused for a moment after repeated failures. Try again shortly.",
    )


@dataclass(frozen=True, slots=True)
class Retries:
    """The model adapters' standard resilience handler: retry, circuit breaker and both timeouts.

    Three more attempts (RetryConstants.cs:11) with decorrelated jitter from 2 s (RetryConstants.cs:15,
    RetryHelper.cs:61), a 2-minute attempt timeout and a 6-minute total timeout around all attempts and waits
    (Drover.Adapters.*/ServiceCollectionExtensions.cs). The timeouts cover the request up to the answer's
    headers, as the handler does: reading the body is outside the pipeline.
    """

    attempts: int = MAX_RETRIES
    base: float = BASE_DELAY
    attempt: float = MODEL_ATTEMPT_SECONDS
    total: float = MODEL_TOTAL_SECONDS
    sleep: Callable[[float], Awaitable[None]] = field(default=asyncio.sleep)
    jitter: Callable[[], float] = field(default=random.random)
    clock: Callable[[], float] = field(default=time.monotonic)

    def backoff(self, attempt: int, previous: float) -> tuple[float, float]:
        return decorrelated_jitter(attempt, previous, self.jitter(), self.base)


NO_RETRIES = Retries(attempts=0)
# Some calls are optional and must stop at the first refusal. Scope this to
# the calling task so concurrent replies keep their normal recovery behavior.
single_attempt = ContextVar("single_attempt", default=False)

type Describe = Callable[[int, object, Mapping[str, str]], ProviderFailure]


def _never_reached(error: BaseException) -> bool:
    """HttpRequestError.ConnectionError or NameResolutionError; a TLS failure is not one."""
    return (
        isinstance(error, aiohttp.ClientConnectorError)
        and not isinstance(error, aiohttp.ClientSSLError)
        and _blocked(error) is None
    )


def _counts(error: BaseException) -> bool:
    """CountsAgainstCircuit for a failure with no answer: transient (an HttpRequestException or an attempt timeout,
    HttpClientResiliencePredicates.IsTransient) and not the deployment's own refusal."""
    return isinstance(error, (aiohttp.ClientError, OSError)) and _blocked(error) is None


@asynccontextmanager
async def respond(
    transport: SecureTransport,
    method: str,
    path: str,
    *,
    headers: dict[str, str],
    body: object | None,
    describe: Describe,
    rule: Rule,
    retries: Retries,
    malformed: bool,
    breaker: CircuitBreaker,
    spared: tuple[int, ...] = (429,),
) -> AsyncIterator[aiohttp.ClientResponse]:
    """The provider's successful answer, through the standard handler's total timeout, retry, circuit breaker and
    attempt timeout, in that order (HttpStandardResilienceOptions). A status in `spared` never counts against the
    circuit: a rate limit, and for Anthropic an overloaded provider, says nothing about the connection's health.
    """
    clock = retries.clock
    deadline = clock() + retries.total
    attempt = 0
    previous = 0.0
    while True:
        try:
            breaker.enter()
        except BrokenCircuit:
            raise from_paused() from None
        exchange = AsyncExitStack()
        failure: ProviderFailure | None = None
        wait: Wait
        left = deadline - clock()
        try:
            async with asyncio.timeout(max(0.0, min(retries.attempt, left))):
                response = await exchange.enter_async_context(
                    transport.stream(method, path, headers=headers, body=body)
                )
        except asyncio.CancelledError:
            await exchange.aclose()
            breaker.record(
                False
            )  # CircuitBreakerResilienceStrategy.cs:37-47: not handled, so a success.
            raise
        except (aiohttp.ClientError, OSError, ValueError) as error:
            await exchange.aclose()
            if isinstance(error, TimeoutError) and retries.attempt >= left:
                # The total timeout: outside the breaker and the retry, so neither sees a failure.
                breaker.record(False)
                raise from_timeout() from None
            breaker.record(_counts(error))
            failure = transport_failure(error, malformed=malformed)
            wait = _never_reached(error) or (
                method in _READS
                and _blocked(error) is None
                and isinstance(error, (aiohttp.ClientError, TimeoutError))
            )
            status = None
        else:
            status = response.status
            if 200 <= status < 300:
                breaker.record(False)
                async with exchange:
                    yield response
                return
            breaker.record(_transient(status) and status not in spared)
            wait = rule(method, status, response.headers)
        if wait is False or single_attempt.get() or attempt >= retries.attempts:
            if failure is None:
                try:
                    raw = await read_error_body(response)
                finally:
                    await exchange.aclose()
                raise describe(response.status, parse_json(raw), response.headers)
            raise failure
        if status is not None:
            await exchange.aclose()
        # RetryResilienceStrategy.cs:75-83: the backoff advances on every retry; a named wait replaces its delay.
        delay, previous = retries.backoff(attempt, previous)
        if wait is not True:
            delay = float(wait)
        if delay >= deadline - clock():
            # The total timeout ends the wait (RetryResilienceStrategy.cs:106-110) with TimeoutRejectedException.
            # Nothing can answer within it, so it is reported now instead of after the wait.
            raise from_timeout()
        if delay > 0:  # RetryResilienceStrategy.cs:102
            await retries.sleep(delay)
        attempt += 1


async def read_error_body(response: aiohttp.ClientResponse) -> bytes | None:
    """At most MAX_ERROR_BYTES of the body; None when it is longer or cannot be read."""
    raw = bytearray()
    try:
        while len(raw) <= MAX_ERROR_BYTES:
            chunk = await response.content.read(MAX_ERROR_BYTES + 1 - len(raw))
            if not chunk:
                break
            raw.extend(chunk)
    except (aiohttp.ClientError, OSError):
        return None
    return None if len(raw) > MAX_ERROR_BYTES else bytes(raw)


async def read_json(response: aiohttp.ClientResponse, limit: int = 8 * 1024 * 1024) -> object:
    """A successful answer's JSON, bounded as SecureTransport.request_json bounds it."""
    raw = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        raw.extend(chunk)
        if len(raw) > limit:
            raise ValueError("Provider response exceeds its JSON size limit.")
    return json.loads(raw)


def parse_json(raw: bytes | bytearray | None) -> object:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None


def _until(value: str) -> float | None:
    try:
        moment = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return max(0.0, (moment - datetime.now(UTC)).total_seconds())


def _object(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}
