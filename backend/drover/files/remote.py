"""Object transport for an already authorized, space-qualified storage key."""

import asyncio
import base64
import hmac
import os
import re
from dataclasses import dataclass, field
from email.utils import formatdate
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol

import aiohttp
from aws_sdk_signers import URI, AWSCredentialIdentity, AWSRequest, Fields, SigV4Signer
from aws_sdk_signers.exceptions import BaseAWSSDKException
from yarl import URL

from drover.providers.transport import guarded_connector

_BINARY = "application/octet-stream"
_FAILED = "Remote file storage is unavailable."


@dataclass(frozen=True, slots=True)
class RemoteConfig:
    kind: str = ""
    bucket: str = ""
    region: str = ""
    account: str = ""
    container: str = ""
    endpoint: str = field(default="", repr=False)
    username: str = field(default="", repr=False)
    access_key: str = field(default="", repr=False)
    secret: str = field(default="", repr=False)


def _webdav_allowed(endpoint: str) -> bool:
    bases = os.environ.get("DROVER_FILES_WEBDAV_BASE_URLS", "").split(",")
    if endpoint.removesuffix("/") not in {base.strip().removesuffix("/") for base in bases}:
        return False
    if any(c in endpoint for c in "?#\\") or not endpoint.isprintable():
        return False
    url = URL(endpoint)
    return (
        url.scheme == "https"
        and bool(url.host)
        and bool(url.port)
        and url.user is None
        and url.password is None
        and str(url) == endpoint
        and not re.search(r"%(?:2f|5c|25)", endpoint, re.IGNORECASE)
    )


def validate(config: RemoteConfig) -> None:
    try:
        if not config.secret.strip():
            raise ValueError
        if config.kind == "s3" and not config.endpoint:
            if (
                re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", config.bucket)
                and ".." not in config.bucket
                and not re.fullmatch(r"(?:[0-9]+\.){3}[0-9]+", config.bucket)
                and re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-[0-9]+", config.region)
                and re.fullmatch(r"[A-Za-z0-9]+", config.access_key)
            ):
                return
        elif config.kind == "azure" and not config.endpoint:
            if (
                re.fullmatch(r"[a-z0-9]{3,24}", config.account)
                and re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", config.container)
                and "--" not in config.container
                and base64.b64decode(config.secret, validate=True)
            ):
                return
        elif (
            config.kind == "webdav"
            and _webdav_allowed(config.endpoint)
            and config.username.strip()
            and ":" not in config.username
        ):
            return
    except ValueError:
        pass
    raise ValueError("Invalid or disallowed remote file storage configuration.")


def _s3_headers(config: RemoteConfig, method: str, url: URL) -> dict[str, str]:
    signed = SigV4Signer().sign(
        request=AWSRequest(
            destination=URI(host=url.raw_host or "", path=url.raw_path),
            method=method,
            fields=Fields(),
            body=None,
        ),
        identity=AWSCredentialIdentity(
            access_key_id=config.access_key, secret_access_key=config.secret
        ),
        properties={
            "region": config.region,
            "service": "s3",
            "content_checksum_enabled": True,
            "payload_signing_enabled": False,
            "uri_encode_path": False,
            "normalize_path": False,
        },
    )
    return {item.name: item.as_string() for item in signed.fields}


def _azure_headers(config: RemoteConfig, method: str, url: URL, size: int) -> dict[str, str]:
    headers = {"x-ms-date": formatdate(usegmt=True), "x-ms-version": "2023-11-03"}
    if method == "PUT":
        headers["x-ms-blob-type"] = "BlockBlob"
    # Shared Key signs twelve standard fields, sorted x-ms headers and the account resource.
    fields = [method, "", "", str(size) if size else "", "", _BINARY if method == "PUT" else ""]
    fields.extend([""] * 6)
    fields.extend(f"{name}:{headers[name]}" for name in sorted(headers))
    fields.append(f"/{config.account}{url.raw_path}")
    signature = hmac.digest(base64.b64decode(config.secret), "\n".join(fields).encode(), "sha256")
    headers["Authorization"] = f"SharedKey {config.account}:{base64.b64encode(signature).decode()}"
    return headers


async def _download(response: aiohttp.ClientResponse, path: Path, limit: int) -> None:
    if (response.content_length or 0) > limit:
        raise OSError(_FAILED)
    with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as temporary:
        async for chunk in response.content.iter_chunked(256 * 1024):
            limit -= len(chunk)
            if limit < 0:
                raise OSError(_FAILED)
            await asyncio.to_thread(temporary.write, chunk)
        temporary.close()
        os.replace(temporary.name, path)


class ObjectStore(Protocol):
    """Private, bounded transfer of opaque bytes under a server-assigned key."""

    async def put(self, key: str, path: Path) -> None: ...
    async def get(self, key: str, path: Path, limit: int) -> bool: ...
    async def delete(self, key: str) -> None: ...


class RemoteFiles:
    def __init__(self, config: RemoteConfig) -> None:
        validate(config)
        self._config = config
        if config.kind == "s3":
            self._base = URL(f"https://s3.{config.region}.amazonaws.com/{config.bucket}")
        elif config.kind == "azure":
            self._base = URL(f"https://{config.account}.blob.core.windows.net/{config.container}")
        else:
            self._base = URL(config.endpoint)

    async def put(self, key: str, path: Path) -> None:
        await self._request("PUT", key, path)

    async def get(self, key: str, path: Path, limit: int) -> bool:
        return await self._request("GET", key, path, limit)

    async def delete(self, key: str) -> None:
        await self._request("DELETE", key)

    async def _request(
        self, method: str, key: str, path: Path | None = None, limit: int = 0
    ) -> bool:
        config = self._config
        url = self._base / key
        try:
            size = (await asyncio.to_thread(path.stat)).st_size if method == "PUT" and path else 0
            if config.kind == "s3":
                headers = _s3_headers(config, method, url)
            elif config.kind == "azure":
                headers = _azure_headers(config, method, url, size)
            else:
                basic = base64.b64encode(f"{config.username}:{config.secret}".encode()).decode()
                headers = {"Authorization": f"Basic {basic}"}

            async with aiohttp.ClientSession(
                connector=guarded_connector(False),
                timeout=aiohttp.ClientTimeout(total=120, sock_connect=10, sock_read=30),
                cookie_jar=aiohttp.DummyCookieJar(),
                auto_decompress=False,
                trust_env=False,
                headers={"Accept-Encoding": "identity"},
            ) as session:
                if method == "PUT" and path is not None:
                    if config.kind == "webdav":
                        async with session.request(
                            "MKCOL", url.parent, headers=headers, allow_redirects=False
                        ) as folder:
                            if folder.status not in (201, 405):
                                raise OSError(_FAILED)
                    headers["Content-Type"] = _BINARY
                    headers["Content-Length"] = str(size)
                    with path.open("rb") as source:
                        async with session.put(
                            url, headers=headers, data=source, allow_redirects=False
                        ) as result:
                            if result.status not in (200, 201, 204):
                                raise OSError(_FAILED)
                    return True
                async with session.request(
                    method, url, headers=headers, allow_redirects=False
                ) as response:
                    if response.status == 404:
                        return False
                    if method == "GET" and path is not None and response.status == 200:
                        await _download(response, path, limit)
                        return True
                    if method == "DELETE" and response.status in (200, 202, 204):
                        return True
        except (aiohttp.ClientError, OSError, ValueError, BaseAWSSDKException):
            # Transport and signing errors can contain addresses, credentials or response bytes.
            pass
        raise OSError(_FAILED)
