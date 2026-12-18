from __future__ import annotations

from fastapi import FastAPI, Request, Response
from httpx import ASGITransport, AsyncClient

from drover.http import Boundary


def _app() -> FastAPI:
    app = FastAPI()
    app.state.boundary_probe = True
    app.add_middleware(Boundary)

    @app.post("/{path:path}", status_code=204)
    async def accept(request: Request, path: str) -> Response:
        del path
        await request.body()
        return Response(status_code=204)

    return app


async def test_connector_body_limits_match_protocol() -> None:
    transport = ASGITransport(app=_app())
    identifier = "00000000-0000-0000-0000-000000000001"
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        output_ok = await client.post(
            f"/api/connector/jobs/{identifier}/output", content=b"x" * (256 * 1024)
        )
        output_large = await client.post(
            f"/api/connector/jobs/{identifier}/output", content=b"x" * (256 * 1024 + 1)
        )
        result_ok = await client.post(
            f"/api/connector/jobs/{identifier}/result", content=b"x" * (6 * 1024 * 1024)
        )
        result_large = await client.post(
            f"/api/connector/jobs/{identifier}/result", content=b"x" * (8 * 1024 * 1024)
        )

    assert output_ok.status_code == 204
    assert output_large.status_code == 413
    assert result_ok.status_code == 204
    assert result_large.status_code == 413


async def test_connector_pair_and_refresh_share_sign_in_rate_limit() -> None:
    transport = ASGITransport(app=_app(), client=("192.0.2.5", 1234))
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        accepted = [await client.post("/api/connector/pair", content=b"{}") for _ in range(10)]
        refused = await client.post("/api/connector/refresh", content=b"{}")

    assert all(response.status_code == 204 for response in accepted)
    assert refused.status_code == 429
