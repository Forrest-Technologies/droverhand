"""Credential and settings files of the connector command line program."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Protocol, cast

from drover.connector_cli.errors import ConnectorRefusedError
from drover.connector_cli.models import (
    CliSettings,
    ConnectorCredential,
    json_object,
)


class TokenStore(Protocol):
    async def load(self) -> ConnectorCredential | None: ...

    async def save(self, credential: ConnectorCredential) -> None: ...

    async def delete(self) -> None: ...


def default_config_folder() -> Path:
    """The connector's own settings folder, which no job can reach."""
    override = os.environ.get("DROVER_CONNECTOR_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Roaming"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_CONFIG_HOME")
        root = Path(base) if base else Path.home() / ".config"
    return root / "drover-connector"


class FileTokenStore:
    """Keep the credential in one file only the person's own account can read."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    async def load(self) -> ConnectorCredential | None:
        return await asyncio.to_thread(self._load_sync)

    async def save(self, credential: ConnectorCredential) -> None:
        await asyncio.to_thread(self._save_sync, credential)

    async def delete(self) -> None:
        await asyncio.to_thread(self._delete_sync)

    def _load_sync(self) -> ConnectorCredential | None:
        if not self._path.exists():
            return None
        if os.name != "nt":
            mode = stat.S_IMODE(self._path.stat().st_mode)
            if mode & (stat.S_IRWXG | stat.S_IRWXO):
                raise ConnectorRefusedError(
                    f"Other people on this computer can read {self._path}. "
                    f'Run: chmod 600 "{self._path}", then start the connector again.'
                )
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ConnectorRefusedError(
                "The credential file could not be read. Pair this computer again."
            ) from error
        value = json_object(raw)
        try:
            origin = value["origin"]
            refresh = value["refreshToken"]
            connector_id = value["connectorId"]
            connector_name = value["connectorName"]
            account_name = value["accountName"]
            space_name = value["spaceName"]
        except KeyError as error:
            raise ConnectorRefusedError(
                "The credential file could not be read. Pair this computer again."
            ) from error
        if not all(
            isinstance(item, str)
            for item in (origin, refresh, connector_id, connector_name, account_name, space_name)
        ):
            raise ConnectorRefusedError(
                "The credential file could not be read. Pair this computer again."
            )
        return ConnectorCredential(
            origin=cast("str", origin),
            refresh_token=cast("str", refresh),
            connector_id=cast("str", connector_id),
            connector_name=cast("str", connector_name),
            account_name=cast("str", account_name),
            space_name=cast("str", space_name),
        )

    def _save_sync(self, credential: ConnectorCredential) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(f"{self._path}.new")
        if temporary.exists():
            temporary.unlink()
        payload = {
            "origin": credential.origin,
            "refreshToken": credential.refresh_token,
            "connectorId": credential.connector_id,
            "connectorName": credential.connector_name,
            "accountName": credential.account_name,
            "spaceName": credential.space_name,
        }
        if os.name == "nt":
            descriptor = os.open(
                temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, stat.S_IRUSR | stat.S_IWUSR
            )
            try:
                _restrict_windows_file(temporary)
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    descriptor = -1
                    json.dump(payload, handle, ensure_ascii=False, indent=2)
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
        else:
            descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.fchmod(descriptor, 0o600)
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    descriptor = -1
                    json.dump(payload, handle, ensure_ascii=False, indent=2)
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
        os.replace(temporary, self._path)

    def _delete_sync(self) -> None:
        self._path.unlink(missing_ok=True)


def _restrict_windows_file(path: Path) -> None:
    user = os.environ.get("USERNAME")
    if not user:
        raise ConnectorRefusedError("The current Windows account could not be read.")
    domain = os.environ.get("USERDOMAIN")
    principal = f"{domain}\\{user}" if domain else user
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    icacls = os.path.join(system_root, "System32", "icacls.exe")
    try:
        completed = subprocess.run(  # noqa: S603 - fixed Windows tool, argument list
            [icacls, str(path), "/inheritance:r", "/grant:r", f"{principal}:F"],
            check=False,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as error:
        raise ConnectorRefusedError(
            "The credential file could not be limited to your Windows account."
        ) from error
    if completed.returncode != 0:
        raise ConnectorRefusedError(
            "The credential file could not be limited to your Windows account."
        )


async def load_cli_settings(path: Path) -> CliSettings | None:
    return await asyncio.to_thread(_load_settings_sync, path)


def _load_settings_sync(path: Path) -> CliSettings | None:
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        value = json_object(raw)
        origin = value.get("origin")
        folders = value.get("folders", [])
        if not isinstance(origin, str) or not isinstance(folders, list):
            raise TypeError("settings")
        if not all(isinstance(item, str) for item in folders):
            raise TypeError("settings")
        return CliSettings(origin=origin, folders=tuple(cast("list[str]", folders)))
    except (
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        TypeError,
        ValueError,
        ConnectorRefusedError,
    ) as error:
        raise ConnectorRefusedError(
            "The connector's settings file could not be read. Pair this computer again."
        ) from error


async def save_cli_settings(path: Path, settings: CliSettings) -> None:
    await asyncio.to_thread(_save_settings_sync, path, settings)


def _save_settings_sync(path: Path, settings: CliSettings) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"origin": settings.origin, "folders": list(settings.folders)}
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


async def delete_cli_settings(path: Path) -> None:
    await asyncio.to_thread(_unlink, path)


def _unlink(path: Path) -> None:
    path.unlink(missing_ok=True)
