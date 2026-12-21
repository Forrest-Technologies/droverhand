"""Bounded provider OAuth/device-code protocol calls."""

import base64
import hashlib
import hmac
import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal, cast
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import aiohttp
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from drover.providers import ProviderError
from drover.providers.transport import JsonResponse, SecureTransport

SignInKind = Literal[
    "openai_signin",
    "openrouter_signin",
    "poe_signin",
    "xai_signin",
    "copilot_signin",
]


@dataclass(frozen=True, slots=True)
class ProtocolOrigins:
    openai_auth: str = "https://auth.openai.com"
    openrouter: str = "https://openrouter.ai"
    poe_auth: str = "https://poe.com"
    poe_api: str = "https://api.poe.com"
    xai_auth: str = "https://auth.x.ai"
    github: str = "https://github.com"
    github_api: str = "https://api.github.com"
    allow_private_network: bool = False


ORIGINS = ProtocolOrigins()


@dataclass(frozen=True, slots=True)
class ProtocolAttempt:
    kind: SignInKind
    redirect_uri: str | None
    state: str = field(repr=False)
    nonce: str = field(repr=False)
    verifier: str = field(repr=False)
    kept: dict[str, str] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class ProtocolStep:
    address: str
    wait: Literal["return", "poll"]
    code: str | None = None
    interval_seconds: int = 5
    lifetime_seconds: int = 600
    kept: dict[str, str] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class OAuthTokens:
    access_token: str = field(repr=False)
    refresh_token: str | None = field(default=None, repr=False)
    expires_at: datetime | None = None
    details: dict[str, str] = field(default_factory=dict, repr=False)
    account_label: str | None = None


class SignInEndedError(ProviderError):
    """SignInEndedException: the provider says the sign-in is over (the refresh token was revoked,
    ran out or was already spent). Signing in again is the only way on. Fixed words only."""

    def __init__(self) -> None:
        super().__init__("The sign-in has ended. Sign in again.")


class SignInUnreachableError(ProviderError):
    """The provider could not renew the sign-in just now: it did not answer, failed on its side or
    sent an answer that could not be read. The sign-in stays as it is. Fixed words only."""

    def __init__(self) -> None:
        super().__init__("The sign-in could not be renewed just now.")


# OpenAIPlanSignIn.endedCodes: the provider's codes for a refresh token that cannot be used any more.
_OPENAI_ENDED = frozenset(
    {
        "invalid_grant",
        "invalid_refresh_token",
        "token_expired",
        "refresh_token_expired",
        "refresh_token_invalidated",
        "refresh_token_reused",
    }
)


def _refresh_codes(body: object) -> list[str]:
    """OpenAIPlanSignIn.ErrorCodes: `error` as a word or as an object's `code`, `code`, `error_code`."""
    if not isinstance(body, dict):
        return []
    codes = []
    for name in ("error", "code", "error_code"):
        value = body.get(name)
        if isinstance(value, str):
            codes.append(value)
        elif isinstance(value, dict) and isinstance(value.get("code"), str):
            codes.append(cast("str", value["code"]))
    return codes


def _refresh_ended(kind: SignInKind, response: JsonResponse) -> bool:
    """Whether a refused refresh answer says the sign-in is over, per adapter.

    OpenAIPlanSignIn.PostToken, XaiPlanSignIn.Refresh and CopilotPlanSignIn.Failure. Any other
    refused answer may pass, and is the provider being unreachable for now.
    """
    status = response.status
    if 200 <= status < 300 or status not in {400, 401, 403}:
        return False
    codes = _refresh_codes(response.body)
    if kind == "openai_signin":
        return any(code in _OPENAI_ENDED or code.startswith("refresh_token_") for code in codes)
    if kind == "xai_signin":
        code = _error(response.body) if isinstance(response.body, dict) else None
        return code is not None and (code == "invalid_grant" or code.startswith("refresh_token_"))
    if kind == "copilot_signin":
        code = _error(response.body) if isinstance(response.body, dict) else None
        named = code is not None and (
            code in {"invalid_grant", "bad_refresh_token"} or code.startswith("refresh_token_")
        )
        return named or status in {401, 403}
    return False


