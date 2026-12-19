"""Rewrap existing Drover secrets atomically on an isolated database clone."""

from __future__ import annotations

import argparse
import asyncio
import shutil
import struct
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import asyncpg

from cutover.checks import RehearsalBlockedError, require_none
from drover.config import Database
from drover.vault import Vault
from drover.vault_protection import CERTIFICATE, CERTIFICATE_KEY, setting_path

_MAX = 8 * 1024 * 1024


class Legacy:
    """Length-prefixed, anonymous pipes to the source platform's protector."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process

    async def transform(
        self, space: UUID, identifier: UUID, data: bytes, *, protect: bool, push: bool = False
    ) -> bytes:
        reader, writer = self.process.stdout, self.process.stdin
        if reader is None or writer is None or not 0 < len(data) <= _MAX:
            raise ValueError("Invalid keyring request")
        async with asyncio.timeout(15):
            writer.write(
                struct.pack(
                    "<B16s16sI",
                    (2 if protect else 1) + (2 if push else 0),
                    space.bytes_le,
                    identifier.bytes_le,
                    len(data),
                )
            )
            writer.write(data)
            await writer.drain()
            size = int.from_bytes(await reader.readexactly(4), "little")
            if not 0 < size <= _MAX:
                raise ValueError("Invalid keyring response")
            return await reader.readexactly(size)


def _arguments(
    framework: Path,
    directory: Path,
    certificate: Path | None,
    private: Path | None,
    create_test_key: bool,
) -> list[str]:
    shell = shutil.which("pwsh")
    if (
        not shell
        or not directory.is_dir()
        or directory.is_symlink()
        or directory.stat().st_mode & 0o077
    ):
        raise PermissionError("A private source key directory and PowerShell are required")
    if private and not certificate:
        raise ValueError("A certificate is required")
    args = [
        shell,
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(Path(__file__).with_name("keyring.ps1")),
        "-FrameworkDirectory",
        str(framework.resolve(strict=True)),
        "-KeyDirectory",
        str(directory.resolve(strict=True)),
    ]
    if certificate:
        args.extend(["-CertificatePath", str(certificate.resolve(strict=True))])
    if private:
        args.extend(["-PrivateKeyPath", str(private.resolve(strict=True))])
    if create_test_key:
        args.append("-CreateTestKey")
    return args


@asynccontextmanager
async def keyring(
    framework: Path,
    directory: Path,
    *,
    certificate: Path | None = None,
    private: Path | None = None,
    create_test_key: bool = False,
) -> AsyncIterator[Legacy]:
    args = await asyncio.to_thread(
        _arguments, framework, directory, certificate, private, create_test_key
    )
    process = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=_MAX,
        env={"HOME": str(Path.home()), "POWERSHELL_TELEMETRY_OPTOUT": "1"},
    )
    try:
        yield Legacy(process)
        if process.stdin:
            process.stdin.write(b"\0")
            await process.stdin.drain()
        async with asyncio.timeout(5):
            if await process.wait():
                raise RuntimeError("Source keyring helper failed")
    finally:
        if process.returncode is None:
            process.kill()
        await process.communicate()


async def convert(
    db: asyncpg.Connection[asyncpg.Record], old: Legacy, new: Vault, *, reverse: bool, apply: bool
) -> int:
    """The caller must supply an offline clone connection with complete row visibility."""
    tx = db.transaction()
    await tx.start()
    try:
        await db.execute("SET LOCAL lock_timeout='3s'")
        await db.execute("SET LOCAL row_security=off")
        await db.execute("LOCK TABLE secrets IN ACCESS EXCLUSIVE MODE")
        if not reverse:
            # A clone with rows the cutover must not carry over fails before anything is
            # rewrapped. Going back to the earlier server is never held up by them.
            await require_none(db)
        expected = await db.fetchval("SELECT count(*) FROM secrets")
        count = 0
        async for row in db.cursor(
            "SELECT id,space_id,audience_user_id,kind,ciphertext FROM secrets ORDER BY id",
            prefetch=8,
        ):
            space, identifier = row["space_id"], row["id"]
            audience, kind, data = row["audience_user_id"], row["kind"], row["ciphertext"]
            if reverse:
                clear = new.open(space, identifier, audience, kind, data).encode()
                sealed = await old.transform(space, identifier, clear, protect=True)
                verified = await old.transform(space, identifier, sealed, protect=False)
            else:
                clear = await old.transform(space, identifier, data, protect=False)
                sealed = new.seal(space, identifier, audience, kind, clear.decode())
                verified = new.open(space, identifier, audience, kind, sealed).encode()
            if clear != verified:
                raise ValueError("Secret verification failed")
            del clear, verified
            updated = await db.execute(
                "UPDATE secrets SET ciphertext=$1 WHERE id=$2 AND space_id=$3 AND ciphertext=$4",
                sealed,
                identifier,
                space,
                data,
            )
            if updated != "UPDATE 1":
                raise ValueError("Secret row changed")
            count += 1
        if count != expected:
            raise ValueError("Secret count mismatch")
    except BaseException:
        await tx.rollback()
        raise
    if apply:
        await tx.commit()
    else:
        await tx.rollback()
    return count


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--framework", required=True, type=Path)
    parser.add_argument("--ring", required=True, type=Path)
    # The reference server's own settings name the ring's certificate unless given here.
    parser.add_argument("--certificate", type=Path, default=setting_path(CERTIFICATE))
    parser.add_argument("--private-key", type=Path, default=setting_path(CERTIFICATE_KEY))
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--apply-to-clone", action="store_true")
    parser.add_argument("--clone-name", required=True)
    args = parser.parse_args()
    config = Database.load("postgres")
    if config.name != args.clone_name or not config.name.startswith("drover_rehearsal_"):
        raise ValueError("Expected a named rehearsal clone")
    db = await asyncpg.connect(config.dsn())
    try:
        if await db.fetchval("SELECT current_database()") != args.clone_name:
            raise ValueError("Unexpected database")
        async with keyring(
            args.framework, args.ring, certificate=args.certificate, private=args.private_key
        ) as source:
            count = await convert(
                db, source, Vault.load(), reverse=args.reverse, apply=args.apply_to_clone
            )
        print("Committed" if args.apply_to_clone else "Rolled back", count, "verified rows")
    finally:
        await db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RehearsalBlockedError as blocked:
        sys.exit(f"Vault rehearsal failed: {blocked}")
    except (
        KeyError,
        RuntimeError,
        ValueError,
        OSError,
        EOFError,
        asyncpg.PostgresError,
    ) as failure:
        sys.exit(f"Vault rehearsal failed ({type(failure).__name__})")
