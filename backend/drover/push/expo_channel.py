"""Opt-in Expo push HTTP adapter. Fixed addresses, token-only, generic wake-up, no token in logs."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import aiohttp

from drover.providers.transport import OutboundBlockedError, guarded_connector

_LOG = logging.getLogger(__name__)

SEND_ADDRESS = "https://exp.host/--/api/v2/push/send"
RECEIPT_ADDRESS = "https://exp.host/--/api/v2/push/getReceipts"
ALERT_TITLE = "DroverHand"
ALERT_BODY = "Something changed. Open DroverHand to see it."
MAX_TOKEN_LENGTH = 256
MAX_TICKET_LENGTH = 128
MAX_ANSWER_BYTES = 64 * 1024
_PREFIXES = ("ExponentPushToken[", "ExpoPushToken[")

type ExpoPost = Callable[[str, bytes, Mapping[str, str]], Awaitable[tuple[int, bytes]]]


class PushOutcome(StrEnum):
    DELIVERED = "delivered"
    RETRY_LATER = "retry_later"
    SUBSCRIPTION_GONE = "subscription_gone"
    REFUSED = "refused"


@dataclass(frozen=True, slots=True)
class ExpoPushSendResult:
    outcome: PushOutcome
    ticket_id: str | None = None


@dataclass(frozen=True, slots=True)
class ExpoPushReceipt:
    ticket_id: str
    outcome: PushOutcome


class ExpoPushChannelProtocol(Protocol):
    @property
    def kind(self) -> str: ...

    async def send(self, token: str, reference: str | None = None) -> ExpoPushSendResult: ...

    async def read_receipts(self, ticket_ids: Sequence[str]) -> list[ExpoPushReceipt]: ...


def is_well_formed_expo_token(token: str | None) -> bool:
    if not token or len(token) > MAX_TOKEN_LENGTH:
        return False
    for prefix in _PREFIXES:
        if token.startswith(prefix) and token.endswith("]"):
            inner = token[len(prefix) : -1]
            return bool(inner) and all(
                c.isascii() and (c.isalnum() or c in {"_", "-"}) for c in inner
            )
    return False


def is_expo_ticket_id(ticket_id: str | None) -> bool:
    if not ticket_id or len(ticket_id) > MAX_TICKET_LENGTH:
        return False
    return all(c.isascii() and (c.isalnum() or c in {"_", "-"}) for c in ticket_id)


class ExpoPushChannel:
    """Delivers generic wake-ups and reads delivery receipts over Expo's HTTP push API."""

    kind = "expo"

    def __init__(self, post: ExpoPost | None = None) -> None:
        self._post_fn = post

    async def send(self, token: str, reference: str | None = None) -> ExpoPushSendResult:
        if not is_well_formed_expo_token(token):
            return ExpoPushSendResult(PushOutcome.SUBSCRIPTION_GONE, None)
        body: Mapping[str, object] = {
            "to": token,
            "title": ALERT_TITLE,
            "body": ALERT_BODY,
            "sound": "default",
            "priority": "high",
            "data": {"kind": "wake", **({"reference": reference} if reference else {})},
            **({"mutableContent": True} if reference else {}),
        }
        try:
            status, content = await self._post(SEND_ADDRESS, body)
        except OutboundBlockedError:
            _LOG.warning("Expo refused the fixed push address")
            return ExpoPushSendResult(PushOutcome.RETRY_LATER, None)
        except TimeoutError:
            _LOG.warning("Expo did not answer a wake-up in time")
            return ExpoPushSendResult(PushOutcome.RETRY_LATER, None)
        except (aiohttp.ClientError, OSError):
            _LOG.warning("Expo could not be reached for a wake-up")
            return ExpoPushSendResult(PushOutcome.RETRY_LATER, None)
        return _read_send(status, content)

    async def read_receipts(self, ticket_ids: Sequence[str]) -> list[ExpoPushReceipt]:
        seen: set[str] = set()
        ids: list[str] = []
        for ticket_id in ticket_ids:
            if is_expo_ticket_id(ticket_id) and ticket_id not in seen:
                seen.add(ticket_id)
                ids.append(ticket_id)
                if len(ids) == 100:
                    break
        if not ids:
            return []
        try:
            status, content = await self._post(RECEIPT_ADDRESS, {"ids": ids})
        except TimeoutError:
            _LOG.warning("Expo did not answer a receipt request in time")
            return []
        except (OutboundBlockedError, aiohttp.ClientError, OSError):
            _LOG.warning("Expo receipts could not be read")
            return []
        return _read_receipts(status, content, ids)

    async def _post(self, address: str, payload: Mapping[str, object]) -> tuple[int, bytes]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if self._post_fn is not None:
            return await self._post_fn(address, raw, headers)
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(
            connector=guarded_connector(allow_private_network=False),
            timeout=timeout,
            max_line_size=8190,
            max_field_size=8190,
        ) as session:
            async with asyncio.timeout(15):
                async with session.post(
                    address, data=raw, headers=headers, allow_redirects=False
                ) as reply:
                    data = bytearray()
                    async for chunk in reply.content.iter_chunked(MAX_ANSWER_BYTES):
                        data.extend(chunk)
                        if len(data) > MAX_ANSWER_BYTES:
                            break
                    return reply.status, bytes(data)


