"""Authenticated file routes and isolated HTML preview delivery."""

import hashlib
import hmac
from urllib.parse import quote, urlsplit
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict
from starlette.responses import FileResponse, HTMLResponse, JSONResponse

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.files.preview import MAX_HTML_BYTES, PreviewGrants, native_preview, sanitize_html
from drover.files.service import Files, StoredFile
from drover.files.settings import FileSettings
from drover.http import Problem
from drover.spaces import require_space

_DOWNLOAD_POLICY = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
_PREVIEW_POLICY = (
    "default-src 'none'; script-src 'none'; connect-src 'none'; frame-src 'none'; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; img-src data:; font-src data:; "
    "style-src 'unsafe-inline'; media-src 'none'; sandbox"
)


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
    preview_grants = grants or PreviewGrants()

    async def service(
        request: Request, space_id: UUID, *, admin: bool = False
    ) -> tuple[Files, str]:
        identity = await auth.require(request)
        role = await require_space(pool, identity, space_id)
        if admin and role not in {"owner", "admin"}:
            raise Problem(403)
        return Files(pool, settings, space_id, identity.user_id), role

    @router.get("/files/rules")
    async def rules(request: Request, space_id: UUID) -> dict[str, int]:
        await service(request, space_id)
        return {"maxFileBytes": settings.max_file_bytes}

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
            "modelReadsImages": abilities.model_reads_images,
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
        return _upload_result(result.file, result.problem, response, space_id)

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
            return _upload_problem(result.problem)
        response.headers["Location"] = (
            f"/api/spaces/{space_id}/projects/{project_id}/files/{result.file.id}"
        )
        return result.file.project_response()

    @router.get("/files/{file_id:uuid}")
    async def download(
        request: Request,
        space_id: UUID,
        file_id: UUID,
        download: bool | None = None,
    ) -> Response:
        files, _ = await service(request, space_id)
        return await _download(files, file_id, None, download)

    @router.get("/projects/{project_id:uuid}/files/{file_id:uuid}")
    async def download_project(
        request: Request,
        space_id: UUID,
        project_id: UUID,
        file_id: UUID,
        download: bool | None = None,
    ) -> Response:
        files, _ = await service(request, space_id)
        return await _download(files, file_id, project_id, download)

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
        limit = (
            1024 * 1024
            if file.content_type.startswith("image/") or file.content_type == "application/pdf"
            else 16 * 1024
            if file.content_type.startswith("text/")
            or file.content_type in {"application/json", "application/xml", "application/yaml"}
            else 0
        )
        content = await files.read_bounded(file, limit + 1)
        if content is None:
            content = b"x" * (limit + 1)
        response.headers["Cache-Control"] = "no-store"
        return native_preview(content, file.content_type)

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
            rendered = sanitize_html(content.decode("utf-8-sig", "strict"))
        except UnicodeDecodeError as failure:
            raise Problem(404) from failure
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
) -> dict[str, object | None] | Response:
    if file is None:
        return _upload_problem(problem)
    response.headers["Location"] = f"/api/spaces/{space}/files/{file.id}"
    return file.response()


def _upload_problem(problem: str | None) -> Response:
    if problem == "not_found":
        return Response(status_code=404)
    refused = {
        "space_full",
        "private_conversation",
        "model_cannot_read_images",
        "nothing_can_open_it",
    }
    status = 413 if problem == "too_large" else 422 if problem in refused else 503
    titles = {
        "too_large": "The file is larger than the server allows.",
        "space_full": "The space has reached its file storage limit.",
        "private_conversation": "This private conversation cannot share files with the sandbox.",
        "model_cannot_read_images": "This bot cannot read images.",
        "nothing_can_open_it": "This bot has no way to open this file.",
    }
    return JSONResponse(
        {
            "status": status,
            "title": titles.get(problem or "", "The file could not be stored."),
            "refusal": problem,
        },
        status_code=status,
        media_type="application/problem+json",
    )


async def _download(
    files: Files, file_id: UUID, project_id: UUID | None, force_download: bool | None
) -> Response:
    file = await files.find(file_id, project_id)
    if file is None or (path := files.path(file)) is None:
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
    disposition = "inline" if inline else "attachment"
    response.headers["Content-Disposition"] = (
        f"{disposition}; filename*=UTF-8''{quote(file.name, safe='')}"
    )
    response.headers["Content-Security-Policy"] = _DOWNLOAD_POLICY
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


def _is_preview_origin(request: Request, settings: FileSettings) -> bool:
    if settings.preview_origin is None:
        return False
    expected = urlsplit(settings.preview_origin)
    return request.url.scheme == expected.scheme and request.url.netloc == expected.netloc
