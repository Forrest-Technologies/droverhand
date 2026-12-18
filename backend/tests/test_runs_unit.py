from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from drover.runs.repository import parse_waiting_cursor, write_waiting_cursor
from drover.runs.signals import SIGNAL_KINDS


def test_waiting_cursor_round_trips_dotnet_ticks() -> None:
    timestamp = datetime(2026, 12, 18, 12, 34, 56, 123456, tzinfo=UTC)
    identifier = uuid4()

    encoded = write_waiting_cursor(timestamp, identifier)

    assert parse_waiting_cursor(encoded) == (timestamp, identifier)


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "1",
        "x.00000000000000000000000000000000",
        "1.not-a-uuid",
        "999999999999999999999999999999999999999.00000000000000000000000000000000",
    ],
)
def test_waiting_cursor_rejects_malformed_values(cursor: str) -> None:
    assert parse_waiting_cursor(cursor) is None


def test_server_signal_contract_never_includes_client_reconnected_event() -> None:
    assert "reconnected" not in SIGNAL_KINDS
