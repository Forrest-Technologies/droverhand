"""In-memory concurrent connection and rolling byte limits per sandbox."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from threading import Lock
from uuid import UUID

_BUCKETS = 60


@dataclass(slots=True)
class _Counter:
    gate: Lock = field(default_factory=Lock)
    open: int = 0
    minutes: list[int] = field(default_factory=lambda: [0] * _BUCKETS)
    values: list[int] = field(default_factory=lambda: [0] * _BUCKETS)

    def try_open(self, limit: int) -> bool:
        with self.gate:
            if self.open >= limit:
                return False
            self.open += 1
            return True

    def close(self) -> None:
        with self.gate:
            self.open = max(0, self.open - 1)

    def add(self, count: int, minute: int) -> None:
        with self.gate:
            slot = minute % _BUCKETS
            if self.minutes[slot] != minute:
                self.minutes[slot] = minute
                self.values[slot] = 0
            self.values[slot] += max(0, count)

    def total(self, minute: int) -> int:
        with self.gate:
            return sum(
                self.values[slot]
                for slot in range(_BUCKETS)
                if 0 <= minute - self.minutes[slot] < _BUCKETS
            )

    def idle(self, minute: int) -> bool:
        with self.gate:
            total = sum(
                self.values[slot]
                for slot in range(_BUCKETS)
                if 0 <= minute - self.minutes[slot] < _BUCKETS
            )
            return self.open == 0 and total == 0


class EgressUsage:
    def __init__(self) -> None:
        self._gate = Lock()
        self._counters: dict[UUID, _Counter] = {}

    def try_open(self, sandbox_id: UUID, limit: int) -> bool:
        with self._gate:
            counter = self._counters.setdefault(sandbox_id, _Counter())
        return counter.try_open(limit)

    def close(self, sandbox_id: UUID) -> None:
        with self._gate:
            counter = self._counters.get(sandbox_id)
        if counter is not None:
            counter.close()

    def add_bytes(self, sandbox_id: UUID, count: int, *, now: float | None = None) -> None:
        minute = _minute(now)
        with self._gate:
            counter = self._counters.setdefault(sandbox_id, _Counter())
        counter.add(count, minute)

    def bytes_in_last_hour(self, sandbox_id: UUID, *, now: float | None = None) -> int:
        with self._gate:
            counter = self._counters.get(sandbox_id)
        return 0 if counter is None else counter.total(_minute(now))

    def prune(self, *, now: float | None = None) -> None:
        minute = _minute(now)
        with self._gate:
            stale = [
                identifier for identifier, value in self._counters.items() if value.idle(minute)
            ]
            for identifier in stale:
                self._counters.pop(identifier, None)


def _minute(now: float | None) -> int:
    return int(time.time() if now is None else now) // 60
