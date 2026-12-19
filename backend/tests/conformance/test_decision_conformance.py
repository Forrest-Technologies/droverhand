"""Every Python decision model kind through the one decision suite (decision_suite.py), offline.

Ports SystemOneTests.cs's rig (TypeSafe, Cloudflare, OpenRouter, Foundry and Compatible decision
conformance): each kind's client posts to its own https address, which a local server answers with
the recorded answers in tests/Drover.Adapters.Tests/Fixtures/systemone/<kind>. For
``private_address`` the outbound connector refuses the name, as .NET's RefusingHandler does.
"""

from __future__ import annotations

import secrets
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from typing import Any

import aiohttp
import pytest
from aiohttp.abc import AbstractResolver, ResolveResult

pytest.register_assert_rewrite("decision_suite")

from conformance_http import load
from decision_suite import (
    CHECKS,
    PRIVATE_ADDRESS_REFUSAL,
    DecisionUnderTest,
    Scenario,
    Start,
)
from standin_tls import recorded_at

from drover.decisions.client import KINDS, Client
from drover.providers import transport
from drover.providers.transport import OutboundBlockedError

_ANSWER_BYTES = 4096
"""A small bound, so a fixture can be larger than it without being large (TestAnswerBytes)."""

_ADDRESSES: dict[str, tuple[str, str | None, str | None, str]] = {
    # kind: (host, address, account, model), as SystemOneRig.Endpoint and Model give them.
    "typesafe": ("api.typesafe.ai", "https://wrong.example.test/", None, "jev-latest"),
    "cloudflare_workers_ai": ("api.cloudflare.com", None, "test-account", "clef-flash"),
    "openrouter": ("openrouter.ai", "https://wrong.example.test/", None, "typesafe/jev-1.14"),
    "microsoft_foundry": (
        "test-resource.services.ai.azure.com",
        "https://test-resource.services.ai.azure.com",
        None,
        "my-decision-deployment",
    ),
    "systemone_compatible": (
        "judge.example.test",
        "https://judge.example.test/api/systemone",
        None,
        "local-judge",
    ),
}


class _Refusing(AbstractResolver):
    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        raise OutboundBlockedError(PRIVATE_ADDRESS_REFUSAL)

    async def close(self) -> None:
        return None


def _client(kind: str, scenario: str) -> Client:
    _, address, account, model = _ADDRESSES[kind]
    bound = _ANSWER_BYTES * (4 if scenario == Scenario.SPLIT else 1)
    return Client(kind, address, account, model, secrets.token_urlsafe(24), max_answer_bytes=bound)


def _rig(kind: str, stack: AsyncExitStack, patch: pytest.MonkeyPatch) -> Start:
    async def start(scenario: str) -> DecisionUnderTest:
        if scenario == Scenario.PRIVATE_ADDRESS:

            def refusing(_: bool, **options: Any) -> aiohttp.TCPConnector:
                options.pop("ttl_dns_cache", None)
                return aiohttp.TCPConnector(resolver=_Refusing(), **options)

            patch.setattr(transport, "guarded_connector", refusing)
            return DecisionUnderTest(_client(kind, scenario), list)
        # A kind's fixture folder holds only the scenarios it answers.
        exchanges = load(f"systemone/{kind}", scenario)
        server = await stack.enter_async_context(
            recorded_at((_ADDRESSES[kind][0],), exchanges, transport)
        )
        return DecisionUnderTest(_client(kind, scenario), lambda: list(server.sent))

    return start


@pytest.fixture
async def rigs() -> AsyncIterator[Callable[[str], Start]]:
    async with AsyncExitStack() as stack:
        with pytest.MonkeyPatch.context() as patch:
            yield lambda kind: _rig(kind, stack, patch)


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("kind", list(_ADDRESSES))
async def test_passes_the_decision_suite(
    kind: str, check: str, rigs: Callable[[str], Start]
) -> None:
    await CHECKS[check](rigs(kind))


def test_every_kind_is_in_the_suite() -> None:
    assert set(_ADDRESSES) == set(KINDS)


# What each kind claims, as SystemOneKind.cs states it (ReadsPictures is PictureWire is not
# None; LocatesInPictures). The suite's picture checks follow these claims, so each kind is
# asked exactly what it says it does.
_CLAIMS = {
    "typesafe": ("assets", True),
    "cloudflare_workers_ai": ("images", False),
    "openrouter": (None, False),
    "microsoft_foundry": (None, False),
    "systemone_compatible": ("images", False),
}


def test_each_kind_claims_what_the_reference_claims() -> None:
    assert {
        name: (kind.picture_wire, kind.locates_pictures) for name, kind in KINDS.items()
    } == _CLAIMS
