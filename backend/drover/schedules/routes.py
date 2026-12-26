from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Request, Response

from drover.accounts.routes import Authentication
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.policy import DEFAULT, Policy
from drover.schedules import activity
from drover.schedules.contracts import (
    BotInitiativeResponse,
    BotScheduleBody,
    BotScheduleResponse,
    LeadActivity,
    PauseInitiativeRequest,
    PersonInitiativeResponse,
    RoutineCallAuth,
    RoutineCallPreset,
    RoutineDeliveryPage,
    RoutineOptionsResponse,
    ScheduleAcceptingCallsBody,
    ScheduleCheckBody,
    ScheduleCheckResponse,
    SchedulePage,
    ScheduleRunOnceResponse,
    SetInitiativeLeadRequest,
    SpaceRoutineCallLimitBody,
    UpdateInitiativeRequest,
    WatchSourceRequest,
)
from drover.schedules.service import Access, Initiative, ScheduleProblem, Schedules
from drover.vault import Vault


def schedule_routes(
    auth: Authentication,
    pool: DatabasePool,
    policy: Policy = DEFAULT,
    *,
    vault: Vault | None = None,
) -> APIRouter:
    router = APIRouter()
    schedules = Schedules(pool, policy, vault)
    initiative = Initiative(pool, policy)

    def shown_limit(name: str) -> int | None:
        value = policy.limit(name)
        return None if value == 2_147_483_647 else value

    async def access(
        request: Request, space_id: UUID, *, admin: bool = False, hidden: bool = False
    ) -> Access:
        identity, role = await auth.require_member(request, space_id)
        if admin and role not in {"admin", "owner"}:
            raise Problem(404 if hidden else 403)
        return Access(space_id, identity.user_id, role)

    def hide_call_setup(schedule: BotScheduleResponse, role: str) -> BotScheduleResponse:
        if role in {"admin", "owner"}:
            return schedule
        return schedule.model_copy(
            update={
                "callPath": None,
                "callAuth": None,
                "eventFilter": None,
                "callsDay": None,
                "callsToday": 0,
                "callsRefusedToday": 0,
                "callsStartedToday": 0,
                "callsFilteredToday": 0,
                "callsRepeatedToday": 0,
                "lastRefusal": None,
                "maxCallsPerDay": None,
                "callsADayCap": None,
                "acceptingCalls": False,
            }
        )

    def translate(error: ScheduleProblem) -> Problem:
        return Problem(error.status, error.title)

    @router.get(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/schedules",
        response_model=list[BotScheduleResponse],
    )
    async def list_bot(request: Request, space_id: UUID, bot_id: UUID) -> list[BotScheduleResponse]:
        current = await access(request, space_id, admin=True, hidden=True)
        found = await schedules.list_bot(current, bot_id)
        if found is None:
            raise Problem(404)
        return found

    @router.post(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/schedules",
        response_model=BotScheduleResponse,
        status_code=201,
    )
    async def create(
        request: Request, response: Response, space_id: UUID, bot_id: UUID, body: BotScheduleBody
    ) -> BotScheduleResponse:
        try:
            created = await schedules.create(
                await access(request, space_id, admin=True, hidden=True), bot_id, body
            )
        except ScheduleProblem as error:
            raise translate(error) from error
        if created is None:
            raise Problem(404)
        response.headers["Location"] = (
            f"/api/spaces/{space_id}/bots/{bot_id}/schedules/{created.id}"
        )
        response.headers["Cache-Control"] = "no-store"
        return created

    @router.post(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/schedules/check",
        response_model=ScheduleCheckResponse,
    )
    async def check(
        request: Request, space_id: UUID, bot_id: UUID, body: ScheduleCheckBody
    ) -> ScheduleCheckResponse:
        current = await access(request, space_id, admin=True)
        return await schedules.check(current, bot_id, body)

    @router.get(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/schedules/options",
        response_model=RoutineOptionsResponse,
    )
    async def options(request: Request, space_id: UUID, bot_id: UUID) -> RoutineOptionsResponse:
        del bot_id
        await access(request, space_id, admin=True, hidden=True)
        return RoutineOptionsResponse(
            allowCalls=policy.enabled("AllowCallRoutines"),
            maxCallBodyBytes=shown_limit("MaxCallBodyBytes"),
            maxCallsPerHour=shown_limit("MaxCallsPerRoutinePerHour"),
            callsADayCap=shown_limit("MaxCallDeliveriesPerRoutinePerDay"),
        )

    @router.get(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/schedules/call-presets",
        response_model=list[RoutineCallPreset],
    )
    async def presets(request: Request, space_id: UUID, bot_id: UUID) -> list[RoutineCallPreset]:
        current = await access(request, space_id, admin=True, hidden=True)
        if await schedules.list_bot(current, bot_id) is None:
            raise Problem(404)
        return [
            RoutineCallPreset(
                id="standard_webhooks",
                name="Standard Webhooks",
                auth=RoutineCallAuth(
                    preset="standard_webhooks",
                    scheme="hmac_sha256",
                    signatureHeader="webhook-signature",
                    prefix="v1,",
                    encoding="base64",
                    signedContent="id.timestamp.body",
                    timestampHeader="webhook-timestamp",
                    toleranceSeconds=300,
                    deliveryIdHeader="webhook-id",
                    keyEncoding="whsec_base64",
                ),
            ),
            RoutineCallPreset(
                id="custom",
                name="Custom",
                auth=RoutineCallAuth(
                    preset="custom",
                    scheme="hmac_sha256",
                    encoding="hex",
                    signedContent="body",
                    keyEncoding="utf8",
                ),
            ),
        ]

    @router.put(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/schedules/{schedule_id:uuid}",
        response_model=BotScheduleResponse,
    )
    async def update(
        request: Request, space_id: UUID, bot_id: UUID, schedule_id: UUID, body: BotScheduleBody
    ) -> BotScheduleResponse:
        try:
            changed = await schedules.update(
                await access(request, space_id, admin=True, hidden=True),
                bot_id,
                schedule_id,
                body,
            )
        except ScheduleProblem as error:
            raise translate(error) from error
        if changed is None:
            raise Problem(404)
        return changed

    @router.delete(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/schedules/{schedule_id:uuid}",
        status_code=204,
    )
    async def remove(request: Request, space_id: UUID, bot_id: UUID, schedule_id: UUID) -> Response:
        if not await schedules.delete(
            await access(request, space_id, admin=True), bot_id, schedule_id
        ):
            raise Problem(404)
        return Response(status_code=204)

    @router.post(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/schedules/{schedule_id:uuid}/run-once",
        response_model=ScheduleRunOnceResponse,
        status_code=202,
    )
    async def run_once(
        request: Request,
        response: Response,
        space_id: UUID,
        bot_id: UUID,
        schedule_id: UUID,
    ) -> ScheduleRunOnceResponse:
        try:
            found = await schedules.run_once(
                await access(request, space_id, admin=True), bot_id, schedule_id
            )
        except ScheduleProblem as error:
            raise translate(error) from error
        if found is None:
            raise Problem(404)
        if found[1] is not None:
            response.headers["Location"] = f"/api/spaces/{space_id}/runs/{found[1]}"
        return ScheduleRunOnceResponse(threadId=found[0], runId=found[1])

    @router.put(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/schedules/{schedule_id:uuid}/accepting-calls",
        response_model=BotScheduleResponse,
    )
    async def accepting(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        schedule_id: UUID,
        body: ScheduleAcceptingCallsBody,
    ) -> BotScheduleResponse:
        found = await schedules.accepting(
            await access(request, space_id, admin=True, hidden=True),
            bot_id,
            schedule_id,
            body.acceptingCalls,
        )
        if found is None:
            raise Problem(404)
        return found

    @router.post(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/schedules/{schedule_id:uuid}/call-secret",
        response_model=BotScheduleResponse,
    )
    async def replace_secret(
        request: Request, response: Response, space_id: UUID, bot_id: UUID, schedule_id: UUID
    ) -> BotScheduleResponse:
        try:
            found = await schedules.replace_secret(
                await access(request, space_id, admin=True, hidden=True), bot_id, schedule_id
            )
        except ScheduleProblem as error:
            raise translate(error) from error
        if found is None:
            raise Problem(404)
        response.headers["Cache-Control"] = "no-store"
        return found

    @router.get(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/schedules/{schedule_id:uuid}/deliveries",
        response_model=RoutineDeliveryPage,
    )
    async def deliveries(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        schedule_id: UUID,
        before: datetime | None = None,
        beforeId: UUID | None = None,
    ) -> RoutineDeliveryPage:
        try:
            found = await schedules.deliveries(
                await access(request, space_id, admin=True, hidden=True),
                bot_id,
                schedule_id,
                before,
                beforeId,
            )
        except ScheduleProblem as error:
            raise translate(error) from error
        if found is None:
            raise Problem(404)
        return found

    @router.get("/api/spaces/{space_id:uuid}/schedules", response_model=list[BotScheduleResponse])
    async def list_space(request: Request, space_id: UUID) -> list[BotScheduleResponse]:
        return await schedules.list_space(await access(request, space_id, admin=True))

    @router.get("/api/spaces/{space_id:uuid}/schedules/page", response_model=SchedulePage)
    async def page(request: Request, space_id: UUID, after: UUID | None = None) -> SchedulePage:
        return await schedules.list_page(await access(request, space_id, admin=True), after)

    @router.put("/api/spaces/{space_id:uuid}/schedules/call-limit", status_code=204)
    async def call_limit(
        request: Request, space_id: UUID, body: SpaceRoutineCallLimitBody
    ) -> Response:
        try:
            found = await schedules.set_space_call_limit(
                await access(request, space_id, admin=True, hidden=True), body.maxCallsPerDay
            )
        except ScheduleProblem as error:
            raise translate(error) from error
        if not found:
            raise Problem(404)
        return Response(status_code=204)

    @router.get(
        "/api/spaces/{space_id:uuid}/schedules/mine", response_model=list[BotScheduleResponse]
    )
    async def mine(request: Request, space_id: UUID) -> list[BotScheduleResponse]:
        current = await access(request, space_id)
        return [
            hide_call_setup(schedule, current.role)
            for schedule in await schedules.list_space(current, mine=True)
        ]

    @router.post(
        "/api/spaces/{space_id:uuid}/schedules/mine/{schedule_id:uuid}/turn-off",
        response_model=BotScheduleResponse,
    )
    async def turn_off(request: Request, space_id: UUID, schedule_id: UUID) -> BotScheduleResponse:
        current = await access(request, space_id)
        found = await schedules.turn_off(current, schedule_id)
        if found is None:
            raise Problem(404)
        return hide_call_setup(found, current.role)

    @router.post("/api/calls/{routine_key}", status_code=202)
    async def call(request: Request, routine_key: str) -> Response:
        if not policy.enabled("AllowCallRoutines"):
            return Response(status_code=404, headers={"Cache-Control": "no-store"})
        header_values: dict[str, list[str]] = {}
        for name, value in request.scope["headers"]:
            header_values.setdefault(name.decode("latin-1").lower(), []).append(
                value.decode("latin-1")
            )
        secrets = [value for value in header_values.get("x-drover-secret", [])]
        supplied = secrets[0] if len(secrets) == 1 else None
        found = await schedules.receive_call(
            routine_key,
            supplied,
            await request.body(),
            {name: values[0] for name, values in header_values.items() if len(values) == 1},
        )
        if not found:
            return Response(status_code=404, headers={"Cache-Control": "no-store"})
        return Response(status_code=202, headers={"Cache-Control": "no-store"})

    @router.get(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/initiative",
        response_model=BotInitiativeResponse,
    )
    async def get_initiative(
        request: Request, space_id: UUID, bot_id: UUID, zone: str = "UTC"
    ) -> BotInitiativeResponse:
        found = await initiative.get(await access(request, space_id), bot_id, zone)
        if found is None:
            raise Problem(404)
        return found

    @router.put(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/initiative",
        response_model=BotInitiativeResponse,
    )
    async def set_initiative(
        request: Request, space_id: UUID, bot_id: UUID, body: UpdateInitiativeRequest
    ) -> BotInitiativeResponse:
        try:
            found = await initiative.set(await access(request, space_id), bot_id, body)
        except ScheduleProblem as error:
            raise translate(error) from error
        if found is None:
            raise Problem(404)
        return found

    @router.put(
        "/api/spaces/{space_id:uuid}/bots/{bot_id:uuid}/initiative/pause",
        response_model=BotInitiativeResponse,
    )
    async def pause_initiative(
        request: Request, space_id: UUID, bot_id: UUID, body: PauseInitiativeRequest
    ) -> BotInitiativeResponse:
        try:
            found = await initiative.pause(
                await access(request, space_id), bot_id, body.paused, body.timeZone
            )
        except ScheduleProblem as error:
            raise translate(error) from error
        if found is None:
            raise Problem(404)
        return found

    @router.get(
        "/api/spaces/{space_id:uuid}/me/initiative", response_model=PersonInitiativeResponse
    )
    async def get_person_initiative(
        request: Request, space_id: UUID, zone: str = "UTC"
    ) -> PersonInitiativeResponse:
        return await initiative.get_person(await access(request, space_id), zone)

    @router.put(
        "/api/spaces/{space_id:uuid}/me/initiative", response_model=PersonInitiativeResponse
    )
    async def set_person_initiative(
        request: Request, space_id: UUID, body: UpdateInitiativeRequest
    ) -> PersonInitiativeResponse:
        try:
            return await initiative.set_person(await access(request, space_id), body)
        except ScheduleProblem as error:
            raise translate(error) from error

    @router.put(
        "/api/spaces/{space_id:uuid}/me/initiative/pause", response_model=PersonInitiativeResponse
    )
    async def pause_person_initiative(
        request: Request, space_id: UUID, body: PauseInitiativeRequest
    ) -> PersonInitiativeResponse:
        try:
            return await initiative.pause_person(
                await access(request, space_id), body.paused, body.timeZone
            )
        except ScheduleProblem as error:
            raise translate(error) from error

    @router.put(
        "/api/spaces/{space_id:uuid}/me/initiative/lead", response_model=PersonInitiativeResponse
    )
    async def set_initiative_lead(
        request: Request, space_id: UUID, body: SetInitiativeLeadRequest
    ) -> PersonInitiativeResponse:
        try:
            found = await initiative.lead(await access(request, space_id), body)
        except ScheduleProblem as error:
            raise translate(error) from error
        if found is None:
            raise Problem(404)
        return found

    @router.put(
        "/api/spaces/{space_id:uuid}/me/initiative/watched/{kind}",
        response_model=PersonInitiativeResponse,
    )
    async def watch_source(
        request: Request, space_id: UUID, kind: str, body: WatchSourceRequest
    ) -> PersonInitiativeResponse:
        found = await initiative.watch(await access(request, space_id), kind, body)
        if found is None:
            raise Problem(404)
        return found

    @router.get("/api/spaces/{space_id:uuid}/me/initiative/activity")
    async def lead_activity(
        request: Request, space_id: UUID, view: str = "activity", messageId: UUID | None = None
    ) -> LeadActivity:
        who = await access(request, space_id)
        if view not in {"open", "activity", "quiet"} or messageId and view != "activity":
            raise Problem(400, "Choose open items, activity or quiet decisions.")
        async with TenantScope(pool.raw_pool, TenantContext(space_id, who.user_id)).begin() as work:
            return await activity.read(
                work.connection,
                who.user_id,
                view,
                messageId,
                policy.enabled("AllowToolConnections"),
            )

    return router
