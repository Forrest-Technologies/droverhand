"""Apps the person chose "Always allow" for, kept on this computer only.

Port of Drover.Connector/AllowedApps.cs. With no file it remembers nothing past this process.
A file that cannot be read allows nothing, so each app asks again.
"""

from __future__ import annotations

import builtins
import json
import logging
import threading
from pathlib import Path

from drover.desktop_screen.limits import ScreenLimits
from drover.desktop_screen.models import AllowedApp

_LOGGER = logging.getLogger(__name__)


class AllowedApps:
    def __init__(
        self, file: str | Path | None = None, logger: logging.Logger | None = None
    ) -> None:
        self._file = Path(file) if file is not None else None
        self._logger = logger or _LOGGER
        self._gate = threading.Lock()
        self._apps: builtins.list[AllowedApp] | None = None

    def list(self) -> builtins.list[AllowedApp]:
        with self._gate:
            return builtins.list(self._apps_locked())

    def remove(self, app_id: str) -> bool:
        identity = ScreenLimits.identity(app_id)
        with self._gate:
            apps = self._apps_locked()
            kept = [app for app in apps if app.id != identity]
            if len(kept) == len(apps):
                return False
            apps[:] = kept
            self._save_locked()
            return True

    def allows(self, identity: str) -> bool:
        with self._gate:
            return any(app.id == identity for app in self._apps_locked())

    def add(self, identity: str, name: str) -> None:
        with self._gate:
            apps = self._apps_locked()
            if any(app.id == identity for app in apps):
                return
            apps.append(AllowedApp(identity, name))
            self._save_locked()

    def _apps_locked(self) -> builtins.list[AllowedApp]:
        if self._apps is not None:
            return self._apps
        try:
            if self._file is not None and self._file.exists():
                raw: object = json.loads(self._file.read_text(encoding="utf-8"))
                entries = raw if isinstance(raw, list) else []
            else:
                entries = []
            apps: builtins.list[AllowedApp] = []
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                app_id = entry.get("id")
                name = entry.get("name")
                if (
                    isinstance(app_id, str)
                    and isinstance(name, str)
                    and ScreenLimits.identity(app_id) == app_id
                ):
                    apps.append(AllowedApp(app_id, name))
            self._apps = apps
        except (OSError, ValueError, TypeError) as error:
            self._logger.warning(
                "The apps bots may always use could not be read, so each app asks again (%s).",
                type(error).__name__,
            )
            self._apps = []
        return self._apps

    def _save_locked(self) -> None:
        if self._file is None or self._apps is None:
            return
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            payload = [{"id": app.id, "name": app.name} for app in self._apps]
            self._file.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        except OSError as error:
            self._logger.warning(
                "The apps bots may always use could not be saved, so they ask again after a "
                "restart (%s).",
                type(error).__name__,
            )
