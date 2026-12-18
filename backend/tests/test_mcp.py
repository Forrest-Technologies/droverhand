from __future__ import annotations

import json
from typing import Any, Self
from uuid import uuid4

import pytest

from drover.mcp.client import McpClient, McpEndpoint, McpError, _decode_response
from drover.mcp.oauth import OAuthMetadata, begin_oauth, register_client
from drover.mcp.routes import _public_client_document_allowed, _public_origin, _read_return
from drover.mcp.service import ConnectionBody, _valid_header


class _Content:
    def __init__(self, body: bytes) -> None:
        self._body = body

    async def iter_chunked(self, size: int) -> Any:
        del size
        yield self._body


class _Response:
    def __init__(self, status: int, body: object | None) -> None:
        self.status = status
        self.headers = {"content-type": "application/json", "mcp-session-id": "session"}
        self.content = _Content(b"" if body is None else json.dumps(body).encode())


class _Request:
    def __init__(self, response: _Response) -> None:
        self._response = response

    async def __aenter__(self) -> _Response:
        return self._response

    async def __aexit__(self, *_: object) -> None:
        return None


class _Transport:
    def __init__(self, *_: object, **__: object) -> None:
        self.requests: list[dict[str, object]] = []

    def stream(self, method: str, path: str, *, headers: dict[str, str], body: object) -> _Request:
        del method, path, headers
        request = dict(body) if isinstance(body, dict) else {}
        self.requests.append(request)
        if request.get("method") == "initialize":
            return _Request(
                _Response(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": request["id"],
                        "result": {"protocolVersion": "2025-11-25"},
                    },
                )
            )
        if request.get("method") == "notifications/initialized":
            return _Request(_Response(202, None))
        return _Request(
            _Response(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "result": {
                        "tools": [
                            {
                                "name": "safe.read",
                                "description": "Read safely",
                                "inputSchema": {"type": "object"},
                            }
                        ]
                    },
                },
            )
        )

    async def aclose(self) -> None:
        return None


class _JsonResponse:
    def __init__(self) -> None:
        self.status = 201
        self.body: object = {"client_id": "registered-client"}


class _OAuthTransport:
    requested_path: str | None = None

    def __init__(self, *_: object, **__: object) -> None:
        pass

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def request_json(
        self, method: str, path: str, *, body: object | None = None
    ) -> _JsonResponse:
        del method, body
        type(self).requested_path = path
        return _JsonResponse()


async def test_scripted_mcp_initializes_and_lists(monkeypatch: Any) -> None:
    monkeypatch.setattr("drover.mcp.client.SecureTransport", _Transport)
    async with McpClient(McpEndpoint(uuid4(), "https://tools.example.test/mcp")) as client:
        tools = await client.list_tools()
    assert [tool.name for tool in tools] == ["safe.read"]


def test_sse_and_malformed_frames_are_bounded() -> None:
    payload = _decode_response(
        b'data: {"jsonrpc":"2.0","id":1,"result":{}}\n\n', "text/event-stream"
    )
    assert payload["id"] == 1
    try:
        _decode_response(b"event: message\n\n", "text/event-stream")
    except McpError:
        pass
    else:
        raise AssertionError("An incomplete SSE response was accepted.")


def test_connection_secrets_are_not_represented() -> None:
    body = ConnectionBody(
        name="Tools",
        url="https://tools.example.test/mcp",
        authKind="header",
        headerName="x-api-key",
        headerValue="do-not-show",
    )
    assert "do-not-show" not in repr(body)
    assert _valid_header("Authorization")
    assert not _valid_header("Connection")
    assert not _valid_header("X-Key\r\nHost")


def test_oauth_attempt_uses_pkce_and_hides_state() -> None:
    attempt = begin_oauth(
        OAuthMetadata(
            "https://login.example.test",
            "https://login.example.test/authorize",
            "https://login.example.test/token",
        ),
        client_id="public-client",
        redirect_uri="https://drover.example.test/oauth/mcp/callback",
    )
    assert "code_challenge_method=S256" in attempt.authorization_url
    assert attempt.state in attempt.authorization_url
    assert attempt.verifier not in repr(attempt)
    assert attempt.verifier not in attempt.authorization_url


def test_native_return_allowlist_refuses_open_redirects() -> None:
    assert _read_return("com.forresttechnologies.drover.client") == (
        "com.forresttechnologies.drover.client://tool-sign-in",
        "/",
    )
    assert _read_return("http://127.0.0.1:43210") == (
        "http://127.0.0.1:43210/tool-sign-in",
        "/",
    )
    assert _read_return("https://attacker.example/steal") is None
    assert _read_return("http://localhost:43210") is None
    assert _read_return("http://127.0.0.1:43210/path") is None


def test_public_oauth_origin_drops_paths_and_client_document_requires_public_https() -> None:
    assert (
        _public_origin("https://drover.example.test/native/?ignored")
        == "https://drover.example.test"
    )
    assert _public_origin("https://drover.example.test/native/") == "https://drover.example.test"
    assert _public_origin("https://user@drover.example.test") is None
    assert _public_client_document_allowed("https://drover.example.test")
    assert not _public_client_document_allowed("http://drover.example.test")
    assert not _public_client_document_allowed("https://127.0.0.1")


async def test_oauth_registration_preserves_endpoint_query_and_refuses_downgrade(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr("drover.mcp.oauth.SecureTransport", _OAuthTransport)
    registered = await register_client(
        OAuthMetadata(
            "https://login.example.test",
            "https://login.example.test/authorize",
            "https://login.example.test/token",
            "https://login.example.test/register?tenant=one",
        ),
        redirect_uri="https://drover.example.test/oauth/mcp/callback",
        allow_private_network=False,
    )
    assert registered.client_id == "registered-client"
    assert _OAuthTransport.requested_path == "/register?tenant=one"

    with pytest.raises(ValueError, match="pinned issuer"):
        await register_client(
            OAuthMetadata(
                "https://login.example.test",
                "https://login.example.test/authorize",
                "https://login.example.test/token",
                "http://login.example.test/register",
            ),
            redirect_uri="https://drover.example.test/oauth/mcp/callback",
            allow_private_network=False,
        )
