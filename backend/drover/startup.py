"""What the serving process says and decides before it serves a request."""

import secrets
import socket
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import uvicorn

from drover.http import Stopping
from drover.keys import private_bytes
from drover.policy import Policy, held_migration_settings
from drover.schema import StartupMigration
from drover.vault_protection import KeyProtection

if sys.platform != "win32":
    import resource

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_SETTING = "DROVER_SETUP_CODE"
_WILDCARDS = frozenset({"0.0.0.0", "::", ""})  # noqa: S104 - recognized, never bound here


class SettingError(ValueError):
    """A setting the server cannot start with. The message names the setting, never its value."""


@dataclass(frozen=True, slots=True)
class SetupCode:
    """The one-time code that guards first-run setup.

    Generated at start while the server has no users and printed to the log, unless the operator
    supplied one. Every setup request needs it, including one from this machine: a reverse proxy
    or an SSH tunnel on the same host makes a remote request look local.
    """

    value: str = field(repr=False)
    generated: bool

    @classmethod
    def load(cls, env: Mapping[str, str]) -> "SetupCode":
        given, path = env.get(_SETTING), env.get(_SETTING + "File")
        if not given and not path:
            return cls("".join(secrets.choice(_ALPHABET) for _ in range(12)), True)
        if given and path:
            raise SettingError(f"Supply only one of {_SETTING} and {_SETTING}File")
        text = private_bytes(Path(path)).decode("utf-8") if path else given or ""
        code = text.strip().replace("-", "").upper()
        if len(code) < 12 or not code.isascii() or not code.isalnum():
            raise SettingError(f"{_SETTING} must be at least 12 letters and digits")
        return cls(code, False)

    @property
    def display(self) -> str:
        return f"{self.value[:4]}-{self.value[4:8]}-{self.value[8:]}"


def load_policy(env: Mapping[str, str]) -> tuple[Policy, KeyProtection]:
    """The deployment policy, checked against the certificate this server's key files are under.

    Like DeploymentPolicySetup.Validate, KeyRingProtection is met by DataProtection settings;
    here the certificate and its key are also read and matched before the policy is checked, and
    the key files are then read through them, so a server that starts under the rule has its
    keys protected in fact. Every key file is loaded with the protection returned here.
    """
    protection = KeyProtection.load(env)
    return Policy.load(env, protected_keys=protection.protected), protection


MAX_CONNECTIONS = 4096
"""With this many connections open, or requests in progress, uvicorn answers each further request
503, health checks included, so it is set far above what open tabs reach. It is not a cap on
connections: idle keep-alive connections are accepted past it, and a WebSocket upgrade is never
refused by it, though an open socket counts towards it. Live streams get at most half; WebSockets
and connector long polls are outside that half."""
_OTHER_FILES = 1024
"""Open files asked for beside the connections, for everything else: database sessions, attached
files, sandboxes (each may hold 64 proxied connections of two files) and the pipes of child
processes."""
_FEWEST_OTHER_FILES = 256
"""Where the hard limit leaves less, the files still kept from connections."""