def _read_json(content: bytes) -> dict[str, object] | None:
    if len(content) > MAX_ANSWER_BYTES:
        _LOG.warning("Expo answered with more than this server reads")
        return None
    try:
        parsed = json.loads(content)
    except ValueError:
        _LOG.warning("Expo answered with text this server does not read as JSON")
        return None
    return parsed if isinstance(parsed, dict) else None


def _read_send(status: int, content: bytes) -> ExpoPushSendResult:
    if status == 429 or status >= 500:
        _LOG.warning("Expo answered %d to a wake-up; it will be tried again", status)
        return ExpoPushSendResult(PushOutcome.RETRY_LATER, None)
    if status in {400, 401, 403}:
        _LOG.warning("Expo refused a wake-up with %d", status)
        return ExpoPushSendResult(PushOutcome.REFUSED)
    if not (200 <= status < 300):
        _LOG.warning("Expo refused a wake-up with %d", status)
        return ExpoPushSendResult(PushOutcome.RETRY_LATER, None)
    parsed = _read_json(content)
    if parsed is None:
        return ExpoPushSendResult(PushOutcome.RETRY_LATER, None)
    ticket = _extract_ticket(parsed)
    if ticket is None:
        _LOG.warning("Expo answered a wake-up in a form this server does not read")
        return ExpoPushSendResult(PushOutcome.RETRY_LATER, None)
    return _outcome_from_ticket(ticket)


def _read_receipts(status: int, content: bytes, asked: list[str]) -> list[ExpoPushReceipt]:
    if not (200 <= status < 300):
        _LOG.warning("Expo answered %d to a receipt request", status)
        return []
    parsed = _read_json(content)
    if parsed is None:
        return []
    data = parsed.get("data")
    if not isinstance(data, dict):
        return []
    receipts: list[ExpoPushReceipt] = []
    for ticket_id in asked:
        entry = data.get(ticket_id)
        if not isinstance(entry, dict):
            continue
        receipts.append(ExpoPushReceipt(ticket_id, _outcome_from_receipt(entry)))
    return receipts


def _extract_ticket(root: dict[str, object]) -> dict[str, object] | None:
    data = root.get("data")
    if isinstance(data, dict):
        return data
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
        return data[0]
    return None


def _error_code(element: dict[str, object]) -> str | None:
    details = element.get("details")
    if isinstance(details, dict):
        error = details.get("error")
        if isinstance(error, str):
            return error
    return None


def _outcome_from_ticket(ticket: dict[str, object]) -> ExpoPushSendResult:
    status = ticket.get("status")
    if status == "ok":
        raw_id = ticket.get("id")
        ticket_id = raw_id if isinstance(raw_id, str) and is_expo_ticket_id(raw_id) else None
        return ExpoPushSendResult(PushOutcome.DELIVERED, ticket_id)
    code = _error_code(ticket)
    if code == "DeviceNotRegistered":
        _LOG.info("Expo reported a device as gone")
        return ExpoPushSendResult(PushOutcome.SUBSCRIPTION_GONE, None)
    if code == "InvalidCredentials":
        _LOG.warning("Expo refused a wake-up because of invalid credentials")
        return ExpoPushSendResult(PushOutcome.REFUSED)
    _LOG.warning("Expo returned ticket status %s", status if isinstance(status, str) else "missing")
    return ExpoPushSendResult(PushOutcome.RETRY_LATER, None)


def _outcome_from_receipt(receipt: dict[str, object]) -> PushOutcome:
    status = receipt.get("status")
    if status == "ok":
        return PushOutcome.DELIVERED
    if _error_code(receipt) == "DeviceNotRegistered":
        _LOG.info("Expo receipt reported a device as gone")
        return PushOutcome.SUBSCRIPTION_GONE
    _LOG.warning("Expo receipt status %s", status if isinstance(status, str) else "missing")
    return PushOutcome.RETRY_LATER
