"""Tenant-scoped model sign-in attempts and encrypted credential loading."""

import base64
import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal, cast
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from uuid import UUID, uuid4

import aiohttp

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.policy import Policy
from drover.providers import ProviderClientFactory, ProviderConfig, ProviderError
from drover.providers.openai_compatible import OpenAICompatibleChatClient
from drover.providers.transport import SecureTransport
from drover.signins.runner import ClaudeRunnerClient
from drover.vault import Vault

SignInKind = Literal["openrouter_signin", "anthropic_signin"]


@dataclass(frozen=True, slots=True)
class SignInStart:
    attempt_id: UUID
    address: str
    wait: Literal["return", "paste"]
    code: str | None = None


@dataclass(frozen=True, slots=True)
class SignInResult:
    state: Literal["waiting", "done", "refused", "expired"]
    connection_id: UUID | None = None
    problem: str | None = None


@dataclass(slots=True)
class _Attempt:
    attempt_id: UUID
    space_id: UUID
    user_id: UUID
    kind: SignInKind
    address: str
    wait: Literal["return", "paste"]
    expires_at: datetime
    state: str = field(repr=False)
    verifier: str = field(repr=False)
    kept: dict[str, str] = field(default_factory=dict, repr=False)
    result: SignInResult = field(default_factory=lambda: SignInResult("waiting"))
    finishing: bool = False


