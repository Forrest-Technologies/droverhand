import hashlib
import os
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest

from drover.files.inspection import clean_name, inspect
from drover.files.preview import PreviewGrants, native_preview, native_preview_wire, sanitize_html
from drover.files.settings import FileSettings
from drover.files.storage import (
    FileTooLargeError,
    LocalFiles,
    UnsafeStorageError,
    storage_key,
)


async def chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


async def test_local_store_writes_atomically_and_privately(tmp_path: Path) -> None:
    space, file = uuid4(), uuid4()
    store = LocalFiles(tmp_path / "files")
    key = storage_key(space, file)

    saved = await store.save(space, key, chunks(b"hello", b" world"), 100)
    path = store.path(space, key)

    assert path is not None and path.read_bytes() == b"hello world"
    assert saved.size == 11
    assert saved.sha256 == "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9"
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert list(path.parent.glob("*.partial")) == []


async def test_local_store_keeps_order_and_bound_across_write_batches(tmp_path: Path) -> None:
    space, file = uuid4(), uuid4()
    store = LocalFiles(tmp_path / "files")
    key = storage_key(space, file)
    # Uneven pieces cross the 1 MiB write batch several times and leave a partial last batch.
    pieces = [bytes([index % 251]) * (70_001 + index) for index in range(40)]
    content = b"".join(pieces)

    saved = await store.save(space, key, chunks(*pieces), len(content))

    path = store.path(space, key)
    assert path is not None and path.read_bytes() == content
    assert (saved.size, saved.sha256) == (len(content), hashlib.sha256(content).hexdigest())
    assert saved.head == content[: 256 * 1024]
    other = storage_key(space, uuid4())
    with pytest.raises(FileTooLargeError):
        await store.save(space, other, chunks(*pieces), len(content) - 1)
    assert store.path(space, other) is None
    assert sorted(item.name for item in (tmp_path / "files" / space.hex).iterdir()) == [file.hex]


async def test_local_store_removes_partial_file_after_bound(tmp_path: Path) -> None:
    space, file = uuid4(), uuid4()
    store = LocalFiles(tmp_path / "files")
    key = storage_key(space, file)

    with pytest.raises(FileTooLargeError):
        await store.save(space, key, chunks(b"123", b"456"), 5)

    assert store.path(space, key) is None
    assert list((tmp_path / "files" / space.hex).iterdir()) == []


def test_storage_keys_cannot_cross_spaces_or_become_paths(tmp_path: Path) -> None:
    store = LocalFiles(tmp_path)
    with pytest.raises(UnsafeStorageError):
        store.path(uuid4(), "../etc/passwd")
    with pytest.raises(UnsafeStorageError):
        store.path(uuid4(), storage_key(uuid4(), uuid4()))


def test_names_and_content_types_do_not_trust_the_caller() -> None:
    assert clean_name("../../bad<name>.md") == "badname.md"
    text = inspect(b"hello\nworld", "note.md")
    assert (text.kind, text.content_type, text.preview) == (
        "text",
        "text/markdown",
        "hello\nworld",
    )
    executable = inspect(b"MZ\x00binary", "picture.png")
    assert executable.content_type == "application/octet-stream"
    png = (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + (2).to_bytes(4, "big")
        + (3).to_bytes(4, "big")
    )
    picture = inspect(png, "wrong.txt")
    assert (picture.content_type, picture.width, picture.height) == ("image/png", 2, 3)
    html = inspect(b"<p>safe</p>", "page.html")
    assert (html.kind, html.content_type) == ("text", "text/html")
    named_text = inspect(b"<p>safe</p>", "page.txt")
    assert (named_text.kind, named_text.content_type) == ("text", "text/plain")
    pdf = inspect(b"%PDF-1.7", "picture.png")
    assert (pdf.kind, pdf.content_type) == ("document", "application/pdf")


def test_preview_grants_are_hashed_bound_single_use_and_bounded() -> None:
    grants = PreviewGrants(maximum=1)
    space, user, file = uuid4(), uuid4(), uuid4()
    token = grants.add(space, user, file, "a" * 64)
    assert token is not None
    assert token not in repr(grants._grants)
    assert grants.add(space, user, uuid4(), "b" * 64) is None
    assert grants.take("not-a-token") is None
    assert grants.take(token) is not None
    assert grants.take(token) is None


