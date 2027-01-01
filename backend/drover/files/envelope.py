"""Encrypt remote bytes with a fresh data key bound to the space and file by Vault."""

import base64
import os
from pathlib import Path
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from drover.vault import Vault

_VERSION = b"DHF1"
_KIND = "file_data_key"
_SHARED = UUID(int=0)
_CHUNK = 1024 * 1024
_NONCE = 12
_TAG = 16
_MAX_WRAPPED = 1024
MAX_OVERHEAD = len(_VERSION) + 2 + _MAX_WRAPPED + _NONCE + _TAG


def encrypt(vault: Vault, space: UUID, file: UUID, source: Path, target: Path) -> None:
    key = os.urandom(32)
    nonce = os.urandom(_NONCE)
    wrapped = vault.seal(space, file, _SHARED, _KIND, base64.b64encode(key).decode())
    header = _VERSION + len(wrapped).to_bytes(2) + wrapped + nonce
    cipher = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    cipher.authenticate_additional_data(header)
    with source.open("rb") as data, target.open("xb") as output:
        output.write(header)
        while block := data.read(_CHUNK):
            output.write(cipher.update(block))
        output.write(cipher.finalize())
        output.write(cipher.tag)


def decrypt(vault: Vault, space: UUID, file: UUID, source: Path, target: Path, limit: int) -> None:
    try:
        with source.open("rb") as data, target.open("xb") as output:
            prefix = data.read(len(_VERSION) + 2)
            size = int.from_bytes(prefix[-2:])
            if not prefix.startswith(_VERSION) or not 0 < size <= _MAX_WRAPPED:
                raise ValueError
            wrapped = data.read(size)
            nonce = data.read(_NONCE)
            header = prefix + wrapped + nonce
            remaining = source.stat().st_size - len(header) - _TAG
            if not 0 <= remaining <= limit:
                raise ValueError
            key = base64.b64decode(vault.open(space, file, _SHARED, _KIND, wrapped), validate=True)
            cipher = Cipher(algorithms.AES(key), modes.GCM(nonce)).decryptor()
            cipher.authenticate_additional_data(header)
            while remaining:
                block = data.read(min(remaining, _CHUNK))
                if not block:
                    raise ValueError
                remaining -= len(block)
                output.write(cipher.update(block))
            output.write(cipher.finalize_with_tag(data.read(_TAG)))
    except (ValueError, InvalidTag):
        target.unlink(missing_ok=True)
        raise OSError("Stored file could not be verified.") from None
