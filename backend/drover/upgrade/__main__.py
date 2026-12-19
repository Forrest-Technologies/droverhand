"""python -m drover.upgrade: the conversion step of the upgrade from the .NET server.

Started by compose.yaml (service upgrade) as root with only the capabilities to read the password
and backup files and to change user: it reads the superuser password, connects, checks the backup,
then runs as the owner of the key folder (the server's own account) for everything else.
"""

import asyncio
import logging
import os
import sys
from pathlib import Path

import asyncpg

from drover.config import Database
from drover.upgrade.convert import Loader, UpgradeRefused, upgrade
from drover.upgrade.dataprotection import KeyRing
from drover.vault import Vault
from drover.vault_protection import KeyProtectionError

_LOG = logging.getLogger("drover.upgrade")


def _as_key_owner(env: os._Environ[str]) -> tuple[KeyRing, Vault, Path]:
    folder = Path(env["DROVER_VAULT_KEYS_FILE"]).parent
    owner = folder.stat()
    if os.geteuid() == 0 and owner.st_uid != 0:
        os.setgroups([])
        os.setgid(owner.st_gid)
        os.setuid(owner.st_uid)
    return Loader(env)()


async def run() -> int:
    env = os.environ
    config = Database.load("postgres")
    db = await asyncpg.connect(config.dsn(), timeout=max(config.timeout, 10))
    try:
        result = await upgrade(
            db,
            backup_root=Path(env.get("DROVER_UPGRADE_BACKUP", "/backup")),
            load=lambda: _as_key_owner(env),
        )
    finally:
        await db.close()
    if result.now:
        _LOG.info(
            "Upgraded from the .NET server: %d stored secrets now open with this server's vault; "
            "Web Push key %s. Sign-ins and paired devices start again; everything else is kept.",
            result.secrets,
            result.push,
        )
    else:
        _LOG.info("Nothing to convert (%s).", result.state)
    return 0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    try:
        code = asyncio.run(run())
    except UpgradeRefused as refused:
        _LOG.error("The upgrade from the .NET server stopped: %s", refused)
        code = 1
    except KeyProtectionError as error:
        _LOG.error("The upgrade from the .NET server stopped: %s Nothing was converted.", error)
        code = 1
    except (KeyError, OSError, ValueError, asyncpg.PostgresError) as failure:
        # The type only: a message could carry a path or a value.
        _LOG.error(
            "The upgrade from the .NET server stopped (%s). Nothing was converted.",
            type(failure).__name__,
        )
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