class PollPending(ProviderError):
    def __init__(self, interval_seconds: int = 5) -> None:
        super().__init__("The provider is still waiting for approval.")
        self.interval_seconds = interval_seconds


async def begin_protocol(attempt: ProtocolAttempt) -> ProtocolStep:
    if attempt.kind == "openrouter_signin":
        redirect = _required_redirect(attempt.redirect_uri)
        return ProtocolStep(
            f"{ORIGINS.openrouter}/auth?"
            + urlencode(
                {
                    "callback_url": _localhost(redirect),
                    "code_challenge": _challenge(attempt.verifier),
                    "code_challenge_method": "S256",
                    "state": attempt.state,
                    "key_label": "DroverHand",
                    "expiration": "never",
                }
            ),
            "return",
        )
    if attempt.kind == "poe_signin":
        redirect = _required_redirect(attempt.redirect_uri)
        return ProtocolStep(
            f"{ORIGINS.poe_auth}/oauth/authorize?"
            + urlencode(
                {
                    "client_id": _env("DROVER_POE_CLIENT_ID", "The Poe app is not configured."),
                    "redirect_uri": _localhost(redirect),
                    "response_type": "code",
                    "scope": "apikey:create",
                    "code_challenge": _challenge(attempt.verifier),
                    "code_challenge_method": "S256",
                    "state": attempt.state,
                }
            ),
            "return",
        )
    if attempt.kind == "xai_signin":
        response = await _form(
            ORIGINS.xai_auth,
            "/oauth2/device/code",
            {
                "client_id": _xai_client(),
                "scope": "openid profile email offline_access grok-cli:access api:access",
                "referrer": "drover",
            },
        )
        return _device_step(response)
    if attempt.kind == "copilot_signin":
        client_id = _env("DROVER_COPILOT_CLIENT_ID", "The Copilot app is not configured.")
        if attempt.redirect_uri is not None:
            return ProtocolStep(
                f"{ORIGINS.github}/login/oauth/authorize?"
                + urlencode(
                    {
                        "client_id": client_id,
                        "redirect_uri": attempt.redirect_uri,
                        "scope": "read:user",
                        "code_challenge": _challenge(attempt.verifier),
                        "code_challenge_method": "S256",
                        "state": attempt.state,
                    }
                ),
                "return",
            )
        response = await _form(
            ORIGINS.github,
            "/login/device/code",
            {"client_id": client_id, "scope": "read:user"},
            _github_headers(),
        )
        return _device_step(response)
    if attempt.kind == "openai_signin":
        if attempt.redirect_uri is not None:
            return _openai_browser_step(attempt)
        response = await _json(
            ORIGINS.openai_auth,
            "/api/accounts/deviceauth/usercode",
            {"client_id": _openai_code_client()},
        )
        body = _body(response)
        device = _text(body, "device_auth_id")
        code = _text(body, "user_code") or _text(body, "usercode")
        if response.status >= 300 or device is None or code is None:
            raise ProviderError("ChatGPT could not start device sign-in.")
        return ProtocolStep(
            f"{ORIGINS.openai_auth}/codex/device",
            "poll",
            code,
            _seconds(body.get("interval"), 5),
            900,
            {"device_auth_id": device, "user_code": code},
        )
    raise ProviderError("That sign-in protocol is not implemented.")


