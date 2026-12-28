from __future__ import annotations

import json
from typing import Any, Self
from uuid import uuid4

import pytest
from aiohttp import web

from drover.mcp.client import McpClient, McpEndpoint, McpError, _decode_response
from drover.mcp.oauth import (
    MAX_TOKEN_LIFETIME_SECONDS,
    OAuthMetadata,
    RedirectRefusedError,
    begin_oauth,
    discover_tool_sign_in,
    register_client,
)
from drover.mcp.routes import (
    _public_client_document_allowed,
    _public_origin,
    _read_pasted,
    _read_return,
)
from drover.mcp.service import ConnectionBody, _token_expiry, _valid_header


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
    requested_body: object | None = None

    def __init__(self, *_: object, **__: object) -> None:
        pass

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def request_json(
        self, method: str, path: str, *, body: object | None = None
    ) -> _JsonResponse:
        del method
        type(self).requested_path = path
        type(self).requested_body = body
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


def test_oauth_token_lifetime_accepts_a_long_lived_access_token() -> None:
    expires_at = _token_expiry({"expires_in": MAX_TOKEN_LIFETIME_SECONDS})
    assert expires_at is not None
    with pytest.raises(ValueError, match="invalid lifetime"):
        _token_expiry({"expires_in": MAX_TOKEN_LIFETIME_SECONDS + 1})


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
    asked = begin_oauth(
        OAuthMetadata(
            "https://login.example.test",
            "https://login.example.test/authorize",
            "https://login.example.test/token",
        ),
        client_id="public-client",
        redirect_uri="https://drover.example.test/oauth/mcp/callback",
        scope="mcp.access offline_access",
        resource="https://tools.example.test/mcp",
    )
    assert "scope=mcp.access+offline_access" in asked.authorization_url
    assert "resource=https%3A%2F%2Ftools.example.test%2Fmcp" in asked.authorization_url
    assert "audience=https%3A%2F%2Ftools.example.test%2Fmcp" in asked.authorization_url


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


@pytest.mark.parametrize(
    ("error", "expected"),
    [("invalid_redirect_uri", RedirectRefusedError), ("invalid_client_metadata", ValueError)],
)
async def test_oauth_registration_tells_a_refused_redirect_from_other_refusals(
    monkeypatch: Any, error: str, expected: type[ValueError]
) -> None:
    class Refusing(_OAuthTransport):
        async def request_json(
            self, method: str, path: str, *, body: object | None = None
        ) -> _JsonResponse:
            del method, path, body
            answer = _JsonResponse()
            answer.status = 400
            answer.body = {"error": error}
            return answer

    monkeypatch.setattr("drover.mcp.oauth.SecureTransport", Refusing)
    with pytest.raises(ValueError) as refused:
        await register_client(
            OAuthMetadata(
                "https://login.example.test",
                "https://login.example.test/authorize",
                "https://login.example.test/token",
                "https://login.example.test/register",
            ),
            redirect_uri="https://drover.example.test/oauth/mcp/callback",
            allow_private_network=False,
        )
    assert type(refused.value) is expected


def test_a_pasted_return_is_read_only_from_the_loopback_address() -> None:
    base = "http://127.0.0.1:41765/oauth/mcp/callback"
    assert _read_pasted(f" {base}?code=one%2Ftwo&state=three ") == {
        "code": "one/two",
        "state": "three",
    }
    for address in (
        base,
        f"{base}?code=one",
        f"{base}?code=one&state=two&state=three",
        "http://127.0.0.1:41766/oauth/mcp/callback?code=one&state=two",
        "https://drover.example.test/oauth/mcp/callback?code=one&state=two",
        f"{base}?state=two&code={'x' * 16384}",
    ):
        assert _read_pasted(address) is None


async def test_oauth_registration_asks_only_for_listed_grants(monkeypatch: Any) -> None:
    monkeypatch.setattr("drover.mcp.oauth.SecureTransport", _OAuthTransport)
    await register_client(
        OAuthMetadata(
            "https://login.example.test",
            "https://login.example.test/authorize",
            "https://login.example.test/token",
            "https://login.example.test/register",
            grant_types=("authorization_code",),
        ),
        redirect_uri="https://drover.example.test/oauth/mcp/callback",
        allow_private_network=False,
    )
    assert isinstance(_OAuthTransport.requested_body, dict)
    assert _OAuthTransport.requested_body["grant_types"] == ["authorization_code"]


async def test_sign_in_discovery_reads_the_issuer_from_a_path_resource() -> None:
    seen: list[str] = []
    origin = ""

    async def routed(request: web.Request) -> web.StreamResponse:
        if request.path == "/mcp":
            return web.Response(
                status=401,
                headers={
                    "WWW-Authenticate": (
                        'Bearer realm="MCP", scope="read write", '
                        f'resource_metadata="{origin}/.well-known/'
                        'oauth-protected-resource/mcp"'
                    )
                },
            )
        if request.path == "/.well-known/oauth-protected-resource/mcp":
            seen.append("resource")
            return web.json_response(
                {
                    "resource": f"{origin}/mcp",
                    "authorization_servers": [origin],
                    "scopes_supported": ["read", "write"],
                }
            )
        if request.path == "/.well-known/oauth-authorization-server":
            seen.append("metadata")
            return web.json_response(
                {
                    "issuer": origin,
                    "authorization_endpoint": f"{origin}/oauth/authorize",
                    "token_endpoint": f"{origin}/oauth/token",
                    "registration_endpoint": f"{origin}/oauth/register",
                    "scopes_supported": ["read", "write"],
                    "grant_types_supported": ["authorization_code"],
                    "client_id_metadata_document_supported": True,
                }
            )
        return web.json_response({"error": "missing"}, status=404)

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", routed)
    runner = web.AppRunner(app, handle_signals=False, shutdown_timeout=1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    server = site._server
    sockets = getattr(server, "sockets", None)
    assert sockets
    origin = f"http://127.0.0.1:{sockets[0].getsockname()[1]}"
    try:
        found = await discover_tool_sign_in(
            f"{origin}/mcp",
            pinned_issuer=None,
            allow_private_network=True,
        )
        assert found.metadata.issuer == origin
        assert found.resource == f"{origin}/mcp"
        assert found.scope == "read write"
        assert found.metadata.client_documents
        assert found.metadata.grant_types == ("authorization_code",)
        assert seen == ["resource", "metadata"]
        with pytest.raises(ValueError, match="different sign-in service"):
            await discover_tool_sign_in(
                f"{origin}/mcp",
                pinned_issuer="https://login.example.test",
                allow_private_network=True,
            )
    finally:
        await runner.cleanup()
