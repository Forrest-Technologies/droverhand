"""Authenticated, versioned storage for space and user scoped provider secrets."""

import base64
import os
from pathlib import Path
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from drover.data import TenantWork
from drover.vault_protection import KeyProtection

_SHARED = UUID(int=0)
_VERSION = b"DHV1"


class Vault:
    def __init__(self, keys: list[bytes]) -> None:
        if not 1 <= len(keys) <= 8 or any(len(k) != 32 for k in keys):
            raise ValueError("Supply one to eight 256-bit vault keys")
        self._keys = tuple(AESGCM(k) for k in keys)

    @classmethod
    def load(cls, protection: KeyProtection | None = None) -> "Vault":
        """The keys in DROVER_VAULT_KEYS_FILE, through the certificate that protects them if any.

        Without ``protection`` the DataProtection settings are read from the environment.
        """
        if protection is None:
            protection = KeyProtection.load(os.environ)
        path = Path(os.environ["DROVER_VAULT_KEYS_FILE"])
        lines = protection.read("DROVER_VAULT_KEYS_FILE", path)
        return cls([base64.b64decode(line, altchars=b"-_", validate=True) for line in lines])

    @staticmethod
    def _context(space: UUID, secret: UUID, audience: UUID, kind: str) -> bytes:
        return _VERSION + space.bytes + secret.bytes + audience.bytes + kind.encode("ascii")

    def seal(self, space: UUID, secret: UUID, audience: UUID, kind: str, value: str) -> bytes:
        nonce = os.urandom(12)
        context = self._context(space, secret, audience, kind)
        return _VERSION + nonce + self._keys[0].encrypt(nonce, value.encode(), context)

    def open(self, space: UUID, secret: UUID, audience: UUID, kind: str, value: bytes) -> str:
        if len(value) >= 32 and value.startswith(_VERSION):
            context = self._context(space, secret, audience, kind)
            for key in self._keys:
                try:
                    return key.decrypt(value[4:16], value[16:], context).decode()
                except InvalidTag:
                    continue
        raise ValueError("Secret unavailable or requires conversion")

    async def store(
        self,
        work: TenantWork,
        space: UUID,
        user: UUID,
        kind: str,
        value: str,
        *,
        private: bool = False,
    ) -> UUID:
        secret = uuid4()
        audience = user if private else _SHARED
        await work.connection.execute(
            """INSERT INTO secrets
            (id,space_id,audience_user_id,kind,ciphertext,created_by_user_id)
            VALUES($1,$2,$3,$4,$5,$6)""",
            secret,
            space,
            audience,
            kind,
            self.seal(space, secret, audience, kind, value),
            user,
        )
        return secret

    async def reveal(
        self, work: TenantWork, space: UUID, secret: UUID, kind: str, *, audience: UUID = _SHARED
    ) -> str:
        value = await work.connection.fetchval(
            """SELECT ciphertext FROM secrets WHERE
            id=$1 AND space_id=$2 AND kind=$3 AND audience_user_id=$4""",
            secret,
            space,
            kind,
            audience,
        )
        if value is None:
            raise ValueError("Secret unavailable")
        return self.open(space, secret, audience, kind, value)