async def finish_protocol(attempt: ProtocolAttempt, answer: str) -> OAuthTokens:
    if attempt.kind == "openrouter_signin":
        fields = _returned(answer, attempt.state)
        response = await _json(
            ORIGINS.openrouter,
            "/api/v1/auth/keys",
            {
                "code": fields["code"],
                "code_verifier": attempt.verifier,
                "code_challenge_method": "S256",
            },
        )
        key = _text(_body(response), "key")
        if response.status >= 300 or key is None:
            raise ProviderError("The provider refused the sign-in code.")
        return OAuthTokens(key)
    if attempt.kind == "poe_signin":
        fields = _returned(answer, attempt.state)
        response = await _form(
            ORIGINS.poe_api,
            "/token",
            {
                "grant_type": "authorization_code",
                "client_id": _env("DROVER_POE_CLIENT_ID", "The Poe app is not configured."),
                "code": fields["code"],
                "redirect_uri": _localhost(_required_redirect(attempt.redirect_uri)),
                "code_verifier": attempt.verifier,
            },
        )
        body = _body(response)
        key = _text(body, "api_key")
        if response.status >= 300 or key is None:
            raise ProviderError("Poe refused the sign-in code.")
        seconds = _optional_seconds(body.get("api_key_expires_in"), 315_360_000)
        return OAuthTokens(
            key,
            expires_at=None if seconds is None else datetime.now(UTC) + timedelta(seconds=seconds),
        )
    if attempt.kind == "xai_signin":
        response = await _form(
            ORIGINS.xai_auth,
            "/oauth2/token",
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "client_id": _xai_client(),
                "device_code": _kept(attempt, "device_code"),
            },
        )
        return _device_tokens(response)
    if attempt.kind == "copilot_signin":
        response = await _form(
            ORIGINS.github,
            "/login/oauth/access_token",
            _copilot_token_form(attempt, answer),
            _github_headers(),
        )
        return _device_tokens(response)
    if attempt.kind == "openai_signin":
        return await _finish_openai(attempt, answer)
    raise ProviderError("That sign-in protocol is not implemented.")


async def refresh_protocol(kind: SignInKind, current: OAuthTokens) -> OAuthTokens:
    """A renewed token set, or SignInEndedError when the provider says the sign-in is over, or
    SignInUnreachableError for any other failure, which leaves the sign-in as it is."""
    refresh = current.refresh_token
    if refresh is None:
        if current.expires_at is None or current.expires_at > datetime.now(UTC):
            return current
        raise SignInEndedError
    try:
        response = await _refresh_request(kind, current, refresh)
    except SignInEndedError:
        raise
    except ProviderError:
        raise SignInUnreachableError from None
    if response is None:
        return current
    if _refresh_ended(kind, response):
        raise SignInEndedError
    try:
        renewed = _oauth_tokens(response, refresh)
    except ProviderError:
        raise SignInUnreachableError from None
    account = _plan_account(renewed.access_token) if kind == "openai_signin" else None
    if (
        kind == "openai_signin"
        and isinstance(account, str)
        and current.details.get("account_id") not in (None, account)
    ):
        # An answer for another account ends the sign-in, so calls never go out as someone else.
        raise SignInEndedError
    return OAuthTokens(
        renewed.access_token,
        renewed.refresh_token,
        renewed.expires_at,
        current.details,
        current.account_label,
    )


async def _refresh_request(
    kind: SignInKind, current: OAuthTokens, refresh: str
) -> JsonResponse | None:
    if kind == "xai_signin":
        response = await _form(
            ORIGINS.xai_auth,
            "/oauth2/token",
            {
                "grant_type": "refresh_token",
                "client_id": _xai_client(),
                "refresh_token": refresh,
            },
        )
    elif kind == "copilot_signin":
        fields = {
            "grant_type": "refresh_token",
            "client_id": _env("DROVER_COPILOT_CLIENT_ID", "The Copilot app is not configured."),
            "refresh_token": refresh,
        }
        client_secret = os.environ.get("DROVER_COPILOT_CLIENT_SECRET", "").strip()
        if client_secret:
            fields["client_secret"] = client_secret
        response = await _form(
            ORIGINS.github,
            "/login/oauth/access_token",
            fields,
            _github_headers(),
        )
    elif kind == "openai_signin":
        code_flow = current.details.get("flow") == "code"
        fields = {
            "grant_type": "refresh_token",
            "client_id": (
                _openai_code_client()
                if code_flow
                else current.details.get("client_id", "dynamic_agent_client")
            ),
            "refresh_token": refresh,
        }
        if code_flow:
            response = await _json(ORIGINS.openai_auth, "/oauth/token", fields)
        else:
            fields["resource"] = "https://api.openai.com/v1"
            response = await _form(ORIGINS.openai_auth, "/api/accounts/oauth/token", fields)
    else:
        return None
    return response


