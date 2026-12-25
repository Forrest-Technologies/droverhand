"""Preview, save, refresh, and call OpenAPI operations as tools."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

import aiohttp

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.mcp.client import ListedTool
from drover.mcp.service import (
    McpConnections,
    McpRefresh,
    _free_slug,
    _is_control,
    _valid_header,
)
from drover.openapi_tools.fetch import fetch_document
from drover.openapi_tools.parser import DocumentProblem, Operation, parse_document
from drover.policy import Policy
from drover.providers.transport import OutboundBlockedError, guarded_connector, outbound_host
from drover.vault import Vault

_BLOCKED = {"authorization", "cookie", "host"}
_UNSAFE_PATH = re.compile(r"[\\/?#@\s]")


class OpenApiConnections:
    def __init__(self, pool: DatabasePool, vault: Vault, policy: Policy) -> None:
        self._pool = pool
        self._vault = vault
        self._policy = policy
        self._mcp = McpConnections(pool, vault, policy)

    async def preview(
        self, space: UUID, user: UUID, *, url: str | None, document: str | None
    ) -> dict[str, object]:
        text, fetched = await self._text(space, user, url, document)
        parsed = parse_document(text, limit=self._policy.limit("MaxApiDocumentBytes"))
        self._bound(parsed)
        return {
            "title": parsed.title,
            "servers": list(parsed.servers),
            "headerName": parsed.header_name,
            "fetchedFrom": fetched,
            "operations": [_preview(item) for item in parsed.operations],
        }

    async def create(
        self,
        space: UUID,
        user: UUID,
        *,
        name: str,
        base_url: str,
        url: str | None,
        document: str | None,
        operations: list[dict[str, object]],
        header_name: str | None,
        header_value: str | None,
    ) -> McpRefresh:
        if not self._policy.enabled("AllowToolConnections"):
            raise ValueError("Tool connections are turned off on this server.")
        name, base_url, header_name, header_value = await self._checked(
            space, user, name, base_url, header_name, header_value
        )
        text, fetched = await self._text(space, user, url, document)
        parsed = parse_document(text, limit=self._policy.limit("MaxApiDocumentBytes"))
        self._bound(parsed)
        picked = _picked(parsed.operations, operations)
        identifier = uuid4()
        digest = hashlib.sha256(text.encode()).hexdigest()
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            slug = await _free_slug(work.connection, name)
            await work.connection.execute(
                """INSERT INTO tool_connections
                   (id,space_id,name,slug,url,transport,auth_kind,credential_scope,oauth,
                    trust,status,protocol_mode,kind)
                   VALUES($1,$2,$3,$4,$5,'streamable_http',$6,$7,NULL,'untrusted','pending',
                          'automatic','openapi')""",
                identifier,
                space,
                name,
                slug,
                base_url,
                "header" if header_value else "none",
                "per_user" if header_value else "space",
            )
            if header_value:
                secret = await self._vault.store(
                    work,
                    space,
                    user,
                    "tool_header",
                    json.dumps({"name": header_name, "value": header_value}),
                    private=True,
                )
                await work.connection.execute(
                    """INSERT INTO tool_connection_credentials
                       (id,space_id,audience_user_id,tool_connection_id,secret_id,status)
                       VALUES($1,$2,$3,$4,$5,'active')""",
                    uuid4(),
                    space,
                    user,
                    identifier,
                    secret,
                )
            await work.connection.execute(
                """INSERT INTO tool_connection_documents
                   (id,space_id,tool_connection_id,document,content_hash,fetched_from,operations)
                   VALUES($1,$2,$3,$4,$5,$6,$7::jsonb)""",
                uuid4(),
                space,
                identifier,
                text,
                digest,
                fetched,
                json.dumps(picked),
            )
            await work.commit()
        return await self.refresh(space, user, identifier)

    async def operations(self, space: UUID, user: UUID, connection_id: UUID) -> dict[str, object]:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT d.document,d.operations,c.url FROM tool_connection_documents d
                    JOIN tool_connections c ON c.id=d.tool_connection_id
                   WHERE c.id=$1 AND c.kind='openapi' AND c.status<>'disabled'""",
                connection_id,
            )
        if row is None:
            raise LookupError("Tool connection not found.")
        parsed = parse_document(row["document"], limit=self._policy.limit("MaxApiDocumentBytes"))
        saved = _saved(row["operations"])
        picked = {str(entry.get("key")): entry for entry in saved}
        listed = []
        for item in parsed.operations:
            view = _preview(item)
            chosen = picked.get(item.key)
            view["picked"] = chosen is not None and item.supported
            if chosen and chosen.get("sensitivity") in {"read", "write"}:
                view["sensitivity"] = chosen["sensitivity"]
            listed.append(view)
        return {
            "title": parsed.title,
            "servers": [row["url"]],
            "headerName": parsed.header_name,
            "operations": listed,
        }

    async def refresh(self, space: UUID, user: UUID, connection_id: UUID) -> McpRefresh:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT d.document,d.operations,d.fetched_from,d.content_hash
                     FROM tool_connection_documents d
                     JOIN tool_connections c ON c.id=d.tool_connection_id
                    WHERE c.id=$1 AND c.kind='openapi' AND c.status<>'disabled'""",
                connection_id,
            )
        if row is None:
            raise LookupError("Tool connection not found.")
        text = row["document"]
        fetched = row["fetched_from"]
        if isinstance(fetched, str) and fetched:
            try:
                private = await self._mcp.private_allowed(space, user)
                text = await fetch_document(
                    fetched, limit=self._policy.limit("MaxApiDocumentBytes"), private=private
                )
            except DocumentProblem as failure:
                return McpRefresh(
                    await self._mcp.get(space, user, connection_id),
                    tuple(await self._mcp.list_tools(space, user, connection_id)),
                    str(failure),
                )
            digest = hashlib.sha256(text.encode()).hexdigest()
            if digest != row["content_hash"]:
                async with TenantScope(
                    self._pool.raw_pool, TenantContext(space, user)
                ).begin() as work:
                    await work.connection.execute(
                        """UPDATE tool_connection_documents
                              SET document=$2,content_hash=$3,updated_at=now()
                            WHERE tool_connection_id=$1""",
                        connection_id,
                        text,
                        digest,
                    )
                    await work.commit()
        parsed = parse_document(text, limit=self._policy.limit("MaxApiDocumentBytes"))
        saved = _saved(row["operations"])
        listed = [
            ListedTool(
                item.name,
                item.summary or item.name,
                item.description,
                item.input_schema,
                {"readOnlyHint": item.claims_read_only},
            )
            for item in parsed.operations
            if item.supported and item.key in {entry.get("key") for entry in saved}
        ]
        added, changed, missing, reviews = await self._mcp._record_listing(
            space, user, connection_id, listed, "openapi", source_kind="openapi"
        )
        missing += await self._mark_missing(
            space, user, connection_id, {tool.name for tool in listed}
        )
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            for entry in saved:
                sensitivity = entry.get("sensitivity")
                if sensitivity in {"read", "write"}:
                    await work.connection.execute(
                        """UPDATE tools SET sensitivity=$3
                            WHERE tool_connection_id=$1 AND name=$2""",
                        connection_id,
                        _name_for(parsed.operations, str(entry.get("key"))),
                        sensitivity,
                    )
            await work.connection.execute(
                """UPDATE tool_connections SET status='ready',last_listed_at=now(),last_error=NULL
                    WHERE id=$1""",
                connection_id,
            )
            await work.commit()
        return McpRefresh(
            await self._mcp.get(space, user, connection_id),
            tuple(await self._mcp.list_tools(space, user, connection_id)),
            None,
            added,
            changed,
            missing,
            reviews,
        )

    async def update_operations(
        self, space: UUID, user: UUID, connection_id: UUID, operations: list[dict[str, object]]
    ) -> McpRefresh:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT d.document FROM tool_connection_documents d
                    JOIN tool_connections c ON c.id=d.tool_connection_id
                   WHERE c.id=$1 AND c.kind='openapi' AND c.status<>'disabled'""",
                connection_id,
            )
            if row is None:
                raise LookupError("Tool connection not found.")
            parsed = parse_document(
                row["document"], limit=self._policy.limit("MaxApiDocumentBytes")
            )
            picked = _picked(parsed.operations, operations)
            await work.connection.execute(
                """UPDATE tool_connection_documents
                      SET operations=$2::jsonb,updated_at=now()
                    WHERE tool_connection_id=$1""",
                connection_id,
                json.dumps(picked),
            )
            await work.commit()
        return await self.refresh(space, user, connection_id)

    async def _text(
        self, space: UUID, user: UUID, url: str | None, document: str | None
    ) -> tuple[str, str | None]:
        if document and document.strip():
            return document, None
        if not url or not url.strip():
            raise DocumentProblem("Give the description as an address or as text.")
        private = await self._mcp.private_allowed(space, user)
        return await fetch_document(
            url.strip(), limit=self._policy.limit("MaxApiDocumentBytes"), private=private
        ), url.strip()

    async def _checked(
        self,
        space: UUID,
        user: UUID,
        name: str,
        base_url: str,
        header_name: str | None,
        header_value: str | None,
    ) -> tuple[str, str, str, str | None]:
        cleaned = name.strip()
        url = base_url.strip()
        parsed = urlsplit(url)
        if not cleaned or len(cleaned) > 200:
            raise ValueError("Give the tool connection a name of up to 200 characters.")
        if len(url) > 2048 or parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("Give the host an http or https address.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("The host address cannot contain credentials, a query, or a fragment.")
        private = await self._mcp.private_allowed(space, user)
        try:
            outbound_host(url, allow_private_network=private)
        except (ValueError, OutboundBlockedError) as failure:
            raise ValueError("This host is not one this server will use.") from failure
        if header_value:
            chosen = header_name or "Authorization"
            if (
                not _valid_header(chosen)
                or len(header_value) > 4096
                or any(_is_control(character) for character in header_value)
            ):
                raise ValueError("Give the connection a safe header name and value.")
            if parsed.scheme != "https" and not self._policy.enabled("AllowPrivateAddresses"):
                raise ValueError("A credentialed connection must use https.")
            return cleaned, url, chosen, header_value
        return cleaned, url, header_name or "Authorization", None

    def _bound(self, parsed: object) -> None:
        operations = getattr(parsed, "operations", ())
        if len(operations) > self._policy.limit("MaxToolsPerConnection"):
            raise DocumentProblem(
                "This description has more operations than this server will keep."
            )

    async def _mark_missing(
        self, space: UUID, user: UUID, connection_id: UUID, keep: set[str]
    ) -> int:
        async with TenantScope(self._pool.raw_pool, TenantContext(space, user)).begin() as work:
            missing = int(
                await work.connection.fetchval(
                    """WITH changed AS (
                         UPDATE tools SET state='missing'
                          WHERE tool_connection_id=$1 AND state<>'missing'
                            AND NOT (name = ANY($2::text[]))
                          RETURNING 1
                       )
                       SELECT count(*) FROM changed""",
                    connection_id,
                    list(keep),
                )
                or 0
            )
            await work.commit()
        return missing


async def call_operation(
    *,
    base_url: str,
    method: str,
    path: str,
    arguments: dict[str, object],
    headers: dict[str, str],
    private: bool,
    limit: int,
) -> tuple[str, bool]:
    raw_extra = arguments.get("headers")
    extra: dict[object, object] = raw_extra if isinstance(raw_extra, dict) else {}
    blocked = {name.lower() for name in headers} | _BLOCKED
    for name in extra:
        lowered = str(name).lower()
        if lowered in blocked or lowered.startswith("x-forwarded-"):
            raise ValueError("This call cannot set that header.")
    target = _url(base_url, path, arguments)
    try:
        outbound_host(target, allow_private_network=private)
    except (ValueError, OutboundBlockedError) as failure:
        raise ValueError("This host is not one this server will use.") from failure
    raw_query = arguments.get("query")
    query: dict[object, object] = raw_query if isinstance(raw_query, dict) else {}
    body = arguments.get("body")
    sent = {**headers, **{str(k): str(v) for k, v in extra.items()}}
    async with (
        aiohttp.ClientSession(
            connector=guarded_connector(private),
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=30),
            trust_env=False,
        ) as session,
        session.request(
            method,
            target,
            params={str(key): str(value) for key, value in query.items()},
            json=body if body is not None and method not in {"GET", "HEAD"} else None,
            headers=sent,
            allow_redirects=False,
        ) as response,
    ):
        if response.status in {301, 302, 303, 307, 308}:
            raise ValueError("The API redirected. Calls stay on the confirmed host.")
        data = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            data += chunk
            if len(data) > limit:
                raise ValueError("The API answer is too large.")
        text = data.decode(errors="replace")
        return f"{response.status}\n{text}", response.status >= 400


