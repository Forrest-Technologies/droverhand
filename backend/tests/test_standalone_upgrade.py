"""The platform image (root Dockerfile, last stage): one container that upgrades a .NET database
itself before it serves, where no compose file runs the upgrade services.

The backup here is the real backup.sh with the PostgreSQL tools on PATH, against a database in the
.NET schema state with the .NET-sealed fixtures of test_dotnet_upgrade.py. Which folders count as
persistent is decided from /proc/self/mountinfo, so each test hands in the mount table it means.
"""

from __future__ import annotations

import asyncio
import base64
import os
import stat
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest
import test_dotnet_upgrade as dotnet_case
from conftest import connect_test_database

import drover.upgrade.convert as convert_module
from drover.config import MissingSettingError, accept_reference_names, require_settings
from drover.keys import private_bytes
from drover.standalone import apply_platform_defaults, ensure_keys, prepare, supervise
from drover.upgrade.convert import UpgradeRefused
from drover.upgrade.inplace import NotPersistent, mount_of, require_persistent, upgrade_in_place

_ROOT_ONLY = "22 1 0:21 / / rw,relatime - overlay overlay rw,lowerdir=/l,upperdir=/u,workdir=/w\n"


def _mounts(*volumes: Path, kind: str = "ext4") -> str:
    return _ROOT_ONLY + "".join(
        f"{30 + index} 22 8:1 /volumes/{index} {path} rw,relatime - {kind} /dev/sda1 rw\n"
        for index, path in enumerate(volumes)
    )


# Which folders are persistent.


def test_the_container_layer_and_memory_are_not_persistent_and_a_volume_is() -> None:
    folder = Path("/var/lib/drover/upgrade-backup")
    assert mount_of(folder, _ROOT_ONLY) == ("/", "overlay")
    with pytest.raises(NotPersistent, match="is not a persistent volume"):
        require_persistent(folder, _ROOT_ONLY, purpose="the backup")
    with pytest.raises(NotPersistent):
        require_persistent(folder, _mounts(folder, kind="tmpfs"), purpose="the backup")
    require_persistent(folder, _mounts(folder), purpose="the backup")
    # A volume on a parent folder holds it too; a volume on a sibling does not.
    require_persistent(folder, _mounts(Path("/var/lib/drover")), purpose="the backup")
    with pytest.raises(NotPersistent):
        require_persistent(folder, _mounts(Path("/var/lib/drover/upgrade")), purpose="x")
    # Of two mounts on one folder the later is on top.
    stacked = _mounts(folder) + f"40 22 0:50 / {folder} rw - tmpfs tmpfs rw\n"
    assert mount_of(folder, stacked) == (str(folder), "tmpfs")


# The settings a .NET CapRover app has, and what the image fills in.


def test_a_dotnet_platform_apps_settings_start_this_server() -> None:
    env = {
        "DataProtection__KeyPath": "/data/keys",
        "Files__Path": "/var/lib/drover/files",
        "Database__Host": "srv-captain--drover-db",
        "Database__AppPassword": "x" * 40,
        "Drover__Sandbox__Docker__Endpoint": "tcp://drover-docker-gate:2375",
        "Drover__Models__ClaudeRunner__Address": "http://srv-captain--drover-claude-runner:8080",
    }
    assert apply_platform_defaults(env, lambda: "3f2a9c1d7e5b") == Path("/data/keys")
    accept_reference_names(env)
    require_settings(env)

    assert env["DROVER_VAULT_KEYS_FILE"] == "/data/keys/vault"
    assert env["DROVER_TICKET_KEYS_FILE"] == "/data/keys/tickets"
    assert env["DROVER_EGRESS_KEYS_FILE"] == "/data/keys/egress"
    assert env["DROVER_DOTNET_KEY_RING"] == "/data/keys"
    # As .NET: the egress proxy on 8081, and this container is the one sandbox networks join.
    assert env["DROVER_EGRESS_PORT"] == "8081"
    assert env["DROVER_SERVER_CONTAINER"] == "3f2a9c1d7e5b"
    assert env["Files__Root"] == "/var/lib/drover/files"
    assert env["DROVER_ENGINE_GATE_URL"] == "http://drover-docker-gate:2375"
    assert env["DROVER_CLAUDE_RUNNER_URL"] == "http://srv-captain--drover-claude-runner:8080"
    assert env["DROVER_CELLULAR_SOCKET"] == "/run/drover/cellular.sock"


