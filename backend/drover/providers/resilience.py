"""The standard resilience handler's retry backoff and circuit breaker, shared by the model clients and the
sandbox control plane.

Ported from the versions the .NET server resolves: Microsoft.Extensions.Http.Resilience 11.0.1, which depends
on Microsoft.Extensions.Resilience 11.0.1 and through it on Polly.Extensions 8.4.2. Sources, read 2026-12-19:
- github.com/App-vNext/Polly, tag 8.4.2, src/Polly.Core/:
  Retry/RetryConstants.cs, Retry/RetryHelper.cs, Retry/RetryResilienceStrategy.cs,
  CircuitBreaker/CircuitBreakerConstants.cs, CircuitBreaker/Controller/CircuitStateController.cs,
  CircuitBreaker/Controller/AdvancedCircuitBehavior.cs, CircuitBreaker/Health/HealthMetrics.cs,
  CircuitBreaker/Health/RollingHealthMetrics.cs.
- github.com/dotnet/extensions, tag v11.0.1, src/Libraries/Microsoft.Extensions.Http.Resilience/:
  Polly/HttpRetryStrategyOptions.cs, Resilience/HttpStandardResilienceOptions.cs,
  Polly/HttpClientResiliencePredicates.cs, Internal/RetryAfterHelper.cs.
"""

import math
from collections import deque
from collections.abc import Callable
from typing import Final, Literal
from urllib.parse import urlsplit

# RetryConstants.cs:11 (DefaultRetryCount = 3) and :15 (DefaultBaseDelay = 2 s). HttpRetryStrategyOptions.cs:34-36
# sets BackoffType Exponential, ShouldRetryAfterHeader true and UseJitter true; RetryHelper.cs:61 turns
# Exponential with jitter into DecorrelatedJitterBackoffV2.
MAX_RETRIES: Final = 3
BASE_DELAY: Final = 2.0

# CircuitBreakerConstants.cs:13 (FailureRatio 0.1), :15 (MinimumThroughput 100), :19 (BreakDuration 5 s).
# HealthMetrics.cs: ten windows across the sampling duration.
FAILURE_RATIO: Final = 0.1
MINIMUM_THROUGHPUT: Final = 100
BREAK_SECONDS: Final = 5.0
WINDOWS: Final = 10

# The model adapters widen the standard handler's timeouts and sampling for replies that take minutes
# (Drover.Adapters.*/ServiceCollectionExtensions.cs: AttemptTimeout 2 min, TotalRequestTimeout 6 min,
# CircuitBreaker.SamplingDuration 5 min).
MODEL_ATTEMPT_SECONDS: Final = 120.0
MODEL_TOTAL_SECONDS: Final = 360.0
MODEL_SAMPLING_SECONDS: Final = 300.0

# RetryHelper.cs:103 and :107.
_P_FACTOR: Final = 4.0
_RP_SCALING: Final = 1 / 1.4


def decorrelated_jitter(
    attempt: int, previous: float, jitter: float, base: float = BASE_DELAY
) -> tuple[float, float]:
    """RetryHelper.DecorrelatedJitterBackoffV2 (RetryHelper.cs:96-130): the wait and the next state.

    RetryResilienceStrategy.cs:75 computes this on every retry, also when a generated delay (a Retry-After)
    replaces it (:76-83), so the state always advances.
    """
    t = attempt + jitter
    following = 2.0**t * math.tanh(math.sqrt(_P_FACTOR * t))
    return (following - previous) * _RP_SCALING * base, following


class BrokenCircuit(Exception):
    """BrokenCircuitException: the circuit is open, so nothing was sent."""


class CircuitBreaker:
    """CircuitStateController with AdvancedCircuitBehavior over RollingHealthMetrics.

    Closed until a failure leaves at least the minimum throughput of outcomes in the window failing at the
    failure ratio or more; then open for BREAK_SECONDS; then one trial call: its success closes the circuit and clears the
    window, its failure opens it again. A failure that arrives while the circuit is open is counted and changes
    nothing (CircuitStateController.cs:204-215).
    """

    def __init__(
        self,
        clock: Callable[[], float],
        *,
        sampling_seconds: float = MODEL_SAMPLING_SECONDS,
        minimum_throughput: int = MINIMUM_THROUGHPUT,
        failure_ratio: float = FAILURE_RATIO,
    ) -> None:
        self._clock = clock
        self._sampling = sampling_seconds
        self._minimum = minimum_throughput
        self._ratio = failure_ratio
        self._windows: deque[list[float]] = deque()  # [start, successes, failures]
        self._state: Literal["closed", "open", "half_open"] = "closed"
        self._blocked_until = 0.0

    @property
    def state(self) -> str:
        return self._state

    def enter(self) -> None:
        """OnActionPreExecuteAsync (CircuitStateController.cs:122-164)."""
        now = self._clock()
        if self._state == "open" and now >= self._blocked_until:
            self._blocked_until = now + BREAK_SECONDS
            self._state = "half_open"
            return
        if self._state != "closed":
            raise BrokenCircuit

    def record(self, failed: bool) -> None:
        """OnHandledOutcomeAsync for a failure, OnUnhandledOutcomeAsync for anything else."""
        if failed:
            if self._state == "half_open":
                self._open()
                return
            self._count(failed=True)
            if self._state == "closed":
                successes, failures = self._totals()
                total = successes + failures
                if total >= self._minimum and failures / total >= self._ratio:
                    self._open()
            return
        self._count(failed=False)
        if self._state == "half_open":
            self._state = "closed"
            self._blocked_until = 0.0
            self._windows.clear()

    def _open(self) -> None:
        self._state = "open"
        self._blocked_until = self._clock() + BREAK_SECONDS

    def _count(self, *, failed: bool) -> None:
        self._window()[2 if failed else 1] += 1

    def _totals(self) -> tuple[float, float]:
        self._window()
        return (
            sum(window[1] for window in self._windows),
            sum(window[2] for window in self._windows),
        )

    def _window(self) -> list[float]:
        """RollingHealthMetrics.UpdateCurrentWindow."""
        now = self._clock()
        if not self._windows or now - self._windows[-1][0] >= self._sampling / WINDOWS:
            self._windows.append([now, 0.0, 0.0])
        while now - self._windows[0][0] >= self._sampling:
            self._windows.popleft()
        return self._windows[-1]


_BREAKERS: dict[tuple[str, str], CircuitBreaker] = {}


def breaker_for(pipeline: str, url: str, clock: Callable[[], float]) -> CircuitBreaker:
    """One breaker for each named client and authority, as SelectPipelineByAuthority keeps them."""
    parts = urlsplit(url)
    key = (pipeline, f"{parts.scheme}://{parts.netloc}".lower())
    found = _BREAKERS.get(key)
    if found is None:
        found = _BREAKERS[key] = CircuitBreaker(clock)
    return found