def _preview(item: Operation) -> dict[str, object]:
    return {
        "key": item.key,
        "name": item.name,
        "method": item.method,
        "path": item.path,
        "summary": item.summary,
        "supported": item.supported,
        "claimsReadOnly": item.claims_read_only,
        "problem": item.problem,
        "picked": item.claims_read_only and item.supported,
        "sensitivity": "read" if item.claims_read_only else "write",
    }


def _picked(
    operations: tuple[Operation, ...], chosen: list[dict[str, object]]
) -> list[dict[str, object]]:
    known = {item.key: item for item in operations}
    picked: list[dict[str, object]] = []
    seen: set[str] = set()
    for entry in chosen:
        key = entry.get("key")
        if not isinstance(key, str) or key not in known or not known[key].supported:
            raise ValueError("Pick only operations this description supports.")
        if key in seen:
            raise ValueError("Each operation must appear once.")
        seen.add(key)
        sensitivity = entry.get("sensitivity")
        if sensitivity not in {"read", "write"}:
            sensitivity = "read" if known[key].claims_read_only else "write"
        item: dict[str, object] = {"key": key, "sensitivity": str(sensitivity)}
        picked.append(item)
    return picked


def _saved(value: object) -> list[dict[str, Any]]:
    loaded = json.loads(value) if isinstance(value, str) else value
    if not isinstance(loaded, list):
        return []
    return [entry for entry in loaded if isinstance(entry, dict)]


