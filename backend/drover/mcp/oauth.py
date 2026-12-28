"""OAuth metadata discovery and PKCE exchange for MCP connections."""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import SplitResult, urlencode, urlsplit

import aiohttp

from drover.providers.transport import SecureTransport

# Some MCP servers issue a long-lived access token and no refresh grant.
MAX_TOKEN_LIFETIME_SECONDS = 315_360_000

_SCOPE = re.compile(r'(?:^|[\s,])scope=(?:"([^"]*)"|([^,\s]+))', re.IGNORECASE)
_RESOURCE_METADATA = re.compile(r'resource_metadata="([^"]+)"', re.IGNORECASE)
_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "DroverHand", "version": "0"},
    },
}


@dataclass(frozen=True, slots=True)
class OAuthMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None = None
    client_documents: bool = False
    """Whether the service reads client id metadata documents (a client id that is a URL)."""
    scopes_supported: tuple[str, ...] = ()
    grant_types: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SignInDiscovery:
    metadata: OAuthMetadata
    resource: str
    scope: str


@dataclass(frozen=True, slots=True)
class OAuthAttempt:
    authorization_url: str
    state: str = field(repr=False)
    verifier: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class RegisteredClient:
    client_id: str
    client_secret: str | None = field(default=None, repr=False)


class RedirectRefusedError(ValueError):
    """The sign-in service registers clients, but not with this redirect address."""


class OAuthRefreshError(ValueError):
    def __init__(self, message: str, *, sign_in_required: bool = False) -> None:
        super().__init__(message)
        self.sign_in_required = sign_in_required


async def discover_oauth(issuer: str, *, allow_private_network: bool) -> OAuthMetadata:
    parsed = _origin(issuer)
    suffix = parsed.path.rstrip("/")
    paths = [
        f"/.well-known/oauth-authorization-server{suffix}",
        (
            f"{suffix}/.well-known/openid-configuration"
            if suffix
            else "/.well-known/openid-configuration"
        ),
        f"/.well-known/openid-configuration{suffix}",
    ]
    published: dict[str, object] | None = None
    async with SecureTransport(
        parsed._replace(path="", query="", fragment="").geturl(),
        allow_private_network=allow_private_network,
        max_json_bytes=256 * 1024,
        timeout_seconds=20,
    ) as transport:
        for path in dict.fromkeys(paths):
            try:
                response = await transport.request_json("GET", path)
            except (aiohttp.ClientError, OSError, ValueError):
                continue
            if response.status == 200 and isinstance(response.body, dict):
                published = response.body
                break
    if published is None:
        raise ValueError("The sign-in service did not publish usable metadata.")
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
        _strings(published.get("scopes_supported")),
        _strings(published.get("grant_types_supported")),
    )


async def discover_tool_sign_in(
    mcp_url: str,
    *,
    pinned_issuer: str | None,
    allow_private_network: bool,
    challenge: str | None = None,
) -> SignInDiscovery:
    """The sign-in service, resource, and scopes for one MCP server.

    The MCP address is the resource, not the issuer. The issuer comes from the
    server's protected-resource document, or from a client id's pinned service.
    """
    parsed = urlsplit(mcp_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("The tool server address is invalid.")
    challenge = challenge or await _challenge(mcp_url, allow_private_network=allow_private_network)
    resource, offered, document_scopes = await _protected_resource(
        mcp_url, challenge, allow_private_network=allow_private_network
    )
    if pinned_issuer:
        if offered and not any(same_service(found, pinned_issuer) for found in offered):
            raise ValueError(
                "The tool server names a different sign-in service than the one this "
                "connection was set up with. Nothing was sent to it."
            )
        issuer = pinned_issuer
    elif offered:
        issuer = offered[0]
    else:
        raise ValueError("The tool server does not say which sign-in service it uses.")
    if parsed.scheme == "https" and urlsplit(issuer).scheme != "https":
        raise ValueError(
            "The tool server pointed this server's credentials at an address they must not "
            "go to. Nothing was sent."
        )
    metadata = await discover_oauth(issuer, allow_private_network=allow_private_network)
    return SignInDiscovery(metadata, resource, _scope(challenge, document_scopes, metadata))


def begin_oauth(
    metadata: OAuthMetadata,
    *,
    client_id: str,
    redirect_uri: str,
    scope: str = "",
    resource: str = "",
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
    if resource:
        parameters["resource"] = resource
        # Some sign-in services still key the access token off audience.
        parameters["audience"] = resource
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
    resource: str = "",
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
    if resource:
        form["resource"] = resource
        form["audience"] = resource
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
    resource: str = "",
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
    if resource:
        form["resource"] = resource
        form["audience"] = resource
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
        or seconds > MAX_TOKEN_LIFETIME_SECONDS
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
                "grant_types": _registration_grants(metadata),
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            },
        )
    if (
        response.status == 400
        and isinstance(response.body, dict)
        and response.body.get("error") == "invalid_redirect_uri"
    ):
        raise RedirectRefusedError("The sign-in service refused the redirect address.")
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


