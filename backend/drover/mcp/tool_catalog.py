"""Ready tool servers a person can connect without typing an address."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal, cast
from urllib.parse import urlsplit
from uuid import UUID

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.mcp.service import ConnectionBody, McpConnections, McpRefresh
from drover.policy import Policy
from drover.providers.transport import OutboundBlockedError, outbound_host

_ID = re.compile(r"^[a-z][a-z0-9-]{1,62}$")
_AUTH = frozenset({"none", "header", "oauth"})
_SCOPE = frozenset({"space", "per_user"})
_TRANSPORT = frozenset({"streamable_http", "sse"})
Auth = Literal["none", "header", "oauth"]
Scope = Literal["space", "per_user"]


@dataclass(frozen=True, slots=True)
class KnownTool:
    name: str
    purpose: str


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    id: str
    name: str
    purpose: str
    publisher: str
    homepage: str
    url: str
    transport: str
    auth: Auth
    credential_scope: Scope
    known_tools: tuple[KnownTool, ...]
    source: Literal["drover", "operator"]
    header_name: str | None = None
    header_hint: str | None = None


class CatalogProblem(ValueError):
    """The catalog file is not one this server will load."""


def _text(value: object, field: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise CatalogProblem(f"The catalog entry has no usable {field}.")
    return value.strip()


def _https(value: object, field: str, *, allow_private: bool) -> str:
    text = _text(value, field, 2048)
    parsed = urlsplit(text)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise CatalogProblem(f"The catalog entry {field} must be an https address.")
    if parsed.query or parsed.fragment:
        raise CatalogProblem(f"The catalog entry {field} cannot carry a query or a fragment.")
    try:
        outbound_host(text, allow_private_network=allow_private)
    except (ValueError, OutboundBlockedError) as failure:
        raise CatalogProblem(
            f"The catalog entry {field} is not an address this server will use."
        ) from failure
    return text


def _entry(
    raw: object, *, source: Literal["drover", "operator"], allow_private: bool
) -> CatalogEntry:
    if not isinstance(raw, dict):
        raise CatalogProblem("A catalog entry must be an object.")
    known = {
        "id",
        "name",
        "purpose",
        "publisher",
        "homepage",
        "url",
        "transport",
        "auth",
        "credentialScope",
        "knownTools",
        "headerName",
        "headerHint",
    }
    extra = set(raw) - known
    if extra:
        raise CatalogProblem(
            f"The catalog entry has a field this server does not know: {min(extra)}."
        )
    identifier = _text(raw.get("id"), "id", 64)
    if not _ID.fullmatch(identifier):
        raise CatalogProblem(f"The catalog entry id {identifier} is not a stable lower-case name.")
    auth = raw.get("auth")
    if auth not in _AUTH:
        raise CatalogProblem(f"The catalog entry {identifier} has an unknown sign-in style.")
    scope = raw.get("credentialScope")
    if scope not in _SCOPE:
        raise CatalogProblem(f"The catalog entry {identifier} has an unknown credential scope.")
    transport = raw.get("transport")
    if transport not in _TRANSPORT:
        raise CatalogProblem(f"The catalog entry {identifier} has an unknown transport.")
    tools_raw = raw.get("knownTools")
    if not isinstance(tools_raw, list):
        raise CatalogProblem(f"The catalog entry {identifier} needs a knownTools list.")
    tools: list[KnownTool] = []
    for item in tools_raw:
        if not isinstance(item, dict) or set(item) - {"name", "purpose"}:
            raise CatalogProblem(f"The catalog entry {identifier} has an unreadable known tool.")
        tools.append(
            KnownTool(
                _text(item.get("name"), "tool name", 80),
                _text(item.get("purpose"), "tool purpose", 160),
            )
        )
    header_name = raw.get("headerName")
    header_hint = raw.get("headerHint")
    if auth == "header":
        header_name = _text(header_name, "header name", 100)
        header_hint = _text(header_hint, "header hint", 160)
    elif header_name is not None or header_hint is not None:
        raise CatalogProblem(f"The catalog entry {identifier} names a header it does not use.")
    return CatalogEntry(
        identifier,
        _text(raw.get("name"), "name", 80),
        _text(raw.get("purpose"), "purpose", 160),
        _text(raw.get("publisher"), "publisher", 80),
        _https(raw.get("homepage"), "homepage", allow_private=True),
        _https(raw.get("url"), "url", allow_private=allow_private),
        str(transport),
        cast(Auth, auth),
        cast(Scope, scope),
        tuple(tools),
        source,
        header_name if isinstance(header_name, str) else None,
        header_hint if isinstance(header_hint, str) else None,
    )


def read_catalog(
    payload: object, *, source: Literal["drover", "operator"], allow_private: bool
) -> tuple[CatalogEntry, ...]:
    if not isinstance(payload, dict) or set(payload) - {"version", "checkedOn", "entries"}:
        raise CatalogProblem("The tool server catalog is not a versioned list of entries.")
    if payload.get("version") != 1:
        raise CatalogProblem("The tool server catalog version is not 1.")
    entries = payload.get("entries")
    if not isinstance(entries, list) or not entries:
        raise CatalogProblem("The tool server catalog has no entries.")
    found: list[CatalogEntry] = []
    seen: set[str] = set()
    for raw in entries:
        entry = _entry(raw, source=source, allow_private=allow_private)
        if entry.id in seen:
            raise CatalogProblem(f"The catalog entry id {entry.id} is used twice.")
        seen.add(entry.id)
        found.append(entry)
    return tuple(found)


@lru_cache(maxsize=1)
def shipped() -> tuple[CatalogEntry, ...]:
    path = Path(__file__).resolve().parents[1] / "catalog" / "tool-servers.json"
    return read_catalog(json.loads(path.read_text()), source="drover", allow_private=False)


def catalog(policy: Policy) -> tuple[CatalogEntry, ...]:
    entries = list(shipped())
    extra = os.environ.get("DROVER_TOOL_CATALOG_EXTRA")
    if extra:
        payload = json.loads(Path(extra).read_text())
        more = read_catalog(
            payload,
            source="operator",
            allow_private=policy.enabled("AllowPrivateAddresses"),
        )
        taken = {entry.id for entry in entries}
        for entry in more:
            if entry.id in taken:
                raise CatalogProblem(f"The catalog entry id {entry.id} is used twice.")
            entries.append(entry)
            taken.add(entry.id)
    return tuple(entries)


def entry_by_id(policy: Policy, entry_id: str) -> CatalogEntry | None:
    return next((entry for entry in catalog(policy) if entry.id == entry_id), None)


def view(entry: CatalogEntry, connected: bool) -> dict[str, object]:
    return {
        "id": entry.id,
        "name": entry.name,
        "purpose": entry.purpose,
        "publisher": entry.publisher,
        "homepage": entry.homepage,
        "auth": entry.auth,
        "credentialScope": entry.credential_scope,
        "headerName": entry.header_name,
        "headerHint": entry.header_hint,
        "knownTools": [{"name": tool.name, "purpose": tool.purpose} for tool in entry.known_tools],
        "source": entry.source,
        "connected": connected,
        "host": urlsplit(entry.url).hostname,
    }


class ToolServerCatalog:
    def __init__(self, pool: DatabasePool, connections: McpConnections, policy: Policy) -> None:
        self._pool = pool
        self._connections = connections
        self._policy = policy

    async def list_entries(
        self, space: UUID, user: UUID, query: str | None
    ) -> list[dict[str, object]]:
        if not self._policy.enabled("AllowToolConnections"):
            raise ValueError("Tool connections are turned off on this server.")
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            rows = await work.connection.fetch(
                "SELECT catalog_entry_id FROM tool_connections WHERE status<>'disabled' AND catalog_entry_id IS NOT NULL"
            )
        connected = {row["catalog_entry_id"] for row in rows}
        needle = (query or "").strip().lower()
        found = []
        for entry in catalog(self._policy):
            hay = f"{entry.name} {entry.purpose} {entry.publisher}".lower()
            if needle and needle not in hay:
                continue
            found.append(view(entry, entry.id in connected))
        return found

    async def connect(
        self,
        space: UUID,
        user: UUID,
        entry_id: str,
        *,
        header_value: str | None,
    ) -> McpRefresh:
        if not self._policy.enabled("AllowToolConnections"):
            raise ValueError("Tool connections are turned off on this server.")
        entry = entry_by_id(self._policy, entry_id)
        if entry is None:
            raise LookupError("There is no such tool server.")
        if entry.auth == "header" and not (header_value or "").strip():
            raise ValueError("Give the header value this tool server needs.")
        if entry.auth != "header" and header_value:
            raise ValueError("This tool server does not take a header value.")
        body = ConnectionBody(
            name=entry.name,
            url=entry.url,
            authKind=entry.auth,
            signInScope=entry.credential_scope,
            headerName=entry.header_name,
            headerValue=header_value,
            trust="untrusted",
            protocolMode="automatic",
        )
        return await self._connections.create(space, user, body, catalog_entry_id=entry.id)