def _name_for(operations: tuple[Operation, ...], key: str) -> str:
    return next((item.name for item in operations if item.key == key), key)


def _url(base: str, path: str, arguments: dict[str, object]) -> str:
    if not path.startswith("/") or "://" in path or path.startswith("//"):
        raise ValueError("This call cannot leave the confirmed host.")
    filled = path
    raw_values = arguments.get("path")
    values: dict[object, object] = raw_values if isinstance(raw_values, dict) else {}
    for key, value in values.items():
        token = str(value)
        if not token or _UNSAFE_PATH.search(token) or ".." in token:
            raise ValueError("This call cannot leave the confirmed host.")
        filled = filled.replace("{" + str(key) + "}", quote(token, safe=""))
    if "{" in filled or "}" in filled:
        raise ValueError("This call is missing a path value.")
    origin = urlsplit(base)
    if origin.scheme not in {"http", "https"} or not origin.hostname:
        raise ValueError("This call cannot leave the confirmed host.")
    prefix = origin.path.rstrip("/")
    target = f"{origin.scheme}://{origin.netloc}{prefix}{filled}"
    dest = urlsplit(target)
    if (dest.scheme, dest.netloc) != (origin.scheme, origin.netloc):
        raise ValueError("This call cannot leave the confirmed host.")
    return target
