"""What the environment sets. A secret comes as a value or as a file, never both."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Self
from urllib.parse import urlsplit

_SHORTEST_KEY: Final = 32


class SettingError(ValueError):
    """A setting is missing or wrong. The message names it and holds no value."""


def _required(env: Mapping[str, str], name: str) -> str:
    if value := env.get(name, "").strip():
        return value
    raise SettingError(f"Set {name}")


def _secret(env: Mapping[str, str], name: str) -> str:
    value, path = env.get(name, "").strip(), env.get(f"{name}_FILE", "").strip()
    if bool(value) == bool(path):
        raise SettingError(f"Set exactly one of {name} and {name}_FILE")
    if path:
        try:
            value = Path(path).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            raise SettingError(f"{name}_FILE cannot be read") from None
    if not value or not value.isascii() or not value.isprintable():
        raise SettingError(f"{name} is empty or holds characters a secret cannot have")
    return value


def _key(env: Mapping[str, str], name: str) -> str:
    value = _secret(env, name)
    if len(value) < _SHORTEST_KEY:
        raise SettingError(f"{name} must have at least {_SHORTEST_KEY} characters")
    return value


def _port(env: Mapping[str, str], name: str, default: int) -> int:
    value = env.get(name, "").strip() or str(default)
    if not value.isdecimal() or not 0 < int(value) < 65_536:
        raise SettingError(f"{name} must be a port number")
    return int(value)


@dataclass(frozen=True, slots=True)
class Settings:
    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)
    api_key: str = field(repr=False)
    """What DroverHand sends as a bearer token."""

    models_url: str
    models_key: str = field(repr=False)
    """DroverHand's private model address and its secret (drover.memory.relay)."""

    bind: str
    listen: int

    @classmethod
    def load(cls, env: Mapping[str, str]) -> Self:
        models_url = _required(env, "MEMORY_MODELS_URL").rstrip("/")
        address = urlsplit(models_url)
        if address.scheme not in ("http", "https") or not address.hostname or address.query:
            raise SettingError("MEMORY_MODELS_URL must be an http or https address")
        return cls(
            _required(env, "MEMORY_DATABASE_HOST"),
            _port(env, "MEMORY_DATABASE_PORT", 5432),
            env.get("MEMORY_DATABASE_NAME", "").strip() or "mem0",
            env.get("MEMORY_DATABASE_USER", "").strip() or "mem0",
            _secret(env, "MEMORY_DATABASE_PASSWORD"),
            _key(env, "MEMORY_API_KEY"),
            models_url,
            _key(env, "MEMORY_MODELS_KEY"),
            env.get("MEMORY_BIND", "").strip() or "127.0.0.1",
            _port(env, "MEMORY_PORT", 8000),
        )
