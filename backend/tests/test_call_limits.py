from collections.abc import AsyncIterator

import httpx
import pytest
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from drover.http import Boundary
from drover.throttle import Limit, RateLimits


@pytest.mark.parametrize("limit", [0, 3])
async def test_public_call_refusal_masks_disabled_and_oversize_bodies(limit: int) -> None:
    async def unexpected(scope: Scope, receive: Receive, send: Send) -> None:
        raise AssertionError("Refused calls must not reach routing or database lookups")

    app = Boundary(unexpected, max_call_bytes=limit)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:

        async def stream() -> AsyncIterator[bytes]:
            yield b"123"
            yield b"4"
            raise AssertionError("Read beyond the body limit")

        path = "/api/calls/example"
        for result in (
            await client.post(path, content=b"1234"),
            await client.post(path + "/", content=stream()),
        ):
            assert result.status_code == 404 and not result.content
            assert result.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("enabled", [False, True])
async def test_forge_events_never_consume_routine_calls(enabled: bool) -> None:
    async def accepted(scope: Scope, receive: Receive, send: Send) -> None:
        await Response(status_code=204)(scope, receive, send)

    app = Boundary(accepted, forge_events=enabled, limits=RateLimits(routine_call=Limit(1)))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        assert (await client.post("/api/forge/example")).status_code == (204 if enabled else 404)
        assert (await client.post("/api/forge/example")).status_code == 404
        assert (await client.post("/api/calls/example")).status_code == 204
        assert (await client.post("/api/calls/example")).status_code == 404
