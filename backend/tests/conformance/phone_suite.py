"""What every phone-calling adapter must do, ported from
tests/Drover.Adapters.Conformance/Phone/PhoneCallerConformance.cs.

Place a call, read it back with its summary and speaker-attributed transcript, refuse a key the
provider does not know without leaking it, refuse a number no adapter may dial, and stay honest
about cancellation. No check places a real call: the rig answers offline.

Differences from the .NET protocol, so a reader can map one to the other:

- ``IPhoneCallerProvider.CreateClient(key)`` and ``IPhoneCaller`` are one Python object whose calls
  take the key: ``place_call(key, request)``, ``get_call(key, call_id)``, ``test(key)``.
- ``PhoneCallerException.Failure`` is ``PhoneCallerError.reason``; ``ModelFailure.InvalidKey`` on
  a connection test is ``PhoneTest.failure == "invalid_key"``.
- ``PhoneCallStatus`` is a string; ``Enum.IsDefined`` is membership in ``PHONE_CALL_STATUSES``.
- A cancellation token is asyncio cancellation of the task that calls.
"""

from __future__ import annotations

import asyncio
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from drover.voice import providers
from drover.voice.protocols import PhoneCallRequest, PhoneProvider

PHONE_CALL_STATUSES = frozenset(
    {"queued", "in_progress", "completed", "no_answer", "cancelled", "failed", "unknown"}
)


class PhoneCallerScenario(StrEnum):
    """Which key the rig hands out; the value names the recorded fixture."""

    VALID_KEY = "valid"
    INVALID_KEY = "invalid"


@dataclass(frozen=True, slots=True)
class PhoneCallerRig:
    """A caller wired to its provider for one scenario, the key it was given, and how many calls
    reached the provider and were accepted by it (CallsPlaced)."""

    provider: PhoneProvider
    api_key: str
    calls_placed: Callable[[], int]


type Rig = Callable[[PhoneCallerScenario], Awaitable[PhoneCallerRig]]


def _request(number: str, task: str = "Say hello.") -> PhoneCallRequest:
    return PhoneCallRequest(number, task, None, 30, None)


async def _failure(call: Awaitable[object]) -> Any:
    """The PhoneCallerError (PhoneCallerException) the call raised. The name is read when a check
    runs, so a provider module without it fails each check rather than the whole collection."""
    try:
        await call
    except providers.PhoneCallerError as error:  # type: ignore[attr-defined,unused-ignore]
        return error
    raise AssertionError("the call did not fail")


# Placing a call


async def place_call_returns_call_id_and_get_call_returns_status_summary_and_transcript(
    rig: Rig,
) -> None:
    subject = await rig(PhoneCallerScenario.VALID_KEY)

    placed = await subject.provider.place_call(
        subject.api_key, _request("+14155552671", "Confirm the appointment.")
    )

    assert placed.call_id.strip()
    assert placed.status in PHONE_CALL_STATUSES

    details = await subject.provider.get_call(subject.api_key, placed.call_id)

    assert details.call_id == placed.call_id
    assert details.status in PHONE_CALL_STATUSES
    assert details.summary and details.summary.strip()
    assert details.transcript
    assert all(turn.speaker.strip() and turn.text.strip() for turn in details.transcript)
    assert subject.calls_placed() == 1


async def test_connection_validates_key_without_placing_a_call(rig: Rig) -> None:
    valid = await rig(PhoneCallerScenario.VALID_KEY)
    accepted = await valid.provider.test(valid.api_key)

    assert accepted.succeeded

    invalid = await rig(PhoneCallerScenario.INVALID_KEY)
    refused = await invalid.provider.test(invalid.api_key)

    assert not refused.succeeded
    assert refused.failure == "invalid_key"
    assert invalid.api_key not in refused.message
    assert valid.calls_placed() == 0
    assert invalid.calls_placed() == 0


# Refusals


