"""Offline conformance tests for ExpoPushChannel against the recorded fixtures."""

from __future__ import annotations

import json
import logging
import secrets
from collections.abc import Mapping
from pathlib import Path

import pytest

from drover.providers.transport import OutboundBlockedError
from drover.push.expo_channel import (
    ALERT_BODY,
    ALERT_TITLE,
    MAX_ANSWER_BYTES,
    RECEIPT_ADDRESS,
    SEND_ADDRESS,
    ExpoPost,
    ExpoPushChannel,
    ExpoPushReceipt,
    PushOutcome,
    is_expo_ticket_id,
    is_well_formed_expo_token,
)

FIXTURES = Path(__file__).parent / "fixtures" / "adapters" / "expo-push"


def _fixture_post(name: str, seen: list[tuple[str, bytes]]) -> ExpoPost:
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    exchanges = list(data["exchanges"])

    async def post(address: str, raw: bytes, headers: Mapping[str, str]) -> tuple[int, bytes]:
        del headers
        seen.append((address, raw))
        exchange = exchanges.pop(0)
        assert exchange["method"] == "POST"
        assert address.endswith(exchange["path"])
        body = exchange.get("body")
        if body is None:
            return int(exchange["status"]), b""
        if isinstance(body, str):
            return int(exchange["status"]), body.encode("utf-8")
        return int(exchange["status"]), json.dumps(body).encode("utf-8")

    return post


def test_token_and_ticket_validation() -> None:
    assert is_well_formed_expo_token("ExponentPushToken[sample-abc_123]")
    assert is_well_formed_expo_token("ExpoPushToken[sample-abc_123]")
    assert not is_well_formed_expo_token("")
    assert not is_well_formed_expo_token("ExponentPushToken[]")
    assert not is_well_formed_expo_token("ExponentPushToken[bad space]")
    assert not is_well_formed_expo_token("not-a-token")
    assert not is_well_formed_expo_token(f"ExponentPushToken[{'a' * 250}]")

    assert is_expo_ticket_id("ticket-sample_1")
    assert not is_expo_ticket_id("")
    assert not is_expo_ticket_id("ticket with space")
    assert not is_expo_ticket_id("a" * 129)


@pytest.mark.asyncio
async def test_send_accepted_fixture_uses_fixed_url_and_generic_payload(
    caplog: pytest.LogCaptureFixture,
) -> None:
    seen: list[tuple[str, bytes]] = []
    push_addr = f"ExponentPushToken[sample-{secrets.token_hex(6)}]"
    channel = ExpoPushChannel(_fixture_post("accepted", seen))
    with caplog.at_level(logging.DEBUG):
        result = await channel.send(push_addr)
    assert result.outcome is PushOutcome.DELIVERED
    assert result.ticket_id == "ticket-sample-1"
    assert len(seen) == 1
    assert seen[0][0] == SEND_ADDRESS
    payload = json.loads(seen[0][1])
    assert payload == {
        "to": push_addr,
        "title": ALERT_TITLE,
        "body": ALERT_BODY,
        "sound": "default",
        "priority": "high",
        "data": {"kind": "wake"},
    }
    assert push_addr not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("gone", PushOutcome.SUBSCRIPTION_GONE),
        ("malformed", PushOutcome.RETRY_LATER),
        ("refused", PushOutcome.REFUSED),
        ("too_many_requests", PushOutcome.RETRY_LATER),
        ("unavailable", PushOutcome.RETRY_LATER),
    ],
)
async def test_send_error_fixtures(
    fixture: str, expected: PushOutcome, caplog: pytest.LogCaptureFixture
) -> None:
    seen: list[tuple[str, bytes]] = []
    push_addr = f"ExponentPushToken[sample-{fixture}]"
    channel = ExpoPushChannel(_fixture_post(fixture, seen))
    with caplog.at_level(logging.DEBUG):
        result = await channel.send(push_addr)
    assert result.outcome is expected
    assert result.ticket_id is None
    assert push_addr not in caplog.text


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (401, b""),
        (403, b""),
        (200, b'{"data":{"status":"error","details":{"error":"InvalidCredentials"}}}'),
    ],
)
async def test_refused_credentials_are_terminal(status: int, body: bytes) -> None:
    async def post(address: str, raw: bytes, headers: Mapping[str, str]) -> tuple[int, bytes]:
        return status, body

    result = await ExpoPushChannel(post).send("ExponentPushToken[synthetic]")
    assert result.outcome is PushOutcome.REFUSED
    assert result.ticket_id is None


