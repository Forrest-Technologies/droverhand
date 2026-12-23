from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class CronProblem(ValueError):
    pass


class UnknownTimeZone(CronProblem):
    pass


@dataclass(frozen=True, slots=True)
class _Field:
    values: frozenset[int]
    wildcard: bool


def _field(text: str, low: int, high: int, *, weekday: bool = False) -> _Field:
    values: set[int] = set()
    wildcard = text == "*"
    for part in text.split(","):
        base, slash, step_text = part.partition("/")
        try:
            step = int(step_text) if slash else 1
            if step < 1:
                raise ValueError
            if base == "*":
                start, end = low, high
            elif "-" in base:
                first, last = base.split("-", 1)
                start, end = int(first), int(last)
            else:
                start = end = int(base)
        except ValueError as error:
            raise CronProblem(
                "Write the time as five cron fields using numbers, stars, ranges, lists, or steps."
            ) from error
        if start < low or end > high or start > end:
            raise CronProblem(
                "Write the time as five cron fields using values in their valid ranges."
            )
        values.update(range(start, end + 1, step))
    if weekday and 7 in values:
        values.remove(7)
        values.add(0)
    return _Field(frozenset(values), wildcard)


@dataclass(frozen=True, slots=True)
class Cron:
    minute: _Field
    hour: _Field
    day: _Field
    month: _Field
    weekday: _Field

    @classmethod
    def parse(cls, expression: str) -> Cron:
        parts = expression.strip().split()
        if len(parts) != 5:
            raise CronProblem(
                "Write the time as five cron fields: minute, hour, day, month, and weekday."
            )
        return cls(
            _field(parts[0], 0, 59),
            _field(parts[1], 0, 23),
            _field(parts[2], 1, 31),
            _field(parts[3], 1, 12),
            _field(parts[4], 0, 7, weekday=True),
        )

    def matches_day(self, value: date) -> bool:
        if value.month not in self.month.values:
            return False
        day_matches = value.day in self.day.values
        cron_weekday = (value.weekday() + 1) % 7
        weekday_matches = cron_weekday in self.weekday.values
        if self.day.wildcard:
            return weekday_matches
        if self.weekday.wildcard:
            return day_matches
        return day_matches or weekday_matches


def zone(value: str) -> ZoneInfo:
    try:
        return ZoneInfo(value.strip())
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise UnknownTimeZone(
            "Choose a time zone by its IANA name, such as America/New_York."
        ) from error


def next_occurrences(
    expression: str,
    time_zone: str,
    after: datetime,
    *,
    count: int = 3,
) -> list[datetime]:
    cron = Cron.parse(expression)
    selected_zone = zone(time_zone)
    after_utc = after.astimezone(UTC)
    local_day = after_utc.astimezone(selected_zone).date()
    results: list[datetime] = []
    for offset in range(366 * 15):
        candidate_day = local_day + timedelta(days=offset)
        if not cron.matches_day(candidate_day):
            continue
        for hour in sorted(cron.hour.values):
            for minute in sorted(cron.minute.values):
                naive = datetime.combine(candidate_day, time(hour, minute))
                local = naive.replace(tzinfo=selected_zone, fold=0)
                # A DST gap is normalized to a different wall time on round trip.
                if local.astimezone(UTC).astimezone(selected_zone).replace(tzinfo=None) != naive:
                    continue
                instant = local.astimezone(UTC)
                if instant <= after_utc:
                    continue
                results.append(instant)
                if len(results) == count:
                    return results
    if results:
        return results
    raise CronProblem(
        "That time never comes: no date matches it. For example, 0 0 30 2 * asks for 30 February."
    )
