"""The browser client's files: served beside the API under the previous server's headers, with the
page for any address the client navigates to, and never in place of an API, health or preview
answer."""

from __future__ import annotations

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
from drover.http import _CSP
from drover.web import ClientFiles, native_target

# The Python server's default policy (backend/drover/http.py), with no preview site.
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
    (folder / "boot.js").write_bytes(b"navigator.serviceWorker.register('/service-worker.js')")
    (folder / "service-worker.js").write_bytes(b"self.addEventListener('install', () => {})")
    (folder / "manifest.webmanifest").write_bytes(b'{"name":"DroverHand","start_url":"/"}')
    (folder / "icon-192.png").write_bytes(b"\x89PNG sample")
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


def test_the_policy_matches_the_http_boundary_default() -> None:
    assert f"{_CSP}; frame-src 'none'" == POLICY


async def test_the_page_answers_the_root_and_every_client_address(web: Path) -> None:
    async with _client(_app(web)) as client:
        for address in (
            "/",
            "/sign-in",
            "/spaces/sample/bots/sample-bot",
            "/chats/11111111-1111-1111-1111-111111111111",
            "/talk/sample-bot",
            "/talk/sample-bot/side/sample-side",
            "/threads/former-thread",
            "/projects/sample-project",
            "/bots/sample-bot/sandbox",
            "/setup",
            "/share",
        ):
            response = await client.get(address)
            assert response.status_code == 200, address
            assert response.content == PAGE
            assert response.headers["content-type"].startswith("text/html")
            _assert_previous_headers(response)


async def test_the_clients_files_are_served_with_the_same_headers(web: Path) -> None:
    async with _client(_app(web)) as client:
        script = await client.get("/app.js")
        boot = await client.get("/boot.js")
        worker = await client.get("/service-worker.js")
        manifest = await client.get("/manifest.webmanifest")
        icon = await client.get("/icon-192.png")
        picture = await client.get("/assets/logo.svg")
        head = await client.head("/app.js")
    assert script.status_code == 200 and script.content == b"console.log('sample')"
    assert "javascript" in script.headers["content-type"]
    _assert_previous_headers(script)
    assert boot.status_code == 200 and "javascript" in boot.headers["content-type"]
    assert worker.status_code == 200 and "javascript" in worker.headers["content-type"]
    _assert_previous_headers(worker)
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    assert icon.status_code == 200 and icon.headers["content-type"] == "image/png"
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
            "/assets/%00.js",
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
            "/preview/file?grant=sample",
            "/auth/no-such-step",
            "/hubs/no-such-hub",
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


async def test_retired_native_addresses_move_to_the_root_and_keep_the_query(web: Path) -> None:
    async with _client(_app(web)) as client:
        moved = await client.get("/native/chats/11111111-1111-1111-1111-111111111111?tab=files")
        root = await client.get("/native")
        hostile = await client.get("/native/../api/session")
        encoded = await client.get("/native/%2e%2e/api/session")
        spaced = await client.get("/native/foo%20bar")
    assert moved.status_code == 302
    assert moved.headers["location"] == "/chats/11111111-1111-1111-1111-111111111111?tab=files"
    assert moved.content != PAGE
    assert root.status_code == 302 and root.headers["location"] == "/"
    for response in (hostile, encoded, spaced):
        assert response.content != PAGE
        if response.status_code == 302:
            assert response.headers["location"].startswith("/")
            assert "://" not in response.headers["location"]


async def test_a_browser_that_still_runs_the_native_worker_is_retired(web: Path) -> None:
    async with _client(_app(web)) as client:
        worker = await client.get("/native/service-worker.js")
        manifest = await client.get("/native/manifest.webmanifest")
        page = await client.get("/chats/11111111-1111-1111-1111-111111111111")
    assert worker.status_code == 200 and "javascript" in worker.headers["content-type"]
    assert b"unregister" in worker.content
    assert b"drover-shell-" in worker.content
    assert b"/api/" not in worker.content
    _assert_previous_headers(worker)
    body = manifest.json()
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    assert body["id"] == "/native/"
    assert body["start_url"] == "/"
    assert body["scope"] == "/"
    assert page.status_code == 200 and page.content == PAGE


def test_native_target_never_leaves_this_origin() -> None:
    assert native_target("/native/sign-in") == "/sign-in"
    assert native_target("/native/") == "/"
    assert native_target("/native/foo/../../etc") == "/"
    assert native_target("/native/foo bar") == "/"


async def test_the_preview_host_never_serves_the_page_or_the_worker(web: Path) -> None:
    app = _app(web, preview="https://preview.example.net")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://preview.example.net"
    ) as client:
        for address in ("/", "/chats/sample", "/service-worker.js", "/manifest.webmanifest"):
            response = await client.get(address)
            assert response.status_code == 404, address
            assert response.content != PAGE


def test_the_previous_servers_preview_setting_names_the_preview_site() -> None:
    env = {
        "DROVER_PREVIEW_URL": "https://preview.example.net/",
        "DROVER_PUBLIC_URL": "https://drover.example.org/",
    }
    accept_reference_names(env)
    assert env["Preview__Origin"] == "https://preview.example.net"
    assert env["App__Origin"] == "https://drover.example.org"
