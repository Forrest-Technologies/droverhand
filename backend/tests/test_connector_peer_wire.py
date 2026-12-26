"""Pin the boundary between stored jobs, peer claims and partial pilot replies."""

import json
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

import pytest

from drover.connectors.broker import ConnectorBroker, JobResult
from drover.connectors.pilot import (
    PilotComputer,
    PilotContext,
    PreparedPilot,
    _BrokerTransport,
    _exact_action,
)
from drover.connectors.pilot_plan import PilotPlan

_WIRE = json.loads(
    (Path(__file__).parents[2] / "contracts/connectors/pilot.json").read_text(encoding="utf-8")
)


def test_claimed_job_kinds_preserve_ordinary_actions() -> None:
    for job in _WIRE["jobs"]:
        assert ConnectorBroker._wire_kind(job["stored"], job["request"]) == job["claimed"]


class _Peer:
    def __init__(self, reply: object) -> None:
        self.reply = reply
        self.claims: list[tuple[str, object]] = []

    async def queue(
        self,
        space: UUID,
        user: UUID,
        connector: UUID,
        call: UUID,
        kind: str,
        request: object,
        **options: object,
    ) -> UUID:
        self.claims.append((ConnectorBroker._wire_kind(kind, request), request))
        return uuid4()

    async def wait_result(
        self, space: UUID, user: UUID, job: UUID, *, timeout_seconds: float
    ) -> JobResult:
        return JobResult(self.reply, False, False)

    async def ask(
        self,
        space: UUID,
        user: UUID,
        connector: UUID,
        call: UUID,
        kind: str,
        request: object,
        **options: object,
    ) -> JobResult:
        await self.queue(space, user, connector, call, kind, request, **options)
        return JobResult(self.reply, False, False)


@pytest.mark.parametrize("platform", ["android", "windows", "browser"])
@pytest.mark.parametrize("reply", _WIRE["responses"])
async def test_queue_delivery_and_prefix(platform: str, reply: dict[str, object]) -> None:
    context = PilotContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker", 1
    )
    plan = PilotPlan.read(_WIRE["plan"])
    peer = _Peer(reply)
    prepared = PreparedPilot(context, plan, PilotComputer(uuid4(), "Device", platform, "Helper"))
    result = await _BrokerTransport(cast(ConnectorBroker, peer), prepared).batch(
        plan.window, tuple(_exact_action(step) for step in plan.steps)
    )
    # Even an ambiguous response must never cause a second delivery.
    [(kind, payload)] = peer.claims
    assert isinstance(payload, dict)
    assert payload["steps"] == _WIRE["steps"]
    assert not {"goal", "guidance", "plan", "inputs"}.intersection(payload)
    if platform == "browser":
        assert kind == "browser" and payload["action"] == "pilot" and payload["tab"] == 7
        assert payload["botId"] == str(context.bot)
    else:
        assert kind == "screen_queue" and payload["window"] == plan.window
    assert result.ran == reply["ran"]
    assert result.done == (reply["stop"] == "done")
    # A screen's `ambiguous` is a name that fits two controls: that step was not done. A browser's is
    # an input it cannot say was delivered.
    assert result.ambiguous == (reply["stop"] == "ambiguous" and platform == "browser")
    assert result.screen is not None and result.screen.tree == reply["tree"]


@pytest.mark.parametrize(
    ("platform", "expected"),
    [("browser", (1920, 1080)), ("android", (1024, 576))],
)
async def test_initial_read_uses_peer_input_coordinates(
    platform: str, expected: tuple[int, int]
) -> None:
    context = PilotContext(
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "worker", 1
    )
    plan = PilotPlan.read(_WIRE["plan"])
    peer = _Peer(
        {"tree": "Filters", "width": 1024, "height": 576, "cssWidth": 1920, "cssHeight": 1080}
    )
    prepared = PreparedPilot(context, plan, PilotComputer(uuid4(), "Device", platform, "Helper"))
    screen = await _BrokerTransport(cast(ConnectorBroker, peer), prepared).read(plan.window)
    assert (screen.width, screen.height) == expected
