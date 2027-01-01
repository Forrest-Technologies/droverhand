"""What every push channel must do, ported from
tests/Drover.Adapters.Conformance/Push/PushChannelConformance.cs.

The suite holds the one promise the design rests on: a push service is told the kind, the thread
and the person, and nothing else. An adapter joins by giving a rig for each answer.

Differences from the .NET protocol, so a reader can map one to the other:

- ``Channel.send`` answers with a status, not a ``PushOutcome``: 204 is ``Delivered``, 410 is
  ``SubscriptionGone`` (the caller removes the device) and 503 is ``RetryLater``. A refusal preserves its status and is terminal for the wake.
- ``Channel`` has no ``Kind``, so ``The_channel_has_a_kind`` has nothing to assert and is not here.
- A cancellation token is asyncio cancellation of the task that sends.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import Protocol
from uuid import UUID, uuid4


class PushServiceAnswer(StrEnum):
    """How the push service answers in a scenario; the value names the recorded fixture."""

    ACCEPTED = "accepted"
    GONE = "gone"
    NOT_FOUND = "not_found"
    TOO_MANY_REQUESTS = "too_many_requests"
    UNAVAILABLE = "unavailable"
    REFUSED = "refused"
    BAD_REQUEST = "bad_request"
    UNREACHABLE = "unreachable"
    BLOCKED = "blocked"
    """This server's outbound policy refuses the address before any request leaves."""


class PushOutcome(IntEnum):
    DELIVERED = 204
    SUBSCRIPTION_GONE = 410
    RETRY_LATER = 503


@dataclass(frozen=True, slots=True)
class PushSubscription:
    user: UUID
    endpoint: str
    key: str
    auth: str


@dataclass(frozen=True, slots=True)
class ReceivedPush:
    """What reached the push service: its headers, and the payload as the device reads it."""

    headers: dict[str, str]
    payload: str


class PushChannel(Protocol):
    """The shape the suite sends through; drover.push.channel.Channel has it."""

    async def send(
        self, endpoint: str, key: str, auth: str, user: UUID, kind: str, thread: UUID
    ) -> int: ...


@dataclass(frozen=True, slots=True)
class PushRig:
    """A channel aimed at a push service that answers as asked, a subscription it can address,
    the header names it may send, and what the service received."""

    channel: PushChannel
    subscription: PushSubscription
    allowed_headers: frozenset[str]
    received: Callable[[], list[ReceivedPush]]


type Rig = Callable[[PushServiceAnswer], AbstractAsyncContextManager[PushRig]]

ALLOWED_HEADERS = frozenset(
    name.lower()
    for name in (
        "Authorization",
        "Crypto-Key",
        "Content-Encoding",
        "Content-Type",
        "Content-Length",
        "TTL",
        "Urgency",
    )
)
"""Header names a channel may send (PushChannelConformance.AllowedHeaders). None of them can carry
a thread, a bot, or a word of the conversation. A rig may widen it, as .NET's is virtual."""

APPROVAL_WAITING = "approval.waiting"
_WAKE_UP_THREAD = uuid4()


async def _send(rig: PushRig, subscription: PushSubscription | None = None) -> int:
    to = subscription or rig.subscription
    return await rig.channel.send(
        to.endpoint, to.key, to.auth, to.user, APPROVAL_WAITING, _WAKE_UP_THREAD
    )


def _single(rig: PushRig) -> ReceivedPush:
    received = rig.received()
    assert len(received) == 1, received
    return received[0]


# region Delivery


async def an_accepted_push_is_delivered(rig: Rig) -> None:
    async with rig(PushServiceAnswer.ACCEPTED) as under_test:
        assert await _send(under_test) == PushOutcome.DELIVERED
        _single(under_test)


async def the_payload_is_the_kind_the_thread_and_the_subscribing_person_and_nothing_else(
    rig: Rig,
) -> None:
    async with rig(PushServiceAnswer.ACCEPTED) as under_test:
        await _send(under_test)

        payload = json.loads(_single(under_test).payload)
        assert set(payload) == {"kind", "thread", "user"}
        assert payload["kind"] == APPROVAL_WAITING
        assert UUID(payload["thread"]) == _WAKE_UP_THREAD
        # The worker asks about the wake only as the person it was sent for.
        assert UUID(payload["user"]) == under_test.subscription.user


