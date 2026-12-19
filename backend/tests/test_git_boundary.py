from __future__ import annotations

from fastapi import FastAPI, Request, Response
from httpx import ASGITransport, AsyncClient

from drover.http import Boundary


def _app() -> FastAPI:
    app = FastAPI()
    app.state.boundary_probe = True
    app.add_middleware(Boundary)

    @app.put("/{path:path}", status_code=204)
    @app.post("/{path:path}", status_code=204)
    async def accept(request: Request, path: str) -> Response:
        del path
        await request.body()
        return Response(status_code=204)

    return app


async def test_git_small_and_access_body_limits() -> None:
    space = "00000000-0000-0000-0000-000000000001"
    account = "00000000-0000-0000-0000-000000000002"
    transport = ASGITransport(app=_app())
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        small_ok = await client.post(f"/api/spaces/{space}/git/token", content=b"x" * 4096)
        small_large = await client.post(f"/api/spaces/{space}/git/token", content=b"x" * 4097)
        access_ok = await client.put(
            f"/api/spaces/{space}/git/accounts/{account}/access",
            content=b"x" * (2 * 1024 * 1024),
        )
        access_large = await client.put(
            f"/api/spaces/{space}/git/accounts/{account}/access",
            content=b"x" * (4 * 1024 * 1024 + 1),
        )

    assert small_ok.status_code == 204
    assert small_large.status_code == 413
    assert access_ok.status_code == 204
    assert access_large.status_code == 413