async def revoke_protocol(kind: str, current: OAuthTokens) -> None:
    if kind == "copilot_signin":
        client_id = os.environ.get("DROVER_COPILOT_CLIENT_ID", "").strip()
        client_secret = os.environ.get("DROVER_COPILOT_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            return
        basic = base64.b64encode(f"{client_id}:{client_secret}".encode("ascii")).decode("ascii")
        try:
            async with (
                SecureTransport(
                    ORIGINS.github_api,
                    allow_private_network=ORIGINS.allow_private_network,
                    max_json_bytes=64 * 1024,
                ) as transport,
                transport.stream(
                    "DELETE",
                    f"/applications/{client_id}/grant",
                    headers={**_github_headers(), "Authorization": f"Basic {basic}"},
                    body={"access_token": current.access_token},
                ) as response,
            ):
                await response.content.read(64 * 1024)
        except (aiohttp.ClientError, OSError, ValueError):
            return
        return
    if kind != "openai_signin" or current.refresh_token is None:
        return
    code_flow = current.details.get("flow") == "code"
    path = "/oauth/revoke" if code_flow else "/api/accounts/oauth/revoke"
    body = {
        "token": current.refresh_token,
        "token_type_hint": "refresh_token",
        "client_id": (
            _openai_code_client()
            if code_flow
            else current.details.get("client_id", "dynamic_agent_client")
        ),
    }
    try:
        async with SecureTransport(
            ORIGINS.openai_auth,
            allow_private_network=ORIGINS.allow_private_network,
            max_json_bytes=64 * 1024,
        ) as transport:
            request = (
                transport.stream("POST", path, body=body)
                if code_flow
                else transport.stream_form("POST", path, form=body)
            )
            async with request as response:
                await response.content.read(64 * 1024)
    except (aiohttp.ClientError, OSError, ValueError):
        return


def _openai_browser_step(attempt: ProtocolAttempt) -> ProtocolStep:
    redirect = _required_redirect(attempt.redirect_uri)
    client_id = attempt.kept.get("client_id", "dynamic_agent_client")
    query = {
        "client_id": client_id,
        "ext_agent_host_id": attempt.kept.get("host_id", ""),
        "response_type": "code",
        "redirect_uri": redirect,
        "scope": "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct",
        "resource": "https://api.openai.com/v1",
        "state": attempt.state,
        "nonce": attempt.nonce,
        "code_challenge_method": "S256",
        "code_challenge": _challenge(attempt.verifier),
    }
    if client_id == "dynamic_agent_client":
        query["agent_name_hint"] = "DroverHand"
    return ProtocolStep(
        f"{ORIGINS.openai_auth}/api/accounts/authorize?{urlencode(query)}", "return"
    )


async def _finish_openai(attempt: ProtocolAttempt, answer: str) -> OAuthTokens:
    if attempt.redirect_uri is None:
        polled = await _json(
            ORIGINS.openai_auth,
            "/api/accounts/deviceauth/token",
            {
                "device_auth_id": _kept(attempt, "device_auth_id"),
                "user_code": _kept(attempt, "user_code"),
            },
        )
        body = _body(polled)
        if polled.status == 429 or _error(body) == "slow_down":
            raise PollPending(_seconds(body.get("interval"), 10))
        if polled.status in (403, 404) or _error(body) in (
            "deviceauth_authorization_pending",
            "authorization_pending",
        ):
            raise PollPending(_seconds(body.get("interval"), 5))
        if polled.status in (408,) or polled.status >= 500:
            raise PollPending(_seconds(body.get("interval"), 5))
        code = _text(body, "authorization_code")
        verifier = _text(body, "code_verifier")
        if polled.status >= 300 or code is None or verifier is None:
            raise ProviderError("ChatGPT refused the device sign-in.")
        client_id = _openai_code_client()
        redirect = f"{ORIGINS.openai_auth}/deviceauth/callback"
        path = "/oauth/token"
    else:
        fields = _returned(answer, attempt.state)
        expected_client = attempt.kept.get("client_id")
        client_id = fields.get("client_id", expected_client or "dynamic_agent_client")
        if expected_client is not None and client_id != expected_client:
            raise ProviderError("ChatGPT returned a different app registration.")
        code = fields["code"]
        verifier = attempt.verifier
        redirect = attempt.redirect_uri
        path = "/api/accounts/oauth/token"
    form = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": redirect,
    }
    if attempt.redirect_uri is not None:
        form["resource"] = "https://api.openai.com/v1"
    response = await _form(ORIGINS.openai_auth, path, form)
    tokens = _oauth_tokens(response)
    subject, email = await _openai_identity(
        _text(_body(response), "id_token"),
        client_id,
        None if attempt.redirect_uri is None else attempt.nonce,
    )
    if attempt.kept.get("subject") not in (None, subject):
        raise ProviderError("That is a different ChatGPT account. Sign out first.")
    scopes = set((_text(_body(response), "scope") or "").split())
    # Only the direct browser grant requests this scope. Device grants use the
    # Codex endpoint and must identify the account to route each request to.
    if attempt.redirect_uri is not None and "chatgpt.tokens.use.direct" not in scopes:
        raise ProviderError("ChatGPT signed in without allowing plan use.")
    details = {
        "flow": "code" if attempt.redirect_uri is None else "browser",
        "subject": subject,
    }
    if attempt.redirect_uri is not None:
        details["client_id"] = client_id
    elif "client_id" in attempt.kept:
        details["client_id"] = attempt.kept["client_id"]
    if "host_id" in attempt.kept:
        details["host_id"] = attempt.kept["host_id"]
    account = _plan_account(tokens.access_token) or _plan_account(
        _text(_body(response), "id_token")
    )
    if attempt.redirect_uri is None and not account:
        raise ProviderError("ChatGPT did not identify the account for device sign-in.")
    if account:
        details["account_id"] = account
    return OAuthTokens(
        tokens.access_token,
        tokens.refresh_token,
        tokens.expires_at,
        details,
        email,
    )