def test_preview_grant_revoke_is_bound_and_expiry_fails_closed() -> None:
    grants = PreviewGrants()
    space, user, file = uuid4(), uuid4(), uuid4()
    token = grants.add(space, user, file, "a" * 64)
    assert token is not None
    grants.revoke(token, space, uuid4(), file)
    grants.revoke(token, uuid4(), user, file)
    grants.revoke(token, space, user, uuid4())
    claimed = grants.take(token)
    assert claimed is not None
    assert (claimed.space, claimed.user, claimed.file, claimed.sha256) == (
        space,
        user,
        file,
        "a" * 64,
    )
    token = grants.add(space, user, file, "b" * 64)
    assert token is not None
    grants.revoke(token, space, user, file)
    assert grants.take(token) is None
    expired = PreviewGrants(lifetime_seconds=0)
    stale = expired.add(space, user, file, "c" * 64)
    assert stale is not None
    assert expired.take(stale) is None


def test_html_preview_strips_active_and_address_bearing_content() -> None:
    source = """<main onclick="steal()"><script>alert(1)</script><a href="https://evil">go</a>
        <img src="https://evil/x"><img src="data:image/png;base64,AA==">
        <p style="color:red;background:url(https://evil)">safe & text</p></main>"""
    cleaned = sanitize_html(source)

    assert "script" not in cleaned
    assert "alert" not in cleaned
    assert "onclick" not in cleaned
    assert "href" not in cleaned
    assert "https://evil" not in cleaned
    assert "data:image/png;base64,AA==" in cleaned
    assert "safe &amp; text" in cleaned


def test_html_preview_drops_forms_embeds_and_refresh() -> None:
    source = """<form action="https://evil"><input name="q"></form>
        <iframe src="https://evil">framed</iframe>
        <base href="https://evil/">
        <meta http-equiv="refresh" content="0;url=https://evil">
        <p>kept</p>"""
    cleaned = sanitize_html(source)

    assert "form" not in cleaned
    assert "iframe" not in cleaned
    assert "framed" not in cleaned
    assert "base" not in cleaned
    assert "refresh" not in cleaned
    assert "https://evil" not in cleaned
    assert "<p>kept</p>" in cleaned


def test_native_preview_is_bounded_strict_and_fail_closed() -> None:
    assert native_preview(b"hello", "text/plain")["markdown"] == "hello"
    assert native_preview(b"\xff", "text/plain")["refusal"] == "malformed"
    assert native_preview(b"x" * (16 * 1024 + 1), "text/plain")["refusal"] == "tooLarge"
    assert native_preview(b"%PDF-1.7", "application/pdf")["refusal"] == "unsupported"


def test_native_preview_wire_maps_refusals_to_frozen_integer_enum() -> None:
    shown = native_preview(b"hello", "text/plain")
    assert native_preview_wire(shown)["refusal"] is None
    assert native_preview_wire(native_preview(b"\x01x", "text/plain"))["refusal"] == 0
    assert native_preview_wire(native_preview(b"x" * (16 * 1024 + 1), "text/plain"))["refusal"] == 1
    assert native_preview_wire(native_preview(b"\xff", "text/plain"))["refusal"] == 2
    nodes = ";".join(f"n{index}" for index in range(32))
    complex_diagram = native_preview(f"graph TD\n{nodes};overflow".encode(), "text/plain")
    assert native_preview_wire(complex_diagram)["refusal"] == 3
    with pytest.raises(ValueError, match="Unknown native preview refusal"):
        native_preview_wire({**shown, "refusal": "unknown"})


def test_file_settings_reject_insecure_limits(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        FileSettings(tmp_path, max_file_bytes=2, max_space_bytes=1)


def test_store_refuses_symlink_root(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    os.symlink(target, link)
    store = LocalFiles(link)
    space = uuid4()
    with pytest.raises(UnsafeStorageError):
        store._prepare_folder(space)


def test_storage_rejects_redirected_space_directories(tmp_path: Path) -> None:
    space, file = uuid4(), uuid4()
    destination = tmp_path / "outside"
    destination.mkdir()
    (destination / file.hex).write_bytes(b"private")
    (tmp_path / space.hex).symlink_to(destination, target_is_directory=True)
    store = LocalFiles(tmp_path)
    with pytest.raises(UnsafeStorageError):
        store.path(space, storage_key(space, file))
    with pytest.raises(UnsafeStorageError):
        store.delete(space, storage_key(space, file))
    assert (destination / file.hex).exists()
