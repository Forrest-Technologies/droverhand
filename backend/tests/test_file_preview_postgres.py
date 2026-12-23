"""HTTP contracts for native PDF/HTML preview, isolated HTML delivery, and download fallback."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import httpx
from cryptography.fernet import Fernet
from test_documents import pdf
from test_files_postgres import _client, _seed

from drover.accounts.credentials import Tickets
from drover.app import create_app
from drover.data import DatabasePool
from drover.files import FileSettings
from drover.files.preview import sanitize_html

_HTML = b"<html><body><script>alert(1)</script><p>safe</p></body></html>"
_DOWNLOAD_POLICY = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
_PREVIEW_POLICY = (
    "default-src 'none'; script-src 'none'; connect-src 'none'; frame-src 'none'; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; img-src data:; font-src data:; "
    "style-src 'unsafe-inline'; media-src 'none'; sandbox; frame-ancestors https://app.example.test"
)


def _settings(root: Path, *, preview: str | None) -> FileSettings:
    return FileSettings(
        root,
        max_file_bytes=3 * 1024 * 1024,
        max_space_bytes=8 * 1024 * 1024,
        preview_origin=preview,
        app_origin="https://app.example.test",
        sandbox_available=True,
    )


async def _upload(
    client: httpx.AsyncClient, prefix: str, thread: str, name: str, content: bytes
) -> dict[str, Any]:
    uploaded = await client.post(f"{prefix}/threads/{thread}/files?name={name}", content=content)
    assert uploaded.status_code == 201
    payload = uploaded.json()
    assert isinstance(payload, dict)
    return payload


async def test_native_pdf_and_html_preview_keep_download_as_the_safe_fallback(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    owner, member, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    settings = _settings(tmp_path / "stored", preview="https://preview.example.test")
    app = create_app(app_pool, tickets, file_settings=settings)
    async with (
        await _client(app, tickets, owner) as owner_client,
        await _client(app, tickets, member) as member_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://app.example.test",
        ) as anonymous,
    ):
        prefix = f"/api/spaces/{space}"
        thread = (await owner_client.put(f"{prefix}/bots/{bot}/main-thread")).json()["id"]

        pdf_file = await _upload(owner_client, prefix, thread, "scan.pdf", pdf())
        pdf_id = pdf_file["id"]
        assert pdf_file["contentType"] == "application/pdf"
        assert pdf_file["kind"] == "other"
        native_pdf = await owner_client.get(f"{prefix}/files/{pdf_id}/native-preview")
        assert native_pdf.status_code == 200
        assert native_pdf.headers["cache-control"] == "no-store"
        assert native_pdf.json() == {
            "markdown": None,
            "pages": [{"number": 1, "text": "hello", "image": None}],
            "image": None,
            "diagram": None,
            "refusal": None,
        }
        pdf_download = await owner_client.get(f"{prefix}/files/{pdf_id}")
        assert pdf_download.content.startswith(b"%PDF-")
        assert pdf_download.headers["content-type"] == "application/octet-stream"
        assert pdf_download.headers["content-disposition"] == (
            "attachment; filename*=UTF-8''scan.pdf"
        )
        assert pdf_download.headers["content-security-policy"] == _DOWNLOAD_POLICY
        assert pdf_download.headers["x-content-type-options"] == "nosniff"
        assert pdf_download.headers["cross-origin-resource-policy"] == "same-origin"
        pdf_mint = await owner_client.post(f"{prefix}/files/{pdf_id}/preview")
        assert pdf_mint.json() == {
            "address": None,
            "problem": "Only HTML files use the isolated preview.",
            "grant": None,
        }
        assert (await member_client.get(f"{prefix}/files/{pdf_id}")).status_code == 404
        assert (
            await member_client.get(f"{prefix}/files/{pdf_id}/native-preview")
        ).status_code == 404
        assert (await anonymous.get(f"{prefix}/files/{pdf_id}")).status_code == 401

        html_file = await _upload(owner_client, prefix, thread, "page.html", _HTML)
        html_id = html_file["id"]
        assert html_file["contentType"] == "text/html"
        assert html_file["kind"] == "text"
        native_html = await owner_client.get(f"{prefix}/files/{html_id}/native-preview")
        assert native_html.json() == {
            "markdown": _HTML.decode(),
            "pages": None,
            "image": None,
            "diagram": None,
            "refusal": None,
        }
        inline = await owner_client.get(f"{prefix}/files/{html_id}")
        assert inline.content == _HTML
        assert inline.headers["content-type"] == "text/plain; charset=utf-8"
        assert inline.headers["content-disposition"] == "inline; filename*=UTF-8''page.html"
        saved = await owner_client.get(f"{prefix}/files/{html_id}?download=true")
        assert saved.content == _HTML
        assert saved.headers["content-type"] == "text/plain; charset=utf-8"
        assert saved.headers["content-disposition"] == "attachment; filename*=UTF-8''page.html"
        named_text = await _upload(owner_client, prefix, thread, "page.txt", _HTML)
        named_mint = await owner_client.post(f"{prefix}/files/{named_text['id']}/preview")
        assert named_mint.json()["problem"] == "Only HTML files use the isolated preview."
        oversized = await _upload(
            owner_client,
            prefix,
            thread,
            "huge.html",
            b"<p>" + b"x" * (2 * 1024 * 1024) + b"</p>",
        )
        huge_mint = await owner_client.post(f"{prefix}/files/{oversized['id']}/preview")
        assert huge_mint.json() == {
            "address": None,
            "problem": "HTML preview is too large.",
            "grant": None,
        }
        huge_download = await owner_client.get(f"{prefix}/files/{oversized['id']}?download=true")
        assert huge_download.status_code == 200
        assert huge_download.headers["content-disposition"].startswith("attachment;")

        project = await owner_client.post(
            f"{prefix}/projects",
            json={"name": "Files", "description": "", "instructions": "", "botIds": []},
        )
        project_id = project.json()["id"]
        added = await owner_client.post(
            f"{prefix}/projects/{project_id}/files?name=shared.html", content=_HTML
        )
        project_file = added.json()["file"]["id"]
        member_download = await member_client.get(
            f"{prefix}/projects/{project_id}/files/{project_file}?download=true"
        )
        assert member_download.content == _HTML
        assert member_download.headers["content-type"] == "text/plain; charset=utf-8"
        assert member_download.headers["content-disposition"].startswith("attachment;")


async def test_html_preview_origin_isolation_revocation_and_missing_origin_fallback(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    owner, member, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    settings = _settings(tmp_path / "stored", preview="https://preview.example.test")
    app = create_app(app_pool, tickets, file_settings=settings)
    async with (
        await _client(app, tickets, owner) as owner_client,
        await _client(app, tickets, member) as member_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://preview.example.test",
        ) as preview,
    ):
        prefix = f"/api/spaces/{space}"
        thread = (await owner_client.put(f"{prefix}/bots/{bot}/main-thread")).json()["id"]
        html_id = (await _upload(owner_client, prefix, thread, "page.html", _HTML))["id"]
        minted = await owner_client.post(f"{prefix}/files/{html_id}/preview")
        grant = minted.json()["grant"]
        address = minted.json()["address"]
        assert isinstance(grant, str) and len(grant) == 64
        assert address == f"https://preview.example.test/preview/file?grant={grant}"
        assert (await member_client.post(f"{prefix}/files/{html_id}/preview")).status_code == 404

        cookie = await preview.get(
            "/preview/file", params={"grant": grant}, headers={"cookie": "session=1"}
        )
        assert cookie.status_code == 404
        assert (await preview.post("/preview/file", params={"grant": grant})).status_code == 404
        assert (await preview.get("/health/live")).status_code == 404
        assert (await preview.get(f"{prefix}/files/{html_id}")).status_code == 404
        doubled = await preview.get(f"/preview/file?grant={grant}&grant={grant}")
        assert doubled.status_code == 404
        shown = await preview.get("/preview/file", params={"grant": grant})
        assert shown.status_code == 200
        assert shown.content == b"<html><body><p>safe</p></body></html>"
        assert shown.headers["content-type"].startswith("text/html")
        assert shown.headers["content-security-policy"] == _PREVIEW_POLICY
        assert shown.headers["cross-origin-resource-policy"] == "cross-origin"
        assert shown.headers["referrer-policy"] == "no-referrer"
        assert shown.headers["x-content-type-options"] == "nosniff"
        assert shown.headers["cache-control"] == "no-store"
        assert "set-cookie" not in shown.headers
        assert (await preview.get("/preview/file", params={"grant": grant})).status_code == 404

        held = (await owner_client.post(f"{prefix}/files/{html_id}/preview")).json()["grant"]
        revoke = await member_client.post(
            f"{prefix}/files/{html_id}/preview/revoke", json={"grant": held}
        )
        assert revoke.status_code == 204
        kept = await preview.get("/preview/file", params={"grant": held})
        assert kept.status_code == 200
        owner_grant = (await owner_client.post(f"{prefix}/files/{html_id}/preview")).json()["grant"]
        closed = await owner_client.post(
            f"{prefix}/files/{html_id}/preview/revoke", json={"grant": owner_grant}
        )
        assert closed.status_code == 204
        assert (
            await preview.get("/preview/file", params={"grant": owner_grant})
        ).status_code == 404

        bound = (await owner_client.post(f"{prefix}/files/{html_id}/preview")).json()["grant"]
        await database.execute("UPDATE files SET sha256=$1 WHERE id=$2", "0" * 64, UUID(html_id))
        assert (await preview.get("/preview/file", params={"grant": bound})).status_code == 404

    fallback = create_app(
        app_pool,
        tickets,
        file_settings=_settings(tmp_path / "fallback", preview=None),
    )
    async with (
        await _client(fallback, tickets, owner) as owner_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=fallback),
            base_url="https://preview.example.test",
        ) as preview,
    ):
        prefix = f"/api/spaces/{space}"
        thread = (await owner_client.put(f"{prefix}/bots/{bot}/main-thread")).json()["id"]
        html_id = (await _upload(owner_client, prefix, thread, "fallback.html", _HTML))["id"]
        minted = await owner_client.post(f"{prefix}/files/{html_id}/preview")
        assert minted.json() == {
            "address": None,
            "problem": "HTML preview is unavailable.",
            "grant": None,
        }
        saved = await owner_client.get(f"{prefix}/files/{html_id}?download=true")
        assert saved.status_code == 200
        assert saved.content == _HTML
        native = await owner_client.get(f"{prefix}/files/{html_id}/native-preview")
        assert native.json()["markdown"] == _HTML.decode()
        missing = await preview.get("/preview/file", params={"grant": "ab" * 32})
        assert missing.status_code == 404


async def test_native_preview_http_refusals_use_the_frozen_integer_contract(
    tmp_path: Path,
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
) -> None:
    # NativePreviewRefusal on the frozen ASP.NET export is an integer enum:
    # Unsupported=0, TooLarge=1, Malformed=2, TooComplex=3.
    owner, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    settings = _settings(tmp_path / "stored", preview=None)
    app = create_app(app_pool, tickets, file_settings=settings)
    nodes = ";".join(f"n{index}" for index in range(32))
    cases = (
        ("controls.txt", b"\x01x", 0),
        ("huge.txt", b"x" * (16 * 1024 + 1), 1),
        ("broken.pdf", b"%PDF-1.7", 2),
        ("wide.mmd", f"graph TD\n{nodes};overflow".encode(), 3),
    )
    async with await _client(app, tickets, owner) as owner_client:
        prefix = f"/api/spaces/{space}"
        thread = (await owner_client.put(f"{prefix}/bots/{bot}/main-thread")).json()["id"]
        for name, content, refusal in cases:
            file_id = (await _upload(owner_client, prefix, thread, name, content))["id"]
            native = await owner_client.get(f"{prefix}/files/{file_id}/native-preview")
            assert native.status_code == 200
            assert native.headers["cache-control"] == "no-store"
            assert native.json() == {
                "markdown": None,
                "pages": None,
                "image": None,
                "diagram": None,
                "refusal": refusal,
            }


def test_an_element_with_no_end_hides_only_itself() -> None:
    shown = sanitize_html(
        "<p>one</p><embed src='x'><p>two</p><svg/><p>three</p><math /><p>four</p>"
        "<svg><text>hidden</text></svg><p>five</p>"
    )
    assert shown == "<p>one</p><p>two</p><p>three</p><p>four</p><p>five</p>"
    assert "<script" not in sanitize_html("<svg/><script>alert(1)</script><embed><script>x")