@pytest.mark.asyncio
async def test_send_malformed_token_skips_network() -> None:
    seen: list[tuple[str, bytes]] = []

    async def post(address: str, raw: bytes, headers: Mapping[str, str]) -> tuple[int, bytes]:
        del headers
        seen.append((address, raw))
        return 200, b""

    result = await ExpoPushChannel(post).send("not-a-token")
    assert result.outcome is PushOutcome.SUBSCRIPTION_GONE
    assert not seen


@pytest.mark.asyncio
async def test_send_oversize_and_blocked_responses_retry_later() -> None:
    async def oversize(address: str, raw: bytes, headers: Mapping[str, str]) -> tuple[int, bytes]:
        del address, raw, headers
        return 200, b"{" + b" " * (MAX_ANSWER_BYTES + 10) + b"}"

    result = await ExpoPushChannel(oversize).send("ExponentPushToken[sample-big]")
    assert result.outcome is PushOutcome.RETRY_LATER

    async def blocked(address: str, raw: bytes, headers: Mapping[str, str]) -> tuple[int, bytes]:
        del address, raw, headers
        raise OutboundBlockedError("blocked")

    result = await ExpoPushChannel(blocked).send("ExponentPushToken[sample-blocked]")
    assert result.outcome is PushOutcome.RETRY_LATER


@pytest.mark.asyncio
async def test_receipt_fixtures() -> None:
    seen: list[tuple[str, bytes]] = []
    receipts = await ExpoPushChannel(_fixture_post("receipt_delivered", seen)).read_receipts(
        ["ticket-sample-1"]
    )
    assert receipts == [ExpoPushReceipt("ticket-sample-1", PushOutcome.DELIVERED)]
    assert seen[0][0] == RECEIPT_ADDRESS

    seen.clear()
    receipts = await ExpoPushChannel(_fixture_post("receipt_gone", seen)).read_receipts(
        ["ticket-sample-2"]
    )
    assert receipts == [ExpoPushReceipt("ticket-sample-2", PushOutcome.SUBSCRIPTION_GONE)]

    seen.clear()
    receipts = await ExpoPushChannel(_fixture_post("receipt_mixed", seen)).read_receipts(
        ["ticket-sample-1", "ticket-sample-2"]
    )
    assert receipts == [
        ExpoPushReceipt("ticket-sample-1", PushOutcome.DELIVERED),
        ExpoPushReceipt("ticket-sample-2", PushOutcome.SUBSCRIPTION_GONE),
    ]

    for fixture in ("receipt_pending", "receipt_malformed", "receipt_unavailable"):
        seen.clear()
        receipts = await ExpoPushChannel(_fixture_post(fixture, seen)).read_receipts(
            ["ticket-sample-1"]
        )
        assert receipts == [], fixture


@pytest.mark.asyncio
async def test_mutable_alert_keeps_fallback_and_only_adds_opaque_reference() -> None:
    seen: list[tuple[str, bytes]] = []
    channel = ExpoPushChannel(_fixture_post("accepted", seen))
    ref = secrets.token_urlsafe(40)
    await channel.send(f"ExponentPushToken[sample-{secrets.token_hex(6)}]", ref)
    body = json.loads(seen[0][1])
    assert body["mutableContent"] is True
    assert body["data"] == {"kind": "wake", "reference": ref}
    assert body["title"] == ALERT_TITLE and body["body"] == ALERT_BODY
