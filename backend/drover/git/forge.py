"""Metadata is normalized inside each compiled host. No host payload crosses this boundary."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

Kind = Literal["push", "commit", "open", "closed", "merged", "review", "passed", "failed"]


@dataclass(frozen=True)
class Change:
    kind: Kind
    key: str
    head: str
    at: datetime
    card: int | None = None
    opened: datetime | None = None


@dataclass(frozen=True)
class Delivery:
    name: str
    installation: str
    repository: str
    identity: str
    changes: tuple[Change, ...]


@dataclass(frozen=True)
class Page:
    changes: tuple[Change, ...]
    cursor: int


@dataclass(frozen=True)
class Installation:
    space: UUID
    id: UUID
    name: str
    repository: str


class Forge(Protocol):
    managed: Installation | None
    kind: str

    async def resolve(self, installation: str, name: str) -> str: ...
    async def poll(self, installation: str, name: str, repository: str, cursor: int) -> Page: ...
    def verify(self, headers: Mapping[str, str], body: bytes) -> Delivery: ...


def mentioned(*text: object) -> int | None:
    keys = {
        int(n)
        for part in text
        if isinstance(part, str)
        for n in re.findall(r"(?<![\w-])P-([1-9][0-9]{0,9})(?![\w-])", part)
    }
    return next(iter(keys)) if len(keys) == 1 and max(keys) <= 2147483647 else None
