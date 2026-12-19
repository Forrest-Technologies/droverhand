"""OAuth metadata discovery and PKCE exchange for MCP connections."""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import SplitResult, urlencode, urlsplit

import aiohttp

from drover.providers.transport import SecureTransport


@dataclass(frozen=True, slots=True)
class OAuthMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None = None
    client_documents: bool = False
    """Whether the service reads client id metadata documents (a client id that is a URL)."""


@dataclass(frozen=True, slots=True)
class OAuthAttempt:
    authorization_url: str
    state: str = field(repr=False)
    verifier: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class RegisteredClient:
    client_id: str
    client_secret: str | None = field(default=None, repr=False)


class OAuthRefreshError(ValueError):
    def __init__(self, message: str, *, sign_in_required: bool = False) -> None:
        super().__init__(message)
        self.sign_in_required = sign_in_required


async def discover_oauth(issuer: str, *, allow_private_network: bool) -> OAuthMetadata:
    parsed = _origin(issuer)
    path = f"/.well-known/oauth-authorization-server{parsed.path.rstrip('/')}"
    async with SecureTransport(
        parsed._replace(path="", query="", fragment="").geturl(),
        allow_private_network=allow_private_network,
        max_json_bytes=256 * 1024,
        timeout_seconds=20,
    ) as transport:
        response = await transport.request_json("GET", path)
    if response.status != 200 or not isinstance(response.body, dict):
        raise ValueError("The sign-in service did not publish usable metadata.")
    published = response.body
    found_issuer = published.get("issuer")
    authorization = published.get("authorization_endpoint")
    token = published.get("token_endpoint")
    if not all(isinstance(value, str) for value in (found_issuer, authorization, token)):
        raise ValueError("The sign-in service metadata is incomplete.")
    if not _same_origin(_origin(cast_str(found_issuer)), parsed):
        raise ValueError("The sign-in service named a different issuer.")
    if not _same_origin(_origin(cast_str(authorization)), parsed) or not _same_origin(
        _origin(cast_str(token)), parsed
    ):
        raise ValueError("The sign-in service endpoints leave their pinned issuer.")
    registration = published.get("registration_endpoint")
    return OAuthMetadata(
        cast_str(found_issuer),
        cast_str(authorization),
        cast_str(token),
        cast_str(registration) if isinstance(registration, str) else None,
        published.get("client_id_metadata_document_supported") is True,
    )


def begin_oauth(
    metadata: OAuthMetadata,
    *,
    client_id: str,
    redirect_uri: str,
    scope: str = "",
) -> OAuthAttempt:
    state = _token()
    verifier = _token()
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    parameters = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if scope:
        parameters["scope"] = scope
    separator = "&" if urlsplit(metadata.authorization_endpoint).query else "?"
    return OAuthAttempt(
        f"{metadata.authorization_endpoint}{separator}{urlencode(parameters)}", state, verifier
    )


async def exchange_code(
    metadata: OAuthMetadata,
    *,
    client_id: str,
    client_secret: str | None,
    redirect_uri: str,
    code: str,
    verifier: str,
    allow_private_network: bool,
) -> dict[str, object]:
    endpoint = _origin(metadata.token_endpoint)
    if not _same_origin(endpoint, _origin(metadata.issuer)):
        raise ValueError("The token endpoint leaves its pinned issuer.")
    form = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code": code,
        "code_verifier": verifier,
    }
    if client_secret is not None:
        form["client_secret"] = client_secret
    async with SecureTransport(
        endpoint._replace(path="", query="", fragment="").geturl(),
        allow_private_network=allow_private_network,
        max_json_bytes=256 * 1024,
    ) as transport:
        response = await transport.request_form_json("POST", _path(endpoint), form=form)
    if response.status != 200 or not isinstance(response.body, dict):
        raise ValueError("The sign-in service did not exchange the code.")
    token = response.body.get("access_token")
    if not isinstance(token, str) or not token or len(token) > 16 * 1024:
        raise ValueError("The sign-in service returned invalid tokens.")
    return response.body


