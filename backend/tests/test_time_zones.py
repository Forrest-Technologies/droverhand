from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import uuid4
from zoneinfo import TZPATH

import httpx
from fastapi import FastAPI, Request

from drover.accounts.credentials import Identity
from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.spaces import space_routes, time_zone_choices, zones


class FixedAuthentication(Authentication):
    def __init__(self) -> None:
        pass

    async def require(self, request: Request) -> Identity:
        del request
        return Identity(uuid4(), uuid4(), "stamp")


def test_time_zones_match_the_platform_canonical_zone_table() -> None:
    table = next(Path(root) / "zone.tab" for root in TZPATH if (Path(root) / "zone.tab").is_file())
    expected = {
        fields[2]
        for line in table.read_text(encoding="utf-8").splitlines()
        if not line.startswith("#") and len(fields := line.split()) >= 3
    }
    expected.add("UTC")

    assert [zone.key for zone in zones()] == sorted(expected)


def test_time_zone_choices_use_current_offsets_in_minutes() -> None:
    winter = time_zone_choices(datetime(2026, 1, 15, 12, tzinfo=UTC))
    summer = time_zone_choices(datetime(2026, 7, 15, 12, tzinfo=UTC))
    winter_by_id = {str(choice["id"]): choice["offsetMinutes"] for choice in winter}
    summer_by_id = {str(choice["id"]): choice["offsetMinutes"] for choice in summer}

    assert winter_by_id["UTC"] == summer_by_id["UTC"] == 0
    assert winter_by_id["America/New_York"] == -300
    assert summer_by_id["America/New_York"] == -240
    assert winter_by_id["Europe/Berlin"] == 60
    assert summer_by_id["Europe/Berlin"] == 120


async def test_time_zone_route_returns_ordered_wire_choices() -> None:
    app = FastAPI()
    app.include_router(space_routes(FixedAuthentication(), cast(DatabasePool, object())))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        response = await client.get("/api/time-zones")

    assert response.status_code == 200
    choices = response.json()
    assert [choice["id"] for choice in choices] == [zone.key for zone in zones()]
    assert all(
        set(choice) == {"id", "offsetMinutes"}
        and isinstance(choice["id"], str)
        and isinstance(choice["offsetMinutes"], int)
        for choice in choices
    )