def _copilot_token_form(attempt: ProtocolAttempt, answer: str) -> dict[str, str]:
    client_id = _env("DROVER_COPILOT_CLIENT_ID", "The Copilot app is not configured.")
    if attempt.redirect_uri is None:
        form = {
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": client_id,
            "device_code": _kept(attempt, "device_code"),
        }
        secret = os.environ.get("DROVER_COPILOT_CLIENT_SECRET", "").strip()
        if secret:
            form["client_secret"] = secret
        return form
    return {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "client_secret": _env(
            "DROVER_COPILOT_CLIENT_SECRET", "The Copilot app secret is not configured."
        ),
        "code": _returned(answer, attempt.state)["code"],
        "redirect_uri": attempt.redirect_uri,
        "code_verifier": attempt.verifier,
    }


def _device_step(response: JsonResponse) -> ProtocolStep:
    body = _body(response)
    device = _text(body, "device_code")
    code = _text(body, "user_code")
    address = _text(body, "verification_uri_complete") or _text(body, "verification_uri")
    if response.status >= 300 or device is None or code is None or address is None:
        raise ProviderError("The provider returned a malformed device sign-in answer.")
    parsed = urlsplit(address)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ProviderError("The provider returned an unsafe verification address.")
    return ProtocolStep(
        parsed.geturl(),
        "poll",
        code,
        _seconds(body.get("interval"), 5),
        min(_seconds(body.get("expires_in"), 900), 900),
        {"device_code": device},
    )


def _device_tokens(response: JsonResponse) -> OAuthTokens:
    body = _body(response)
    error = _error(body)
    if error == "authorization_pending":
        raise PollPending(_seconds(body.get("interval"), 5))
    if error == "slow_down":
        raise PollPending(_seconds(body.get("interval"), 10))
    if response.status in (408, 429) or response.status >= 500:
        raise PollPending(_seconds(body.get("interval"), 5))
    if response.status >= 300:
        raise ProviderError("The provider refused the device sign-in.")
    return _oauth_tokens(response)


def _oauth_tokens(response: JsonResponse, fallback_refresh: str | None = None) -> OAuthTokens:
    body = _body(response)
    access = _text(body, "access_token")
    if response.status >= 300 or access is None:
        raise ProviderError("The provider refused the token request.")
    seconds = _optional_seconds(body.get("expires_in"), 31_536_000)
    return OAuthTokens(
        access,
        _text(body, "refresh_token") or fallback_refresh,
        None if seconds is None else datetime.now(UTC) + timedelta(seconds=seconds),
    )


