"""The one-time upgrade from the .NET server where no compose file runs it.

compose.yaml backs up and converts in two services of its own (upgrade-backup, upgrade) that run
before anything else. A platform that builds the root Dockerfile, such as CapRover, runs one
container per app with nothing before it, so the platform image runs the same two steps itself
before it migrates or serves: backup.sh, then convert.upgrade(). Both are the compose steps
unchanged; what is here is only their order, the lock around them, and the checks a platform needs
that a compose volume gives for free.

The advisory lock is the migrations' own (drover.schema.holding_lock), held on one superuser
session for the whole of it. Of
several containers that start together one upgrades; the others wait on the lock and then find the
database converted. A container without the superuser password does not upgrade: its migrations
and its serving process refuse the database until one that has it has finished.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Final

import asyncpg

from drover.config import Database
from drover.schema import holding_lock
from drover.upgrade.convert import Loader, Result, UpgradeRefused, upgrade
from drover.upgrade.state import unconverted

_LOG = logging.getLogger("drover.upgrade")
BACKUP_FOLDER: Final = Path("/var/lib/drover/upgrade-backup")
_BACKUP_SCRIPT: Final = Path(__file__).with_name("backup.sh")
# File systems held in memory. The container's own layer is the mount on /, refused separately.
_FLEETING: Final = frozenset({"tmpfs", "ramfs", "devtmpfs"})

Backup = Callable[[Mapping[str, str]], Awaitable[int]]


def holds_superuser(env: Mapping[str, str]) -> bool:
    return any(
        (env.get(name) or "").strip() for name in ("Database__Password", "Database__PasswordFile")
    )


def mount_of(path: Path, mountinfo: str) -> tuple[str, str]:
    """The mount that holds ``path``, read from /proc/self/mountinfo: its mount point and file
    system type. Of mounts on the same point the last listed is the one on top."""
    target = os.path.normpath(path)
    found = ("/", "")
    for line in mountinfo.splitlines():
        fields, _, after = line.partition(" - ")
        parts, kind = fields.split(), after.split()
        if len(parts) < 5 or not kind:
            continue
        point = parts[4].replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")
        inside = target == point or point == "/" or target.startswith(point.rstrip("/") + "/")
        if inside and len(point) >= len(found[0]):
            found = (point, kind[0])
    return found


class NotPersistent(UpgradeRefused):
    """A folder that must outlive the container is not on a volume that does."""


def require_persistent(path: Path, mountinfo: str, *, purpose: str) -> None:
    """Refuses a folder that is not on a volume of its own that outlives the container."""
    point, kind = mount_of(path, mountinfo)
    if point == "/" or kind in _FLEETING:
        raise NotPersistent(
            f"{path} is not a persistent volume, so {purpose} would be lost with the container. "
            f"Mount a persistent directory at {path} (on CapRover: App Configs, Persistent "
            "Directories), then deploy again. Nothing was changed."
        )


def _mountinfo() -> str:
    return Path("/proc/self/mountinfo").read_text(encoding="utf-8")


async def run_backup(env: Mapping[str, str]) -> int:
    """backup.sh with this process's settings; its output goes to the log as it comes."""
    process = await asyncio.create_subprocess_exec("sh", str(_BACKUP_SCRIPT), env=dict(env))
    return await process.wait()


async def upgrade_in_place(
    env: Mapping[str, str],
    *,
    backup: Backup = run_backup,
    mountinfo: Callable[[], str] = _mountinfo,
) -> Result | None:
    """Backs up and converts a .NET database before anything else touches it. None when this
    process cannot (no superuser password) or there is nothing to do. Raises UpgradeRefused with
    what to do when it stops; the data is then as the .NET server left it."""
    if not holds_superuser(env):
        return None
    config = Database.load("postgres")
    db = await asyncpg.connect(config.dsn(), timeout=max(config.timeout, 10))
    try:
        async with holding_lock(db):
            if not await unconverted(db):
                return None
            root = Path(env.get("DROVER_UPGRADE_BACKUP") or BACKUP_FOLDER)
            require_persistent(root, mountinfo(), purpose="the backup of the .NET data")
            _LOG.info("The database holds data from the .NET server. Backing it up to %s.", root)
            settings = dict(env) | {"DROVER_UPGRADE_BACKUP": str(root)}
            if await backup(settings) != 0:
                raise UpgradeRefused(
                    "The backup did not finish (the lines above say why), so nothing was "
                    "converted and the .NET data is as it was."
                )
            result = await upgrade(db, backup_root=root, load=Loader(env), reopen=False)
            # backup.sh stopped the application role from signing in. compose turns it back on
            # in its database step (roles.sql); here that step comes later, on its own terms.
            await db.execute("ALTER ROLE drover_app LOGIN")
            return result
    finally:
        await db.close()