class ModelSignIns:
    def __init__(self, pool: DatabasePool, vault: Vault, policy: Policy) -> None:
        self._pool = pool
        self._vault = vault
        self._policy = policy
        self._attempts: dict[UUID, _Attempt] = {}

    async def begin(
        self,
        space_id: UUID,
        user_id: UUID,
        kind: str,
        redirect_uri: str | None,
    ) -> SignInStart:
        if not self._policy.offers(kind):
            raise ProviderError("That kind of sign-in is not available on this server.")
        if kind == "anthropic_signin" and self._policy.values["SubscriptionSignIn"] != "Available":
            raise ProviderError("Personal plan sign-in needs operator approval.")
        if kind not in ("openrouter_signin", "anthropic_signin"):
            raise ProviderError("That kind of sign-in is not implemented by this backend.")
        self._expire()
        for attempt_id, earlier in list(self._attempts.items()):
            if earlier.space_id == space_id and earlier.user_id == user_id and earlier.kind == kind:
                if earlier.finishing:
                    raise ProviderError("Your earlier sign-in is still finishing.")
                self._attempts.pop(attempt_id, None)
        checked_kind = cast("SignInKind", kind)
        attempt = _Attempt(
            uuid4(),
            space_id,
            user_id,
            checked_kind,
            redirect_uri or "",
            "return" if kind == "openrouter_signin" else "paste",
            datetime.now(UTC) + timedelta(minutes=10),
            secrets.token_urlsafe(32),
            secrets.token_urlsafe(48),
        )
        if kind == "openrouter_signin":
            if redirect_uri is None or not _safe_return(redirect_uri):
                raise ProviderError("Use a loopback return address without a query or fragment.")
            attempt.address = _openrouter_address(attempt)
        else:
            profile, address = await _runner_begin()
            attempt.kept["profile"] = profile
            attempt.address = address
        self._attempts[attempt.attempt_id] = attempt
        return SignInStart(
            attempt.attempt_id,
            attempt.address,
            attempt.wait,
        )

    async def finish(
        self,
        space_id: UUID,
        user_id: UUID,
        attempt_id: UUID,
        answer: str,
    ) -> SignInResult | None:
        self._expire()
        attempt = self._attempts.get(attempt_id)
        if attempt is None or attempt.space_id != space_id or attempt.user_id != user_id:
            return None
        if attempt.result.state != "waiting" or attempt.finishing:
            return attempt.result
        attempt.finishing = True
        try:
            if attempt.kind == "openrouter_signin":
                access_token = await _openrouter_finish(attempt, answer)
                details: dict[str, str] = {}
                label = None
            else:
                profile = attempt.kept.get("profile", "")
                await _runner_finish(profile, answer)
                access_token = profile
                details = {"profile": profile}
                label = None
            connection = await self._store(attempt, access_token, details, label)
            attempt.result = SignInResult("done", connection)
        except ProviderError as failure:
            attempt.result = SignInResult("refused", problem=str(failure))
        finally:
            attempt.finishing = False
            attempt.expires_at = datetime.now(UTC) + timedelta(minutes=10)
        return attempt.result

    def read(self, space_id: UUID, user_id: UUID, attempt_id: UUID) -> SignInResult | None:
        self._expire()
        attempt = self._attempts.get(attempt_id)
        return (
            attempt.result
            if attempt is not None and attempt.space_id == space_id and attempt.user_id == user_id
            else None
        )

    def cancel(self, space_id: UUID, user_id: UUID, attempt_id: UUID) -> bool:
        attempt = self._attempts.get(attempt_id)
        if (
            attempt is None
            or attempt.space_id != space_id
            or attempt.user_id != user_id
            or attempt.finishing
        ):
            return False
        self._attempts.pop(attempt_id, None)
        return True

    async def sign_out(self, space_id: UUID, user_id: UUID, connection_id: UUID) -> bool:
        scope = TenantScope(self._pool.raw_pool, TenantContext(space_id, user_id))
        async with scope.begin() as work:
            found = await work.connection.fetchrow(
                """SELECT c.kind,s.id credential_id,s.secret_id
                     FROM model_connection_credentials s
                     JOIN model_connections c ON c.id=s.model_connection_id
                    WHERE s.model_connection_id=$1 AND s.audience_user_id=$2""",
                connection_id,
                user_id,
            )
            if found is None:
                return False
            tokens = json.loads(
                await self._vault.reveal(
                    work,
                    space_id,
                    found["secret_id"],
                    "oauth_tokens",
                    audience=user_id,
                )
            )
        if found["kind"] == "anthropic_signin":
            profile = _details(tokens).get("profile")
            if profile:
                await _runner_delete(profile)
        async with scope.begin() as work:
            await work.connection.execute(
                "DELETE FROM model_connection_credentials WHERE id=$1",
                found["credential_id"],
            )
            await work.connection.execute(
                "DELETE FROM secrets WHERE id=$1 AND kind='oauth_tokens'",
                found["secret_id"],
            )
            await work.commit()
        return True

    async def _store(
        self,
        attempt: _Attempt,
        access_token: str,
        details: dict[str, str],
        account_label: str | None,
    ) -> UUID:
        tokens = json.dumps(
            {
                "access_token": access_token,
                "details": details,
                "account_label": account_label,
            },
            separators=(",", ":"),
        )
        scope = TenantScope(
            self._pool.raw_pool,
            TenantContext(attempt.space_id, attempt.user_id),
        )
        async with scope.begin() as work:
            await work.connection.fetchval(
                "SELECT id FROM spaces WHERE id=$1 FOR UPDATE", attempt.space_id
            )
            connection = await work.connection.fetchval(
                "SELECT id FROM model_connections WHERE space_id=$1 AND kind=$2 ORDER BY id LIMIT 1",
                attempt.space_id,
                attempt.kind,
            )
            if connection is None:
                connection = uuid4()
                await work.connection.execute(
                    """INSERT INTO model_connections
                       (id,space_id,name,kind,base_url,auth_kind,credential_scope,status)
                       VALUES($1,$2,$3,$4,NULL,'sign_in','per_user','ready')""",
                    connection,
                    attempt.space_id,
                    "OpenRouter" if attempt.kind == "openrouter_signin" else "Claude plan",
                    attempt.kind,
                )
            old = await work.connection.fetchrow(
                """SELECT id,secret_id FROM model_connection_credentials
                    WHERE model_connection_id=$1 AND audience_user_id=$2 FOR UPDATE""",
                connection,
                attempt.user_id,
            )
            secret_id = await self._vault.store(
                work,
                attempt.space_id,
                attempt.user_id,
                "oauth_tokens",
                tokens,
                private=True,
            )
            if old is None:
                await work.connection.execute(
                    """INSERT INTO model_connection_credentials
                       (id,space_id,audience_user_id,model_connection_id,secret_id,
                        account_label,status,renewed_at)
                       VALUES($1,$2,$3,$4,$5,$6,'active',now())""",
                    uuid4(),
                    attempt.space_id,
                    attempt.user_id,
                    connection,
                    secret_id,
                    account_label,
                )
            else:
                await work.connection.execute(
                    """UPDATE model_connection_credentials
                          SET secret_id=$2,account_label=$3,status='active',renewed_at=now()
                        WHERE id=$1""",
                    old["id"],
                    secret_id,
                    account_label,
                )
                await work.connection.execute(
                    "DELETE FROM secrets WHERE id=$1 AND kind='oauth_tokens'",
                    old["secret_id"],
                )
            await work.commit()
        return cast("UUID", connection)

    def _expire(self) -> None:
        now = datetime.now(UTC)
        for attempt_id, attempt in list(self._attempts.items()):
            if attempt.result.state == "waiting" and attempt.expires_at <= now:
                attempt.result = SignInResult("expired", problem="Sign-in took too long.")
                attempt.expires_at = now + timedelta(minutes=10)
            elif attempt.result.state != "waiting" and attempt.expires_at <= now:
                self._attempts.pop(attempt_id, None)


