"""Whether a space can search by meaning, and what is missing when it cannot."""

from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.meaning.index import State, read_state
from drover.policy import DEFAULT, Policy


class MemorySearchResponse(BaseModel):
    state: State
    sentence: str
    waiting: int
    connectionId: UUID | None
    model: str | None


def meaning_routes(auth: Authentication, pool: DatabasePool, policy: Policy = DEFAULT) -> APIRouter:
    router = APIRouter()

    @router.get("/api/spaces/{space_id:uuid}/memory-search")
    async def memory_search(request: Request, space_id: UUID) -> MemorySearchResponse:
        identity, _ = await auth.require_member(request, space_id)
        scope = TenantScope(pool.raw_pool, TenantContext(space_id, identity.user_id))
        async with scope.begin() as work:
            index = await read_state(work, space_id, policy)
        return MemorySearchResponse(
            state=index.state,
            sentence=index.sentence,
            waiting=index.waiting,
            connectionId=index.connection,
            model=index.model,
        )

    return router