async def _json(origin: str, path: str, body: object) -> JsonResponse:
    try:
        async with SecureTransport(
            origin,
            allow_private_network=ORIGINS.allow_private_network,
            max_json_bytes=64 * 1024,
        ) as transport:
            return await transport.request_json("POST", path, body=body)
    except (aiohttp.ClientError, OSError, ValueError):
        raise ProviderError("The provider sign-in service is unavailable.") from None


async def _form(
    origin: str,
    path: str,
    form: dict[str, str],
    headers: dict[str, str] | None = None,
) -> JsonResponse:
    try:
        async with (
            SecureTransport(
                origin,
                allow_private_network=ORIGINS.allow_private_network,
                max_json_bytes=64 * 1024,
            ) as transport,
            transport.stream_form("POST", path, headers=headers, form=form) as response,
        ):
            return JsonResponse(response.status, await _json_or_none(response))
    except (aiohttp.ClientError, OSError, ValueError):
        raise ProviderError("The provider sign-in service is unavailable.") from None


async def _json_or_none(response: aiohttp.ClientResponse) -> object:
    """The answer's JSON, or None for an empty or non-JSON body, so a bare refusal keeps its status
    (CopilotPlanSignIn.Failure ends a sign-in on a 401 or 403 whatever the body says)."""
    raw = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        raw.extend(chunk)
        if len(raw) > 64 * 1024:
            raise ValueError("Provider response exceeds its JSON size limit.")
    try:
        return json.loads(raw)
    except ValueError:
        return None


