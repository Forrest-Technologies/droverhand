import base64
import hmac
import json
import secrets
import time
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest


def pull() -> dict[str, Any]:
    return dict(
        json.loads((Path(__file__).parent / "fixtures/adapters/forge/pull.json").read_bytes())
    )


def signed(secret: str, body: bytes) -> dict[str, str]:
    return {"x-hub-signature-256": "sha256=" + hmac.digest(secret.encode(), body, "sha256").hex()}


def merge_request() -> dict[str, Any]:
    return dict(
        json.loads(
            (Path(__file__).parent / "fixtures/adapters/forge/merge_request.json").read_bytes()
        )
    )


def install(monkeypatch: pytest.MonkeyPatch, space: UUID) -> bytes:
    key = secrets.token_bytes(32)
    for field, value in {
        "SPACEID": str(space),
        "PROJECTID": "52",
        "PROJECTPATH": "owner/sample",
        "SIGNINGTOKEN": "whsec_" + base64.b64encode(key).decode(),
    }.items():
        monkeypatch.setenv("DROVER__GIT__GITLAB__" + field, value)
    return key


def webhook(key: bytes, body: bytes, age: int = 0) -> dict[str, str]:
    identifier = str(uuid4())
    stamp = str(int(time.time()) - age)
    message = f"{identifier}.{stamp}.".encode() + body
    return {
        "webhook-id": identifier,
        "webhook-timestamp": stamp,
        "webhook-signature": "v1," + base64.b64encode(hmac.digest(key, message, "sha256")).decode(),
    }