def same_service(one: str, other: str) -> bool:
    first, second = urlsplit(one), urlsplit(other)
    return (
        first.scheme == second.scheme
        and first.port == second.port
        and (first.hostname or "").lower() == (second.hostname or "").lower()
        and first.path.rstrip("/") == second.path.rstrip("/")
    )


def _strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str) and item)


def _registration_grants(metadata: OAuthMetadata) -> list[str]:
    grants = ["authorization_code"]
    if not metadata.grant_types or "refresh_token" in metadata.grant_types:
        grants.append("refresh_token")
    return grants


def _scope(challenge: str | None, document_scopes: tuple[str, ...], metadata: OAuthMetadata) -> str:
    named = _challenge_scopes(challenge) or document_scopes
    scopes = list(dict.fromkeys(named))
    if "offline_access" in metadata.scopes_supported and "offline_access" not in scopes:
        scopes.append("offline_access")
    return " ".join(scopes)


def _challenge_scopes(challenge: str | None) -> tuple[str, ...]:
    if not challenge:
        return ()
    match = _SCOPE.search(challenge)
    if match is None:
        return ()
    raw = match.group(1) if match.group(1) is not None else match.group(2)
    return tuple(part for part in raw.split() if part)


async def _challenge(mcp_url: str, *, allow_private_network: bool) -> str | None:
    parsed = urlsplit(mcp_url)
    origin = parsed._replace(path="", query="", fragment="").geturl()
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    try:
        async with (
            SecureTransport(
                origin,
                allow_private_network=allow_private_network,
                max_json_bytes=256 * 1024,
                timeout_seconds=20,
            ) as transport,
            transport.stream(
                "POST",
                path,
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                },
                body=_INITIALIZE,
            ) as response,
        ):
            header = response.headers.get("WWW-Authenticate")
            return header if isinstance(header, str) and header else None
    except (aiohttp.ClientError, OSError, ValueError):
        return None


async def _protected_resource(
    mcp_url: str, challenge: str | None, *, allow_private_network: bool
) -> tuple[str, list[str], tuple[str, ...]]:
    parsed = urlsplit(mcp_url)
    origin = parsed._replace(path="", query="", fragment="").geturl()
    paths: list[str] = []
    pointed = _RESOURCE_METADATA.search(challenge) if challenge else None
    if pointed is not None:
        target = urlsplit(pointed.group(1))
        if (target.scheme, target.netloc.lower()) == (parsed.scheme, parsed.netloc.lower()):
            paths.append(target.path + (f"?{target.query}" if target.query else ""))
    suffix = parsed.path.rstrip("/")
    if suffix:
        paths.append(f"/.well-known/oauth-protected-resource{suffix}")
    paths.append("/.well-known/oauth-protected-resource")
    async with SecureTransport(
        origin,
        allow_private_network=allow_private_network,
        max_json_bytes=256 * 1024,
        timeout_seconds=20,
    ) as transport:
        for path in dict.fromkeys(paths):
            try:
                response = await transport.request_json("GET", path)
            except (aiohttp.ClientError, OSError, ValueError):
                continue
            if response.status != 200 or not isinstance(response.body, dict):
                continue
            servers = response.body.get("authorization_servers")
            offered = (
                [found for found in servers if isinstance(found, str) and found][:8]
                if isinstance(servers, list)
                else []
            )
            if not offered:
                continue
            resource = response.body.get("resource")
            return (
                resource if isinstance(resource, str) and resource else mcp_url,
                offered,
                _strings(response.body.get("scopes_supported")),
            )
    return mcp_url, [], ()
