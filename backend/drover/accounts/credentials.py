"""ASP.NET Identity password records and purpose-bound encrypted session tickets."""

import asyncio
import binascii
import hashlib
import hmac
import json
import secrets
import struct
import time
from base64 import b64decode, b64encode
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

type Purpose = Literal["session", "access", "refresh", "browser", "csrf"]
SESSION_SECONDS = 14 * 86400
LIFETIME: dict[Purpose, int] = {
    "session": SESSION_SECONDS,
    "access": 600,
    "refresh": SESSION_SECONDS,
    "browser": 30 * 86400,
    "csrf": SESSION_SECONDS,
}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, 100_000, 32)
    return b64encode(struct.pack(">BIII", 1, 2, 100_000, len(salt)) + salt + derived).decode()


def verify_password(password: str, encoded: str) -> bool:
    if len(encoded) > 1024:
        return False
    try:
        record = b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return False
    if len(record) == 49 and record[0] == 0:
        digest, iterations, salt, expected = "sha1", 1000, record[1:17], record[17:]
    elif len(record) >= 45 and record[0] == 1:
        algorithm, iterations, size = struct.unpack_from(">III", record, 1)
        if algorithm > 2 or not 1 <= iterations <= 2_000_000 or size < 16:
            return False
        digest = ("sha1", "sha256", "sha512")[algorithm]
        salt, expected = record[13 : 13 + size], record[13 + size :]
        if not 16 <= len(expected) <= 64:
            return False
    else:
        return False
    computed = hashlib.pbkdf2_hmac(digest, password.encode(), salt, iterations, len(expected))
    return hmac.compare_digest(expected, computed)


@lru_cache(maxsize=1)
def _decoy() -> str:
    return hash_password(secrets.token_urlsafe(32))


class PasswordChecks:
    def __init__(self) -> None:
        self._slots = asyncio.Semaphore(4)

    async def verify(self, password: str, encoded: str | None) -> bool:
        async with self._slots:
            result = await asyncio.to_thread(lambda: verify_password(password, encoded or _decoy()))
            return encoded is not None and result


@dataclass(frozen=True, slots=True)
class Identity:
    user_id: UUID
    session_id: UUID
    stamp: str = field(repr=False)
    refresh_generation: int = 0


class Tickets:
    def __init__(self, keys: list[bytes]) -> None:
        self._keys = MultiFernet([Fernet(key) for key in keys])

    def issue(self, purpose: Purpose, identity: Identity) -> str:
        payload = f"{purpose}:{identity.user_id.hex}:{identity.session_id.hex}:{identity.stamp}"
        if purpose in {"access", "refresh"}:
            payload += f":{identity.refresh_generation}"
        return self._keys.encrypt(payload.encode()).decode().rstrip("=")

    def read(self, purpose: Purpose, token: str | None) -> Identity | None:
        if not token or len(token) > 4096 or not token.isascii():
            return None
        try:
            plaintext = self._keys.decrypt(
                (token + "=" * (-len(token) % 4)).encode(), ttl=LIFETIME[purpose]
            )
            parts = plaintext.decode().split(":")
            if len(parts) not in {4, 5}:
                return None
            kind, user, session, stamp = parts[:4]
            generation = int(parts[4]) if len(parts) == 5 else 0
            if (
                kind == purpose
                and stamp
                and (purpose in {"access", "refresh"} or len(parts) == 4)
                and 0 <= generation <= 2_147_483_647
            ):
                return Identity(UUID(user), UUID(session), stamp, generation)
        except (InvalidToken, ValueError):
            return None
        return None

    def due_for_renewal(self, token: str) -> bool:
        """Called only after authenticating the session ticket."""
        padded = token + "=" * (-len(token) % 4)
        return time.time() - self._keys.extract_timestamp(padded.encode()) >= 300

    def protect(self, purpose: str, context: tuple[str, ...], payload: bytes) -> str:
        header = json.dumps([purpose, *context], separators=(",", ":")).encode() + b"\0"
        return self._keys.encrypt(header + payload).decode().rstrip("=")

    def unprotect(
        self,
        purpose: str,
        context: tuple[str, ...],
        token: str | None,
        *,
        ttl: int,
        max_length: int = 16_384,
    ) -> bytes | None:
        if not token or len(token) > max_length or not token.isascii():
            return None
        try:
            plaintext = self._keys.decrypt((token + "=" * (-len(token) % 4)).encode(), ttl=ttl)
            header, separator, payload = plaintext.partition(b"\0")
            expected = json.dumps([purpose, *context], separators=(",", ":")).encode()
            if separator and hmac.compare_digest(header, expected):
                return payload
        except InvalidToken:
            return None
        return None
