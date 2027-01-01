"""Authenticated file routes and isolated HTML preview delivery."""

import asyncio
import hashlib
import hmac
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Annotated, Literal
from urllib.parse import quote, urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict
from starlette.responses import FileResponse, HTMLResponse, JSONResponse

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.files.contracts import (
    FileVersionResponse,
    LibraryEntryResponse,
    LibraryFileResponse,
    LibraryPageResponse,
)
from drover.files.documents import Documents
from drover.files.library import (
    FileVersion,
    LibraryEntry,
    LibraryQuery,
    parse_limit,
    parse_source,
    parse_words,
)
from drover.files.preview import (
    MAX_HTML_BYTES,
    MAX_IMAGE_BYTES,
    PreviewGrants,
    native_preview_wire,
    sanitize_html,
)
from drover.files.service import Files, StoredFile
from drover.files.settings import FileSettings
from drover.http import Problem

_DOWNLOAD_POLICY = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
_PREVIEW_POLICY = (
    "default-src 'none'; script-src 'none'; connect-src 'none'; frame-src 'none'; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; img-src data:; font-src data:; "
    "style-src 'unsafe-inline'; media-src 'none'; sandbox"
)


# Sanitizing is pure-Python parsing: about 0.4 s of CPU for the 2 MiB limit. It runs on
# worker threads so other requests keep being served, two at a time so it cannot take every core.
_SANITIZERS = asyncio.Semaphore(2)


