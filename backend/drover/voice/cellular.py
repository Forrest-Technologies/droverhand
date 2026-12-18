"""Short-lived paired-phone offer queue and authenticated cellular WebSocket bridge."""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect

from drover.connectors.auth import ConnectorAuthentication, ConnectorIdentity
from drover.http import Problem
from drover.policy import Policy
from drover.voice.contracts import CellularPoll
from drover.voice.protocols import (
    CellularOffer,
    CellularSession,
    PhoneCallDetails,
    PhoneCallRequest,
    PhoneCallTurn,
    PlacedPhoneCall,
)
from drover.voice.tools import PhoneToolContext, PhoneToolError

_E164 = re.compile(r"^\+[1-9][0-9]{7,14}$", re.ASCII)
_PREMIUM_US = ("+1900", "+1976")


@dataclass(frozen=True, slots=True)
class Handset:
    identity: ConnectorIdentity
    build: str
    session: UUID
    announce_as_ai: bool | None
    ask_before_continuing: bool | None


@dataclass(slots=True)
class CellularCallState:
    context: PhoneToolContext
    offer: CellularOffer
    created: datetime
    status: str = "queued"
    turns: list[PhoneCallTurn] = field(default_factory=list)
    guidance: str | None = None
    ended: datetime | None = None


