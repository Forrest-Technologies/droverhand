"""The platform image's entry point (the root Dockerfile's last stage): one container, no compose.

A platform such as CapRover builds the root Dockerfile, runs one container per app and nothing
before it. The .NET server ran there as one process. This does what compose.yaml's one-shot
services do, then runs the API and the worker side by side:

1. Accepts the .NET server's setting names (accept_reference_names) after filling in what this
   image's own layout implies: the key files in the DataProtection__KeyPath folder beside the
   .NET key ring, the sandbox egress proxy on 8081 as .NET had it, this container as the one the
   sandbox networks join (the .NET default), and the API-worker sockets.
2. Creates this server's key files when they are missing, as compose's init service does, and
   only on a persistent volume.
3. Backs up and converts a .NET database once (drover.upgrade.inplace).
4. Starts ``python -m drover --worker`` and ``python -m drover``; when either stops, stops the
   other and exits, so the platform restarts the container.

Given arguments (``--initialize-database``, ``--reset-password EMAIL``), it does steps 1 to 3 and
then runs ``python -m drover`` with them instead of step 4.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import os
import signal
import socket
import subprocess
import sys
from collections.abc import Callable, MutableMapping
from pathlib import Path
from types import FrameType
from typing import Final

import asyncpg

from drover.config import (
    MissingSettingError,
    ReferenceSettingError,
    accept_reference_names,
    require_settings,
)
from drover.upgrade.convert import UpgradeRefused
from drover.upgrade.inplace import NotPersistent, require_persistent, upgrade_in_place
from drover.vault_protection import CERTIFICATE, KeyProtectionError, protect, setting_path

_LOG = logging.getLogger("drover.standalone")
KEY_FOLDER: Final = "/var/lib/drover/keys"
_KEY_FILES: Final = (
    ("DROVER_VAULT_KEYS_FILE", "vault"),
    ("DROVER_TICKET_KEYS_FILE", "tickets"),
    ("DROVER_EGRESS_KEYS_FILE", "egress"),
)
# How long the second process has to finish after the first stopped: the API's graceful 30 s.
_STOP_SECONDS: Final = 35


def _given(env: MutableMapping[str, str], name: str) -> str | None:
    found = [value for key, value in env.items() if key.lower() == name.lower()]
    return found[0] if found else None


def apply_platform_defaults(
    env: MutableMapping[str, str], hostname: Callable[[], str] = socket.gethostname
) -> Path:
    """Fills in the settings this image's layout implies, never over one that is set, and returns
    the key folder. The .NET names are honored where they decide the same thing."""
    folder = Path(_given(env, "DataProtection__KeyPath") or KEY_FOLDER)
    for setting, name in _KEY_FILES:
        env.setdefault(setting, str(folder / name))
    # The .NET key ring is read from the same folder by the one-time upgrade.
    env.setdefault("DROVER_DOTNET_KEY_RING", str(folder))
    listen = (_given(env, "Drover__SecretBroker__Listen") or "true").strip().lower()
    if (
        "DROVER_EGRESS_PORT" not in env
        and _given(env, "Drover__SecretBroker__Port") is None
        and listen != "false"
    ):
        env["DROVER_EGRESS_PORT"] = "8081"
    if _given(env, "Drover__Sandbox__Docker__ServerContainer") is None:
        env.setdefault("DROVER_SERVER_CONTAINER", hostname())
    env.setdefault("DROVER_CELLULAR_SOCKET", "/run/drover/cellular.sock")
    env.setdefault("DROVER_PICTURE_SOCKET", "/run/drover/pictures.sock")
    return folder


def ensure_keys(env: MutableMapping[str, str], mountinfo: Callable[[], str]) -> list[str]:
    """Creates each of this server's key files that is missing, owner-only, and returns the
    settings it created a file for. A file another container made first is kept. With a
    certificate configured the new key is written protected by it."""
    missing = [
        (setting, Path(env[setting]))
        for setting, _ in _KEY_FILES
        if not os.path.lexists(env[setting])
    ]
    if not missing:
        return []
    for folder in {path.parent for _, path in missing}:
        require_persistent(folder, mountinfo(), purpose="this server's keys")
    certificate = setting_path(CERTIFICATE) if _given(env, CERTIFICATE) else None
    created = []
    for setting, path in missing:
        line = base64.urlsafe_b64encode(os.urandom(32)) + b"\n"
        content = protect(certificate.read_bytes(), line) if certificate else line
        draft = path.with_name(f".{path.name}.{os.getpid()}.new")
        descriptor = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(draft, path)
                created.append(setting)
            except FileExistsError:
                pass
        finally:
            os.unlink(draft)
    return created


def _mountinfo() -> str:
    return Path("/proc/self/mountinfo").read_text(encoding="utf-8")


def prepare(env: MutableMapping[str, str], mountinfo: Callable[[], str] = _mountinfo) -> int:
    """Steps 1 to 3. 0 when the processes may start; otherwise the reason is logged."""
    try:
        apply_platform_defaults(env)
        accept_reference_names(env)
        require_settings(env)
        for setting in ensure_keys(env, mountinfo):
            _LOG.info("Created %s, this server's new key file, on the keys volume.", setting)
        result = asyncio.run(upgrade_in_place(env, mountinfo=mountinfo))
    except (MissingSettingError, ReferenceSettingError, KeyProtectionError, NotPersistent) as error:
        _LOG.error("Drover startup failed. %s", error)
        return 1
    except UpgradeRefused as refused:
        _LOG.error("The upgrade from the .NET server stopped: %s", refused)
        return 1
    except (KeyError, OSError, ValueError, asyncpg.PostgresError) as failure:
        # The type only: a message could carry a path or a value.
        _LOG.error(
            "Drover startup failed (%s) before the upgrade from the .NET server finished. "
            "Nothing was converted. Check the database settings and the volumes.",
            type(failure).__name__,
        )
        return 1
    if result is not None and result.now:
        _LOG.info(
            "Upgraded from the .NET server: %d stored secrets now open with this server's vault; "
            "Web Push key %s. Sign-ins and paired devices start again; everything else is kept.",
            result.sealed,
            result.push,
        )
    return 0


def supervise(commands: list[list[str]], env: MutableMapping[str, str]) -> int:
    """Runs the processes until one stops or a stop signal comes, then stops the rest."""
    processes = [subprocess.Popen(command, env=dict(env)) for command in commands]  # noqa: S603
    stopping = False

    def stop(signum: int, frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True
        for process in processes:
            if process.poll() is None:
                process.send_signal(signum)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    first = None
    while first is None:
        try:
            pid, status = os.wait()
        except ChildProcessError:
            break
        first = next((process for process in processes if process.pid == pid), None)
        if first is not None:
            first.returncode = os.waitstatus_to_exitcode(status)
    for process in processes:
        if process.poll() is None:
            process.terminate()
    for process in processes:
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=_STOP_SECONDS)
        if process.poll() is None:
            process.kill()
            process.wait()
    if stopping:
        return 0
    if first is not None:
        _LOG.error(
            "%s stopped (exit %s), so the container stops and the platform starts it again.",
            "The worker" if first is not processes[-1] else "The API",
            first.returncode,
        )
    return 1


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    arguments = sys.argv[1:] if argv is None else argv
    env = os.environ
    if code := prepare(env):
        return code
    python = [sys.executable, "-m", "drover"]
    if arguments:
        return subprocess.call([*python, *arguments], env=dict(env))  # noqa: S603
    return supervise([[*python, "--worker"], python], env)