class RevokePreview(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    grant: str


def file_routes(
    auth: Authentication,
    pool: DatabasePool,
    settings: FileSettings,
    grants: PreviewGrants | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")
    documents = Documents()
    preview_grants = grants or PreviewGrants()

    async def service(
        request: Request, space_id: UUID, *, admin: bool = False
    ) -> tuple[Files, str]:
        identity, role = await auth.require_member(request, space_id)
        if admin and role not in {"owner", "admin"}:
            raise Problem(403)
        return Files(pool, settings, space_id, identity.user_id), role

    @router.get("/files/rules")
    async def rules(request: Request, space_id: UUID) -> dict[str, int]:
        await service(request, space_id)
        return {"maxFileBytes": settings.max_file_bytes}

    @router.get("/files")
    async def library(
        request: Request,
        space_id: UUID,
        bot: UUID | None = None,
        source: str | None = None,
        q: str | None = None,
        after: str | None = None,
        limit: int | None = None,
    ) -> LibraryPageResponse:
        files, _ = await service(request, space_id)
        page = await files.list_library(
            LibraryQuery(
                bot=bot,
                source=parse_source(source),
                words=parse_words(q),
                after=after,
                limit=parse_limit(limit),
            )
        )
        if page is None:
            raise Problem(404)
        return LibraryPageResponse(
            entries=[_library_wire(entry) for entry in page.entries],
            next=page.next,
        )

    @router.get("/files/{file_id:uuid}/versions")
    async def versions(
        request: Request, space_id: UUID, file_id: UUID
    ) -> list[FileVersionResponse]:
        files, _ = await service(request, space_id)
        found = await files.list_versions(file_id)
        if found is None:
            raise Problem(404)
        return [_version_wire(item) for item in found]

    @router.get("/threads/{thread_id:uuid}/attachment-rules")
    async def attachment_rules(
        request: Request, space_id: UUID, thread_id: UUID
    ) -> dict[str, object]:
        files, _ = await service(request, space_id)
        abilities = await files.attachment_rules(thread_id)
        if abilities is None:
            raise Problem(404)
        return {
            "maxFileBytes": settings.max_file_bytes,
            "maxFilesPerMessage": settings.max_files_per_message,
            "modelReadsImages": abilities.accepts_images,
            "hasSandbox": abilities.accepts_sandbox_files,
        }

    @router.post("/threads/{thread_id:uuid}/files", status_code=201, response_model=None)
    async def upload_thread(
        request: Request,
        response: Response,
        space_id: UUID,
        thread_id: UUID,
        name: str | None = None,
    ) -> dict[str, object | None] | Response:
        files, _ = await service(request, space_id)
        result = await files.upload_thread(
            thread_id, name, request.stream(), _content_length(request)
        )
        return _upload_result(result.file, result.problem, response, space_id, settings)

    @router.post("/projects/{project_id:uuid}/files", status_code=201, response_model=None)
    async def upload_project(
        request: Request,
        response: Response,
        space_id: UUID,
        project_id: UUID,
        name: str | None = None,
    ) -> dict[str, object] | Response:
        files, _ = await service(request, space_id, admin=True)
        result = await files.upload_project(
            project_id, name, request.stream(), _content_length(request)
        )
        if result.file is None:
            return _upload_problem(result.problem, settings)
        response.headers["Location"] = (
            f"/api/spaces/{space_id}/projects/{project_id}/files/{result.file.id}"
        )
        return result.file.project_response()

    @router.get("/files/{file_id:uuid}")
    async def download(
        request: Request,
        space_id: UUID,
        file_id: UUID,
        lifetime: Annotated[AsyncExitStack, Depends(_download_lifetime)],
        download: bool | None = None,
    ) -> Response:
        files, _ = await service(request, space_id)
        return await _download(lifetime, files, file_id, None, download)

    @router.get("/projects/{project_id:uuid}/files/{file_id:uuid}")
    async def download_project(
        request: Request,
        space_id: UUID,
        project_id: UUID,
        file_id: UUID,
        lifetime: Annotated[AsyncExitStack, Depends(_download_lifetime)],
        download: bool | None = None,
    ) -> Response:
        files, _ = await service(request, space_id)
        return await _download(lifetime, files, file_id, project_id, download)

    @router.get("/projects/{project_id:uuid}/files")
    async def list_project(
        request: Request, space_id: UUID, project_id: UUID
    ) -> list[dict[str, object]]:
        files, _ = await service(request, space_id)
        found = await files.list_project(project_id)
        if found is None:
            raise Problem(404)
        return [file.project_response() for file in found]

    @router.delete("/files/{file_id:uuid}", status_code=204)
    async def remove_pending(request: Request, space_id: UUID, file_id: UUID) -> Response:
        files, _ = await service(request, space_id)
        if not await files.remove_pending(file_id):
            raise Problem(404)
        return Response(status_code=204)

    @router.delete("/projects/{project_id:uuid}/files/{file_id:uuid}", status_code=204)
    async def remove_project(
        request: Request, space_id: UUID, project_id: UUID, file_id: UUID
    ) -> Response:
        files, _ = await service(request, space_id, admin=True)
        if not await files.remove_project(project_id, file_id):
            raise Problem(404)
        return Response(status_code=204)

    @router.get("/files/{file_id:uuid}/native-preview")
    async def read_native_preview(
        request: Request, space_id: UUID, file_id: UUID, response: Response
    ) -> dict[str, object | None]:
        files, _ = await service(request, space_id)
        file = await files.find(file_id)
        if file is None:
            raise Problem(404)
        content = await files.read_bounded(file, MAX_IMAGE_BYTES)
        response.headers["Cache-Control"] = "no-store"
        return native_preview_wire(await documents.read(content, files.user))

    @router.post("/files/{file_id:uuid}/preview")
    async def mint_preview(
        request: Request, space_id: UUID, file_id: UUID
    ) -> dict[str, str | None]:
        files, _ = await service(request, space_id)
        file = await files.find(file_id)
        if file is None:
            raise Problem(404)
        if settings.preview_origin is None:
            return {"address": None, "problem": "HTML preview is unavailable.", "grant": None}
        if file.content_type != "text/html":
            return {
                "address": None,
                "problem": "Only HTML files use the isolated preview.",
                "grant": None,
            }
        if file.size > MAX_HTML_BYTES:
            return {"address": None, "problem": "HTML preview is too large.", "grant": None}
        token = preview_grants.add(space_id, files.user, file_id, file.sha256)
        if token is None:
            return {"address": None, "problem": "HTML preview is busy.", "grant": None}
        return {
            "address": f"{settings.preview_origin}/preview/file?grant={token}",
            "problem": None,
            "grant": token,
        }

    @router.post("/files/{file_id:uuid}/preview/revoke", status_code=204)
    async def revoke_preview(
        request: Request, space_id: UUID, file_id: UUID, body: RevokePreview
    ) -> Response:
        files, _ = await service(request, space_id)
        preview_grants.revoke(body.grant, space_id, files.user, file_id)
        return Response(status_code=204)

    return router


def preview_routes(
    pool: DatabasePool,
    settings: FileSettings,
    grants: PreviewGrants,
) -> APIRouter:
    router = APIRouter()

    @router.get("/preview/file")
    async def preview(request: Request, grant: str = "") -> Response:
        if not _is_preview_origin(request, settings) or request.headers.get("cookie") is not None:
            raise Problem(404)
        claimed = grants.take(grant)
        if claimed is None:
            raise Problem(404)
        files = Files(pool, settings, claimed.space, claimed.user)
        file = await files.find(claimed.file)
        if file is None or not hmac.compare_digest(file.sha256, claimed.sha256):
            raise Problem(404)
        content = await files.read_bounded(file, MAX_HTML_BYTES)
        if content is None or not hmac.compare_digest(
            hashlib.sha256(content).hexdigest(), claimed.sha256
        ):
            raise Problem(404)
        try:
            source = content.decode("utf-8-sig", "strict")
        except UnicodeDecodeError as failure:
            raise Problem(404) from failure
        async with _SANITIZERS:
            rendered = await asyncio.to_thread(sanitize_html, source)
        ancestor = settings.app_origin or "'none'"
        headers = {
            "Content-Security-Policy": f"{_PREVIEW_POLICY}; frame-ancestors {ancestor}",
            "Cross-Origin-Resource-Policy": "cross-origin",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        }
        return HTMLResponse(rendered, headers=headers)

    return router


def _content_length(request: Request) -> int | None:
    value = request.headers.get("content-length")
    if value is None:
        return None
    try:
        length = int(value, 10)
    except ValueError as failure:
        raise Problem(400, "Content-Length is invalid.") from failure
    if length < 0:
        raise Problem(400, "Content-Length is invalid.")
    return length


def _upload_result(
    file: StoredFile | None,
    problem: str | None,
    response: Response,
    space: UUID,
    settings: FileSettings,
) -> dict[str, object | None] | Response:
    if file is None:
        return _upload_problem(problem, settings)
    response.headers["Location"] = f"/api/spaces/{space}/files/{file.id}"
    return file.response()


def _upload_problem(problem: str | None, settings: FileSettings) -> Response:
    if problem == "not_found":
        return Response(status_code=404)
    refused = {
        "space_full",
        "upload_expired",
        "private_conversation",
        "model_cannot_read_images",
        "nothing_can_open_it",
    }
    status = 413 if problem == "too_large" else 422 if problem in refused else 503
    titles = {
        "too_large": "The file is larger than the server allows.",
        "space_full": (
            f"This space keeps at most {settings.max_space_bytes // (1024 * 1024)} MB of files, "
            "and this one would take it past that."
        ),
        "upload_expired": (
            "This upload took longer than 15 minutes and expired before it finished."
        ),
        "private_conversation": "This private conversation cannot share files with the sandbox.",
        "model_cannot_read_images": "To read pictures, choose a Chat image reader in Edit bot → Model or use a model that can see images.",
        "nothing_can_open_it": "This bot has no way to open this file.",
    }
    return JSONResponse(
        {
            **(
                {"type": "https://tools.ietf.org/html/rfc4918#section-11.2"}
                if status == 422
                else {}
            ),
            "title": titles.get(problem or "", "The file could not be stored."),
            "status": status,
            "refusal": problem,
        },
        status_code=status,
        media_type="application/problem+json",
    )


async def _download_lifetime() -> AsyncIterator[AsyncExitStack]:
    # FastAPI closes a request dependency after FileResponse sends the body, even on failure.
    async with AsyncExitStack() as lifetime:
        yield lifetime


async def _download(
    lifetime: AsyncExitStack,
    files: Files,
    file_id: UUID,
    project_id: UUID | None,
    force_download: bool | None,
) -> Response:
    file = await files.find(file_id, project_id)
    if file is None:
        raise Problem(404)
    try:
        path = await lifetime.enter_async_context(
            files.store.open(files.space, file.storage_key, file.size)
        )
    except OSError:
        raise Problem(503, "File storage is unavailable.") from None
    if path is None:
        raise Problem(404)
    inline = force_download is not True and (
        file.content_type.startswith(("image/", "text/", "audio/", "video/"))
    )
    media_type = (
        file.content_type
        if file.content_type.startswith(("image/", "audio/", "video/"))
        else "text/plain; charset=utf-8"
        if file.content_type.startswith("text/")
        else "application/octet-stream"
    )
    response = FileResponse(path, media_type=media_type)
    response.headers["Cache-Control"] = "private, no-store"
    disposition = "inline" if inline else "attachment"
    response.headers["Content-Disposition"] = (
        f"{disposition}; filename*=UTF-8''{quote(file.name, safe='')}"
    )
    response.headers["Content-Security-Policy"] = _DOWNLOAD_POLICY
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


def _library_wire(entry: LibraryEntry) -> LibraryEntryResponse:
    kind: Literal["image", "text", "other"] = (
        "image"
        if entry.file.content_type.startswith("image/")
        else (
            "text"
            if entry.file.content_type.startswith("text/")
            or entry.file.content_type
            in {"application/json", "application/xml", "application/yaml"}
            else "other"
        )
    )
    return LibraryEntryResponse(
        file=LibraryFileResponse(
            id=entry.file.id,
            name=entry.file.name,
            contentType=entry.file.content_type,
            kind=kind,
            size=entry.file.size,
            width=entry.file.width,
            height=entry.file.height,
            preview=entry.file.preview,
            caption=entry.file.reading_note,
        ),
        versionCount=entry.version_count,
        threadId=entry.thread_id,
        messageId=entry.message_id,
        inMainConversation=entry.in_main_conversation,
        botId=entry.bot_id,
        botName=entry.bot_name,
        fromBot=entry.from_bot,
        sharedAt=entry.shared_at,
    )


def _version_wire(item: FileVersion) -> FileVersionResponse:
    return FileVersionResponse(
        fileId=item.file_id,
        version=item.version,
        size=item.size,
        sha256=item.sha256,
        sharedAt=item.shared_at,
        messageId=item.message_id,
    )


def _is_preview_origin(request: Request, settings: FileSettings) -> bool:
    if settings.preview_origin is None:
        return False
    expected = urlsplit(settings.preview_origin)
    return request.url.scheme == expected.scheme and request.url.netloc == expected.netloc
