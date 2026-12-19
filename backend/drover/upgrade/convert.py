"""Convert a .NET server's stored secrets and Web Push key to this server, once.

Runs after backup.sh has marked the database backed-up. Nothing is converted without that mark and
a backup folder whose checksums still match. Every secret is opened with the .NET key ring, sealed
with this server's vault, opened again and compared, and written back only if the row still holds
what was read, all in one transaction that also records the database as converted. A failure
anywhere rolls the whole of it back: the .NET data stays exactly as it was. Running it again after
it finished does nothing. The Web Push key file is replaced before that commit, with the .NET file
kept beside it, so a crash between the two leaves something the next run finishes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import stat
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import asyncpg
from cryptography.hazmat.primitives.asymmetric import ec

from drover.push.channel import Channel, decode, encode
from drover.upgrade.dataprotection import PUSH_PURPOSE, KeyRing, KeyRingError, is_protected
from drover.upgrade.state import DONE, MARKER_SQL, classify, record
from drover.vault import SecretUnreadable, Vault

_LOG = logging.getLogger("drover.upgrade")
_ZERO = UUID(int=0)
_PUSH_KIND = "web_push_signing_key"
_PUSH_FILE = "web-push-keys"
_KEPT = ".dotnet"
_PUSH_LIMIT = 16384
# The migrations' advisory lock: the upgrade and a migration never run at once.
LOCK = 0x44524F5645520001


# A direct grant stops the walk up the bot tree, so only a space admin may issue one. Rows that
# are direct and issued by a bot are reported and never changed here (cutover/checks.py).
class UpgradeRefused(RuntimeError):
    """The upgrade cannot go on. The message says why and what to do; it never holds data."""


@dataclass(frozen=True, slots=True)
class Result:
    state: str
    sealed: int = 0
    push: str = "none"
    # True only for the run that converted; a later run finds the database done and changes nothing.
    now: bool = False
    # Direct tool grants a bot had issued, which the conversion removed.
    removed_grants: int = 0


def verify_backup(root: Path, name: str) -> None:
    """The backup folder backup.sh named, with every file matching its checksum."""
    if not name or "/" in name or name.startswith("."):
        raise UpgradeRefused("The database names no backup folder.")
    folder = root / name
    sums = folder / "SHA256SUMS"
    if not folder.is_dir() or folder.is_symlink() or not sums.is_file():
        raise UpgradeRefused(
            f"The backup {name} is not on the backup volume, so nothing is converted. Start the "
            "upgrade again: it takes a new backup first."
        )
    listed = set()
    for line in sums.read_text(encoding="utf-8").splitlines():
        expected, _, relative = line.partition("  ")
        path = folder / relative
        if not relative or ".." in Path(relative).parts or path.is_symlink():
            raise UpgradeRefused(f"The backup {name} has an unexpected checksum list.")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() != expected:
            raise UpgradeRefused(f"The backup {name} no longer matches its checksums.")
        listed.add(relative)
    if not {"database.dump", "MANIFEST", "row-counts.txt"} <= listed:
        raise UpgradeRefused(f"The backup {name} is incomplete.")


def _read_private(path: Path, limit: int) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise UpgradeRefused(f"{path.name} is not a file.")
        data = stream.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise UpgradeRefused(f"{path.name} has an unexpected size.")
    return data


def _public(private: bytes) -> str:
    return Channel(ec.derive_private_key(int.from_bytes(private, "big"), ec.SECP256R1()), "").public


def _open_sealed_push(vault: Vault, raw: bytes) -> bytes:
    try:
        private = decode(vault.open(_ZERO, _ZERO, _ZERO, _PUSH_KIND, raw))
    except (SecretUnreadable, ValueError):
        raise UpgradeRefused(
            "The Web Push key file is in this server's form but does not open with its vault key."
        ) from None
    if len(private) != 32:
        raise UpgradeRefused("The Web Push key file does not hold a signing key.")
    return private


def _dotnet_push(ring: KeyRing, raw: bytes) -> tuple[bytes, str]:
    try:
        stored = json.loads(ring.text(raw.decode("ascii"), PUSH_PURPOSE))
    except (KeyRingError, UnicodeDecodeError, json.JSONDecodeError):
        raise UpgradeRefused(
            "The .NET Web Push key file does not open with the .NET key ring beside it."
        ) from None
    secret, public = stored.get("PrivateKey"), stored.get("PublicKey")
    if not isinstance(secret, str) or not isinstance(public, str):
        raise UpgradeRefused("The .NET Web Push key file does not hold a key pair.")
    private = decode(secret)
    if len(private) != 32 or _public(private) != public:
        raise UpgradeRefused("The .NET Web Push key pair does not match itself.")
    return private, public


def convert_push(path: Path, ring: KeyRing, vault: Vault) -> str:
    """Seals the .NET Web Push key under this server's vault in place, keeping the .NET file as
    ``web-push-keys.dotnet``. Phones and browsers that subscribed keep receiving: the key pair is
    the same. Safe to run again at any point."""
    kept = path.with_name(path.name + _KEPT)
    if not os.path.lexists(path):
        return "none"
    raw = _read_private(path, _PUSH_LIMIT)
    if raw.startswith(b"DHV1"):
        private = _open_sealed_push(vault, raw)
        if os.path.lexists(kept):
            _, public = _dotnet_push(ring, _read_private(kept, _PUSH_LIMIT))
            if _public(private) != public:
                raise UpgradeRefused(
                    "The Web Push key file differs from the .NET key pair kept beside it."
                )
        return "kept"
    private, public = _dotnet_push(ring, raw)
    sealed = vault.seal(_ZERO, _ZERO, _ZERO, _PUSH_KIND, encode(private))
    if _public(_open_sealed_push(vault, sealed)) != public:
        raise UpgradeRefused("The sealed Web Push key does not match the .NET key pair.")
    if os.path.lexists(kept):
        if _read_private(kept, _PUSH_LIMIT) != raw:
            raise UpgradeRefused(f"{kept.name} is there already and differs from {path.name}.")
    else:
        os.link(path, kept, follow_symlinks=False)
    draft = path.with_name(f".{path.name}.upgrade")
    if os.path.lexists(draft):
        os.unlink(draft)
    descriptor = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(sealed)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(draft, path)
    folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)
    return "converted"


async def remove_bot_direct_grants(db: asyncpg.Connection[asyncpg.Record]) -> int:
    """Deletes tool grants a bot issued that are marked direct, inside the caller's transaction.

    Only a space admin may issue a direct grant; one a bot issued would keep a tool for a bot
    whatever an admin later narrows above it. Removing it only narrows access, and the verified
    backup keeps the rows. The log names the bots that issued them, never grant contents."""
    present = await db.fetchval(
        """SELECT count(*) = 2 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'tool_grants'
          AND column_name IN ('is_direct', 'granted_by_bot_id')"""
    )
    if not present:
        return 0
    issuers = await db.fetch(
        "DELETE FROM tool_grants WHERE is_direct AND granted_by_bot_id IS NOT NULL "
        "RETURNING granted_by_bot_id"
    )
    if issuers:
        bots = sorted({str(row["granted_by_bot_id"]) for row in issuers})
        _LOG.info(
            "Removed %d direct tool grants issued by a bot, which only a space admin may issue; "
            "the backup keeps them. Issuing bots: %s.",
            len(issuers),
            ", ".join(bots),
        )
    return len(issuers)


async def convert_secrets(
    db: asyncpg.Connection[asyncpg.Record], ring: KeyRing, vault: Vault
) -> int:
    """Rewraps every .NET secret inside the caller's transaction. Rows already in this server's
    form must open with its vault; anything else stops the upgrade."""
    await db.execute("SET LOCAL lock_timeout = '10s'")
    await db.execute("LOCK TABLE secrets IN ACCESS EXCLUSIVE MODE")
    expected = await db.fetchval("SELECT count(*) FROM secrets")
    count = 0
    async for row in db.cursor(
        "SELECT id, space_id, audience_user_id, kind, ciphertext FROM secrets ORDER BY id",
        prefetch=64,
    ):
        identifier, space, audience = row["id"], row["space_id"], row["audience_user_id"]
        kind, data = row["kind"], bytes(row["ciphertext"])
        if is_protected(data):
            try:
                clear = ring.secret(space, identifier, data)
            except KeyRingError:
                raise UpgradeRefused(
                    "A stored secret does not open with the .NET key ring. Nothing was converted. "
                    "Check that the drover-keys volume is the one the .NET server used."
                ) from None
            sealed = vault.seal(space, identifier, audience, kind, clear)
            if vault.open(space, identifier, audience, kind, sealed) != clear:
                raise UpgradeRefused("A converted secret did not read back. Nothing was converted.")
            del clear
            updated = await db.execute(
                "UPDATE secrets SET ciphertext = $1 WHERE id = $2 AND space_id = $3 "
                "AND ciphertext = $4",
                sealed,
                identifier,
                space,
                data,
            )
            if updated != "UPDATE 1":
                raise UpgradeRefused("A secret changed during the upgrade. Nothing was converted.")
        else:
            try:
                vault.open(space, identifier, audience, kind, data)
            except SecretUnreadable:
                raise UpgradeRefused(
                    "A stored secret is in neither server's form, or in this server's form "
                    "under another vault key. Nothing was converted."
                ) from None
        count += 1
    if count != expected:
        raise UpgradeRefused("The secrets changed during the upgrade. Nothing was converted.")
    return count


async def upgrade(
    db: asyncpg.Connection[asyncpg.Record],
    *,
    backup_root: Path,
    load: Callable[[], tuple[KeyRing, Vault, Path]],
    reopen: bool = True,
) -> Result:
    """The whole conversion on a superuser connection. ``load`` reads the .NET key ring, this
    server's vault and the push key path; it is called only once the backup is verified, so the
    caller may drop privileges inside it.

    After a failure ``reopen`` lets the .NET server's role sign in again, for compose, where the
    old container may still be serving. The platform image has already replaced the .NET server,
    so it keeps the role out: nothing can then change the data, and the next start uses the same
    backup instead of taking one more at every restart (backup.sh)."""
    await db.execute("SELECT pg_advisory_lock($1)", LOCK)
    try:
        state = None
        if await db.fetchval("SELECT to_regclass('sys.dotnet_upgrade') IS NOT NULL"):
            state = await db.fetchval("SELECT state FROM sys.dotnet_upgrade")
        if state in DONE:
            return Result(state)
        if state is None:
            initial = await classify(db)
            if initial in ("fresh", "python"):
                # The migrations record it; there is nothing to convert.
                return Result(str(initial))
        if state != "backed-up":
            raise UpgradeRefused(
                "The database holds .NET data and no verified backup of it was taken, so nothing "
                "is converted. With Docker Compose the upgrade-backup service takes it first: "
                "start the upgrade with `docker compose up --build`."
            )
        try:
            name = str(await db.fetchval("SELECT backup FROM sys.dotnet_upgrade") or "")
            verify_backup(backup_root, name)
            ring, vault, push_path = load()
            async with db.transaction():
                # Whatever is still signed in as the application role is the .NET server.
                await db.execute(
                    "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity "
                    "WHERE usename = 'drover_app' AND datname = current_database()"
                )
                removed = await remove_bot_direct_grants(db)
                count = await convert_secrets(db, ring, vault)
                push = convert_push(push_path, ring, vault)
                await db.execute(MARKER_SQL)
                await record(db, "converted", name)
        except BaseException:
            # Nothing was converted: let the .NET server, if it still runs, sign in again.
            if reopen:
                try:
                    await db.execute("ALTER ROLE drover_app LOGIN")
                except (asyncpg.PostgresError, OSError):
                    _LOG.warning("Could not let the .NET server sign in again.")
            raise
        return Result("converted", count, push, now=True, removed_grants=removed)
    finally:
        await db.execute("SELECT pg_advisory_unlock($1)", LOCK)


class Loader:
    """Reads what the conversion needs from the environment."""

    def __init__(self, env: Mapping[str, str]) -> None:
        self.env = env

    def __call__(self) -> tuple[KeyRing, Vault, Path]:
        from drover.vault_protection import KeyProtection

        protection = KeyProtection.load(self.env)
        vault_file = Path(self.env["DROVER_VAULT_KEYS_FILE"])
        ring_folder = Path(self.env.get("DROVER_DOTNET_KEY_RING") or vault_file.parent)
        named = self.env.get("DROVER_PUSH_KEY_FILE")
        push = Path(named) if named else vault_file.parent / _PUSH_FILE
        try:
            ring = KeyRing.load(ring_folder, protection.key)
        except KeyRingError as error:
            raise UpgradeRefused(f"{error}. Nothing was converted.") from None
        if not ring.keys:
            ring_note = f"No .NET key ring is in {ring_folder}"
        else:
            ring_note = f"{len(ring.keys)} .NET keys in {ring_folder}"
        _LOG.info("%s.", ring_note)
        return ring, Vault.load(protection), push
