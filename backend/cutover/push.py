"""Carry the Web Push identity across a rehearsal without exporting a plaintext key."""

import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric import ec

from cutover.vault import Legacy, keyring
from drover.push.channel import Channel, decode
from drover.vault import Vault
from drover.vault_protection import CERTIFICATE, CERTIFICATE_KEY, setting_path

_ZERO = UUID(int=0)


async def rewrap(source: Legacy, vault: Vault, encoded: str) -> bytes:
    raw = await source.transform(_ZERO, _ZERO, decode(encoded.strip()), protect=False, push=True)
    record = json.loads(raw)
    if not isinstance(record, dict) or not isinstance(secret := record.get("PrivateKey"), str):
        raise TypeError("Invalid VAPID key record")
    private = decode(secret)
    if len(private) != 32:
        raise ValueError("Invalid private scalar")
    key = ec.derive_private_key(int.from_bytes(private, "big"), ec.SECP256R1())
    if Channel(key, "").public != record.get("PublicKey"):
        raise ValueError("Inconsistent VAPID key pair")
    return vault.seal(_ZERO, _ZERO, _ZERO, "web_push_signing_key", secret)


def publish(output: Path, sealed: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=output.parent) as file:
        file.write(sealed)
        file.flush()
        os.fsync(file.fileno())
        os.link(file.name, output)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--framework", required=True, type=Path)
    parser.add_argument("--ring", required=True, type=Path)
    # The reference server's own settings name the ring's certificate unless given here.
    parser.add_argument("--certificate", type=Path, default=setting_path(CERTIFICATE))
    parser.add_argument("--private-key", type=Path, default=setting_path(CERTIFICATE_KEY))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    async with keyring(
        args.framework, args.ring, certificate=args.certificate, private=args.private_key
    ) as source:
        previous = await asyncio.to_thread(
            (args.ring / "web-push-keys").read_text, encoding="ascii"
        )
        sealed = await rewrap(source, Vault.load(), previous)
    await asyncio.to_thread(publish, args.output, sealed)


if __name__ == "__main__":
    asyncio.run(main())
