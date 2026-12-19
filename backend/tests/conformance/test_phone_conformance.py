"""Every Python phone caller through the one phone suite (phone_suite.py), offline.

Ports BlandPhoneCallerTests.cs's rig: the Bland adapter calls its own address, api.bland.ai, which
a local server answers over https with the hand-written answers in
tests/Drover.Adapters.Tests/Fixtures/bland (standin_tls.py). A call counts as placed when a
``POST /calls`` reaches the server and the recorded answer accepts it (CountingCallsHandler). A new
adapter joins by adding a rig.
"""

import json
import secrets
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import pytest

pytest.register_assert_rewrite("phone_suite")

from conformance_http import load
from phone_suite import (
    CHECKS,
    EMERGENCY_AND_PREMIUM,
    UNDIALABLE,
    PhoneCallerRig,
    PhoneCallerScenario,
)
from standin_tls import recorded_at

from drover.voice import providers
from drover.voice.protocols import PhoneCallRequest
from drover.voice.providers import BlandPhoneProvider

_BLAND = ("api.bland.ai",)


def _new_key() -> str:
    """TestKeys.Generate: a key made here that no account has."""
    return f"bland-test-{secrets.token_hex(16)}"


@asynccontextmanager
async def bland(scenario: PhoneCallerScenario) -> AsyncIterator[PhoneCallerRig]:
    exchanges = load("bland", scenario.value)
    accepts = all(
        item.status < 300 for item in exchanges if item.method == "POST" and item.path == "/calls"
    )
    async with recorded_at(_BLAND, exchanges, providers) as server:
        provider = BlandPhoneProvider()
        try:
            yield PhoneCallerRig(
                provider,
                _new_key(),
                lambda: (
                    accepts
                    * sum(
                        sent.method == "POST" and sent.path == "/v1/calls" for sent in server.sent
                    )
                ),
            )
        finally:
            await provider.close()


ADAPTERS = {"bland": bland}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_phone_suite(adapter: str, check: str) -> None:
    async with AsyncExitStack() as stack:

        async def rig(scenario: PhoneCallerScenario) -> PhoneCallerRig:
            return await stack.enter_async_context(ADAPTERS[adapter](scenario))

        await CHECKS[check](rig)


def test_every_adapter_is_asked_every_scenario() -> None:
    """The phone suite has no claims: every adapter is asked every scenario, each refused number
    included."""
    assert len(EMERGENCY_AND_PREMIUM) == 15
    assert len(UNDIALABLE) == 8
    assert len(CHECKS) == 5 + len(EMERGENCY_AND_PREMIUM) + len(UNDIALABLE)


# The Bland adapter's own checks (BlandPhoneCallerTests.cs).


async def test_bland_place_call_sends_authorization_header_and_maps_call_id() -> None:
    key = _new_key()
    async with recorded_at(_BLAND, load("bland", "valid"), providers) as server:
        provider = BlandPhoneProvider()
        try:
            placed = await provider.place_call(
                key,
                PhoneCallRequest(
                    "+14155552671",
                    "Confirm the appointment.",
                    "Karen",
                    5,
                    "Hello, calling about the appointment.",
                ),
            )
        finally:
            await provider.close()

    assert (placed.call_id, placed.status) == ("call-fixture-1", "queued")
    (sent,) = server.sent
    assert (sent.method, sent.path) == ("POST", "/v1/calls")
    assert sent.headers["Authorization"] == key
    assert json.loads(sent.body) == {
        "phone_number": "+14155552671",
        "task": "Confirm the appointment.",
        "voice": "Karen",
        "max_duration": 5,
        "first_sentence": "Hello, calling about the appointment.",
    }


async def test_bland_rate_limited_call_throws_rate_limited_without_placing_it() -> None:
    exchanges, key = load("bland", "busy"), _new_key()
    async with recorded_at(_BLAND, exchanges, providers) as server:
        provider = BlandPhoneProvider()
        try:
            with pytest.raises(providers.PhoneCallerError) as raised:  # type: ignore[attr-defined,unused-ignore]
                await provider.place_call(
                    key,
                    PhoneCallRequest("+14155552671", "Say hello.", None, 30, None),
                )
        finally:
            await provider.close()

    assert raised.value.reason == "rate_limited"
    assert key not in str(raised.value)
    assert key not in repr(raised.value)
    # The one request was refused by the provider: no call was placed.
    assert [(sent.method, sent.path) for sent in server.sent] == [("POST", "/v1/calls")]
