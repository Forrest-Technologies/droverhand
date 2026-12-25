from __future__ import annotations

import json
from uuid import UUID

from fastapi import APIRouter, Request, Response

from drover.accounts.credentials import Tickets
from drover.accounts.routes import Authentication
from drover.connectors.auth import ConnectorAuthentication
from drover.connectors.broker import ConnectorBroker
from drover.connectors.contracts import (
    ConnectorBotsRequest,
    ConnectorJobFrameRequest,
    ConnectorJobHeartbeatRequest,
    ConnectorJobHeartbeatResponse,
    ConnectorJobOutputRequest,
    ConnectorJobResultRequest,
    ConnectorRefreshRequest,
    ConnectorStateRequest,
    FastComputerUseSetting,
    PairConnectorRequest,
    ToolHandbackRequest,
)
from drover.connectors.previews import ScreenPreviews
from drover.connectors.service import Connectors
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import DEFAULT, Policy
from drover.runs.contracts import RunSummary
from drover.runs.repository import PERSONAL_TOOLS, Runs
from drover.runs.screen import HANDOVERS, release_screen
from drover.runs.signals import notify_decision
from drover.sandboxes.broker import SandboxBroker
from drover.sandboxes.runtime import SandboxRefusal
from drover.spaces import lock_membership
from drover.throttle import Limit, RateLimits


