"""Subscription lifecycle, notification preferences and authenticated wake text."""

from collections import OrderedDict
from time import monotonic
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, StrictBool

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.http import Problem
from drover.policy import Policy
from drover.push.channel import Channel
from drover.push.service import Devices
from drover.spaces import require_space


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


def push_routes(
    auth: Authentication, pool: DatabasePool, policy: Policy, channel: Channel | None
) -> APIRouter:
    router = APIRouter(prefix="/api")
    windows: OrderedDict[UUID, tuple[float, int]] = OrderedDict()

    async def devices(request: Request, space: UUID | None = None) -> Devices:
        identity = await auth.require(request)
        if space:
            await require_space(pool, identity, space)
        return Devices(pool, identity.user_id)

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
        d = body.device
        await (await devices(request)).set_device(
            d.endpoint, d.publicKey, d.authSecret, body.previousEndpoint
        )

    @router.post("/push/device/off", status_code=204)
    async def remove(request: Request, body: Query) -> None:
        await (await devices(request)).remove(body.endpoint)

    @router.post("/push/device/state")
    async def state(request: Request, body: Query) -> dict[str, object]:
        current = await devices(request)
        return {"on": await current.find(body.endpoint) is not None, "accountId": current.user}

    @router.post("/push/device/test", status_code=204)
    async def test(request: Request, body: Query) -> None:
        current = await devices(request)
        now = monotonic()
        while windows and next(iter(windows.values()))[0] <= now:
            windows.popitem(last=False)
        expires, count = windows.get(current.user, (now + 60, 0))
        if count >= int(policy.values["MaxPushTestsPerMinute"]) or (
            not count and len(windows) >= 65536
        ):
            raise Problem(429)
        windows[current.user] = (expires, count + 1)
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