class CellularQueue:
    def __init__(self, policy: Policy) -> None:
        self._policy = policy
        self._phones: dict[UUID, tuple[Handset, datetime]] = {}
        self._offers: dict[UUID, CellularOffer] = {}
        self._signals: dict[UUID, asyncio.Event] = {}
        self._calls: dict[UUID, CellularCallState] = {}
        self._lock = asyncio.Lock()

    async def poll(self, identity: ConnectorIdentity, body: CellularPoll) -> CellularOffer | None:
        if (
            not self._policy.enabled("AllowPhoneCalls")
            or not body.build.strip()
            or len(body.build) > 256
            or any(unicodedata.category(character) == "Cc" for character in body.build)
            or body.session.int == 0
        ):
            return None
        handset = Handset(
            identity,
            body.build.strip(),
            body.session,
            body.announceAsAi,
            body.askBeforeContinuing,
        )
        async with self._lock:
            self._prune()
            self._phones[identity.connector_id] = (handset, datetime.now(UTC))
            offer = self._for(handset)
            if offer is not None or not body.wait:
                return offer
            signal = asyncio.Event()
            previous = self._signals.get(identity.connector_id)
            if previous is not None:
                previous.set()
            self._signals[identity.connector_id] = signal
        try:
            async with asyncio.timeout(10):
                await signal.wait()
        except TimeoutError:
            pass
        finally:
            async with self._lock:
                if self._signals.get(identity.connector_id) is signal:
                    self._signals.pop(identity.connector_id, None)
        async with self._lock:
            self._prune()
            return self._for(handset)

    async def place(
        self,
        identity: ConnectorIdentity,
        request_id: UUID,
        connection_id: UUID,
        model: str,
        voice: str,
        destination: str,
        *,
        minutes: int = 10,
    ) -> CellularOffer:
        if not self._policy.enabled("AllowPhoneCalls"):
            raise Problem(409, "Cellular calling is unavailable.")
        _number(destination)
        if request_id.int == 0 or connection_id.int == 0:
            raise Problem(400, "The cellular offer identifiers are invalid.")
        model, voice = _word(model, 256, "model"), _word(voice, 128, "voice")
        maximum = min(
            10,
            _limit(self._policy.values["MaxCallMinutes"]),
            _limit(self._policy.values["MaxPhoneCallMinutes"]),
            minutes,
        )
        if maximum < 1:
            raise Problem(409, "Cellular calling is unavailable.")
        async with self._lock:
            self._prune()
            found = self._phones.get(identity.connector_id)
            if found is None or found[0].identity != identity:
                raise Problem(409, "The paired phone is offline.")
            handset = found[0]
            if identity.connector_id in self._offers:
                raise Problem(409, "The paired phone already has a call waiting.")
            offer = CellularOffer(
                request_id,
                identity.connector_id,
                identity.space_id,
                connection_id,
                model,
                voice,
                destination,
                handset.build,
                (datetime.now(UTC) + timedelta(minutes=maximum)).isoformat(),
            )
            self._offers[identity.connector_id] = offer
            signal = self._signals.get(identity.connector_id)
            if signal is not None:
                signal.set()
            return offer

    async def pending(self, identity: ConnectorIdentity) -> CellularOffer | None:
        async with self._lock:
            self._prune()
            found = self._phones.get(identity.connector_id)
            return self._for(found[0]) if found and found[0].identity == identity else None

    async def tool_ready(self, context: PhoneToolContext) -> bool:
        async with self._lock:
            self._prune()
            return len(self._handsets(context.space, context.user)) == 1

    async def tool_place(
        self,
        context: PhoneToolContext,
        request: PhoneCallRequest,
        connection: UUID,
        model: str,
        voice: str,
    ) -> PlacedPhoneCall:
        async with self._lock:
            self._prune()
            phones = self._handsets(context.space, context.user)
            if len(phones) != 1:
                raise PhoneToolError("Enable cellular calling on one paired Android phone.")
            identity = phones[0].identity
        offer = await self.place(
            identity,
            context.tool_call,
            connection,
            model,
            voice,
            request.phone_number,
            minutes=request.max_duration_minutes,
        )
        async with self._lock:
            if context.tool_call in self._calls:
                self._offers.pop(identity.connector_id, None)
                raise PhoneToolError("The phone call was already requested.")
            self._calls[context.tool_call] = CellularCallState(context, offer, datetime.now(UTC))
        return PlacedPhoneCall(_call_id(context.tool_call), "queued")

    async def tool_guide(self, context: PhoneToolContext, call_id: str, guidance: str) -> None:
        async with self._lock:
            state = self._owned(context, call_id)
            if state.status != "in_progress" or state.guidance is not None:
                raise PhoneToolError("This call cannot accept guidance now.")
            state.guidance = guidance

    async def tool_read(self, context: PhoneToolContext, call_id: str) -> PhoneCallDetails:
        async with self._lock:
            state = self._owned(context, call_id)
            duration = (
                int(((state.ended or datetime.now(UTC)) - state.created).total_seconds())
                if state.status != "queued"
                else None
            )
            return PhoneCallDetails(
                call_id,
                state.status,
                state.ended is not None,
                duration,
                None,
                None,
                tuple(state.turns),
            )

    async def connected(self, offer: CellularOffer) -> None:
        async with self._lock:
            state = self._calls.get(offer.request_id)
            if state is not None and state.offer == offer and state.ended is None:
                state.status = "in_progress"

    async def append_turn(self, offer: CellularOffer, speaker: str, text: str) -> None:
        async with self._lock:
            state = self._calls.get(offer.request_id)
            characters = sum(len(turn.text) for turn in state.turns) if state else 0
            if (
                state is not None
                and state.offer == offer
                and state.status == "in_progress"
                and text.strip()
                and characters <= 20_000
            ):
                state.turns.append(PhoneCallTurn(speaker, text.strip()[: 20_001 - characters]))

    async def take_guidance(self, offer: CellularOffer) -> str | None:
        async with self._lock:
            state = self._calls.get(offer.request_id)
            if state is None or state.offer != offer or state.status != "in_progress":
                return None
            guidance, state.guidance = state.guidance, None
            return guidance

    async def finished(self, offer: CellularOffer, *, failed: bool) -> None:
        async with self._lock:
            state = self._calls.get(offer.request_id)
            if state is not None and state.offer == offer and state.ended is None:
                state.status = "failed" if failed or state.status == "queued" else "completed"
                state.guidance = None
                state.ended = datetime.now(UTC)

    async def claim(
        self, identity: ConnectorIdentity, supplied: CellularOffer
    ) -> CellularOffer | None:
        async with self._lock:
            self._prune()
            current = self._offers.get(identity.connector_id)
            if current != supplied or current.connector_id != identity.connector_id:
                return None
            self._offers.pop(identity.connector_id, None)
            return current

    def _for(self, handset: Handset) -> CellularOffer | None:
        offer = self._offers.get(handset.identity.connector_id)
        return offer if offer and offer.verified_build == handset.build else None

    def _handsets(self, space: UUID, user: UUID) -> list[Handset]:
        return [
            handset
            for handset, _ in self._phones.values()
            if handset.identity.space_id == space and handset.identity.user_id == user
        ]

    def _owned(self, context: PhoneToolContext, call_id: str) -> CellularCallState:
        identifier = _call_identifier(call_id)
        state = self._calls.get(identifier)
        if (
            state is None
            or state.context.space != context.space
            or state.context.user != context.user
            or state.context.bot != context.bot
            or state.context.thread != context.thread
        ):
            raise PhoneToolError("This cellular call is unavailable or its transcript expired.")
        return state

    def _prune(self) -> None:
        now = datetime.now(UTC)
        for connector, (_, seen) in tuple(self._phones.items()):
            if now - seen > timedelta(seconds=30):
                self._phones.pop(connector, None)
                self._offers.pop(connector, None)
        for connector, offer in tuple(self._offers.items()):
            if datetime.fromisoformat(offer.expires_at) <= now:
                self._offers.pop(connector, None)
        for identifier, call in tuple(self._calls.items()):
            if call.ended is not None and now - call.ended >= timedelta(minutes=30):
                self._calls.pop(identifier, None)
            elif call.ended is None and datetime.fromisoformat(call.offer.expires_at) <= now:
                call.status = "failed" if call.status == "queued" else "completed"
                call.ended = now