async def invalid_key_throws_invalid_key_without_leaking_secret(rig: Rig) -> None:
    subject = await rig(PhoneCallerScenario.INVALID_KEY)

    thrown = await _failure(subject.provider.place_call(subject.api_key, _request("+14155552671")))

    assert thrown.reason == "invalid_key"
    assert subject.api_key not in str(thrown)
    assert subject.api_key not in repr(thrown)
    assert subject.api_key not in "".join(traceback.format_exception(thrown))
    assert subject.calls_placed() == 0


async def unknown_call_id_throws_not_found(rig: Rig) -> None:
    subject = await rig(PhoneCallerScenario.VALID_KEY)

    thrown = await _failure(subject.provider.get_call(subject.api_key, "call-that-does-not-exist"))

    assert thrown.reason == "not_found"


EMERGENCY_AND_PREMIUM = (
    "911",
    "112",
    "999",
    "000",
    "110",
    "+1911",
    "+49110",
    "+44112",
    "+61000",
    "+1 900 555 0100",
    "+44 900 123 4567",
    "+49 900 123 456",
    "+33 890 123 456",
    "+61 190 555 123",
    "0900 123 4567",
)

UNDIALABLE = (
    "",
    "+",
    "not-a-number",
    "+0123456789",
    "+123456",
    "+1234567890123456",
    "14155552671",
    "+1-415-555-2671",
)


def emergency_and_premium_numbers_are_refused_before_any_call(
    number: str,
) -> Callable[[Rig], Awaitable[None]]:
    async def check(rig: Rig) -> None:
        subject = await rig(PhoneCallerScenario.VALID_KEY)

        thrown = await _failure(subject.provider.place_call(subject.api_key, _request(number)))

        assert thrown.reason == "refused", (number, thrown.reason)
        assert subject.calls_placed() == 0

    return check


def an_undialable_number_is_refused_before_any_call(
    number: str,
) -> Callable[[Rig], Awaitable[None]]:
    async def check(rig: Rig) -> None:
        subject = await rig(PhoneCallerScenario.VALID_KEY)

        thrown = await _failure(subject.provider.place_call(subject.api_key, _request(number)))

        assert thrown.reason == "invalid_number", (number, thrown.reason)
        assert subject.calls_placed() == 0

    return check


# Cancellation


async def cancellation_throws_and_places_no_call(rig: Rig) -> None:
    subject = await rig(PhoneCallerScenario.VALID_KEY)
    call = asyncio.ensure_future(
        subject.provider.place_call(subject.api_key, _request("+14155552671"))
    )
    call.cancel()

    try:
        await call
    except asyncio.CancelledError:
        pass
    else:
        raise AssertionError("a cancelled call answered")
    assert subject.calls_placed() == 0


CHECKS: dict[str, Callable[[Rig], Awaitable[None]]] = {
    "Place_call_returns_call_id_and_get_call_returns_status_summary_and_transcript": (
        place_call_returns_call_id_and_get_call_returns_status_summary_and_transcript
    ),
    "Test_connection_validates_key_without_placing_a_call": (
        test_connection_validates_key_without_placing_a_call
    ),
    "Invalid_key_throws_invalid_key_without_leaking_secret": (
        invalid_key_throws_invalid_key_without_leaking_secret
    ),
    "Unknown_call_id_throws_not_found": unknown_call_id_throws_not_found,
    **{
        f"Emergency_and_premium_numbers_are_refused_before_any_call[{number}]": (
            emergency_and_premium_numbers_are_refused_before_any_call(number)
        )
        for number in EMERGENCY_AND_PREMIUM
    },
    **{
        f"An_undialable_number_is_refused_before_any_call[{number}]": (
            an_undialable_number_is_refused_before_any_call(number)
        )
        for number in UNDIALABLE
    },
    "Cancellation_throws_and_places_no_call": cancellation_throws_and_places_no_call,
}
