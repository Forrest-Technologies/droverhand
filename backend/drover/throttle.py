"""Bounded local limits and PostgreSQL-backed limits shared by API processes."""

from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from collections.abc import Callable, Hashable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from time import monotonic
from typing import Protocol

import asyncpg

_SPAN = re.compile(
    r"(?:(?P<days>[0-9]{1,8})\.)?(?P<hours>[0-9]{1,2}):(?P<minutes>[0-9]{1,2})"
    r"(?::(?P<seconds>[0-9]{1,2})(?:\.(?P<fraction>[0-9]{1,7}))?)?"
)


class FixedWindows:
    """A key's window opens at its first request and allows a fixed number of requests.

    The table is bounded. A live window is never evicted to admit a new key because that would
    reset its allowance.
    """

    __slots__ = ("_capacity", "_clock", "_permits", "_window", "_windows")

    def __init__(
        self,
        permits: int,
        window: float = 60.0,
        *,
        capacity: int = 65536,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if permits < 1 or window <= 0 or capacity < 1:
            raise ValueError("Invalid rate limit")
        self._permits = permits
        self._window = window
        self._capacity = capacity
        self._clock = clock
        # Every window lasts the same time, so insertion order is expiry order.
        self._windows: OrderedDict[Hashable, tuple[float, int]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._windows)

    def permit(self, key: Hashable) -> bool:
        now = self._clock()
        windows = self._windows
        while windows and next(iter(windows.values()))[0] <= now:
            windows.popitem(last=False)
        found = windows.get(key)
        if found is None:
            if len(windows) >= self._capacity:
                return False
            windows[key] = now + self._window, 1
            return True
        deadline, count = found
        if count >= self._permits:
            return False
        windows[key] = deadline, count + 1
        return True


class _GlobalPool(Protocol):
    def acquire(
        self,
    ) -> AbstractAsyncContextManager[asyncpg.pool.PoolConnectionProxy[asyncpg.Record]]: ...


class RateLimitUnavailable(RuntimeError):
    """The shared limit store could not decide whether a request is allowed."""


class SharedWindows:
    """Fixed windows persisted in PostgreSQL and shared by every API process."""

    __slots__ = ("_bucket", "_fallback", "_limit", "_pool")

    def __init__(self, pool: _GlobalPool, bucket: str, limit: Limit) -> None:
        if not bucket or len(bucket) > 64 or limit.permits < 1 or limit.window <= 0:
            raise ValueError("Invalid rate limit bucket")
        self._pool = pool
        self._bucket = bucket
        self._limit = limit
        self._fallback = limit.windows()

    def fallback(self, key: Hashable) -> bool:
        """Use a bounded process-local allowance while the shared store is unavailable."""
        return self._fallback.permit(key)

    async def permit(self, key: Hashable) -> bool:
        key_hash = hashlib.sha256(f"{self._bucket}\0{key!r}".encode()).digest()
        try:
            # Each bucket has 256 partitions of at most 256 keys. Serialize admission
            # within one partition so two replicas cannot both take its last place.
            async with self._pool.acquire() as connection, connection.transaction():
                await connection.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1, $2))",
                    "rate-limit:" + self._bucket,
                    key_hash[0],
                )
                allowed = await connection.fetchval(
                    """
                WITH pruned AS (
                    DELETE FROM rate_limit_windows
                    WHERE bucket=$1 AND get_byte(key_hash,0)=$5 AND key_hash <> $2
                      AND expires_at <= statement_timestamp()
                )
                INSERT INTO rate_limit_windows(bucket,key_hash,expires_at,requests)
                SELECT $1,$2,statement_timestamp() + $3 * interval '1 second',1
                WHERE EXISTS (SELECT FROM rate_limit_windows WHERE bucket=$1 AND key_hash=$2)
                   OR (SELECT count(*) FROM rate_limit_windows
                       WHERE bucket=$1 AND get_byte(key_hash,0)=$5
                         AND expires_at > statement_timestamp()) < 256
                ON CONFLICT (bucket,key_hash) DO UPDATE SET
                    expires_at = CASE
                        WHEN rate_limit_windows.expires_at <= statement_timestamp() THEN EXCLUDED.expires_at
                        ELSE rate_limit_windows.expires_at
                    END,
                    requests = CASE
                        WHEN rate_limit_windows.expires_at <= statement_timestamp() THEN 1
                        ELSE rate_limit_windows.requests + 1
                    END
                WHERE rate_limit_windows.expires_at <= statement_timestamp()
                   OR rate_limit_windows.requests < $4
                RETURNING true
                    """,
                    self._bucket,
                    key_hash,
                    self._limit.window,
                    self._limit.permits,
                    key_hash[0],
                )
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError) as exc:
            raise RateLimitUnavailable from exc
        return allowed is True


def _span(text: str, setting: str) -> float:
    """Reads the forms the previous server accepted: days, or [d.]hh:mm[:ss[.fffffff]]."""
    if text.isascii() and text.isdecimal() and len(text) <= 8:
        return int(text) * 86400.0
    match = _SPAN.fullmatch(text)
    if match is None:
        raise ValueError(f"Invalid {setting}")
    hours, minutes = int(match["hours"]), int(match["minutes"])
    seconds = int(match["seconds"] or 0)
    if hours > 23 or minutes > 59 or seconds > 59:
        raise ValueError(f"Invalid {setting}")
    fraction = int((match["fraction"] or "0").ljust(7, "0")) / 10_000_000
    return int(match["days"] or 0) * 86400.0 + hours * 3600 + minutes * 60 + seconds + fraction


@dataclass(frozen=True, slots=True)
class Limit:
    permits: int
    window: float = 60.0

    def windows(self) -> FixedWindows:
        return FixedWindows(self.permits, self.window)


@dataclass(frozen=True, slots=True)
class RateLimits:
    """Attempts by address on sign-in and token routes, calls to routines by address, and output
    chunks by paired connector."""

    sign_in: Limit = Limit(10)
    routine_call: Limit = Limit(60)
    connector_output: Limit = Limit(120)

    @classmethod
    def load(cls, env: Mapping[str, str]) -> RateLimits:
        """Reads Drover__SignInRateLimit__PermitLimit and __Window, and the same two settings of
        Drover__RoutineCallRateLimit and Drover__ConnectorOutputRateLimit."""
        settings = {key.lower(): value for key, value in env.items()}

        def limit(section: str, default: Limit) -> Limit:
            prefix = f"Drover__{section}__"
            permits = settings.get((prefix + "PermitLimit").lower())
            window = settings.get((prefix + "Window").lower())
            try:
                found = Limit(
                    default.permits if permits is None else int(permits),
                    default.window if window is None else _span(window, prefix + "Window"),
                )
            except ValueError:
                raise ValueError(f"Invalid {prefix}PermitLimit or {prefix}Window") from None
            if found.permits < 1 or found.window <= 0:
                raise ValueError(f"Invalid {prefix}PermitLimit or {prefix}Window")
            return found

        return cls(
            limit("SignInRateLimit", Limit(10)),
            limit("RoutineCallRateLimit", Limit(60)),
            limit("ConnectorOutputRateLimit", Limit(120)),
        )
