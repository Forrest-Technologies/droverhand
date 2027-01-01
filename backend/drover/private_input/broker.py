"""One process owns each submission. No API returns plaintext, even to the caller."""

import asyncio
import json
import secrets
from contextvars import Context
from dataclasses import dataclass
from datetime import UTC, datetime
from http.client import HTTPSConnection
from time import monotonic

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from drover.private_input.scope import Scope


def _github(scope: Scope, credential: bytearray, expiry: datetime, deadline: float) -> str:
    """One new TLS connection, one GET. No proxy, redirects, retries or provider text."""
    connection = HTTPSConnection("api.github.com", timeout=8)
    try:
        if datetime.now(UTC) >= expiry or monotonic() >= deadline:
            return "expired"
        connection.connect()
        if datetime.now(UTC) >= expiry or monotonic() >= deadline:
            return "expired"
        connection.request(
            "GET",
            scope.prompt.destination.removeprefix("https://api.github.com"),
            headers={
                "Authorization": b"Bearer " + bytes(credential),
                "User-Agent": "DroverHand",
                "Accept": "application/vnd.github+json",
                "Connection": "close",
            },
        )
        response = connection.getresponse()
        if response.status != 200:
            return "unavailable"
        body = response.read(262145)
        if len(body) > 262144:
            return "unavailable"
        runs = json.loads(body)["workflow_runs"]
        if not isinstance(runs, list) or not runs:
            return "unavailable"
        run = runs[0]
        if (
            run.get("repository", {}).get("full_name", "").lower()
            != str(scope.prompt.repository).lower()
        ):
            return "unavailable"
        if run.get("status") in {"in_progress", "queued", "waiting", "requested", "pending"}:
            return "pending"
        if run.get("status") != "completed":
            return "unavailable"
        return {"success": "passed", "failure": "failed", "cancelled": "cancelled"}.get(
            run.get("conclusion"), "unavailable"
        )
    except Exception:  # noqa: BLE001 - discard all transport errors and reflected data.
        return "unavailable"
    finally:
        credential[:] = bytes(len(credential))
        connection.close()


@dataclass(slots=True, repr=False)
class _Entry:
    key: bytearray
    nonce: bytes
    sealed: bytes
    deadline: float
    timer: asyncio.TimerHandle

    def destroy(self) -> None:
        self.timer.cancel()
        self.key[:] = bytes(len(self.key))
        self.sealed = b""


class Broker:
    def __init__(self, capacity: int = 32) -> None:
        self._entries: dict[Scope, _Entry] = {}
        self._capacity = capacity

    def put(self, scope: Scope, expiry: datetime, value: str) -> bool:
        seconds = (expiry - datetime.now(UTC)).total_seconds()
        if seconds <= 0 or scope in self._entries or len(self._entries) >= self._capacity:
            return False
        key = bytearray(AESGCM.generate_key(bit_length=256))
        nonce = secrets.token_bytes(12)
        sealed = AESGCM(key).encrypt(nonce, value.encode("ascii"), scope.context(expiry))
        timer = asyncio.get_running_loop().call_later(seconds, self.drop, scope, context=Context())
        self._entries[scope] = _Entry(key, nonce, sealed, monotonic() + seconds, timer)
        return True

    def drop(self, scope: Scope) -> None:
        if entry := self._entries.pop(scope, None):
            entry.destroy()

    def close(self) -> None:
        for scope in list(self._entries):
            self.drop(scope)

    async def use(self, scope: Scope, expiry: datetime) -> str:
        # No await between removing the only copy, enforcing the deadline and opening it.
        entry = self._entries.pop(scope, None)
        if entry is None:
            return "unavailable"
        try:
            if (
                not scope.prompt.repository
                or datetime.now(UTC) >= expiry
                or monotonic() >= entry.deadline
            ):
                return "expired"
            value = bytearray(
                AESGCM(entry.key).decrypt(entry.nonce, entry.sealed, scope.context(expiry))
            )
        except Exception:  # noqa: BLE001 - never surface crypto or adapter errors.
            return "unavailable"
        finally:
            entry.destroy()
        try:
            return await asyncio.to_thread(_github, scope, value, expiry, entry.deadline)
        except Exception:  # noqa: BLE001 - never surface crypto or adapter errors.
            return "unavailable"
        finally:
            value[:] = bytes(len(value))
