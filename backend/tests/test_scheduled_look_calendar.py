"""Scheduled looks wait through the whole local night, even when the clocks change (#2101)."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from drover.schedules.initiative import night_start, quiet_end


def test_a_skipped_quiet_start_takes_effect_at_the_clock_jump() -> None:
    zone = ZoneInfo("America/New_York")
    quiet = {"start": "02:30", "end": "07:00"}
    jump = datetime.fromisoformat("2027-03-14T07:00Z")
    assert night_start(quiet, zone, jump - timedelta(minutes=1)) is None
    assert night_start(quiet, zone, jump) == jump
    assert night_start(quiet, zone, jump + timedelta(minutes=5)) == jump


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2027-03-14T02:00Z", "2027-03-14T11:00Z"),
        ("2027-11-07T01:00Z", "2027-11-07T12:00Z"),
    ],
)
def test_a_scheduled_look_waits_until_seven_local_across_a_clock_change(
    start: str, end: str
) -> None:
    zone = ZoneInfo("America/New_York")
    quiet = {"start": "21:00", "end": "07:00"}
    began = datetime.fromisoformat(start)
    resume = datetime.fromisoformat(end)

    # The dispatcher and outgoing reminders must agree, including both readings of 01:15.
    moment = began
    while moment < resume:
        assert night_start(quiet, zone, moment) == began
        assert quiet_end(quiet, zone, moment) == resume
        moment += timedelta(minutes=15)

    assert night_start(quiet, zone, resume) is None
    assert quiet_end(quiet, zone, resume) is None


@pytest.mark.parametrize(
    ("end", "inside", "expected"),
    [
        ("01:30", "2027-11-07T05:15Z", "2027-11-07T05:30Z"),
        ("01:30", "2027-11-07T06:15Z", "2027-11-07T06:30Z"),
        ("02:30", "2027-03-14T06:59Z", "2027-03-14T07:00Z"),
    ],
)
def test_quiet_hours_end_at_the_next_valid_local_boundary(
    end: str, inside: str, expected: str
) -> None:
    zone = ZoneInfo("America/New_York")
    quiet = {"start": "21:00", "end": end}
    moment = datetime.fromisoformat(inside)
    resume = datetime.fromisoformat(expected)

    assert night_start(quiet, zone, moment) is not None
    assert quiet_end(quiet, zone, moment) == resume
    assert night_start(quiet, zone, resume) is None
    assert quiet_end(quiet, zone, resume) is None