async def refresh_tokens(
    metadata: OAuthMetadata,
    *,
    client_id: str,
    client_secret: str | None,
    current: dict[str, object],
    allow_private_network: bool,
) -> dict[str, object]:
    refresh = current.get("refresh_token")
    if not isinstance(refresh, str) or not refresh or len(refresh) > 16 * 1024:
        raise OAuthRefreshError("The tool sign-in cannot be renewed.", sign_in_required=True)
    endpoint = _origin(metadata.token_endpoint)
    issuer = _origin(metadata.issuer)
    if not _same_origin(endpoint, issuer):
        raise OAuthRefreshError("The token endpoint leaves its pinned issuer.")
    form = {
        "grant_type": "refresh_token",
        "client_id": client_id,
        "refresh_token": refresh,
    }
    if client_secret is not None:
        form["client_secret"] = client_secret
    try:
        async with SecureTransport(
            endpoint._replace(path="", query="", fragment="").geturl(),
            allow_private_network=allow_private_network,
            max_json_bytes=256 * 1024,
            timeout_seconds=20,
        ) as transport:
            response = await transport.request_form_json("POST", _path(endpoint), form=form)
    except (aiohttp.ClientError, OSError, ValueError) as failure:
        raise OAuthRefreshError("The tool sign-in service is unavailable.") from failure
    if response.status in (400, 401):
        raise OAuthRefreshError("The tool sign-in must be repeated.", sign_in_required=True)
    if response.status != 200 or not isinstance(response.body, dict):
        raise OAuthRefreshError("The tool sign-in service is unavailable.")
    access = response.body.get("access_token")
    rotated = response.body.get("refresh_token", refresh)
    if (
        not isinstance(access, str)
        or not access
        or len(access) > 16 * 1024
        or not isinstance(rotated, str)
        or not rotated
        or len(rotated) > 16 * 1024
    ):
        raise OAuthRefreshError("The tool sign-in service returned invalid tokens.")
    result = dict(response.body)
    result["access_token"] = access
    result["refresh_token"] = rotated
    seconds = result.get("expires_in")
    if (
        not isinstance(seconds, (int, float))
        or isinstance(seconds, bool)
        or seconds <= 0
        or seconds > 31_536_000
    ):
        raise OAuthRefreshError("The tool sign-in service returned an invalid lifetime.")
    result["expires_at"] = (datetime.now(UTC) + timedelta(seconds=float(seconds))).isoformat()
    return result


async def register_client(
    metadata: OAuthMetadata,
    *,
    redirect_uri: str,
    allow_private_network: bool,
    client_name: str = "DroverHand",
) -> RegisteredClient:
    if metadata.registration_endpoint is None:
        raise ValueError("The sign-in service does not register clients automatically.")
    endpoint = _origin(metadata.registration_endpoint)
    issuer = _origin(metadata.issuer)
    if not _same_origin(endpoint, issuer):
        raise ValueError("The client registration endpoint leaves its pinned issuer.")
    async with SecureTransport(
        endpoint._replace(path="", query="", fragment="").geturl(),
        allow_private_network=allow_private_network,
        max_json_bytes=256 * 1024,
    ) as transport:
        response = await transport.request_json(
            "POST",
            _path(endpoint),
            body={
                "client_name": client_name[:200],
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            },
        )
    if response.status not in (200, 201) or not isinstance(response.body, dict):
        raise ValueError("The sign-in service did not register the client.")
    client_id = response.body.get("client_id")
    secret = response.body.get("client_secret")
    if not isinstance(client_id, str) or not client_id or len(client_id) > 2048:
        raise ValueError("The sign-in service returned an invalid client id.")
    if secret is not None and (not isinstance(secret, str) or len(secret) > 4096):
        raise ValueError("The sign-in service returned an invalid client secret.")
    return RegisteredClient(client_id, secret)


def _origin(value: str) -> SplitResult:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise ValueError("The sign-in service address is invalid.")
    return parsed


def _token() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")


def cast_str(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("The sign-in service metadata is incomplete.")
    return value


def _path(endpoint: SplitResult) -> str:
    path = endpoint.path or "/"
    return f"{path}?{endpoint.query}" if endpoint.query else path


def _same_origin(left: SplitResult, right: SplitResult) -> bool:
    return left.scheme == right.scheme and left.netloc.lower() == right.netloc.lower()