async def load_signed_in_provider(
    pool: DatabasePool,
    vault: Vault,
    policy: Policy,
    space_id: UUID,
    user_id: UUID,
    connection_id: UUID,
    model: str,
) -> OpenAICompatibleChatClient | ClaudeRunnerClient:
    scope = TenantScope(pool.raw_pool, TenantContext(space_id, user_id))
    async with scope.begin() as work:
        row = await work.connection.fetchrow(
            """SELECT c.kind,s.secret_id
                 FROM model_connections c
                 JOIN model_connection_credentials s ON s.model_connection_id=c.id
                WHERE c.id=$1 AND c.auth_kind='sign_in' AND c.status='ready'
                  AND s.audience_user_id=$2 AND s.status='active'""",
            connection_id,
            user_id,
        )
        if row is None:
            raise ProviderError("The model sign-in is unavailable.")
        if row["kind"] == "anthropic_signin" and policy.values["SubscriptionSignIn"] != "Available":
            raise ProviderError("Personal plan sign-in needs operator approval.")
        raw = await vault.reveal(
            work,
            space_id,
            row["secret_id"],
            "oauth_tokens",
            audience=user_id,
        )
    try:
        tokens = json.loads(raw)
    except json.JSONDecodeError:
        raise ProviderError("The model sign-in could not be read.") from None
    access_token = tokens.get("access_token") if isinstance(tokens, dict) else None
    if not isinstance(access_token, str) or not access_token:
        raise ProviderError("The model sign-in has ended.")
    if row["kind"] == "openrouter_signin":
        return cast(
            "OpenAICompatibleChatClient",
            ProviderClientFactory.create(
                ProviderConfig(
                    "openai_compatible",
                    model,
                    "https://openrouter.ai/api/v1",
                    access_token,
                )
            ),
        )
    if row["kind"] == "anthropic_signin":
        settings = _runner_settings()
        profile = _details(tokens).get("profile")
        if not profile:
            raise ProviderError("The Claude sign-in has ended.")
        return ClaudeRunnerClient(
            SecureTransport(settings[0], allow_private_network=True),
            profile,
            model,
            settings[1],
        )
    raise ProviderError("That model sign-in kind is not implemented.")


def _openrouter_address(attempt: _Attempt) -> str:
    challenge = _base64url(hashlib.sha256(attempt.verifier.encode("ascii")).digest())
    redirect = urlsplit(attempt.address)
    if redirect.hostname in ("127.0.0.1", "::1"):
        redirect = redirect._replace(netloc=f"localhost:{redirect.port}")
    query = urlencode(
        {
            "callback_url": urlunsplit(redirect),
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": attempt.state,
            "key_label": "DroverHand",
            "expiration": "never",
        }
    )
    return f"https://openrouter.ai/auth?{query}"


