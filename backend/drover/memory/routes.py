from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID

from fastapi import APIRouter, Request, Response

from drover.accounts.credentials import Tickets
from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.memory.contracts import (
    AddPlanEntryRequest,
    BotMemoryResponse,
    ChangePlanEntryRequest,
    ForgetNoteRequest,
    KeepPrivateRequest,
    MemoryNoteResponse,
    PlanEntryBody,
    RemovedNoteResponse,
    RestoreNoteRequest,
    WriteNoteRequest,
)
from drover.memory.service import (
    Access,
    MemoryPlans,
    MemoryProblem,
    PlanList,
    removed_from_json,
    removed_to_json,
)
from drover.policy import DEFAULT, Policy

_UNDO_LIFETIME = timedelta(minutes=10)
_LISTS = frozenset({"goals", "upcoming", "loops", "ideas"})


def memory_routes(
    auth: Authentication,
    pool: DatabasePool,
    tickets: Tickets,
    policy: Policy = DEFAULT,
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")
    service = MemoryPlans(
        pool,
        policy.limit("MaxMemoryNoteCharacters"),
        policy.limit("MaxMemoryCharactersPerPerson"),
    )

    async def access(request: Request, space_id: UUID) -> Access:
        identity, _ = await auth.require_member(request, space_id)
        return Access(space_id, identity.user_id)

    def problem(error: MemoryProblem) -> Problem:
        return Problem(error.status, error.title)

    def plan_list(value: str) -> PlanList:
        lowered = value.lower()
        if lowered not in _LISTS:
            raise Problem(400, "Choose goals, upcoming, loops, or ideas.")
        return cast(PlanList, lowered)

    @router.get("/bots/{bot_id:uuid}/memory", response_model=BotMemoryResponse)
    async def list_memory(request: Request, space_id: UUID, bot_id: UUID) -> BotMemoryResponse:
        found = await service.list_memory(await access(request, space_id), bot_id)
        if found is None:
            raise Problem(404)
        return found

    @router.put("/bots/{bot_id:uuid}/memory/private", status_code=204)
    async def keep_private(
        request: Request, space_id: UUID, bot_id: UUID, body: KeepPrivateRequest
    ) -> Response:
        try:
            changed = await service.keep_private(
                await access(request, space_id), bot_id, body.private, body.removeShared
            )
        except MemoryProblem as error:
            raise problem(error) from error
        if changed is None:
            raise Problem(404)
        return Response(status_code=204)

    @router.post(
        "/bots/{bot_id:uuid}/memory/notes", response_model=MemoryNoteResponse, status_code=201
    )
    async def add_note(
        request: Request,
        response: Response,
        space_id: UUID,
        bot_id: UUID,
        body: WriteNoteRequest,
    ) -> MemoryNoteResponse:
        try:
            created = await service.add_note(
                await access(request, space_id), bot_id, body.text or ""
            )
        except MemoryProblem as error:
            raise problem(error) from error
        if created is None:
            raise Problem(404)
        response.headers["Location"] = (
            f"/api/spaces/{space_id}/bots/{bot_id}/memory/notes/{created.id}"
        )
        return created

    @router.put(
        "/bots/{bot_id:uuid}/memory/notes/{note_id:uuid}", response_model=MemoryNoteResponse
    )
    async def change_note(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        note_id: UUID,
        body: WriteNoteRequest,
    ) -> MemoryNoteResponse:
        try:
            changed = await service.change_note(
                await access(request, space_id), bot_id, note_id, body.text or ""
            )
        except MemoryProblem as error:
            raise problem(error) from error
        if changed is None:
            raise Problem(404)
        return changed

    async def remove(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        note_id: UUID,
        expected: Callable[[], str | None],
    ) -> RemovedNoteResponse:
        # The caller is checked before anything they sent is read.
        current_access = await access(request, space_id)
        try:
            removed = await service.remove_note(current_access, bot_id, note_id, expected())
        except MemoryProblem as error:
            raise problem(error) from error
        if removed is None:
            raise Problem(404)
        until = datetime.now(UTC) + _UNDO_LIFETIME
        return RemovedNoteResponse(
            id=removed.id,
            undo=tickets.protect(
                "memory.undo",
                (str(current_access.space_id), str(current_access.user_id)),
                removed_to_json(removed),
            ),
            undoUntil=until,
        )

    @router.delete(
        "/bots/{bot_id:uuid}/memory/notes/{note_id:uuid}", response_model=RemovedNoteResponse
    )
    async def remove_note(
        request: Request, space_id: UUID, bot_id: UUID, note_id: UUID
    ) -> RemovedNoteResponse:
        return await remove(request, space_id, bot_id, note_id, lambda: None)

    @router.post(
        "/bots/{bot_id:uuid}/memory/notes/{note_id:uuid}/forget",
        response_model=RemovedNoteResponse,
    )
    async def forget_note(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        note_id: UUID,
        body: ForgetNoteRequest,
    ) -> RemovedNoteResponse:
        return await remove(request, space_id, bot_id, note_id, lambda: body.text or "")

    @router.post("/bots/{bot_id:uuid}/memory/notes/restore", response_model=MemoryNoteResponse)
    async def restore_note(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        body: RestoreNoteRequest,
    ) -> MemoryNoteResponse:
        current_access = await access(request, space_id)
        payload = tickets.unprotect(
            "memory.undo",
            (str(current_access.space_id), str(current_access.user_id)),
            body.undo,
            ttl=600,
        )
        if payload is None:
            raise Problem(
                400,
                "This note can no longer be put back. Undo lasts ten minutes; write the note "
                "again to keep it.",
            )
        try:
            removed = removed_from_json(payload)
        except (KeyError, TypeError, ValueError):
            raise Problem(
                400,
                "This note can no longer be put back. Undo lasts ten minutes; write the note "
                "again to keep it.",
            ) from None
        if (
            removed.space_id != current_access.space_id
            or removed.audience_user_id != current_access.user_id
            or removed.bot_id != bot_id
        ):
            raise Problem(
                400,
                "This note can no longer be put back. Undo lasts ten minutes; write the note "
                "again to keep it.",
            )
        try:
            restored = await service.restore_note(current_access, bot_id, removed)
        except MemoryProblem as error:
            raise problem(error) from error
        if restored is None:
            raise Problem(404)
        return restored

    # The plan is the person's own. A bot's address reaches the same one, for installed apps.
    async def plan_of(request: Request, space_id: UUID, bot_id: UUID | None) -> list[PlanEntryBody]:
        found = await service.list_plan(await access(request, space_id), bot_id)
        if found is None:
            raise Problem(404)
        return found

    async def added(
        request: Request,
        response: Response,
        space_id: UUID,
        bot_id: UUID | None,
        body: AddPlanEntryRequest,
    ) -> PlanEntryBody:
        try:
            created = await service.add_plan(
                await access(request, space_id), bot_id, plan_list(body.list), body.text, body.due
            )
        except MemoryProblem as error:
            raise problem(error) from error
        if created is None:
            raise Problem(404)
        response.headers["Location"] = f"{request.url.path}/{created.id}"
        return created

    async def changed_entry(
        request: Request,
        space_id: UUID,
        bot_id: UUID | None,
        entry_id: UUID,
        body: ChangePlanEntryRequest,
    ) -> PlanEntryBody:
        try:
            changed = await service.change_plan(
                await access(request, space_id),
                bot_id,
                entry_id,
                plan_list(body.list),
                body.text,
                body.due,
                body.clearDue,
            )
        except MemoryProblem as error:
            raise problem(error) from error
        if changed is None:
            raise Problem(404)
        return changed

    async def removed_entry(
        request: Request, space_id: UUID, bot_id: UUID | None, entry_id: UUID
    ) -> Response:
        if await service.remove_plan(await access(request, space_id), bot_id, entry_id) is None:
            raise Problem(404)
        return Response(status_code=204)

    @router.get("/me/plan", response_model=list[PlanEntryBody])
    async def list_person_plan(request: Request, space_id: UUID) -> list[PlanEntryBody]:
        return await plan_of(request, space_id, None)

    @router.get("/bots/{bot_id:uuid}/plan", response_model=list[PlanEntryBody])
    async def list_plan(request: Request, space_id: UUID, bot_id: UUID) -> list[PlanEntryBody]:
        return await plan_of(request, space_id, bot_id)

    @router.post("/me/plan", response_model=PlanEntryBody, status_code=201)
    async def add_person_plan(
        request: Request, response: Response, space_id: UUID, body: AddPlanEntryRequest
    ) -> PlanEntryBody:
        return await added(request, response, space_id, None, body)

    @router.post("/bots/{bot_id:uuid}/plan", response_model=PlanEntryBody, status_code=201)
    async def add_plan(
        request: Request,
        response: Response,
        space_id: UUID,
        bot_id: UUID,
        body: AddPlanEntryRequest,
    ) -> PlanEntryBody:
        return await added(request, response, space_id, bot_id, body)

    @router.put("/me/plan/{entry_id:uuid}", response_model=PlanEntryBody)
    async def change_person_plan(
        request: Request, space_id: UUID, entry_id: UUID, body: ChangePlanEntryRequest
    ) -> PlanEntryBody:
        return await changed_entry(request, space_id, None, entry_id, body)

    @router.put("/bots/{bot_id:uuid}/plan/{entry_id:uuid}", response_model=PlanEntryBody)
    async def change_plan(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        entry_id: UUID,
        body: ChangePlanEntryRequest,
    ) -> PlanEntryBody:
        return await changed_entry(request, space_id, bot_id, entry_id, body)

    @router.post("/me/plan/{entry_id:uuid}/done", status_code=204)
    async def finish_person_plan_entry(
        request: Request, space_id: UUID, entry_id: UUID
    ) -> Response:
        if not await service.remove_plan(
            await access(request, space_id), None, entry_id, closed="done"
        ):
            raise Problem(404)
        return Response(status_code=204)

    @router.delete("/me/plan/{entry_id:uuid}", status_code=204)
    async def remove_person_plan(request: Request, space_id: UUID, entry_id: UUID) -> Response:
        return await removed_entry(request, space_id, None, entry_id)

    @router.delete("/bots/{bot_id:uuid}/plan/{entry_id:uuid}", status_code=204)
    async def remove_plan(
        request: Request, space_id: UUID, bot_id: UUID, entry_id: UUID
    ) -> Response:
        return await removed_entry(request, space_id, bot_id, entry_id)

    return router
