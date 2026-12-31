"""Space administrators can probe and select a file destination."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Request, Response
from pydantic import BaseModel, ConfigDict, SecretStr, StringConstraints

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.files.destinations import Destinations
from drover.files.remote import RemoteConfig
from drover.http import Problem
from drover.vault import Vault

Name = Annotated[str, StringConstraints(pattern=r"\S")]


class StorageInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class LocalStorageInput(StorageInput):
    kind: Literal["local"]


class S3StorageInput(StorageInput):
    kind: Literal["s3"]
    bucket: Name
    region: Name
    accessKey: SecretStr
    secret: SecretStr


class AzureStorageInput(StorageInput):
    kind: Literal["azure"]
    account: Name
    container: Name
    secret: SecretStr


class WebDavStorageInput(StorageInput):
    kind: Literal["webdav"]
    endpoint: Name
    username: Name
    secret: SecretStr


StorageRequest = Annotated[
    LocalStorageInput | S3StorageInput | AzureStorageInput | WebDavStorageInput,
    Body(discriminator="kind"),
]


def _credential(value: SecretStr) -> str:
    if not value.get_secret_value().strip():
        raise Problem(400, "Storage credentials are required.")
    return value.get_secret_value()


def _config(body: StorageRequest) -> RemoteConfig:
    if isinstance(body, LocalStorageInput):
        return RemoteConfig(kind=body.kind)
    secret = _credential(body.secret)
    if isinstance(body, S3StorageInput):
        return RemoteConfig(
            kind=body.kind,
            bucket=body.bucket,
            region=body.region,
            access_key=_credential(body.accessKey),
            secret=secret,
        )
    if isinstance(body, AzureStorageInput):
        return RemoteConfig(
            kind=body.kind, account=body.account, container=body.container, secret=secret
        )
    return RemoteConfig(
        kind=body.kind, endpoint=body.endpoint, username=body.username, secret=secret
    )


class FileStorageResponse(BaseModel):
    kind: str
    bucket: str
    region: str
    account: str
    container: str
    endpoint: str
    username: str


def _public(config: RemoteConfig) -> FileStorageResponse:
    return FileStorageResponse(
        kind=config.kind,
        bucket=config.bucket,
        region=config.region,
        account=config.account,
        container=config.container,
        endpoint=config.endpoint,
        username=config.username,
    )


@contextmanager
def _storage_errors() -> Iterator[None]:
    try:
        yield
    except ValueError:
        raise Problem(400, "Invalid or disallowed storage configuration.") from None
    except OSError:
        raise Problem(503, "File storage is unavailable.") from None


def storage_routes(auth: Authentication, pool: DatabasePool, vault: Vault, root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/file-storage")

    async def admin(request: Request, space_id: UUID) -> Destinations:
        identity, role = await auth.require_member(request, space_id)
        if role not in {"owner", "admin"}:
            raise Problem(403)
        return Destinations(pool, vault, space_id, identity.user_id, root)

    @router.get("")
    async def current(request: Request, space_id: UUID) -> FileStorageResponse:
        service = await admin(request, space_id)
        with _storage_errors():
            return _public(await service.current())

    @router.put("")
    async def select(body: StorageRequest, request: Request, space_id: UUID) -> FileStorageResponse:
        service = await admin(request, space_id)
        config = _config(body)
        with _storage_errors():
            await service.select(config)
        return _public(config)

    @router.post("/test", status_code=204)
    async def check(body: StorageRequest, request: Request, space_id: UUID) -> Response:
        service = await admin(request, space_id)
        with _storage_errors():
            await service.check(_config(body))
        return Response(status_code=204)

    return router
