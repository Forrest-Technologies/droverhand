"""Subscription lifecycle, notification preferences and authenticated wake text."""

from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, StrictBool
from starlette.responses import JSONResponse

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import BAD_REQUEST_TYPE, Problem
from drover.policy import Policy
from drover.push.channel import Channel
from drover.push.expo_service import ExpoPushService
from drover.push.previews import digest, lookup
from drover.push.service import Devices
from drover.spaces import require_space
from drover.throttle import FixedWindows
from drover.vault import Vault


class Query(BaseModel):
    endpoint: str


class Device(Query):
    publicKey: str
    authSecret: str


class Move(BaseModel):
    previousEndpoint: str
    device: Device


class Setting(BaseModel):
    notifies: StrictBool


class PushPreview(BaseModel):
    kind: str
    botId: UUID
    botName: str
    threadId: UUID
    spaceId: UUID
    replyText: str | None
    conversationTitle: str | None
    approvalTool: str | None


class ExpoDevice(BaseModel):
    token: str
    installationId: UUID

    def __str__(self) -> str:
        return "ExpoDevice"

    def __repr__(self) -> str:
        return "ExpoDevice"


def push_routes(
    auth: Authentication,
    pool: DatabasePool,
    policy: Policy,
    channel: Channel | None,
    vault: Vault | None,
) -> APIRouter:
    router = APIRouter(prefix="/api")
    # The person is known by then, so the limit is theirs whatever address they come from.
    tests = FixedWindows(policy.limit("MaxPushTestsPerMinute"))

    async def devices(request: Request, space: UUID | None = None) -> Devices:
        identity = await auth.require(request)
        if space:
            await require_space(pool, identity, space)
        return Devices(pool, identity.user_id)

    expo = ExpoPushService(pool, policy)

    @router.put("/push/expo", status_code=204, response_model=None)
    async def turn_on_expo(request: Request, body: ExpoDevice) -> Response | None:
        identity = await auth.require(request)
        if not expo.is_allowed:
            raise Problem(404)
        key = request.headers.get("Push-Preview-Key")
        if not await expo.turn_on(
            identity.user_id,
            body.token,
            body.installationId,
            identity.session_id if key else None,
            digest(key, identity.stamp) if key else None,
        ):
            return JSONResponse(
                {
                    "type": BAD_REQUEST_TYPE,
                    "title": "One or more validation errors occurred.",
                    "status": 400,
                    "errors": {"Token": ["This is not an Expo push token the server can use."]},
                },
                status_code=400,
                media_type="application/problem+json",
            )
        return None

    @router.delete("/push/expo/{installation_id:uuid}", status_code=204)
    async def turn_off_expo(request: Request, installation_id: UUID) -> None:
        identity = await auth.require(request)
        if not expo.is_allowed:
            raise Problem(404)
        await expo.turn_off(identity.user_id, installation_id)

    @router.get("/push/key")
    async def key(request: Request) -> dict[str, str | None]:
        await auth.require(request)
        return {
            "publicKey": channel.public if channel else None,
            "problem": None
            if channel
            else "Notifications require a public HTTPS address and a signing key.",
        }

    @router.put("/push/device", status_code=204)
    async def register(request: Request, body: Device) -> None:
        await (await devices(request)).set_device(body.endpoint, body.publicKey, body.authSecret)

    @router.post("/push/device/move", status_code=204)
    async def move(request: Request, body: Move) -> None:
        current = await devices(request)
        d = body.device
        await current.set_device(d.endpoint, d.publicKey, d.authSecret, body.previousEndpoint)

    @router.post("/push/device/focus", status_code=204)
    async def focus(
        request: Request, body: Query, tab: UUID, active: bool, threadId: UUID | None = None
    ) -> None:
        await (await devices(request)).focus(body.endpoint, tab, active, threadId)

    @router.post("/push/device/off", status_code=204)
    async def remove(request: Request, body: Query) -> None:
        await (await devices(request)).remove(body.endpoint)

    @router.post("/push/device/state")
    async def state(request: Request, body: Query) -> dict[str, object]:
        current = await devices(request)
        return {"on": await current.find(body.endpoint) is not None, "accountId": current.user}

    @router.post("/push/device/test", status_code=204, response_model=None)
    async def test(request: Request, body: Query) -> Response | None:
        current = await devices(request)
        if not tests.permit(current.user):
            return Response(status_code=429)
        status = 503
        if channel:
            found = await current.find(body.endpoint)
            if not found:
                raise Problem(404)
            status = await current.send(channel, found, "device.test", UUID(int=0))
        if status == 410:
            raise Problem(
                410,
                "This device’s subscription expired. Turn notifications off and on to reconnect.",
            )
        if status != 204:
            raise Problem(503, "The notification distributor could not accept the test.")
        return None

    @router.get("/push/preview", response_model=PushPreview)
    async def preview(
        request: Request, response: Response, detailed: bool = False
    ) -> dict[str, object]:
        if not vault or not expo.is_allowed:
            raise Problem(404)
        response.headers["Cache-Control"] = "private, no-store"
        return await lookup(
            pool,
            vault,
            request.headers.get("Push-Reference", ""),
            request.headers.get("Push-Preview-Key", ""),
            detailed,
        )

    @router.get("/push/wake")
    async def wake(
        request: Request, kind: str, thread: UUID, user: UUID | None = None
    ) -> dict[str, object]:
        headers = request.headers.getlist("push-endpoint")
        return await (await devices(request)).wake(
            ",".join(headers) if headers else None, kind, thread, user
        )

    path = "/spaces/{space_id:uuid}/bots/{bot_id:uuid}/notify"

    @router.get(path)
    async def get_notify(request: Request, space_id: UUID, bot_id: UUID) -> dict[str, bool]:
        return await (await devices(request, space_id)).notify(space_id, bot_id, None)

    @router.put(path)
    async def put_notify(
        request: Request, space_id: UUID, bot_id: UUID, body: Setting
    ) -> dict[str, bool]:
        return await (await devices(request, space_id)).notify(space_id, bot_id, body.notifies)

    return router
