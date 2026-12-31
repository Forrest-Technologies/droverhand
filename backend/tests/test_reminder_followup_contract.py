"""A promise follows the person's calendar across clock changes (#2095)."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from drover.awareness.evidence import due_at


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("2027-03-14T04:30Z", "2027-03-14T18:00Z"),
        ("2027-11-07T03:30Z", "2027-11-07T19:00Z"),
    ],
)
def test_tomorrow_at_two_local_after_a_clock_change(said: str, expected: str) -> None:
    # At 23:30 on Saturday in New York it is already Sunday in UTC.
    due = due_at("tomorrow", datetime.fromisoformat(said), ZoneInfo("America/New_York"))
    assert due == datetime.fromisoformat(expected)