def connector_routes(
    auth: Authentication,
    pool: DatabasePool,
    tickets: Tickets,
    policy: Policy = DEFAULT,
    *,
    previews: ScreenPreviews | None = None,
    broker: ConnectorBroker | None = None,
    screens: SandboxBroker | None = None,
    output_limit: Limit | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api")
    pictures = previews or ScreenPreviews()
    service = Connectors(pool, policy)
    connector_auth = ConnectorAuthentication(pool, tickets)
    jobs = broker or ConnectorBroker(pool, pictures, policy)
    output_windows = (output_limit or RateLimits().connector_output).windows()

    @router.get("/spaces/{space_id:uuid}/connectors")
    async def list_connectors(request: Request, space_id: UUID) -> list[object]:
        identity, _ = await auth.require_member(request, space_id)
        return list(await service.list_paired(space_id, identity.user_id))

    @router.post("/spaces/{space_id:uuid}/connectors/pairing", status_code=201)
    async def create_pairing(request: Request, response: Response, space_id: UUID) -> object:
        identity, _ = await auth.require_member(request, space_id)
        pairing = await service.create_pairing(space_id, identity.user_id)
        response.headers["location"] = f"/api/spaces/{space_id}/connectors/{pairing.connectorId}"
        return pairing

    @router.delete("/spaces/{space_id:uuid}/connectors/{connector_id:uuid}", status_code=204)
    async def remove_connector(request: Request, space_id: UUID, connector_id: UUID) -> None:
        identity, _ = await auth.require_member(request, space_id)
        if not await service.remove(space_id, identity.user_id, connector_id):
            raise Problem(404)

    @router.put("/spaces/{space_id:uuid}/connectors/{connector_id:uuid}/bots")
    async def set_connector_bots(
        request: Request,
        space_id: UUID,
        connector_id: UUID,
        body: ConnectorBotsRequest,
    ) -> object:
        identity, _ = await auth.require_member(request, space_id)
        return await service.set_bots(space_id, identity.user_id, connector_id, body)

    @router.get("/spaces/{space_id:uuid}/connectors/screens/{call_id:uuid}")
    async def screen_preview(
        request: Request, space_id: UUID, call_id: UUID, shown: bool = False
    ) -> Response:
        identity, _ = await auth.require_member(request, space_id)
        # A picture for the conversation can be withheld, for example for a password on the
        # screen. The bot's own picture never takes its place.
        content = pictures.read(space_id, identity.user_id, call_id, shown=shown)
        if content is None:
            raise Problem(404)
        media_type = "image/png" if content.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg"
        return Response(
            content,
            media_type=media_type,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @router.post("/connector/pair")
    async def pair_connector(body: PairConnectorRequest) -> dict[str, object]:
        paired = await service.pair(body)
        response = connector_auth.issue(paired.identity)
        response.update(
            {
                "connectorId": paired.identity.connector_id,
                "connectorName": paired.name,
                "accountName": paired.account_name,
                "spaceName": paired.space_name,
            }
        )
        return response

    @router.post("/connector/refresh")
    async def refresh_connector(body: ConnectorRefreshRequest) -> dict[str, object]:
        return await connector_auth.refresh(body)

    @router.put("/connector/state", status_code=204)
    async def update_state(request: Request, body: ConnectorStateRequest) -> None:
        identity = await connector_auth.require(request)
        await service.update_state(identity, body)

    @router.delete("/connector", status_code=204)
    async def remove_self(request: Request) -> None:
        identity = await connector_auth.require(request)
        if not await service.remove(
            identity.space_id,
            identity.user_id,
            identity.connector_id,
            stamp=identity.credential_stamp,
        ):
            raise Problem(401)

    @router.post("/connector/jobs/claim")
    async def claim_job(request: Request, response: Response) -> object | None:
        identity = await connector_auth.require(request)
        # Reading the body first leaves the disconnect as the next thing the server can say.
        await request.body()
        job = await jobs.claim(identity, disconnected=request.is_disconnected)
        if job is None:
            response.status_code = 204
        return job

    @router.post("/connector/jobs/{job_id:uuid}/heartbeat")
    async def heartbeat_job(
        request: Request, job_id: UUID, body: ConnectorJobHeartbeatRequest
    ) -> ConnectorJobHeartbeatResponse:
        identity = await connector_auth.require(request)
        return ConnectorJobHeartbeatResponse(
            cancel=await jobs.heartbeat(identity, job_id, body.claimId)
        )

    @router.post("/connector/jobs/{job_id:uuid}/output", status_code=204, response_model=None)
    async def output_job(
        request: Request, job_id: UUID, body: ConnectorJobOutputRequest
    ) -> Response | None:
        identity = await connector_auth.require(request)
        # Counted once the connector is known, so the limit is its own whatever address it uses.
        if not output_windows.permit(identity.connector_id):
            return Response(status_code=429)
        await jobs.output(identity, job_id, body)
        return None

    @router.post("/connector/jobs/{job_id:uuid}/result", status_code=204)
    async def result_job(request: Request, job_id: UUID, body: ConnectorJobResultRequest) -> None:
        identity = await connector_auth.require(request)
        await jobs.result(identity, job_id, body)

    @router.post("/connector/jobs/{job_id:uuid}/frame", status_code=204)
    async def frame_job(request: Request, job_id: UUID, body: ConnectorJobFrameRequest) -> None:
        identity = await connector_auth.require(request)
        jobs.frame(identity, job_id, body)

    @router.put("/spaces/{space_id:uuid}/decision-model/fast-computer-use")
    async def fast_computer_use(
        request: Request, space_id: UUID, body: FastComputerUseSetting
    ) -> FastComputerUseSetting:
        identity, role = await auth.require_member(request, space_id)
        if role not in {"admin", "owner"}:
            raise Problem(403)
        if body.enabled and not policy.enabled("AllowScreenPilot"):
            raise Problem(400, "Fast computer use is turned off on this server.")
        async with TenantScope(
            pool.raw_pool, TenantContext(space_id, identity.user_id)
        ).begin() as work:
            current = await work.connection.fetchval(
                "SELECT settings FROM spaces WHERE id=$1 FOR UPDATE", space_id
            )
            if current is None:
                raise Problem(404)
            before = json.loads(current).get("fast_computer_use", False)
            await work.connection.execute(
                "UPDATE spaces SET settings=settings||$2::jsonb WHERE id=$1",
                space_id,
                json.dumps({"fast_computer_use": body.enabled}),
            )
            if before != body.enabled:
                await work.connection.execute(
                    """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                       VALUES($1,$2,'user',$3,'space.fast_computer_use_changed','space',$2,$4::jsonb)""",
                    uuid7(),
                    space_id,
                    identity.user_id,
                    json.dumps({"before": before, "after": body.enabled}),
                )
            await work.commit()
        return body

    @router.post("/spaces/{space_id:uuid}/tool-calls/{call_id:uuid}/takeover")
    async def takeover(request: Request, space_id: UUID, call_id: UUID) -> RunSummary:
        return await handover(request, space_id, call_id, None)

    @router.post("/spaces/{space_id:uuid}/tool-calls/{call_id:uuid}/handback")
    async def handback(
        request: Request,
        space_id: UUID,
        call_id: UUID,
        body: ToolHandbackRequest,
    ) -> RunSummary:
        return await handover(request, space_id, call_id, body)

    async def handover(
        request: Request, space_id: UUID, call_id: UUID, body: ToolHandbackRequest | None
    ) -> RunSummary:
        identity = await auth.require(request)
        if not space_id.int:
            raise Problem(404)
        if screens and body is not None:
            try:
                async with screens.for_user(space_id, identity.user_id).handback(call_id):
                    return await settle(space_id, call_id, body, identity.user_id)
            except SandboxRefusal as error:
                raise Problem(error.status, str(error)) from error
        return await settle(space_id, call_id, body, identity.user_id)

    async def settle(
        space_id: UUID, call_id: UUID, body: ToolHandbackRequest | None, user_id: UUID
    ) -> RunSummary:
        async with TenantScope(pool.raw_pool, TenantContext(space_id, user_id)).begin() as work:
            role = await lock_membership(work, space_id, user_id)
            located = await work.connection.fetchrow(
                """SELECT c.run_id,r.root_run_id FROM tool_calls c JOIN runs r ON r.id=c.run_id
                     JOIN threads t ON t.id=c.thread_id WHERE c.id=$1""",
                call_id,
            )
            if located is None:
                raise Problem(404)
            root = await work.connection.fetchrow(
                "SELECT * FROM runs WHERE id=$1 FOR UPDATE", located["root_run_id"]
            )
            run = await work.connection.fetchrow(
                "SELECT * FROM runs WHERE id=$1 FOR UPDATE", located["run_id"]
            )
            call = await work.connection.fetchrow(
                "SELECT * FROM tool_calls WHERE id=$1 FOR UPDATE", call_id
            )
            if root is None or call is None or run is None:
                raise Problem(404)
            if role not in {"owner", "admin"} and (
                body is None or run["principal_user_id"] != user_id
            ):
                raise Problem(403)
            if run["principal_user_id"] != user_id and call["tool_name"] in PERSONAL_TOOLS:
                raise Problem(403)
            if call["tool_name"] not in HANDOVERS:
                raise Problem(409, "This call does not ask a person to take over the screen.")
            if (
                root["status"] != "waiting"
                or root["cancel_requested_at"] is not None
                or run["cancel_requested_at"] is not None
                or call["status"] != "pending_approval"
            ):
                raise Problem(409, "This call is no longer waiting for an answer.")
            if body is None:
                await work.connection.execute(
                    """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                       VALUES($1,$2,'user',$3,'sandbox.taken_over','bot',$4,'{}'::jsonb)""",
                    uuid7(),
                    space_id,
                    user_id,
                    run["bot_id"],
                )
            else:
                note = (body.note or "").strip()[:1000] or None
                result = (
                    None
                    if body.done
                    else {
                        "done": False,
                        "note": "The person could not do it.",
                        **({"said": note} if note else {}),
                    }
                )
                await work.connection.execute(
                    """UPDATE tool_calls SET status=$1,decided_by_user_id=$2,decided_at=now(),
                           result=$3::jsonb,is_error=false,finished_at=CASE WHEN $4 THEN NULL ELSE now() END
                         WHERE id=$5""",
                    "approved" if body.done else "denied",
                    user_id,
                    json.dumps(result) if result is not None else None,
                    body.done,
                    call_id,
                )
                await release_screen(work, run["id"], call_id)
                sequence = await work.connection.fetchval(
                    "UPDATE runs SET last_event_seq=last_event_seq+1 WHERE id=$1 RETURNING last_event_seq",
                    root["id"],
                )
                await work.connection.execute(
                    """INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
                       VALUES($1,$2,$3,$4,$5,$6,$7,$8::jsonb)""",
                    space_id,
                    root["id"],
                    sequence,
                    run["id"],
                    call["thread_id"],
                    call["audience_user_id"],
                    "tool.approved" if body.done else "tool.denied",
                    json.dumps({"toolCallId": str(call_id), "decidedByUserId": str(user_id)}),
                )
                await work.connection.execute(
                    """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
                       VALUES($1,$2,'user',$3,'sandbox.handed_back','bot',$4,
                              jsonb_build_object('outcome',$5::text))""",
                    uuid7(),
                    space_id,
                    user_id,
                    run["bot_id"],
                    "done" if body.done else "could_not",
                )
                await notify_decision(work, root)
            summary = await Runs.read(work, user_id, root["id"])
            await work.commit()
        if summary is None:
            raise Problem(404)
        return summary

    return router
