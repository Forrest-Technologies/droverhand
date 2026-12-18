"""Load explicit operator settings. Error messages name settings, never values."""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from drover.accounts.credentials import Tickets


def secret(setting: str) -> str:
    value, path = os.getenv(setting), os.getenv(setting + "File")
    if bool(value) == bool(path):
        raise ValueError(f"Supply exactly one of {setting} and {setting}File")
    if path:
        value = Path(path).read_text(encoding="utf-8")
    if not value or not value.strip():
        raise ValueError(f"Empty {setting}")
    return value.strip()


@dataclass(frozen=True, slots=True)
class Database:
    host: str
    port: int
    name: str
    ssl: str
    timeout: int
    password: str = field(repr=False)
    role: str

    @classmethod
    def load(cls, role: str = "drover_app") -> "Database":
        key = {
            "postgres": "Password",
            "drover_owner": "OwnerPassword",
            "drover_app": "AppPassword",
        }[role]
        host = os.environ["Database__Host"]
        port = int(os.getenv("Database__Port", "5432"))
        name = os.getenv("Database__Database", "postgres")
        timeout = int(os.getenv("Database__TimeoutSeconds", "3"))
        mode = os.getenv("Database__SslMode", "Prefer").lower().replace("-", "")
        ssl = {
            "disable": "disable",
            "allow": "allow",
            "prefer": "prefer",
            "require": "require",
            "verifyca": "verify-ca",
            "verifyfull": "verify-full",
        }.get(mode)
        if (
            not re.fullmatch(r"[a-zA-Z0-9._-]+", host)
            or not name
            or not ssl
            or not 1 <= port <= 65535
            or timeout <= 0
        ):
            raise ValueError("Invalid PostgreSQL configuration")
        return cls(host, port, name, ssl, timeout, secret("Database__" + key), role)

    def dsn(self) -> str:
        return (
            f"postgresql://{self.role}:{quote(self.password, safe='')}@{self.host}:"
            f"{self.port}/{quote(self.name, safe='')}?sslmode={self.ssl}"
        )


def runtime_database() -> Database:
    if any(
        os.environ.get(key + suffix)
        for key in (
            "Database__Password",
            "Database__OwnerPassword",
            "ConnectionStrings__DroverOwner",
        )
        for suffix in ("", "File")
    ):
        raise ValueError("Remove all migration credentials from the serving process")
    if os.getenv("DROVER_POLICY", "self_hosted") != "self_hosted" or any(
        name.lower().startswith("drover__policy__") for name in os.environ
    ):
        raise ValueError("Deployment policy overrides require the full policy evaluator")
    return Database.load()


def ticket_keys() -> Tickets:
    path = Path(os.environ["DROVER_TICKET_KEYS_FILE"])
    if path.stat().st_mode & 0o077:
        raise PermissionError("Restrict ticket key access to the service account")
    keys = path.read_bytes().splitlines()
    if not 1 <= len(keys) <= 8:
        raise ValueError("Invalid ticket key count")
    return Tickets(keys)