def test_the_image_defaults_never_replace_a_setting_that_is_given() -> None:
    env = {
        "drover__secretbroker__listen": "false",
        "Drover__Sandbox__Docker__ServerContainer": "drover",
        "DROVER_VAULT_KEYS_FILE": "/elsewhere/vault",
    }
    apply_platform_defaults(env, lambda: "unused")
    assert "DROVER_EGRESS_PORT" not in env
    assert "DROVER_SERVER_CONTAINER" not in env
    assert env["DROVER_VAULT_KEYS_FILE"] == "/elsewhere/vault"
    assert env["DROVER_TICKET_KEYS_FILE"] == "/var/lib/drover/keys/tickets"
    ported = {"Drover__SecretBroker__Port": "9000"}
    apply_platform_defaults(ported, lambda: "unused")
    accept_reference_names(ported)
    assert ported["DROVER_EGRESS_PORT"] == "9000"


def test_a_missing_setting_is_named_and_its_value_never_shown() -> None:
    with pytest.raises(MissingSettingError) as missing:
        require_settings({"Database__AppPasswordFile": "/run/secrets/app"})
    assert str(missing.value) == (
        "Not set: Database__Host (the database server's name). docs/platform-deploy.md lists "
        "every setting."
    )
    with pytest.raises(MissingSettingError, match="Database__AppPassword or"):
        require_settings({"Database__Host": "db", "Database__AppPassword": "  "})
    started = subprocess.run(
        [sys.executable, "-m", "drover"],
        env={"PATH": os.environ.get("PATH", ""), "Database__AppPassword": "y" * 40},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert started.returncode == 1
    assert started.stderr.startswith("Drover startup failed. Not set: Database__Host")
    assert "y" * 40 not in started.stderr


# This server's key files.


def test_missing_keys_are_made_owner_only_and_kept_once_made(tmp_path: Path) -> None:
    env = {"DataProtection__KeyPath": str(tmp_path)}
    apply_platform_defaults(env, lambda: "host")
    with pytest.raises(NotPersistent, match="this server's keys"):
        ensure_keys(env, lambda: _ROOT_ONLY)
    assert not any(tmp_path.iterdir())

    made = ensure_keys(env, lambda: _mounts(tmp_path))

    assert made == ["DROVER_VAULT_KEYS_FILE", "DROVER_TICKET_KEYS_FILE", "DROVER_EGRESS_KEYS_FILE"]
    for name in ("vault", "tickets", "egress"):
        path = tmp_path / name
        assert stat.S_IMODE(path.stat().st_mode) == 0o400
        key = private_bytes(path).strip()
        assert len(base64.urlsafe_b64decode(key)) == 32
    assert sorted(item.name for item in tmp_path.iterdir()) == ["egress", "tickets", "vault"]
    vault = (tmp_path / "vault").read_bytes()
    # Present now, so nothing is made and the folder is not even looked at again.
    assert ensure_keys(env, lambda: _ROOT_ONLY) == []
    assert (tmp_path / "vault").read_bytes() == vault


# The supervisor.


def test_when_one_process_stops_the_other_is_stopped_and_the_container_exits(
    tmp_path: Path,
) -> None:
    marker = tmp_path / "stopped"
    waits = (
        "import signal, sys, time, pathlib\n"
        f"signal.signal(signal.SIGTERM, lambda *a: (pathlib.Path({str(marker)!r}).touch(),"
        " sys.exit(0)))\n"
        "time.sleep(60)\n"
    )
    code = supervise(
        [
            [sys.executable, "-c", waits],
            [sys.executable, "-c", "import time; time.sleep(1); exit(3)"],
        ],
        dict(os.environ),
    )
    assert code == 1
    assert marker.exists()


# The upgrade, against PostgreSQL with the real backup.sh.


def _database_settings(name: str) -> dict[str, str]:
    raw = os.environ.get("DROVER_TEST_POSTGRES", "")
    if not raw.startswith(("postgres://", "postgresql://")):
        pytest.skip("These tests reach the database by URL")
    parts = urlsplit(raw)
    return {
        "Database__Host": parts.hostname or "127.0.0.1",
        "Database__Port": str(parts.port or 5432),
        "Database__Database": name,
        # The development cluster trusts local connections; a value must still be given.
        "Database__Password": parts.password or "unused-by-the-test-cluster",
        "Database__AppPassword": "unused-by-these-tests",
    }


class _Install:
    """A .NET install's volumes: its key ring and Web Push file, and the backup volume."""

    def __init__(self, root: Path, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
        self.keys = root / "keys"
        self.keys.mkdir()
        self.keys.chmod(0o700)
        dotnet_case._write_ring(self.keys)
        push = self.keys / "web-push-keys"
        push.write_text(dotnet_case._PUSH["cipher"], encoding="ascii")
        push.chmod(0o600)
        self.backup = root / "backup"
        self.backup.mkdir(mode=0o700)
        self.env = _database_settings(name) | {
            "DataProtection__KeyPath": str(self.keys),
            "DROVER_UPGRADE_BACKUP": str(self.backup),
        }
        for key, value in self.env.items():
            monkeypatch.setenv(key, value)
        apply_platform_defaults(os.environ, lambda: "host")
        self.volumes = _mounts(self.keys, self.backup)
        ensure_keys(os.environ, lambda: self.volumes)

    def backups(self) -> list[str]:
        return sorted(item.name for item in self.backup.iterdir())

    async def upgrade(self) -> convert_module.Result | None:
        return await upgrade_in_place(os.environ, mountinfo=lambda: self.volumes)


async def _can_sign_in(db: asyncpg.Connection[Any]) -> bool:
    return bool(await db.fetchval("SELECT rolcanlogin FROM pg_roles WHERE rolname = 'drover_app'"))


@pytest.fixture
async def database() -> AsyncIterator[tuple[str, asyncpg.Connection[Any]]]:
    name = "drover_py_" + uuid4().hex
    connection = await dotnet_case._dotnet_database(name)
    try:
        yield name, connection
    finally:
        await connection.close()
        admin = await connect_test_database("postgres")
        try:
            # backup.sh turns drover_app's sign-in off while it works; leave the cluster as found.
            await admin.execute("ALTER ROLE drover_app LOGIN")
            await admin.execute("DROP DATABASE IF EXISTS drover_upgrade_verify WITH (FORCE)")
            await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
        finally:
            await admin.close()


@pytest.fixture
def no_stray_environment() -> Iterator[None]:
    """The start fills in settings on the process environment; put it back as it was."""
    saved = dict(os.environ)
    for name in list(os.environ):
        if name != "DROVER_TEST_POSTGRES" and name.lower().startswith(
            ("drover", "database__", "dataprotection__", "files__")
        ):
            del os.environ[name]
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


@pytest.mark.usefixtures("no_stray_environment")
async def test_a_dotnet_database_is_backed_up_converted_and_marked_once(
    database: tuple[str, asyncpg.Connection[Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, db = database
    await dotnet_case._seed(db)
    install = _Install(tmp_path, name, monkeypatch)

    result = await install.upgrade()

    assert result is not None and (result.state, result.sealed, result.push, result.now) == (
        "converted",
        4,
        "converted",
        True,
    )
    [folder] = install.backups()
    assert folder.startswith("dotnet-")
    backup = install.backup / folder
    assert {"database.dump", "roles.sql", "row-counts.txt", "MANIFEST", "SHA256SUMS"} <= {
        item.name for item in backup.iterdir()
    }
    assert (backup / "keys" / "web-push-keys").read_text(encoding="ascii") == dotnet_case._PUSH[
        "cipher"
    ]
    assert stat.S_IMODE(backup.stat().st_mode) == 0o700
    assert "public.secrets 4" in (backup / "row-counts.txt").read_text(encoding="utf-8")
    assert await db.fetchval("SELECT state FROM sys.dotnet_upgrade") == "converted"
    assert await db.fetchval("SELECT backup FROM sys.dotnet_upgrade") == folder
    assert all(value.startswith(b"DHV1") for value in (await dotnet_case._ciphertexts(db)).values())
    # The application role signs in again, and the migrations may now run.
    assert await _can_sign_in(db)

    # The next start finds nothing to do and takes no second backup.
    assert await install.upgrade() is None
    assert install.backups() == [folder]


@pytest.mark.usefixtures("no_stray_environment")
async def test_two_containers_starting_together_upgrade_once(
    database: tuple[str, asyncpg.Connection[Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, db = database
    await dotnet_case._seed(db)
    install = _Install(tmp_path, name, monkeypatch)

    results = await asyncio.gather(install.upgrade(), install.upgrade())

    assert sorted(result is None for result in results) == [False, True]
    assert len(install.backups()) == 1
    assert await db.fetchval("SELECT state FROM sys.dotnet_upgrade") == "converted"


@pytest.mark.usefixtures("no_stray_environment")
async def test_without_a_persistent_backup_folder_nothing_is_changed(
    database: tuple[str, asyncpg.Connection[Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, db = database
    await dotnet_case._seed(db)
    install = _Install(tmp_path, name, monkeypatch)
    before = await dotnet_case._ciphertexts(db)

    with pytest.raises(NotPersistent, match="backup of the .NET data would be lost"):
        await upgrade_in_place(os.environ, mountinfo=lambda: _mounts(install.keys))

    assert install.backups() == []
    assert await dotnet_case._ciphertexts(db) == before
    assert await db.fetchval("SELECT to_regclass('sys.dotnet_upgrade')") is None
    assert await _can_sign_in(db)


@pytest.mark.usefixtures("no_stray_environment")
async def test_a_backup_volume_without_room_stops_before_anything_changes(
    database: tuple[str, asyncpg.Connection[Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, db = database
    await dotnet_case._seed(db)
    install = _Install(tmp_path, name, monkeypatch)
    before = await dotnet_case._ciphertexts(db)
    # df as a full disk sees it.
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "df").write_text(
        "#!/bin/sh\nprintf 'Filesystem 1024-blocks Used Available Capacity Mounted\\n'"
        "\nprintf '/dev/sda1 100 100 0 100%% /backup\\n'\n"
    )
    (tools / "df").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")

    with pytest.raises(UpgradeRefused, match="backup did not finish"):
        await install.upgrade()

    assert install.backups() == []
    assert await dotnet_case._ciphertexts(db) == before
    assert await _can_sign_in(db)


@pytest.mark.usefixtures("no_stray_environment")
async def test_a_conversion_that_stops_keeps_the_dotnet_role_out_and_reuses_its_backup(
    database: tuple[str, asyncpg.Connection[Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, db = database
    await dotnet_case._seed(db)
    install = _Install(tmp_path, name, monkeypatch)
    before = await dotnet_case._ciphertexts(db)
    convert_push = convert_module.convert_push

    def broken(*args: Any) -> str:
        raise UpgradeRefused("The Web Push key file does not hold a key pair.")

    monkeypatch.setattr(convert_module, "convert_push", broken)
    with pytest.raises(UpgradeRefused, match="key pair"):
        await install.upgrade()
    [folder] = install.backups()
    assert await dotnet_case._ciphertexts(db) == before
    assert await db.fetchval("SELECT state FROM sys.dotnet_upgrade") == "backed-up"
    # The .NET server stays out, so nothing changes the data the backup holds.
    assert not await _can_sign_in(db)

    monkeypatch.setattr(convert_module, "convert_push", convert_push)
    result = await install.upgrade()

    assert result is not None and result.now
    assert install.backups() == [folder]
    assert await _can_sign_in(db)


@pytest.mark.usefixtures("no_stray_environment")
async def test_a_new_database_takes_no_backup_and_needs_no_backup_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = "drover_py_" + uuid4().hex
    admin = await connect_test_database("postgres")
    await admin.execute(f"CREATE DATABASE {name}")
    try:
        for key, value in _database_settings(name).items():
            monkeypatch.setenv(key, value)
        monkeypatch.setenv("DROVER_UPGRADE_BACKUP", str(tmp_path))

        assert await upgrade_in_place(os.environ, mountinfo=lambda: _ROOT_ONLY) is None
        assert await asyncio.to_thread(os.listdir, tmp_path) == []
        # Without the superuser password this process does not try.
        monkeypatch.delenv("Database__Password")
        assert await upgrade_in_place(os.environ, mountinfo=lambda: _ROOT_ONLY) is None
    finally:
        await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
        await admin.close()


@pytest.mark.usefixtures("no_stray_environment")
async def test_the_platform_start_upgrades_with_the_dotnet_apps_own_settings(
    database: tuple[str, asyncpg.Connection[Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """prepare() as the container runs it, given what a .NET CapRover app was given."""
    name, db = database
    await dotnet_case._seed(db)
    keys = tmp_path / "keys"
    keys.mkdir(mode=0o700)
    dotnet_case._write_ring(keys)
    (keys / "web-push-keys").write_text(dotnet_case._PUSH["cipher"], encoding="ascii")
    (keys / "web-push-keys").chmod(0o600)
    backup = tmp_path / "upgrade-backup"
    backup.mkdir(mode=0o700)
    settings = _database_settings(name) | {
        "DataProtection__KeyPath": str(keys),
        "Files__Path": str(tmp_path / "files"),
        "DROVER_UPGRADE_BACKUP": str(backup),
    }
    for key, value in settings.items():
        monkeypatch.setenv(key, value)

    # In a thread, as it runs its own event loop.
    assert await asyncio.to_thread(prepare, os.environ, lambda: _mounts(keys, backup)) == 0

    assert await db.fetchval("SELECT state FROM sys.dotnet_upgrade") == "converted"
    assert {"vault", "tickets", "egress", "web-push-keys", "web-push-keys.dotnet"} <= {
        item.name for item in keys.iterdir()
    }
    assert len(list(backup.iterdir())) == 1


async def test_processes_that_start_together_on_a_new_database_all_migrate() -> None:
    """Several starts at once: database steps and migrations. A migration that builds an index
    concurrently waits for every transaction older than it, so a start that waits for the lock
    inside one statement deadlocks with it; the lock is waited for between statements."""
    from drover import schema

    name = "drover_py_" + uuid4().hex
    admin = await connect_test_database("postgres")
    await admin.execute(f"CREATE DATABASE {name}")
    connections = [await connect_test_database(name) for _ in range(5)]
    try:

        async def database_step(connection: asyncpg.Connection[Any]) -> None:
            await schema.configure_database(connection)

        async def migration(connection: asyncpg.Connection[Any]) -> None:
            await connection.execute("SET ROLE drover_owner")
            await schema.migrate(connection)

        await schema.configure_database(connections[0])
        await asyncio.wait_for(
            asyncio.gather(
                *(migration(connection) for connection in connections[:3]),
                *(database_step(connection) for connection in connections[3:]),
            ),
            120,
        )
        db = connections[0]
        assert await db.fetchval("SELECT state FROM sys.dotnet_upgrade") == "fresh"
        assert await db.fetchval("SELECT count(*) FROM sys.python_migrations") == len(
            schema.PYTHON_MIGRATIONS
        )
    finally:
        for connection in connections:
            await connection.close()
        await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
        await admin.close()
