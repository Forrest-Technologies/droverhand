"""Bounded MCP-over-HTTP client with no sampling or elicitation capability."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Self
from urllib.parse import urlsplit
from uuid import UUID

from drover.providers.transport import SecureTransport

_PROTOCOL = "2025-11-25"
_MAX_PAGES = 100


class McpError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class McpEndpoint:
    connection_id: UUID
    url: str
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    allow_private_network: bool = False
    max_response_bytes: int = 8 * 1024 * 1024
    max_tools: int = 500


@dataclass(frozen=True, slots=True)
class ListedTool:
    name: str
    title: str | None
    description: str
    input_schema: dict[str, object]
    annotations: dict[str, object] | None


class McpClient:
    def __init__(self, endpoint: McpEndpoint) -> None:
        parsed = urlsplit(endpoint.url)
        origin = parsed._replace(path="", query="", fragment="").geturl()
        self._path = parsed.path or "/"
        self._endpoint = endpoint
        self._transport = SecureTransport(
            origin,
            allow_private_network=endpoint.allow_private_network,
            max_json_bytes=endpoint.max_response_bytes,
        )
        self._request_id = 0
        self._session_id: str | None = None
        self.protocol = _PROTOCOL

    async def list_tools(self) -> list[ListedTool]:
        await self._initialize()
        found: list[ListedTool] = []
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            parameters: dict[str, object] = {} if cursor is None else {"cursor": cursor}
            result = await self._call("tools/list", parameters)
            raw = result.get("tools")
            if not isinstance(raw, list):
                raise McpError("The tool server returned an invalid tool list.")
            for value in raw:
                tool = _read_tool(value)
                if tool is not None and all(existing.name != tool.name for existing in found):
                    found.append(tool)
                    if len(found) >= self._endpoint.max_tools:
                        return found
            next_cursor = result.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor:
                return found
            cursor = next_cursor
        raise McpError("The tool server returned too many pages.")

    async def call_tool(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
        await self._initialize()
        return await self._call("tools/call", {"name": name, "arguments": arguments})

    async def _initialize(self) -> None:
        if self._session_id is not None:
            return
        result = await self._call(
            "initialize",
            {
                "protocolVersion": _PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "DroverHand", "version": "0"},
            },
        )
        negotiated = result.get("protocolVersion")
        if isinstance(negotiated, str) and len(negotiated) <= 64:
            self.protocol = negotiated
        await self._notify("notifications/initialized", {})

    async def _call(self, method: str, parameters: dict[str, object]) -> dict[str, object]:
        self._request_id += 1
        identifier = self._request_id
        payload = await self._send(
            {"jsonrpc": "2.0", "id": identifier, "method": method, "params": parameters}
        )
        if payload.get("id") != identifier:
            raise McpError("The tool server returned a mismatched response.")
        if "error" in payload:
            raise McpError("The tool server refused the request.")
        result = payload.get("result")
        if not isinstance(result, dict):
            raise McpError("The tool server returned an invalid response.")
        return result

    async def _notify(self, method: str, parameters: dict[str, object]) -> None:
        await self._send(
            {"jsonrpc": "2.0", "method": method, "params": parameters},
            notification=True,
        )

    async def _send(self, body: dict[str, object], *, notification: bool = False) -> dict[str, Any]:
        headers = {
            "accept": "application/json, text/event-stream",
            "content-type": "application/json",
            "mcp-protocol-version": self.protocol,
            **self._endpoint.headers,
        }
        if self._session_id is not None:
            headers["mcp-session-id"] = self._session_id
        try:
            async with self._transport.stream(
                "POST", self._path, headers=headers, body=body
            ) as response:
                if response.status == 202 and notification:
                    return {}
                if response.status < 200 or response.status >= 300:
                    raise McpError("The tool server did not accept the request.")
                session = response.headers.get("mcp-session-id")
                if session is not None:
                    if not session.isascii() or len(session) > 1024:
                        raise McpError("The tool server returned an invalid session id.")
                    self._session_id = session
                raw = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    raw.extend(chunk)
                    if len(raw) > self._endpoint.max_response_bytes:
                        raise McpError("The tool server response was too large.")
                if notification and not raw:
                    return {}
                return _decode_response(bytes(raw), response.headers.get("content-type", ""))
        except McpError:
            raise
        except Exception as failure:
            raise McpError("The tool server could not be reached safely.") from failure

    async def aclose(self) -> None:
        await self._transport.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


def _decode_response(raw: bytes, content_type: str) -> dict[str, Any]:
    try:
        if content_type.split(";", 1)[0].strip().lower() == "text/event-stream":
            data = [
                line[5:].strip()
                for line in raw.decode("utf-8").splitlines()
                if line.startswith("data:")
            ]
            if not data:
                raise ValueError
            value = json.loads("\n".join(data))
        else:
            value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as failure:
        raise McpError("The tool server returned malformed data.") from failure
    if not isinstance(value, dict):
        raise McpError("The tool server returned malformed data.")
    return value


def _read_tool(value: object) -> ListedTool | None:
    if not isinstance(value, dict):
        return None
    name = value.get("name")
    schema = value.get("inputSchema")
    if not isinstance(name, str) or not 0 < len(name) <= 200 or not isinstance(schema, dict):
        return None
    encoded = json.dumps(schema, separators=(",", ":"))
    if len(encoded) > 64 * 1024:
        return None
    title = value.get("title")
    description = value.get("description")
    annotations = value.get("annotations")
    return ListedTool(
        name,
        title[:200] if isinstance(title, str) else None,
        description[:10_000] if isinstance(description, str) else "",
        schema,
        annotations if isinstance(annotations, dict) else None,
    )