async def _openai_identity(
    token: str | None, client_id: str, nonce: str | None
) -> tuple[str, str | None]:
    if token is None:
        raise ProviderError("ChatGPT returned no signed identity.")
    parts = token.split(".")
    if len(parts) != 3:
        raise ProviderError("ChatGPT returned a malformed identity.")
    try:
        header = _jwt_part(parts[0])
        claims = _jwt_part(parts[1])
        signature = _base64url_decode(parts[2])
    except (TypeError, ValueError, json.JSONDecodeError):
        raise ProviderError("ChatGPT returned a malformed identity.") from None
    if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
        raise ProviderError("ChatGPT returned an unsupported identity.")
    keys = await _read_json(ORIGINS.openai_auth, "/.well-known/jwks.json")
    listed = _body(keys).get("keys")
    if not isinstance(listed, list):
        raise ProviderError("ChatGPT identity keys are malformed.")
    key = next(
        (
            cast("dict[str, object]", candidate)
            for candidate in listed
            if isinstance(candidate, dict) and candidate.get("kid") == header["kid"]
        ),
        None,
    )
    if key is None or key.get("kty") != "RSA":
        raise ProviderError("ChatGPT did not publish the identity key.")
    try:
        public = rsa.RSAPublicNumbers(
            int.from_bytes(_base64url_decode(cast("str", key["e"]))),
            int.from_bytes(_base64url_decode(cast("str", key["n"]))),
        ).public_key()
        public.verify(
            signature,
            f"{parts[0]}.{parts[1]}".encode("ascii"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
    except (InvalidSignature, KeyError, TypeError, ValueError):
        raise ProviderError("ChatGPT returned an invalid identity.") from None
    now = datetime.now(UTC).timestamp()
    audience = claims.get("aud")
    audience_ok = audience == client_id or (isinstance(audience, list) and client_id in audience)
    expires = claims.get("exp")
    not_before = claims.get("nbf")
    subject = claims.get("sub")
    if (
        claims.get("iss") != "https://auth.openai.com"
        or not audience_ok
        or not isinstance(expires, (int, float))
        or isinstance(expires, bool)
        or now >= expires + 120
        or (
            not_before is not None
            and (
                not isinstance(not_before, (int, float))
                or isinstance(not_before, bool)
                or now < not_before - 120
            )
        )
        or not isinstance(subject, str)
        or not subject
        or (nonce is not None and claims.get("nonce") != nonce)
    ):
        raise ProviderError("ChatGPT returned an invalid identity.")
    email = claims.get("email")
    return subject, email if isinstance(email, str) else None


async def _read_json(origin: str, path: str) -> JsonResponse:
    try:
        async with SecureTransport(
            origin,
            allow_private_network=ORIGINS.allow_private_network,
            max_json_bytes=1024 * 1024,
        ) as transport:
            response = await transport.request_json("GET", path)
    except (aiohttp.ClientError, OSError, ValueError):
        raise ProviderError("The provider sign-in service is unavailable.") from None
    if response.status >= 300:
        raise ProviderError("The provider sign-in service is unavailable.")
    return response


def _returned(answer: str, expected_state: str) -> dict[str, str]:
    try:
        parsed = parse_qs(answer.lstrip("?"), keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise ProviderError("The provider returned a malformed sign-in answer.") from None
    if any(len(values) != 1 for values in parsed.values()):
        raise ProviderError("The provider returned a malformed sign-in answer.")
    fields = {name: values[0] for name, values in parsed.items()}
    state = fields.get("state", "")
    if (
        "error" in fields
        or not fields.get("code")
        or len(state) != len(expected_state)
        or not hmac.compare_digest(state.encode(), expected_state.encode())
    ):
        raise ProviderError("The provider refused the sign-in return.")
    return fields


def _challenge(verifier: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )


def _localhost(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.hostname in ("127.0.0.1", "::1"):
        parsed = parsed._replace(netloc=f"localhost:{parsed.port}")
    return urlunsplit(parsed)


def _required_redirect(value: str | None) -> str:
    if value is None:
        raise ProviderError("This sign-in needs a return address on this device.")
    return value


def _env(name: str, problem: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ProviderError(problem)
    return value


def _openai_code_client() -> str:
    return os.environ.get("DROVER_OPENAI_CODE_CLIENT_ID", "app_EMoamEEZ73f0CkXaXp7hrann").strip()


def _xai_client() -> str:
    return os.environ.get("DROVER_XAI_CLIENT_ID", "b1a00492-073a-47ea-816f-4c329264a828").strip()


def _github_headers() -> dict[str, str]:
    return {"Accept": "application/json", "User-Agent": "DroverHand"}


def _body(response: JsonResponse) -> dict[str, object]:
    if not isinstance(response.body, dict):
        raise ProviderError("The provider returned a malformed sign-in answer.")
    return cast("dict[str, object]", response.body)


def _text(body: dict[str, object], name: str) -> str | None:
    value = body.get(name)
    return value if isinstance(value, str) and value else None


def _error(body: dict[str, object]) -> str | None:
    value = body.get("error")
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and isinstance(value.get("code"), str):
        return cast("str", value["code"])
    return None


def _seconds(value: object, default: int) -> int:
    return _optional_seconds(value, 900) or default


def _optional_seconds(value: object, maximum: int) -> int | None:
    if isinstance(value, str) and value.isascii() and value.isdigit():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 < value <= maximum else None


def _kept(attempt: ProtocolAttempt, name: str) -> str:
    value = attempt.kept.get(name)
    if not value:
        raise ProviderError("The sign-in attempt cannot be resumed.")
    return value


def _plan_account(token: str | None) -> str | None:
    if not token:
        return None
    auth = _jwt_claim(token, "https://api.openai.com/auth")
    if isinstance(auth, dict):
        return _text(auth, "chatgpt_account_id")
    # Also accept the flat claim used by earlier integrations.
    flat = _jwt_claim(token, "https://api.openai.com/auth.chatgpt_account_id")
    return flat if isinstance(flat, str) and flat else None


def _jwt_claim(token: str, name: str) -> object:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        raw = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))
        body = json.loads(raw)
    except (ValueError, json.JSONDecodeError):
        return None
    return body.get(name) if isinstance(body, dict) else None


def _jwt_part(value: str) -> dict[str, object]:
    body = json.loads(_base64url_decode(value))
    if not isinstance(body, dict):
        raise TypeError("JWT part is not an object.")
    return cast("dict[str, object]", body)


def _base64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