def connection_limit() -> int:
    """MAX_CONNECTIONS, or fewer where this process may not open that many files.

    The soft limit is often 1024, or 256 on a Mac, and a process may raise it to its hard limit
    by itself. Past whatever it ends at, a connection cannot be accepted at all, so the server
    stays below that and answers 503 instead.
    """
    if sys.platform == "win32":
        return MAX_CONNECTIONS
    wanted = MAX_CONNECTIONS + _OTHER_FILES
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft == resource.RLIM_INFINITY or soft >= wanted:
        return MAX_CONNECTIONS
    raised = wanted if hard == resource.RLIM_INFINITY else min(wanted, hard)
    if raised > soft:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (raised, hard))
            soft = raised
        except (OSError, ValueError):
            pass  # The limit stays as it was, and the server takes what fits under it.
    return min(MAX_CONNECTIONS, max(soft - _FEWEST_OTHER_FILES, soft // 2))


def server_config(
    app: Callable[..., Any], env: Mapping[str, str], connections: int
) -> uvicorn.Config:
    return uvicorn.Config(
        app,
        host=env.get("DROVER_BIND", "127.0.0.1"),
        port=int(env.get("DROVER_PORT", "8080")),
        # Forwarded headers are read by drover.proxies alone, from named proxies only.
        proxy_headers=False,
        access_log=False,
        server_header=False,
        # h11 refuses a header block past 16 KiB while it is still arriving. uvicorn's "auto" takes
        # httptools wherever it is installed, which has no such limit.
        http="h11",
        limit_concurrency=connections,
        timeout_graceful_shutdown=30,
        # A screen frame is a PNG, compressed already, and several are sent each second to every
        # viewer: deflating them again would hold the event loop for nothing.
        ws_per_message_deflate=False,
    )


def setup_addresses(public_url: str | None, listening: Iterable[tuple[str, int]]) -> list[str]:
    """Each address a person can open: the public one when it is set, otherwise each address the
    server listens on, with a wildcard host read as this machine."""
    try:
        public = urlsplit(public_url or "")
    except ValueError:
        public = urlsplit("")
    if public.scheme in {"http", "https"} and public.netloc:
        return [f"{public.scheme}://{public.netloc}/setup"]
    addresses = []
    for host, port in listening:
        name = "localhost" if host in _WILDCARDS else f"[{host}]" if ":" in host else host
        address = f"http://{name}:{port}/setup"
        if address not in addresses:
            addresses.append(address)
    return addresses


def setup_announcement(code: SetupCode, addresses: Sequence[str]) -> str:
    where = " or ".join(addresses) if addresses else "/setup on this server"
    what = (
        f"the setup code {code.display}"
        if code.generated
        else f"the setup code this server was given in {_SETTING}"
    )
    return f"First-run setup is open. Open {where} and enter {what}\n"


def unused_migration_settings(env: Mapping[str, str], mode: StartupMigration) -> list[str]:
    """The initialization-only settings this process holds and does not use.

    It never uses them, but anyone who breaks into this process gets a way around row-level
    security. When the server applies its own migrations the owner and superuser passwords are
    held for that, and only an owner connection string is still worth an error.
    """
    applies = mode is not StartupMigration.OFF
    return [
        setting
        for setting in held_migration_settings(env)
        if not applies or setting == "ConnectionStrings__DroverOwner"
    ]


def migration_failure(mode: StartupMigration, error: BaseException) -> str:
    # Only the kind of failure and PostgreSQL's code: a message can carry a host, a role or a
    # statement.
    advice = (
        "Check Database__OwnerPassword. On a database that was never initialized the roles do "
        "not exist yet: also give Database__Password (the superuser) once."
        if mode is StartupMigration.OWNER_ONLY
        else "Check Database__Host and the superuser and owner passwords, or run the "
        "--initialize-database step instead."
    )
    state = getattr(error, "sqlstate", None)
    return (
        f"Applying the database migrations at start failed ({type(error).__name__}, SQL state "
        f"{state if isinstance(state, str) else 'none'}). The server did not start. {advice}\n"
    )


class ListeningServer(uvicorn.Server):
    """A server that says where it listens once it does, so the addresses are the real ones."""

    def __init__(
        self,
        config: uvicorn.Config,
        listening: Callable[[list[tuple[str, int]]], None],
        *,
        stopping: Stopping | None = None,
    ) -> None:
        super().__init__(config)
        self._listening = listening
        self._stopping = stopping

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started:
            self._listening(
                [
                    (str(name[0]), int(name[1]))
                    for listener in self.servers
                    for name in (bound.getsockname() for bound in listener.sockets)
                    if isinstance(name, tuple)
                ]
            )

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        # Before the wait for open connections, which cannot end while a stream goes on.
        if self._stopping is not None:
            self._stopping.ask()
        await super().shutdown(sockets=sockets)
