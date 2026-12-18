"""Stateless authenticated credentials for the sandbox egress proxy."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from collections.abc import Sequence
from uuid import UUID

_VERSION = b"DHE1"
_PURPOSE = b"Drover.Sandbox.EgressToken.v1\0"
_NONCE_BYTES = 16
_MAC_BYTES = 32


class EgressTokens:
    def __init__(self, keys: Sequence[bytes]) -> None:
        if not 1 <= len(keys) <= 8 or any(len(key) < 32 for key in keys):
            raise ValueError("Supply one to eight egress keys of at least 256 bits.")
        self._keys = tuple(keys)

    def issue(self, sandbox_id: UUID) -> str:
        payload = _VERSION + sandbox_id.bytes + secrets.token_bytes(_NONCE_BYTES)
        mac = hmac.digest(self._keys[0], _PURPOSE + payload, hashlib.sha256)
        return base64.urlsafe_b64encode(payload + mac).rstrip(b"=").decode("ascii")

    def verify(self, sandbox_id: UUID, token: str) -> bool:
        if not token or len(token) > 1024 or not token.isascii():
            return False
        try:
            encoded = token.encode("ascii")
            raw = base64.b64decode(
                encoded + b"=" * (-len(encoded) % 4), altchars=b"-_", validate=True
            )
        except (UnicodeEncodeError, ValueError):
            return False
        if not hmac.compare_digest(encoded, base64.urlsafe_b64encode(raw).rstrip(b"=")):
            return False
        payload_bytes = len(_VERSION) + 16 + _NONCE_BYTES
        if len(raw) != payload_bytes + _MAC_BYTES or not raw.startswith(_VERSION):
            return False
        payload, supplied = raw[:payload_bytes], raw[payload_bytes:]
        if not hmac.compare_digest(payload[len(_VERSION) : len(_VERSION) + 16], sandbox_id.bytes):
            return False
        return any(
            hmac.compare_digest(
                supplied,
                hmac.digest(key, _PURPOSE + payload, hashlib.sha256),
            )
            for key in self._keys
        )
