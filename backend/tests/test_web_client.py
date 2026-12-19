"""The browser client's files: served beside the API under the previous server's headers, with the
page for any address the client navigates to, and never in place of an API, health or preview
answer."""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import create_autospec

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from drover.accounts.credentials import Tickets
from drover.app import create_app
from drover.config import accept_reference_names
from drover.data import DatabasePool
from drover.files import FileSettings
from drover.web import ClientFiles

ROOT = Path(__file__).resolve().parents[2]
# The previous server's policy (src/Drover.Server/Security/SecurityHeaders.cs), with no preview site.
POLICY = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'none'; frame-src 'none'"
)
PAGE = b"<!doctype html><title>Sample client page</title><div id=root></div>"


@pytest.fixture
def web(tmp_path: Path) -> Path:
    folder = tmp_path / "web"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_bytes(PAGE)
    (folder / "app.js").write_bytes(b"console.log('sample')")
    (folder / "assets" / "logo.svg").write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    (folder / ".hidden").write_bytes(b"not served")
    (tmp_path / "outside.txt").write_bytes(b"not served")
    return folder


def _app(
    folder: Path | None, preview: str | None = None, files: ClientFiles | None = None
) -> FastAPI:
    pool = create_autospec(DatabasePool, instance=True, spec_set=True)
    return create_app(
        pool,
        Tickets([Fernet.generate_key()]),
        file_settings=FileSettings(
            root=Path("/nonexistent"),
            preview_origin=preview,
            app_origin="https://drover.example.org" if preview else None,
        ),
        client_files=files or ClientFiles(folder),
    )


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost")


def _assert_previous_headers(response: httpx.Response) -> None:
    assert response.headers["content-security-policy"] == POLICY
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cache-control"] == "no-cache, no-store"


def test_the_policy_is_the_previous_servers_word_for_word() -> None:
    source = ROOT / "src/Drover.Server/Security/SecurityHeaders.cs"
    if source.exists():  # Checked while the previous server is in the repository.
        constant = re.search(
            r"ContentSecurityPolicy =\s*(.*?);\n", source.read_text(encoding="utf-8"), re.DOTALL
        )
        assert constant is not None
        previous = "".join(re.findall(r'"([^"]*)"', constant.group(1)))
        assert f"{previous}; frame-src 'none'" == POLICY


async def test_the_page_answers_the_root_and_every_client_address(web: Path) -> None:
    async with _client(_app(web)) as client:
        for address in ("/", "/sign-in", "/spaces/sample/bots/sample-bot"):
            response = await client.get(address)
            assert response.status_code == 200, address
            assert response.content == PAGE
            assert response.headers["content-type"].startswith("text/html")
            _assert_previous_headers(response)


async def test_the_clients_files_are_served_with_the_same_headers(web: Path) -> None:
    async with _client(_app(web)) as client:
        script = await client.get("/app.js")
        picture = await client.get("/assets/logo.svg")
        head = await client.head("/app.js")
    assert script.status_code == 200 and script.content == b"console.log('sample')"
    assert "javascript" in script.headers["content-type"]
    _assert_previous_headers(script)
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/svg+xml"
    assert head.status_code == 200 and head.content == b""


async def test_a_missing_file_hidden_file_or_address_outside_the_folder_is_a_404(
    web: Path,
) -> None:
    async with _client(_app(web)) as client:
        for address in (
            "/missing.js",
            "/.hidden",
            "/assets/../../outside.txt",
            "/%2e%2e/outside.txt",
        ):
            response = await client.get(address)
            assert response.status_code == 404, address
            assert response.content != PAGE


async def test_the_api_health_and_preview_addresses_are_never_the_page(web: Path) -> None:
    async with _client(_app(web)) as client:
        live = await client.get("/health/live")
        assert (live.status_code, live.text) == (200, "Healthy")
        for address in (
            "/api",
            "/api/no-such-thing",
            "/api/spaces/not-a-uuid/bots",
            "/health/no-such-check",
            "/preview/file",
            "/auth/no-such-step",
        ):
            response = await client.get(address)
            assert response.status_code == 404, address
            assert response.content == b"", address
        posted = await client.post("/sign-in")
        assert posted.status_code in {404, 405}
        assert posted.content != PAGE


async def test_a_mapped_route_wins_over_the_page(web: Path) -> None:
    files = ClientFiles(web)
    app = _app(web, files=files)

    # A route outside /api, as a sign-in return or a webhook might be.
    @app.get("/sample-route/{part}")
    async def sample(part: str) -> dict[str, str]:
        return {"part": part}

    files.reserve(getattr(route, "path", "") for route in app.routes)
    async with _client(app) as client:
        response = await client.get("/sample-route/one")
        other = await client.get("/sample-route/one/two")
    assert response.json() == {"part": "one"}
    assert other.status_code == 404 and other.content != PAGE


async def test_without_a_client_build_every_page_address_is_a_404_and_the_server_runs(
    tmp_path: Path,
) -> None:
    for folder in (None, tmp_path / "missing", tmp_path):
        async with _client(_app(folder)) as client:
            page = await client.get("/")
            live = await client.get("/health/live")
        assert page.status_code == 404
        assert live.status_code == 200


async def test_with_a_preview_site_the_page_may_frame_only_that_site(web: Path) -> None:
    async with _client(_app(web, preview="https://preview.example.net")) as client:
        response = await client.get("/")
    policy = response.headers["content-security-policy"]
    assert policy.endswith("; frame-src https://preview.example.net")
    assert "frame-ancestors 'none'" in policy


def test_the_previous_servers_preview_setting_names_the_preview_site() -> None:
    env = {
        "DROVER_PREVIEW_URL": "https://preview.example.net/",
        "DROVER_PUBLIC_URL": "https://drover.example.org/",
    }
    accept_reference_names(env)
    assert env["Preview__Origin"] == "https://preview.example.net"
    assert env["App__Origin"] == "https://drover.example.org"
