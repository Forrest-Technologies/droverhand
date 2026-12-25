"""Value types the connector CLI shares between its HTTP, loop, and job modules."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import cast

from drover.connector_cli.errors import ConnectorRefusedError

MAX_FILE_BYTES = 1024 * 1024
MAX_LIST_ENTRIES = 1000
MAX_COMMAND_CHARACTERS = 16 * 1024
MAX_PATH_CHARACTERS = 1024


@dataclass(frozen=True, slots=True)
class ConnectorFolder:
    name: str
    path: str


@dataclass(frozen=True, slots=True, repr=False)
class ConnectorCredential:
    origin: str
    refresh_token: str = field(repr=False)
    connector_id: str
    connector_name: str
    account_name: str
    space_name: str

    def __repr__(self) -> str:
        return f"ConnectorCredential {{ {self.connector_name} }}"


@dataclass(frozen=True, slots=True)
class CliSettings:
    origin: str
    folders: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ConnectorSettings:
    folders: tuple[ConnectorFolder, ...]
    agents: tuple[str, ...] = ()
    version: str | None = None
    allow_routines: bool = False
    allow_shared: bool = False


@dataclass(frozen=True, slots=True)
class JobAssignment:
    id: str
    claim_id: str
    kind: str
    request: object
    unattended: bool
    shared: bool
    lease_expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class JobOutcome:
    result: object
    is_error: bool
    picture: bytes | None = field(default=None, repr=False)
    # Takes a picture for the person's conversation, after the bot has its answer.
    frame: Callable[[], Awaitable[bytes | None]] | None = field(
        default=None, repr=False, compare=False
    )


def json_object(value: object) -> dict[str, object]:
    """Read a JSON object from a response body, or refuse with the server-shape sentence."""
    if not isinstance(value, dict):
        raise ConnectorRefusedError("The server's answer was not what it should be.")
    return cast("dict[str, object]", value)


def json_bytes(body: bytes) -> object:
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ConnectorRefusedError("The server's answer was not what it should be.") from error