async def _openrouter_finish(attempt: _Attempt, answer: str) -> str:
    try:
        values = parse_qs(answer.lstrip("?"), strict_parsing=True)
    except ValueError:
        raise ProviderError("The provider returned a malformed sign-in answer.") from None
    state = values.get("state", [""])[0]
    code = values.get("code", [""])[0]
    if not code or not hmac.compare_digest(state.encode(), attempt.state.encode()):
        raise ProviderError("The provider refused the sign-in return.")
    try:
        async with SecureTransport(
            "https://openrouter.ai", allow_private_network=False, max_json_bytes=64 * 1024
        ) as transport:
            response = await transport.request_json(
                "POST",
                "/api/v1/auth/keys",
                body={
                    "code": code,
                    "code_verifier": attempt.verifier,
                    "code_challenge_method": "S256",
                },
            )
    except (aiohttp.ClientError, OSError, ValueError):
        raise ProviderError("The provider sign-in service is unavailable.") from None
    if response.status >= 300:
        raise ProviderError("The provider refused the sign-in code.")
    key = response.body.get("key") if isinstance(response.body, dict) else None
    if not isinstance(key, str) or not key:
        raise ProviderError("The provider returned a malformed sign-in answer.")
    return key


async def _runner_begin() -> tuple[str, str]:
    url, secret = _runner_settings()
    try:
        async with SecureTransport(
            url, allow_private_network=True, max_json_bytes=64 * 1024
        ) as transport:
            response = await transport.request_json(
                "POST", "/v1/sign-ins", headers=_runner_headers(secret)
            )
    except (aiohttp.ClientError, OSError, ValueError):
        raise ProviderError("The Claude runner could not start a sign-in.") from None
    body = response.body if isinstance(response.body, dict) else {}
    profile = body.get("profile")
    address = body.get("address")
    if (
        response.status >= 300
        or not isinstance(profile, str)
        or not _profile(profile)
        or not isinstance(address, str)
        or urlsplit(address).scheme != "https"
    ):
        raise ProviderError("The Claude runner could not start a sign-in.")
    return profile, address


async def _runner_finish(profile: str, code: str) -> None:
    if not _profile(profile) or not _whole_code(code):
        raise ProviderError("Copy the whole Claude code, including the # in the middle.")
    url, secret = _runner_settings()
    try:
        async with SecureTransport(
            url, allow_private_network=True, max_json_bytes=64 * 1024
        ) as transport:
            response = await transport.request_json(
                "POST",
                f"/v1/sign-ins/{profile}/code",
                headers=_runner_headers(secret),
                body={"code": code.strip()},
            )
    except (aiohttp.ClientError, OSError, ValueError):
        raise ProviderError("The Claude runner could not finish the sign-in.") from None
    if response.status >= 300:
        raise ProviderError("Claude did not accept that code. Start the sign-in again.")


async def _runner_delete(profile: str) -> None:
    if not _profile(profile):
        return
    url, secret = _runner_settings()
    try:
        async with (
            SecureTransport(url, allow_private_network=True) as transport,
            transport.stream(
                "DELETE", f"/v1/profiles/{profile}", headers=_runner_headers(secret)
            ) as response,
        ):
            await response.read()
    except (aiohttp.ClientError, OSError, ValueError):
        return


def _runner_settings() -> tuple[str, str]:
    url = os.environ.get("DROVER_CLAUDE_RUNNER_URL", "").strip()
    secret = os.environ.get("DROVER_CLAUDE_RUNNER_SECRET", "").strip()
    if not url or len(secret) < 32:
        raise ProviderError("The Claude runner is not configured.")
    return url, secret


def _runner_headers(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}


def _safe_return(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "http"
            and parsed.hostname in ("localhost", "127.0.0.1", "::1")
            and parsed.port is not None
            and parsed.username is None
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        return False


def _profile(value: str) -> bool:
    return len(value) == 32 and all(character in "0123456789abcdef" for character in value)


def _whole_code(value: str) -> bool:
    return (
        2 < len(value.strip()) <= 2048
        and value.count("#") == 1
        and not any(character.isspace() or ord(character) < 32 for character in value.strip())
    )


def _details(tokens: object) -> dict[str, str]:
    if not isinstance(tokens, dict) or not isinstance(tokens.get("details"), dict):
        return {}
    return {
        key: value
        for key, value in tokens["details"].items()
        if isinstance(key, str) and isinstance(value, str)
    }


def _base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")
