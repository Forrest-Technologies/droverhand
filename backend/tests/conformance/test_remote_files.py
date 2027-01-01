"""Provider requests reach only the local TLS stand-in, with generated credentials."""

import asyncio
import base64
import hmac
import secrets
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from conformance_http import load
from standin_tls import recorded_at

from drover.files import remote
from drover.files.remote import RemoteConfig, RemoteFiles, validate

_DAV = "https://cloud.example/remote.php/dav/files/alice/storage"
_KEY = f"{uuid4().hex}/{uuid4().hex}"
_DATA = b"\x00\xfffile"


@pytest.fixture(params=["s3", "azure", "webdav"])
def destination(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> tuple[RemoteConfig, str, str]:
    secret = base64.b64encode(secrets.token_bytes(64)).decode()
    if request.param == "s3":
        config = RemoteConfig(
            kind="s3",
            region="eu-west-2",
            bucket="my.bucket",
            access_key=secrets.token_hex(10),
            secret=secret,
        )
        return config, "s3.eu-west-2.amazonaws.com", "/my.bucket/"
    if request.param == "azure":
        config = RemoteConfig(
            kind="azure", account="account123", container="documents", secret=secret
        )
        return config, "account123.blob.core.windows.net", "/documents/"
    monkeypatch.setenv("DROVER_FILES_WEBDAV_BASE_URLS", f"https://other.example, {_DAV}/")
    config = RemoteConfig(kind="webdav", endpoint=_DAV, username="alice", secret=secret)
    return config, "cloud.example", "/remote.php/dav/files/alice/storage/"


async def test_object_protocol(destination: tuple[RemoteConfig, str, str], tmp_path: Path) -> None:
    config, host, prefix = destination
    store = RemoteFiles(config)
    source, target = tmp_path / "from", tmp_path / "to"
    source.write_bytes(_DATA)
    async with recorded_at((host,), load("remote-files", "objects"), remote) as server:
        await store.put(_KEY, source)
        await store.put(_KEY, source)
        assert await store.get(_KEY, target, len(_DATA))
        assert target.read_bytes() == _DATA
        await store.delete(_KEY)
        await store.delete(_KEY)
        assert not await store.get(_KEY, target, len(_DATA))
        assert target.read_bytes() == _DATA
    methods = ["PUT", "PUT", "GET", "DELETE", "DELETE", "GET"]
    if config.kind == "webdav":
        methods[:2] = ["MKCOL", "PUT", "MKCOL", "PUT"]
    assert [item.method for item in server.sent] == methods
    for item in server.sent:
        assert item.path == prefix + (_KEY.split("/")[0] if item.method == "MKCOL" else _KEY)
        assert not item.query
        assert item.body == (_DATA if item.method == "PUT" else b"")
        headers = {name.lower(): value for name, value in item.headers.items()}
        auth = headers["authorization"]
        if config.kind == "s3":
            assert auth.startswith(f"AWS4-HMAC-SHA256 Credential={config.access_key}/")
            assert "/eu-west-2/s3/aws4_request" in auth
            assert headers["x-amz-content-sha256"] == "UNSIGNED-PAYLOAD"
        elif config.kind == "azure":
            expected = item.method + "\n\n\n"
            if item.method == "PUT":
                expected += (
                    "6\n\napplication/octet-stream\n" + "\n" * 6 + "x-ms-blob-type:BlockBlob\n"
                )
            else:
                expected += "\n" * 9
            expected += (
                f"x-ms-date:{headers['x-ms-date']}\nx-ms-version:2023-11-03\n/account123{item.path}"
            )
            digest = hmac.digest(base64.b64decode(config.secret), expected.encode(), "sha256")
            assert auth == "SharedKey account123:" + base64.b64encode(digest).decode()
        else:
            assert (
                base64.b64decode(auth.removeprefix("Basic ")) == f"alice:{config.secret}".encode()
            )


async def test_failures_are_private_and_do_not_replace_files(
    destination: tuple[RemoteConfig, str, str], tmp_path: Path
) -> None:
    config, host, _ = destination
    store = RemoteFiles(config)
    target = tmp_path / "target"
    target.write_bytes(b"previous")
    exchanges = load("remote-files", "errors", {"{secret}": config.secret})
    async with recorded_at((host,), exchanges, remote) as server:
        for limit in (5, 100, 100):
            with pytest.raises(OSError, match="^Remote file storage is unavailable[.]$"):
                await store.get(_KEY, target, limit)
        with pytest.raises(OSError):
            await store.delete(_KEY)
        with pytest.raises(OSError):
            await store.put(_KEY, target)
        if config.kind == "webdav":
            with pytest.raises(OSError):
                await store.put(_KEY, target)
    assert len(server.sent) == (7 if config.kind == "webdav" else 5)
    assert target.read_bytes() == b"previous"
    assert await asyncio.to_thread(lambda: list(tmp_path.iterdir())) == [target]


def test_credentials_and_endpoint_are_explicit(destination: tuple[RemoteConfig, str, str]) -> None:
    config, _, _ = destination
    for value in (config.username, config.access_key, config.secret):
        if value:
            assert value not in repr(config)
    for change in ({"secret": ""}, {"endpoint": _DAV + "/other"}, {"kind": "unknown"}):
        with pytest.raises(
            ValueError, match="^Invalid or disallowed remote file storage configuration[.]$"
        ):
            RemoteFiles(replace(config, **change))


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://cloud.example",
        "https://user@cloud.example",
        _DAV + "?query",
        _DAV + "#part",
        _DAV + "/../elsewhere",
        _DAV + "/%2f",
    ],
)
def test_unsafe_webdav_bases_rejected_even_if_listed(
    endpoint: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DROVER_FILES_WEBDAV_BASE_URLS", endpoint)
    with pytest.raises(ValueError):
        validate(
            RemoteConfig(
                kind="webdav", endpoint=endpoint, username="alice", secret=secrets.token_hex()
            )
        )


def test_webdav_is_disabled_without_operator_bases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DROVER_FILES_WEBDAV_BASE_URLS", raising=False)
    with pytest.raises(ValueError):
        RemoteFiles(
            RemoteConfig(kind="webdav", endpoint=_DAV, username="alice", secret=secrets.token_hex())
        )


@pytest.mark.parametrize("field", ["bucket", "region", "access_key", "account", "container"])
def test_cloud_parameters_cannot_change_the_host_or_path(field: str) -> None:
    secret = base64.b64encode(secrets.token_bytes(64)).decode()
    if field in {"account", "container"}:
        config = RemoteConfig(
            kind="azure", account="account123", container="documents", secret=secret
        )
    else:
        config = RemoteConfig(
            kind="s3",
            region="us-east-1",
            bucket="documents",
            access_key=secrets.token_hex(10),
            secret=secret,
        )
    with pytest.raises(ValueError):
        RemoteFiles(replace(config, **{field: "foreign.example/other"}))


async def test_limit_is_enforced_without_content_length(tmp_path: Path) -> None:
    config = RemoteConfig(
        kind="azure",
        account="account123",
        container="documents",
        secret=base64.b64encode(secrets.token_bytes(64)).decode(),
    )
    exchange = replace(load("remote-files", "errors")[0], ends=False)
    async with recorded_at(("account123.blob.core.windows.net",), [exchange], remote) as server:
        server.hold_open = True
        async with asyncio.timeout(5):
            with pytest.raises(OSError):
                await RemoteFiles(config).get(_KEY, tmp_path / "object", len(_DATA) - 1)
        assert server.holding.is_set()
    assert await asyncio.to_thread(lambda: list(tmp_path.iterdir())) == []