async def no_header_carries_anything_about_the_conversation(rig: Rig) -> None:
    async with rig(PushServiceAnswer.ACCEPTED) as under_test:
        await _send(under_test)

        received = _single(under_test)
        assert {name.lower() for name in received.headers} <= under_test.allowed_headers, (
            received.headers
        )
        thread = str(_WAKE_UP_THREAD).lower()
        assert not [value for value in received.headers.values() if thread in value.lower()]


# endregion

# region Failures


async def _outcome_of(rig: Rig, answer: PushServiceAnswer) -> int:
    async with rig(answer) as under_test:
        return await _send(under_test)


def a_subscription_the_service_will_never_deliver_to_is_gone(
    answer: PushServiceAnswer,
) -> Callable[[Rig], Awaitable[None]]:
    async def check(rig: Rig) -> None:
        assert await _outcome_of(rig, answer) == PushOutcome.SUBSCRIPTION_GONE

    return check


def a_service_that_is_busy_down_or_unreachable_is_tried_again_later(
    answer: PushServiceAnswer,
) -> Callable[[Rig], Awaitable[None]]:
    async def check(rig: Rig) -> None:
        assert await _outcome_of(rig, answer) == PushOutcome.RETRY_LATER

    return check


def a_refused_request_is_terminal_without_expiring_the_device(
    answer: PushServiceAnswer, status: int
) -> Callable[[Rig], Awaitable[None]]:
    async def check(rig: Rig) -> None:
        assert await _outcome_of(rig, answer) == status

    return check


async def a_device_whose_key_is_not_a_point_on_the_curve_is_gone_and_nothing_is_sent(
    rig: Rig,
) -> None:
    async with rig(PushServiceAnswer.ACCEPTED) as under_test:
        off_the_curve = bytes([0x04]) + bytes(64)
        key = _base64url(off_the_curve)
        subscription = PushSubscription(
            under_test.subscription.user,
            under_test.subscription.endpoint,
            key,
            under_test.subscription.auth,
        )

        assert await _send(under_test, subscription) == PushOutcome.SUBSCRIPTION_GONE
        assert under_test.received() == []


async def cancellation_throws_and_is_not_an_outcome(rig: Rig) -> None:
    async with rig(PushServiceAnswer.ACCEPTED) as under_test:
        sending = asyncio.ensure_future(_send(under_test))
        sending.cancel()

        try:
            outcome = await sending
        except asyncio.CancelledError:
            return
        raise AssertionError(f"A cancelled send answered {outcome} instead of being cancelled.")


# endregion


def _base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


CHECKS: dict[str, Callable[[Rig], Awaitable[None]]] = {
    "An_accepted_push_is_delivered": an_accepted_push_is_delivered,
    "The_payload_is_the_kind_the_thread_and_the_subscribing_person_and_nothing_else": (
        the_payload_is_the_kind_the_thread_and_the_subscribing_person_and_nothing_else
    ),
    "No_header_carries_anything_about_the_conversation": (
        no_header_carries_anything_about_the_conversation
    ),
    **{
        f"A_subscription_the_service_will_never_deliver_to_is_gone[{answer.name}]": (
            a_subscription_the_service_will_never_deliver_to_is_gone(answer)
        )
        for answer in (
            PushServiceAnswer.GONE,
            PushServiceAnswer.NOT_FOUND,
            PushServiceAnswer.BLOCKED,
        )
    },
    **{
        f"A_service_that_is_busy_down_or_unreachable_is_tried_again_later[{answer.name}]": (
            a_service_that_is_busy_down_or_unreachable_is_tried_again_later(answer)
        )
        for answer in (
            PushServiceAnswer.TOO_MANY_REQUESTS,
            PushServiceAnswer.UNAVAILABLE,
            PushServiceAnswer.UNREACHABLE,
        )
    },
    "A_bad_request_does_not_expire_the_device": a_refused_request_is_terminal_without_expiring_the_device(
        PushServiceAnswer.BAD_REQUEST, 400
    ),
    "A_credential_refusal_does_not_retry": a_refused_request_is_terminal_without_expiring_the_device(
        PushServiceAnswer.REFUSED, 403
    ),
    "A_device_whose_key_is_not_a_point_on_the_curve_is_gone_and_nothing_is_sent": (
        a_device_whose_key_is_not_a_point_on_the_curve_is_gone_and_nothing_is_sent
    ),
    "Cancellation_throws_and_is_not_an_outcome": cancellation_throws_and_is_not_an_outcome,
}
