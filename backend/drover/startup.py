"""What the serving process says and decides before it serves a request."""

import secrets
import socket
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn

from drover.keys import private_bytes
from drover.policy import Policy, held_migration_settings
from drover.schema import StartupMigration
from drover.vault_protection import KeyProtection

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
        self, config: uvicorn.Config, listening: Callable[[list[tuple[str, int]]], None]
    ) -> None:
        super().__init__(config)
        self._listening = listening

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
