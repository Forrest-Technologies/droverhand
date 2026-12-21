"""Optional Idempotency-Key handling for one deliberate chat send."""

from __future__ import annotations

import hashlib
import json
from uuid import UUID

from fastapi import Request

from drover.http import Problem
from drover.threads.cards import Answer
from drover.threads.parts import Quote, Reference

_KEY_REQUIRED = "Idempotency-Key must be one UUID."


def read_request_key(request: Request) -> UUID | None:
    values = request.headers.getlist("idempotency-key")
    if not values:
        return None
    if len(values) != 1:
        raise Problem(400, _KEY_REQUIRED)
    try:
        return UUID(values[0])
    except ValueError:
        raise Problem(400, _KEY_REQUIRED) from None


def send_payload_hash(
    text: str,
    steer: bool,
    files: list[UUID],
    quote: Quote | None,
    answer: Answer | None,
    refs: list[Reference],
) -> bytes:
    payload = {
        "text": text,
        "whenBusy": "steer" if steer else "queue",
        "fileIds": [str(item) for item in files],
        "quote": None
        if quote is None
        else {"threadId": str(quote.threadId), "messageId": str(quote.messageId)},
        "answer": None if answer is None else answer.model_dump(mode="json"),
        "references": [item.model_dump(mode="json") for item in refs],
    }
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(encoded).digest()
