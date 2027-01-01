"""One person's private card. A call ID locates the request but grants no authority."""

import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Request

from drover.data import TenantContext, TenantScope
from drover.http import Problem
from drover.private_input.scope import Card, Receipt, Scope, Submission
from drover.private_input.service import PrivateInputs, binding, locked, state, transition
from drover.redaction import redact
from drover.throttle import FixedWindows

_TTLS = (1, 5, 15)


def _validate(body: Submission, scope: Scope) -> str | None:
    if (
        body.confirmation != scope.confirmation
        or body.ttlMinutes not in _TTLS
        or body.shareAnswer != scope.prompt.answer
        or (body.answer is not None) != scope.prompt.answer
        or (body.githubToken is not None) != bool(scope.prompt.repository)
    ):
        raise Problem(400)
    token = body.githubToken.get_secret_value() if body.githubToken else None
    if scope.prompt.repository and (not token or not re.fullmatch(r"[A-Za-z0-9_-]{8,1024}", token)):
        raise Problem(400)
    if body.answer is not None and (
        not body.answer.strip()
        or len(body.answer) > 1000
        or "\x00" in body.answer
        or redact(body.answer, [token]) != body.answer
    ):
        raise Problem(400)
    return token


def input_routes(inputs: PrivateInputs) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/threads/{thread_id:uuid}/private-inputs")
    writes = FixedWindows(30)
    reads = FixedWindows(120)

    @router.get("")
    async def pending(request: Request, space_id: UUID, thread_id: UUID) -> list[UUID]:
        identity, _ = await inputs.auth.require_member(request, space_id)
        user = identity.user_id
        if not reads.permit(user):
            raise Problem(429)
        async with TenantScope(inputs.pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            rows = await work.connection.fetch(
                """SELECT c.id FROM tool_calls c JOIN runs r ON r.id=c.run_id
                   JOIN threads t ON t.id=r.thread_id
                   WHERE c.thread_id=$1 AND r.thread_id=$1 AND t.owner_user_id=$2
                     AND t.audience_user_id=$2 AND c.audience_user_id=$2 AND c.decided_by_user_id=$2
                     AND r.principal_user_id=$2 AND r.status='waiting' AND r.cancel_requested_at IS NULL
                     AND r.id=r.root_run_id AND c.status='claimed'
                     AND c.tool_name='conversation_request_input' AND t.archived_at IS NULL
                     AND (c.result->>'expiresAt')::timestamptz>clock_timestamp()
                   ORDER BY c.id LIMIT 8""",
                thread_id,
                user,
            )
            return [row["id"] for row in rows]

    @router.get("/{request_id:uuid}")
    async def get(request: Request, space_id: UUID, thread_id: UUID, request_id: UUID) -> Card:
        identity, _ = await inputs.auth.require_member(request, space_id)
        user = identity.user_id
        if not reads.permit(user):
            raise Problem(429)
        async with TenantScope(inputs.pool.raw_pool, TenantContext(space_id, user)).begin() as work:
            run, call = await locked(work, space_id, user, thread_id, request_id)
            status, expiry = state(call)
            scope = binding(run, call, inputs.policy)
            if expiry:
                scope = await inputs.verify(work, run, call)
                if datetime.now(UTC) >= expiry:
                    status = "expired"
            return Card(
                requestId=request_id,
                runId=scope.run,
                botId=scope.bot,
                reason=scope.prompt.reason,
                operation=scope.prompt.operation,
                destination=scope.prompt.destination,
                confirmation=scope.confirmation,
                fields=scope.prompt.fields() if status == "pending" else [],
                ttlMinutes=list(_TTLS),
                status=status,
                expiresAt=expiry,
            )

    async def respond(
        request: Request,
        space: UUID,
        thread: UUID,
        call_id: UUID,
        action: str,
        body: Submission | None = None,
    ) -> Receipt:
        identity, _ = await inputs.auth.require_member(request, space)
        user = identity.user_id
        if not writes.permit(user):
            raise Problem(429)
        async with TenantScope(inputs.pool.raw_pool, TenantContext(space, user)).begin() as work:
            run, call = await locked(work, space, user, thread, call_id)
            status, deadline = state(call)
            if (
                not deadline
                or datetime.now(UTC) >= deadline
                or status != ("submitted" if action == "revoked" else "pending")
            ):
                raise Problem(409)
            scope = await inputs.verify(work, run, call)
            if datetime.now(UTC) >= deadline:
                raise Problem(409)
            if body is None:
                await transition(work, run, call_id, action)
                await work.commit()
                inputs.broker.drop(scope)
                return Receipt(status=action, expiresAt=None)
            token = _validate(body, scope)
            expiry = datetime.now(UTC) + timedelta(minutes=body.ttlMinutes)
            if token and not inputs.broker.put(scope, expiry, token):
                raise Problem(503)
            body.githubToken = None
            del token
            try:
                await transition(work, run, call_id, "submitted", expiry)
                await work.commit()
            except BaseException:
                inputs.broker.drop(scope)
                raise
            inputs.dispatch(scope, identity, expiry, body.answer)
            return Receipt(status="submitted", expiresAt=expiry)

    @router.post("/{request_id:uuid}/submit")
    async def submit(
        request: Request,
        space_id: UUID,
        thread_id: UUID,
        request_id: UUID,
        body: Submission,
    ) -> Receipt:
        return await respond(request, space_id, thread_id, request_id, "submitted", body)

    @router.post("/{request_id:uuid}/decline")
    async def decline(
        request: Request, space_id: UUID, thread_id: UUID, request_id: UUID
    ) -> Receipt:
        return await respond(request, space_id, thread_id, request_id, "declined")

    @router.post("/{request_id:uuid}/revoke")
    async def revoke(
        request: Request, space_id: UUID, thread_id: UUID, request_id: UUID
    ) -> Receipt:
        return await respond(request, space_id, thread_id, request_id, "revoked")

    return router
