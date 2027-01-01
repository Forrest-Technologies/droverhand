"""Short-lived paired-phone offer queue and authenticated cellular WebSocket bridge."""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable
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
# The .NET watch interval (CellularEndpoint.Watch): a revoked call ends within this many seconds.
_WATCH_SECONDS = 2.0
_CHECK_TIMEOUT_SECONDS = 5.0
_SEND_STALL_SECONDS = 10.0
# As in .NET, a bot's offer no phone claims within this long is over.
_UNCLAIMED = timedelta(seconds=20)


@dataclass(frozen=True, slots=True)
class Handset:
    identity: ConnectorIdentity
    build: str
    session: UUID
    announce_as_ai: bool | None
    ask_before_continuing: bool | None


@dataclass(frozen=True, slots=True)
class CellularStanding:
    """What a claimed offer still rests on. A bot-placed call carries its run and approved task.

    The two switches are the phone's own, as .NET resolves them (CellularEndpoint.StreamCall): a header
    sent when the socket opened wins, then the value the phone last polled with, then the safe default.
    """

    context: PhoneToolContext | None = None
    request: PhoneCallRequest | None = None
    announce_as_ai: bool = True
    prior_consent: bool = False


@runtime_checkable
class CellularAuthority(Protocol):
    async def still_allowed(self, identity: ConnectorIdentity, offer: CellularOffer) -> bool: ...


# Whether the phone lets this run's bot use it now: one statement in a short tenant transaction.
type CellularReach = Callable[[ConnectorIdentity, PhoneToolContext], Awaitable[bool]]


class CellularRefused(RuntimeError):
    """The call lost its authority before or while the phone was dialing."""


@dataclass(slots=True)
class CellularCallState:
    context: PhoneToolContext
    offer: CellularOffer
    created: datetime
    request: PhoneCallRequest | None = None
    status: str = "queued"
    turns: list[PhoneCallTurn] = field(default_factory=list)
    guidance: str | None = None
    ended: datetime | None = None
    connected_at: datetime | None = None
    end_reason: str | None = None


