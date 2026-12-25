"""A person's own notes for every bot of theirs in a space, and notes they bring in from elsewhere."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Request, Response

from drover.accounts.preferences import units
from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem, import_too_long
from drover.memory.contracts import (
    ChangeSharedNoteRequest,
    ChatNotePreference,
    ImportProposalResponse,
    MemoryNoteResponse,
    SaveImportRequest,
    SaveImportResponse,
    SharedMemoryResponse,
    WriteNoteRequest,
)
from drover.memory.importing import MemoryImport
from drover.memory.service import Access, MemoryProblem
from drover.memory.shared import SharedNotes
from drover.policy import DEFAULT, Policy

_TEXT = frozenset({"text/plain", "text/markdown"})


def shared_memory_routes(
    auth: Authentication, pool: DatabasePool, policy: Policy = DEFAULT
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/me/memory")
    service = SharedNotes(
        pool,
        policy.limit("MaxMemoryNoteCharacters"),
        policy.limit("MaxSharedMemoryCharactersPerPerson"),
    )
    imports = MemoryImport(pool, policy)
    max_import = policy.limit("MaxMemoryImportCharacters")

    async def access(request: Request, space_id: UUID) -> Access:
        identity, _ = await auth.require_member(request, space_id)
        return Access(space_id, identity.user_id)

    @router.get("", response_model=SharedMemoryResponse)
    async def list_notes(request: Request, space_id: UUID) -> SharedMemoryResponse:
        try:
            return await service.list_notes(await access(request, space_id))
        except MemoryProblem as error:
            raise Problem(error.status, error.title) from error

    @router.put("/chat-notes", status_code=204)
    async def set_preference(
        request: Request, space_id: UUID, body: ChatNotePreference
    ) -> Response:
        await service.set_preference(
            await access(request, space_id), body.savesChatNotesWithoutAsking
        )
        return Response(status_code=204)

    @router.post("/chat-notes/{call_id:uuid}/undo", status_code=204)
    async def undo(request: Request, space_id: UUID, call_id: UUID) -> Response:
        try:
            await service.undo(await access(request, space_id), call_id)
        except MemoryProblem as error:
            raise Problem(error.status, error.title) from error
        return Response(status_code=204)

    @router.post("/notes", response_model=MemoryNoteResponse, status_code=201)
    async def add_note(
        request: Request, response: Response, space_id: UUID, body: WriteNoteRequest
    ) -> MemoryNoteResponse:
        try:
            created = await service.add_note(await access(request, space_id), body.text or "")
        except MemoryProblem as error:
            raise Problem(error.status, error.title) from error
        response.headers["Location"] = f"/api/spaces/{space_id}/me/memory/notes/{created.id}"
        return created

    @router.put("/notes/{note_id:uuid}", response_model=MemoryNoteResponse)
    async def change_note(
        request: Request, space_id: UUID, note_id: UUID, body: ChangeSharedNoteRequest
    ) -> MemoryNoteResponse:
        try:
            changed = await service.change_note(
                await access(request, space_id), note_id, body.text, body.expectedUpdatedAt
            )
        except MemoryProblem as error:
            raise Problem(error.status, error.title) from error
        if changed is None:
            raise Problem(404)
        return changed

    @router.delete("/notes/{note_id:uuid}", status_code=204)
    async def remove_note(request: Request, space_id: UUID, note_id: UUID) -> Response:
        if not await service.remove_note(await access(request, space_id), note_id):
            raise Problem(404)
        return Response(status_code=204)

    @router.post("/import/propose", response_model=ImportProposalResponse)
    async def propose(request: Request, space_id: UUID, target: str) -> ImportProposalResponse:
        current = await access(request, space_id)
        kind = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        if kind not in _TEXT:
            raise Problem(415, "Paste the text, or choose a text or Markdown file.")
        try:
            text = (await request.body()).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise Problem(400, "This file is not text that can be read.") from None
        if units(text) > max_import:
            raise import_too_long(max_import)
        proposed = await imports.propose(current, _target(target), text)
        if proposed is None:
            raise Problem(404)
        return proposed

    @router.post("/import/save", response_model=SaveImportResponse)
    async def save(request: Request, space_id: UUID, body: SaveImportRequest) -> SaveImportResponse:
        result = await imports.save(
            await access(request, space_id), _target(body.target), body.texts
        )
        if result is None:
            raise Problem(404)
        saved, refused = result
        return SaveImportResponse(saved=saved, refused=refused)

    return router


def _target(target: str) -> UUID | None:
    """The bot whose notes these are, or none for the notes every bot is given."""
    if target == "shared":
        return None
    try:
        return UUID(target)
    except ValueError:
        raise Problem(400, "Choose every bot, or one bot, to keep these notes.") from None