def cellular_routes(
    auth: ConnectorAuthentication,
    queue: CellularQueue,
    sessions: CellularSession | None,
    policy: Policy,
) -> APIRouter:
    router = APIRouter(prefix="/api/connector/cellular/v1")

    async def identity(request: Request) -> ConnectorIdentity:
        if request.url.scheme != "https" or request.headers.get("origin") is not None:
            raise Problem(403)
        return await auth.require(request)

    @router.get("/offer", response_model=None)
    async def offer(request: Request) -> Response | dict[str, object]:
        found = await queue.pending(await identity(request))
        return Response(status_code=404) if found is None else _wire(found)

    @router.post("/poll", response_model=None)
    async def poll(request: Request, body: CellularPoll) -> Response | dict[str, object]:
        found = await queue.poll(await identity(request), body)
        return Response(status_code=204) if found is None else _wire(found)

    @router.get("/call")
    @router.get("/media")
    async def websocket_readiness(request: Request) -> Response:
        await identity(request)
        if sessions is None or not policy.enabled("AllowPhoneCalls"):
            raise Problem(409, "Cellular voice is not available on this server.")
        return Response(status_code=426, headers={"Upgrade": "websocket"})

    async def bridge(websocket: WebSocket) -> None:
        if websocket.url.scheme != "wss" or websocket.headers.get("origin") is not None:
            await websocket.close(code=1008)
            return
        try:
            connector = await auth.require(websocket)  # type: ignore[arg-type]
        except Problem:
            await websocket.close(code=1008)
            return
        if sessions is None or not policy.enabled("AllowPhoneCalls"):
            await websocket.close(code=1013)
            return
        await websocket.accept()
        try:
            raw = await asyncio.wait_for(websocket.receive_json(), timeout=10)
            supplied = _offer(raw)
            claimed = await queue.claim(connector, supplied)
            if claimed is None:
                await websocket.close(code=1008)
                return

            async def incoming() -> AsyncIterator[bytes]:
                while True:
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        return
                    data = message.get("bytes")
                    if data:
                        yield data

            async for data in sessions.connect(connector, claimed, incoming()):
                await websocket.send_bytes(data)
        except (ValueError, TypeError, KeyError, TimeoutError, WebSocketDisconnect):
            await websocket.close(code=1008)

    router.add_api_websocket_route("/call", bridge)
    router.add_api_websocket_route("/media", bridge)
    return router


def _wire(offer: CellularOffer) -> dict[str, object]:
    values = asdict(offer)
    return {
        "requestId": values["request_id"],
        "connectorId": values["connector_id"],
        "spaceId": values["space_id"],
        "connectionId": values["connection_id"],
        "model": values["model"],
        "voice": values["voice"],
        "destination": values["destination"],
        "verifiedBuild": values["verified_build"],
        "expiresAt": values["expires_at"],
    }


def _offer(value: object) -> CellularOffer:
    if not isinstance(value, dict):
        raise TypeError("offer")
    return CellularOffer(
        UUID(str(value["requestId"])),
        UUID(str(value["connectorId"])),
        UUID(str(value["spaceId"])),
        UUID(str(value["connectionId"])),
        str(value["model"]),
        str(value["voice"]),
        str(value["destination"]),
        str(value["verifiedBuild"]),
        str(value["expiresAt"]),
    )


def _number(value: str) -> None:
    if not _E164.fullmatch(value) or value.startswith(_PREMIUM_US) or value in {"+1911", "+112"}:
        raise Problem(400, "Use a callable non-emergency E.164 phone number.")


def _word(value: str, limit: int, name: str) -> str:
    text = value.strip()
    if (
        not text
        or len(text) > limit
        or any(unicodedata.category(character) == "Cc" for character in text)
    ):
        raise Problem(400, f"The cellular {name} is invalid.")
    return text


def _limit(value: str) -> int:
    return 2_147_483_647 if value in {"NoLimit", "No limit"} else int(value)


def _call_id(identifier: UUID) -> str:
    return f"sim-{identifier.hex}"


def _call_identifier(value: str) -> UUID:
    if not value.startswith("sim-"):
        raise PhoneToolError("This cellular call is unavailable or its transcript expired.")
    try:
        return UUID(hex=value[4:])
    except ValueError:
        raise PhoneToolError(
            "This cellular call is unavailable or its transcript expired."
        ) from None