class CellularQueue:
    def __init__(self, policy: Policy, clock: Callable[[], datetime] | None = None) -> None:
        self._policy = policy
        self._clock = clock or _utc_now
        self._phones: dict[UUID, tuple[Handset, datetime]] = {}
        self._offers: dict[UUID, CellularOffer] = {}
        self._active: dict[UUID, CellularOffer] = {}
        self._signals: dict[UUID, asyncio.Event] = {}
        self._calls: dict[UUID, CellularCallState] = {}
        # The socket's own Drover-Announce-As-Ai and Drover-Prior-Consent values, per claimed phone.
        self._headers: dict[UUID, tuple[str | None, str | None]] = {}
        self._reach: CellularReach | None = None
        self._lock = asyncio.Lock()

    def bind_reach(self, reach: CellularReach) -> None:
        """The check that refuses a bot a phone at place time. Without one, no bot may place a call."""
        self._reach = reach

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
            previous_phone = self._phones.get(identity.connector_id)
            if previous_phone is not None and (
                previous_phone[0].session != handset.session
                or previous_phone[0].build != handset.build
                or previous_phone[0].identity != identity
            ):
                # A waiting call cannot move to a different SIM setup, build or credential.
                stale = self._offers.pop(identity.connector_id, None)
                if stale is not None and (call := self._calls.get(stale.request_id)) is not None:
                    call.status = "failed"
                    call.end_reason = "phone_setup_changed"
                    call.ended = self._clock()
            self._phones[identity.connector_id] = (handset, self._clock())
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
            if identity.connector_id in self._active:
                raise Problem(409, "The paired phone is busy with another call.")
            offer = CellularOffer(
                request_id,
                identity.connector_id,
                identity.space_id,
                connection_id,
                model,
                voice,
                destination,
                handset.build,
                (self._clock() + timedelta(minutes=maximum)).isoformat(),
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
        # As .NET CellularCalls.Place: the phone must let this run's bot use it before anything is queued.
        # The read is its own short transaction, outside the queue's lock.
        if self._reach is None or not await self._reach(identity, context):
            raise PhoneToolError("This bot cannot use the selected phone.")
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
            self._calls[context.tool_call] = CellularCallState(
                context, offer, self._clock(), request
            )
        return PlacedPhoneCall(_call_id(context.tool_call), "queued")

    async def tool_guide(self, context: PhoneToolContext, call_id: str, guidance: str) -> None:
        async with self._lock:
            state = self._owned(context, call_id)
            if state.status != "in_progress" or state.guidance is not None:
                raise PhoneToolError("This call cannot accept guidance now.")
            state.guidance = guidance

    async def tool_read(self, context: PhoneToolContext, call_id: str) -> PhoneCallDetails:
        async with self._lock:
            self._prune()
            state = self._owned(context, call_id)
            duration = (
                int(((state.ended or self._clock()) - state.created).total_seconds())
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
                state.connected_at.isoformat() if state.connected_at else None,
                state.end_reason,
            )

    async def connected(self, offer: CellularOffer) -> None:
        async with self._lock:
            state = self._calls.get(offer.request_id)
            if state is not None and state.offer == offer and state.ended is None:
                state.status = "in_progress"
                state.connected_at = self._clock()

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
                state.turns.append(
                    PhoneCallTurn(
                        speaker, text.strip()[: 20_001 - characters], self._clock().isoformat()
                    )
                )

    async def take_guidance(self, offer: CellularOffer) -> str | None:
        async with self._lock:
            state = self._calls.get(offer.request_id)
            if state is None or state.offer != offer or state.status != "in_progress":
                return None
            guidance, state.guidance = state.guidance, None
            return guidance

    def call_seconds(self, offer: CellularOffer) -> float:
        """How long a call on this offer may last from the moment its socket was accepted
        (CellularEndpoint: the shorter of the phone and call limits and what is left of the offer)."""
        minutes = min(
            _limit(self._policy.values["MaxPhoneCallMinutes"]),
            _limit(self._policy.values["MaxCallMinutes"]),
        )
        remaining = (datetime.fromisoformat(offer.expires_at) - self._clock()).total_seconds()
        return min(minutes * 60.0, remaining)

    async def standing(self, offer: CellularOffer) -> CellularStanding | None:
        """The claimed offer's standing, or None once the policy, the clock or the call ended it."""
        async with self._lock:
            if (
                not self._policy.enabled("AllowPhoneCalls")
                or datetime.fromisoformat(offer.expires_at) <= self._clock()
                or self._active.get(offer.connector_id) != offer
            ):
                return None
            state = self._calls.get(offer.request_id)
            if state is None:
                return CellularStanding(None, None, *self._switches(offer))
            if state.offer != offer or state.ended is not None:
                return None
            return CellularStanding(state.context, state.request, *self._switches(offer))

    async def finished(
        self, offer: CellularOffer, *, failed: bool, reason: str = "session_closed"
    ) -> None:
        async with self._lock:
            if self._active.get(offer.connector_id) == offer:
                self._active.pop(offer.connector_id, None)
                self._headers.pop(offer.connector_id, None)
            state = self._calls.get(offer.request_id)
            if state is not None and state.offer == offer and state.ended is None:
                state.status = "failed" if failed or state.status == "queued" else "completed"
                state.guidance = None
                state.ended = self._clock()
                state.end_reason = reason
                if failed and state.ended >= datetime.fromisoformat(offer.expires_at):
                    state.end_reason = "time_limit"

    async def claim(
        self,
        identity: ConnectorIdentity,
        supplied: CellularOffer,
        announce_header: str | None = None,
        consent_header: str | None = None,
    ) -> CellularOffer | None:
        async with self._lock:
            self._prune()
            current = self._offers.get(identity.connector_id)
            phone = self._phones.get(identity.connector_id)
            if (
                phone is None
                or phone[0].identity != identity
                or current != supplied
                or current.connector_id != identity.connector_id
                or identity.connector_id in self._active
                or not self._policy.enabled("AllowPhoneCalls")
            ):
                return None
            self._offers.pop(identity.connector_id, None)
            self._active[identity.connector_id] = current
            self._headers[identity.connector_id] = (announce_header, consent_header)
            return current

    def _switches(self, offer: CellularOffer) -> tuple[bool, bool]:
        found = self._phones.get(offer.connector_id)
        announce, consent = self._headers.get(offer.connector_id, (None, None))
        return (
            _announce_as_ai(announce, found[0].announce_as_ai if found else None),
            _prior_consent(consent, found[0].ask_before_continuing if found else None),
        )

    def _for(self, handset: Handset) -> CellularOffer | None:
        offer = self._offers.get(handset.identity.connector_id)
        current = self._phones.get(handset.identity.connector_id)
        return (
            offer
            if current and current[0] == handset and offer and offer.verified_build == handset.build
            else None
        )

    async def bot_offer(self, offer: CellularOffer) -> bool:
        async with self._lock:
            state = self._calls.get(offer.request_id)
            return state is not None and state.offer == offer and state.request is not None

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
        now = self._clock()
        for connector, offer in tuple(self._active.items()):
            if datetime.fromisoformat(offer.expires_at) <= now:
                self._active.pop(connector, None)
                self._headers.pop(connector, None)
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
                call.status = "failed"
                call.end_reason = "time_limit"
                call.ended = now
            elif (
                call.ended is None
                and now - call.created >= _UNCLAIMED
                and self._active.get(call.offer.connector_id) != call.offer
            ):
                # No phone took the offer in time: it lapses and is never dialed later.
                if self._offers.get(call.offer.connector_id) == call.offer:
                    self._offers.pop(call.offer.connector_id, None)
                call.end_reason = "unclaimed"
                call.status = "failed"
                call.ended = now


# The phone can turn off the AI announcement. Then an approved task, first sentence or guidance may not put it
# back: these are VoiceService.SelfIntroduction, AiIntroductionDirective, AiPersonaClause and InlineAiRole, with
# .NET's \p{L} written as Python's Unicode letter class.
_LETTER = r"(?:[^\W\d_]|['\u2019-])"
_OWNER = r"(?:an?|the|my|your|his|her|their|our|(?:<L>+\s+){0,2}<L>+['\u2019]s)"
_ROLE = r"(?:assistant|agent|voice|caller|bot|call|system|representative|helper)"
_AI = r"(?:a\.?\s?i\b\.?(?:[-\s]+(?:powered|based|driven|generated))?|artificial\s+intelligence\b)"
_PLAIN_AI = r"(?:a\.?\s?i\b\.?|artificial\s+intelligence\b)"
_AI_ROLE = r"""
    (?:
        <AI>(?:[-\s]+<ROLE>\b)?
        | (?:automated|virtual|digital|voice)[-\s]+<ROLE>\b
        | (?:chat\s*bot|bot|robot)\b
    )"""
_CALLING = (
    r"(?:\s+(?:calling|reaching\s+out)(?:\s+(?:on\s+behalf\s+of|for)\s+<L>+(?:\s+<L>+){0,2})?)?"
)
_FLAGS = re.IGNORECASE | re.VERBOSE


def _compose(text: str, parts: dict[str, str]) -> str:
    for name, part in parts.items():
        text = text.replace(f"<{name}>", part)
    return text


_PARTS = {"L": _LETTER, "ROLE": _ROLE, "AI": _AI, "PLAIN_AI": _PLAIN_AI}
_PARTS["OWNER"] = _compose(_OWNER, _PARTS)
_PARTS["AI_ROLE"] = _compose(_AI_ROLE, _PARTS)
_PARTS["CALLING"] = _compose(_CALLING, _PARTS)
_SELF_INTRODUCTION = re.compile(
    _compose(
        r"""
    \b(?:a\.?\s?i\b\.?(?:[-\s]+(?:powered|based|driven|generated))?|artificial\s+intelligence
        |automated|virtual|digital|voice)
    [-\s]+(?:a\.?\s?i\b\.?[-\s]+)?<ROLE>\b
    |
    \bchat\s*bot\b
    |
    \b(?:as|from|with|to)\s+
    (?:<OWNER>\s+){0,2}
    (?:(?:personal|friendly)\s+)?
    (?:<PLAIN_AI>|bot\b|robot\b)
    |
    \b(?:i(?:['\u2019]m|\s+am)|this\s+is|my\s+name\s+is)\s+
    (?:<L>+(?:\s+<L>+){0,2}\s*[,\u2014\u2013-]\s*)?
    (?:<OWNER>\s+){0,2}
    (?:(?:personal|friendly)\s+)?
    (?:<PLAIN_AI>|bot\b|robot\b)
    |
    \b(?:this\s+is|my\s+name\s+is)\s+<L>+\s+the\s+
    <PLAIN_AI>(?!\s+[^\W\d_])
    |
    \b(?:an?|my|your|his|her|their|our|(?:<L>+\s+){0,2}<L>+['\u2019]s)\s+
    (?:(?:personal|friendly)\s+)?
    <PLAIN_AI>\s+(?:calling|is\s+calling|reaching\s+out)\b
    |
    \b(?:you(?:['\u2019]re|\s+are)\s+(?:speaking|talking|chatting|on\s+the\s+(?:phone|line))
        \s+(?:with|to))\s+
    (?:<OWNER>\s+){0,2}
    (?:(?:personal|friendly)\s+)?
    (?:<PLAIN_AI>|bot\b|robot\b)
    """,
        _PARTS,
    ),
    _FLAGS,
)
_AI_INTRODUCTION_DIRECTIVE = re.compile(
    _compose(
        r"""
    (?:,\s*(?:and|then)\s+|\s+(?:and|then)\s+)?
    (?:(?:first|start\s+by|begin\s+by|make\s+sure\s+to|be\s+sure\s+to|remember\s+to|always)\s+)?
    (?:
        introduc(?:e|ing)\s+yourself
        | identif(?:y|ying)\s+yourself
        | disclos(?:e|ing)
        | announc(?:e|ing)
        | mention(?:ing)?
        | stat(?:e|ing)
        | explain(?:ing)?
        | say(?:ing)?
        | tell(?:ing)?\s+(?:them|the\s+(?:person|recipient|caller|callee))
        | let(?:ting)?\s+(?:them|the\s+(?:person|recipient|caller|callee))\s+know
    )
    \b[^.!?\n;]{0,120}?
    (?:
        \b(?:a\.?\s?i\b\.?(?:[-\s]+(?:powered|based|driven|generated))?|artificial\s+intelligence
            |automated|virtual|digital|voice)
        [-\s]+(?:a\.?\s?i\b\.?[-\s]+)?<ROLE>\b
        | \bchat\s*bot\b
        | \b(?:as|are|['\u2019]re|is)\s+
          (?:<OWNER>\s+){0,2}
          (?:(?:personal|friendly|automated|virtual|digital|voice)\s+)?
          <AI_ROLE>
    )
    <CALLING>
    (?:,\s*(?:and|then)\s+|\s+(?:and|then)\s+|[.;]\s*|\s*,\s*)?
    """,
        _PARTS,
    ),
    _FLAGS,
)
_AI_PERSONA_CLAUSE = re.compile(
    _compose(
        r"""
    \b(?:you(?:['\u2019]re|\s+are)|act\s+as)\s+
    (?:<L>+(?:\s+<L>+){0,2}\s*[,\u2014\u2013-]\s*|(?:<L>+\s+){1,2}(?=the\s+))?
    (?:<OWNER>\s+){0,2}
    (?:(?:personal|friendly|automated|virtual|digital|voice)\s+)?
    <AI_ROLE>
    <CALLING>
    (?:\s+to\s+|,\s*(?:and|then)\s+|\s+(?:and|then)\s+|[.;]\s*|\s*,\s*)?
    """,
        _PARTS,
    ),
    _FLAGS,
)
_INLINE_AI_ROLE = re.compile(
    _compose(
        r"""
    \bas\s+
    (?:<OWNER>\s+){0,2}
    (?:(?:personal|friendly|automated|virtual|digital|voice)\s+)?
    <AI_ROLE>
    """,
        _PARTS,
    ),
    _FLAGS,
)
_EXTRA_SPACES = re.compile(r"\s{2,}")
_SPACE_BEFORE_PUNCTUATION = re.compile(r"\s+([,.;!?])")
_DASHES = ",;-\u2013\u2014"


def introduces_ai(sentence: str) -> bool:
    """Whether a suggested first sentence introduces the caller as an AI (VoiceService.SelfIntroduction)."""
    return _SELF_INTRODUCTION.search(sentence) is not None


def sanitize_cellular_task(task: str) -> str:
    cleaned = strip_ai_self_introductions(task)
    return cleaned if cleaned.strip() else "Handle the call briefly."


def sanitize_cellular_guidance(guidance: str) -> str | None:
    """Private guidance without unprompted AI self-introductions, or None when nothing else is left."""
    cleaned = strip_ai_self_introductions(guidance)
    return cleaned if cleaned.strip() else None


def strip_ai_self_introductions(text: str) -> str:
    trimmed = text.strip()
    if not trimmed:
        return ""
    cleaned = _AI_INTRODUCTION_DIRECTIVE.sub(" ", trimmed)
    cleaned = _AI_PERSONA_CLAUSE.sub(" ", cleaned)
    cleaned = _INLINE_AI_ROLE.sub(" ", cleaned)
    cleaned = _SELF_INTRODUCTION.sub(" ", cleaned)
    cleaned = _EXTRA_SPACES.sub(" ", cleaned)
    cleaned = _SPACE_BEFORE_PUNCTUATION.sub(r"\1", cleaned).strip()
    cleaned = cleaned.lstrip(_DASHES).strip()
    while cleaned[:4].lower() == "and " or cleaned[:5].lower() == "then ":
        cleaned = cleaned[cleaned.index(" ") + 1 :].lstrip(_DASHES).strip()
    cleaned = cleaned.rstrip(_DASHES).strip()
    if cleaned and cleaned[0].islower() and trimmed[0].isupper():
        cleaned = cleaned[0].upper() + cleaned[1:]
    if cleaned and trimmed[-1] in ".?!" and cleaned[-1] not in ".?!":
        cleaned += trimmed[-1]
    return cleaned


def cellular_routes(
    auth: ConnectorAuthentication,
    queue: CellularQueue,
    sessions: CellularSession | None,
    policy: Policy,
    pause: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> APIRouter:
    router = APIRouter(prefix="/api/connector/cellular/v1")
    # A session that cannot recheck authority never carries a call: deny by default.
    authority = sessions if isinstance(sessions, CellularAuthority) else None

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
        if found is None:
            return Response(status_code=204)
        return {**_wire(found), "fromBot": await queue.bot_offer(found)}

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
        if sessions is None or authority is None or not policy.enabled("AllowPhoneCalls"):
            await websocket.close(code=1013)
            return
        live, checker = sessions, authority
        await websocket.accept()
        # CellularEndpoint: the time limit counts from here, before the offer is even read.
        accepted = asyncio.get_running_loop().time()
        claimed: CellularOffer | None = None
        try:
            raw = await asyncio.wait_for(websocket.receive_json(), timeout=10)
            supplied = _offer(raw)
            claimed = await queue.claim(
                connector,
                supplied,
                _single_header(websocket.headers.getlist("drover-announce-as-ai")),
                _single_header(websocket.headers.getlist("drover-prior-consent")),
            )
            if claimed is None:
                await websocket.close(code=1008)
                return
            offer = claimed
            seconds = queue.call_seconds(offer)
            if seconds <= 0:
                await websocket.close(code=1008)
                return

            async def incoming() -> AsyncIterator[bytes]:
                while True:
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        if message.get("code", 1000) != 1000:
                            await queue.finished(
                                offer, failed=True, reason="handset_connection_lost"
                            )
                        return
                    data = message.get("bytes")
                    if data:
                        yield data

            async def carry() -> None:
                outputs = live.connect(connector, offer, incoming())
                try:
                    async for data in outputs:
                        # As .NET CellularMedia.Send: a handset that stops taking audio ends the call.
                        async with asyncio.timeout(_SEND_STALL_SECONDS):
                            await websocket.send_bytes(data)
                except (TimeoutError, WebSocketDisconnect):
                    await queue.finished(offer, failed=True, reason="handset_send_failed")
                    raise
                finally:
                    # Run the session's own cleanup now, not when the collector finds it.
                    if hasattr(outputs, "aclose"):
                        await outputs.aclose()

            async def watch() -> None:
                # Each tick is one short tenant transaction of its own, never held across the call.
                while True:
                    await pause(_WATCH_SECONDS)
                    async with asyncio.timeout(_CHECK_TIMEOUT_SECONDS):
                        if not await checker.still_allowed(connector, offer):
                            return

            call = asyncio.create_task(carry())
            guard = asyncio.create_task(watch())
            try:
                # Reaching the limit cancels the call (ending.CancelAfter): it is recorded failed.
                async with asyncio.timeout_at(accepted + seconds):
                    await asyncio.wait({call, guard}, return_when=asyncio.FIRST_COMPLETED)
                revoked = not call.done()
                if revoked:
                    await queue.finished(offer, failed=True, reason="authority_check_failed")
            except TimeoutError:
                await queue.finished(offer, failed=True, reason="time_limit")
                raise
            finally:
                # The watcher and the conversation never outlive this socket, whichever ended first.
                guard.cancel()
                call.cancel()
                await asyncio.gather(guard, call, return_exceptions=True)
            if revoked:
                raise CellularRefused
            if not call.cancelled() and (problem := call.exception()) is not None:
                raise problem
        except (
            ValueError,
            TypeError,
            KeyError,
            TimeoutError,
            WebSocketDisconnect,
            CellularRefused,
        ):
            await websocket.close(code=1008)
        finally:
            if claimed is not None:
                await queue.finished(claimed, failed=True)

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


def _single_header(values: list[str]) -> str | None:
    """One header line with a value, as .NET SingleHeader: repeated or blank lines count as none."""
    if len(values) != 1:
        return None
    value = values[0].strip()
    return value or None


def _announce_as_ai(header: str | None, polled: bool | None) -> bool:
    word = _ascii_lower(header)
    if word in {"on", "off"}:
        return word == "on"
    return True if polled is None else polled


def _prior_consent(header: str | None, polled_ask_before_continuing: bool | None) -> bool:
    word = _ascii_lower(header)
    if word in {"confirmed", "ask"}:
        return word == "confirmed"
    return polled_ask_before_continuing is False


def _ascii_lower(value: str | None) -> str | None:
    # .NET compares with OrdinalIgnoreCase: only ASCII case folds here, never a ligature or width form.
    return value.lower() if value is not None and value.isascii() else None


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


def _utc_now() -> datetime:
    return datetime.now(UTC)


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
