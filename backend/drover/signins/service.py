"""Tenant-scoped model sign-in attempts and encrypted credential loading."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Literal, cast
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import aiohttp
import asyncpg

from drover.agents.renewing import RenewingCompatibleClient, RenewingResponsesClient
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.models.connections import SIGN_IN_KINDS
from drover.policy import Policy
from drover.providers import (
    OpenAIResponsesClient,
    ProviderError,
)
from drover.providers.failures import ProviderFailure
from drover.providers.fixed import plan_default_effort
from drover.providers.openai_compatible import OpenAICompatibleChatClient
from drover.providers.quotas import Quotas
from drover.providers.transport import ConversationConnections, SecureTransport
from drover.signins.protocols import (
    OAuthTokens,
    PollPending,
    ProtocolAttempt,
    SignInEndedError,
    begin_protocol,
    finish_protocol,
    refresh_protocol,
    revoke_protocol,
)
from drover.signins.protocols import SignInKind as OAuthSignInKind
from drover.signins.runner import RUNNER_MISSING, ClaudeRunnerClient
from drover.vault import Vault

SignInKind = Literal[
    "openai_signin",
    "anthropic_signin",
    "openrouter_signin",
    "poe_signin",
    "xai_signin",
    "copilot_signin",
]


# ChatGPT leaves out of its catalog every model that needs a newer client than the one named here.
# A real release number hides each new model until it is raised, so this one is above any release.
CATALOG_CLIENT_VERSION = "99.99.99"


class SignInProblem(ProviderError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True, slots=True)
class SignInStart:
    attempt_id: UUID
    address: str
    wait: Literal["return", "paste", "poll"]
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
    redirect_uri: str | None
    wait: Literal["return", "paste", "poll"]
    expires_at: datetime
    state: str = field(repr=False)
    nonce: str = field(repr=False)
    verifier: str = field(repr=False)
    kept: dict[str, str] = field(default_factory=dict, repr=False)
    result: SignInResult = field(default_factory=lambda: SignInResult("waiting"))
    finishing: bool = False
    interval_seconds: int = 5
    next_poll: datetime | None = None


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
            raise SignInProblem(400, "That kind of sign-in is not available on this server.")
        if (
            kind
            in (
                "openai_signin",
                "anthropic_signin",
                "xai_signin",
                "copilot_signin",
            )
            and self._policy.values["SubscriptionSignIn"] != "Available"
        ):
            raise SignInProblem(403, "Personal plan sign-in needs operator approval.")
        supported = (
            "openai_signin",
            "anthropic_signin",
            "openrouter_signin",
            "poe_signin",
            "xai_signin",
            "copilot_signin",
        )
        if kind not in supported:
            raise SignInProblem(400, "That kind of sign-in is not implemented by this backend.")
        self._expire()
        for attempt_id, earlier in list(self._attempts.items()):
            if earlier.space_id == space_id and earlier.user_id == user_id and earlier.kind == kind:
                if earlier.finishing:
                    raise SignInProblem(409, "Your earlier sign-in is still finishing.")
                self._attempts.pop(attempt_id, None)
        checked_kind = cast("SignInKind", kind)
        attempt_id = uuid4()
        if kind == "openrouter_signin" and redirect_uri is None:
            redirect_uri = _server_return(attempt_id)
        attempt = _Attempt(
            attempt_id=attempt_id,
            space_id=space_id,
            user_id=user_id,
            kind=checked_kind,
            address=redirect_uri or "",
            redirect_uri=redirect_uri,
            wait="paste" if kind == "anthropic_signin" else "return",
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
            state=secrets.token_urlsafe(32),
            nonce=secrets.token_urlsafe(32),
            verifier=secrets.token_urlsafe(48),
        )
        if kind == "openai_signin":
            attempt.kept.update(await self._earlier_details(space_id, user_id, checked_kind))
            attempt.kept.setdefault("host_id", f"urn:uuid:{uuid4()}")
        code: str | None = None
        if not accepts_return(checked_kind, redirect_uri, server_return=_server_return(attempt_id)):
            raise ProviderError("Use an allowed return address without a query or fragment.")
        if kind == "anthropic_signin":
            profile, address = await _runner_begin()
            attempt.kept["profile"] = profile
            attempt.address = address
        else:
            step = await begin_protocol(_protocol_attempt(attempt))
            attempt.address = step.address
            attempt.wait = step.wait
            attempt.kept.update(step.kept)
            attempt.interval_seconds = step.interval_seconds
            attempt.expires_at = datetime.now(UTC) + timedelta(seconds=step.lifetime_seconds)
            if step.wait == "poll":
                attempt.next_poll = datetime.now(UTC) + timedelta(seconds=step.interval_seconds)
            code = step.code
        self._attempts[attempt.attempt_id] = attempt
        return SignInStart(
            attempt.attempt_id,
            attempt.address,
            attempt.wait,
            code,
        )

    async def finish(
        self,
        space_id: UUID,
        user_id: UUID,
        attempt_id: UUID,
        answer: str,
    ) -> SignInResult | None:
        return await self._finish(space_id, user_id, attempt_id, answer, allow_poll=False)

    async def _finish(
        self,
        space_id: UUID,
        user_id: UUID,
        attempt_id: UUID,
        answer: str,
        *,
        allow_poll: bool,
    ) -> SignInResult | None:
        self._expire()
        attempt = self._attempts.get(attempt_id)
        if attempt is None or attempt.space_id != space_id or attempt.user_id != user_id:
            return None
        if attempt.wait == "poll" and not allow_poll:
            return SignInResult(
                "waiting",
                problem="This sign-in finishes by itself once you approve it.",
            )
        if attempt.result.state != "waiting" or attempt.finishing:
            return attempt.result
        attempt.finishing = True
        try:
            scope = TenantScope(self._pool.raw_pool, TenantContext(space_id, user_id))
            async with scope.begin() as work:
                if not await work.connection.fetchval(
                    "SELECT true FROM memberships WHERE user_id=$1 AND space_id=$2",
                    user_id,
                    space_id,
                ):
                    raise ProviderError("That sign-in is no longer available.")
            if attempt.kind == "anthropic_signin":
                profile = attempt.kept.get("profile", "")
                await _runner_finish(profile, answer)
                tokens = OAuthTokens(profile, details={"profile": profile})
            else:
                tokens = await finish_protocol(_protocol_attempt(attempt), answer)
            connection = await self._store(attempt, tokens)
            attempt.result = SignInResult("done", connection)
        except PollPending as pending:
            attempt.interval_seconds = max(attempt.interval_seconds, pending.interval_seconds)
            attempt.next_poll = datetime.now(UTC) + timedelta(seconds=attempt.interval_seconds)
        except ProviderError as failure:
            attempt.result = SignInResult("refused", problem=str(failure))
        finally:
            attempt.finishing = False
            if attempt.result.state != "waiting":
                attempt.expires_at = datetime.now(UTC) + timedelta(minutes=10)
        return attempt.result

    async def finish_from_return(
        self,
        attempt_id: UUID,
        answer: str,
        caller_user_id: UUID,
    ) -> SignInResult | None:
        self._expire()
        attempt = self._attempts.get(attempt_id)
        if (
            attempt is None
            or attempt.kind != "openrouter_signin"
            or not attempt.redirect_uri
            or attempt.redirect_uri != _server_return(attempt_id)
            or attempt.result.state != "waiting"
            or attempt.finishing
            or caller_user_id != attempt.user_id
        ):
            return None
        return await self._finish(
            attempt.space_id,
            attempt.user_id,
            attempt_id,
            answer,
            allow_poll=False,
        )

    async def read(self, space_id: UUID, user_id: UUID, attempt_id: UUID) -> SignInResult | None:
        self._expire()
        attempt = self._attempts.get(attempt_id)
        if attempt is None or attempt.space_id != space_id or attempt.user_id != user_id:
            return None
        if (
            attempt.wait == "poll"
            and attempt.result.state == "waiting"
            and not attempt.finishing
            and (attempt.next_poll is None or attempt.next_poll <= datetime.now(UTC))
        ):
            return await self._finish(space_id, user_id, attempt_id, "", allow_poll=True)
        return attempt.result

    def cancel(
        self, space_id: UUID, user_id: UUID, attempt_id: UUID
    ) -> Literal["cancelled", "not_found", "ending"]:
        attempt = self._attempts.get(attempt_id)
        if (
            attempt is None
            or attempt.space_id != space_id
            or attempt.user_id != user_id
            or attempt.wait != "poll"
        ):
            return "not_found"
        if attempt.finishing or attempt.result.state != "waiting":
            return "ending"
        self._attempts.pop(attempt_id, None)
        return "cancelled"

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
        else:
            await revoke_protocol(str(found["kind"]), _tokens(tokens))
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
        value: OAuthTokens,
    ) -> UUID:
        tokens = json.dumps(
            {
                "access_token": value.access_token,
                "refresh_token": value.refresh_token,
                "expires_at": value.expires_at.isoformat()
                if value.expires_at is not None
                else None,
                "details": value.details,
                "account_label": value.account_label,
            },
            separators=(",", ":"),
        )
        scope = TenantScope(
            self._pool.raw_pool,
            TenantContext(attempt.space_id, attempt.user_id),
        )
        async with scope.begin() as work:
            if not await work.connection.fetchval(
                """SELECT true FROM spaces s JOIN memberships m ON m.space_id=s.id
                   WHERE s.id=$1 AND m.user_id=$2 FOR UPDATE OF s FOR SHARE OF m""",
                attempt.space_id,
                attempt.user_id,
            ) or attempt.expires_at <= datetime.now(UTC):
                raise ProviderError("That sign-in is no longer available.")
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
                    _display_name(attempt.kind),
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
                        account_label,status,expires_at,renewed_at)
                       VALUES($1,$2,$3,$4,$5,$6,'active',$7,now())""",
                    uuid4(),
                    attempt.space_id,
                    attempt.user_id,
                    connection,
                    secret_id,
                    value.account_label,
                    value.expires_at,
                )
            else:
                await work.connection.execute(
                    """UPDATE model_connection_credentials
                          SET quota_windows=NULL, quota_generation=gen_random_uuid(), secret_id=$2,account_label=$3,status='active',expires_at=$4,
                              renewed_at=now(),renew_attempted_at=NULL
                        WHERE id=$1""",
                    old["id"],
                    secret_id,
                    value.account_label,
                    value.expires_at,
                )
                await work.connection.execute(
                    "DELETE FROM secrets WHERE id=$1 AND kind='oauth_tokens'",
                    old["secret_id"],
                )
            await work.commit()
        return cast("UUID", connection)

    async def _earlier_details(
        self,
        space_id: UUID,
        user_id: UUID,
        kind: SignInKind,
    ) -> dict[str, str]:
        scope = TenantScope(self._pool.raw_pool, TenantContext(space_id, user_id))
        async with scope.begin() as work:
            row = await work.connection.fetchrow(
                """SELECT s.secret_id
                     FROM model_connections c
                     JOIN model_connection_credentials s ON s.model_connection_id=c.id
                    WHERE c.space_id=$1 AND c.kind=$2 AND s.audience_user_id=$3
                      AND s.status='active'
                    ORDER BY s.renewed_at DESC LIMIT 1""",
                space_id,
                kind,
                user_id,
            )
            if row is None:
                return {}
            raw = await self._vault.reveal(
                work,
                space_id,
                row["secret_id"],
                "oauth_tokens",
                audience=user_id,
            )
        try:
            return _details(json.loads(raw))
        except json.JSONDecodeError:
            return {}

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
    revealed: Callable[[str], None] | None = None,
    connections: ConversationConnections | None = None,
    quotas: Quotas | None = None,
) -> OpenAICompatibleChatClient | OpenAIResponsesClient | ClaudeRunnerClient:
    """The person's signed-in client for one run. It borrows ``connections``, those of
    this person's calls only; a renewal of the sign-in always opens its own.

    ``revealed`` is handed the access token, and each token renewed for the client after it, so
    the run removes them wherever they show (RenewingChatClient's revealed, Redactor.Remember).
    No token is logged or kept in a repr.
    """
    scope = TenantScope(pool.raw_pool, TenantContext(space_id, user_id))
    async with scope.begin() as work:
        row = await work.connection.fetchrow(
            """SELECT c.kind,s.id credential_id,s.secret_id,s.status,s.account_label,s.quota_generation,
                        m.capabilities || coalesce(m.operator_capabilities, '{}'::jsonb) AS model_facts
                 FROM model_connections c
                 JOIN model_connection_credentials s ON s.model_connection_id=c.id
                 LEFT JOIN model_catalog m ON m.model_connection_id=c.id AND m.model=$4
                WHERE c.id=$1 AND c.kind=ANY($3::text[]) AND c.status='ready'
                  AND s.audience_user_id=$2""",
            connection_id,
            user_id,
            SIGN_IN_KINDS,
            model,
        )
        if row is None or (row["status"] == "needs_sign_in" and row["account_label"] is None):
            # A row kept after a sign-out holds no account label: the person is not signed in.
            raise ProviderError("The model sign-in is unavailable.")
        if row["status"] == "needs_sign_in":
            # ModelCredentials.Get: the row is kept and says so, and nothing is sent again.
            raise SignInEndedError
        if row["status"] != "active":
            raise ProviderError("The model sign-in is unavailable.")
        if (
            row["kind"]
            in (
                "openai_signin",
                "anthropic_signin",
                "xai_signin",
                "copilot_signin",
            )
            and policy.values["SubscriptionSignIn"] != "Available"
        ):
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
    current = _tokens(tokens)
    kind = str(row["kind"])
    if (
        current.expires_at is not None
        and current.expires_at <= datetime.now(UTC)
        and not current.refresh_token
    ):
        await _mark_ended(
            pool,
            space_id,
            user_id,
            cast("UUID", row["credential_id"]),
            cast("UUID", row["secret_id"]),
        )
        raise SignInEndedError
    token = RunToken(
        pool,
        vault,
        space_id,
        user_id,
        cast("UUID", row["credential_id"]),
        cast("UUID", row["secret_id"]),
        kind,
        current,
        revealed,
    )
    if kind != "anthropic_signin":
        await token.ready()
        current = token.tokens
    if quotas and quotas.kind == kind:
        quotas.generation = row["quota_generation"]
    transport = partial(
        SecureTransport,
        quotas=quotas,
        model_stream_seconds=policy.limit("MaxModelStreamMinutes") * 60,
        connections=connections.signed_in(user_id) if connections else None,
    )
    if kind == "openrouter_signin":
        return RenewingCompatibleClient(
            token,
            transport("https://openrouter.ai/api/v1", allow_private_network=False),
            model,
            current.access_token,
        )
    if kind == "poe_signin":
        return RenewingCompatibleClient(
            token,
            transport("https://api.poe.com/v1", allow_private_network=False),
            model,
            current.access_token,
        )
    if kind == "copilot_signin":
        return RenewingCompatibleClient(
            token,
            transport("https://api.individual.githubcopilot.com", allow_private_network=False),
            model,
            current.access_token,
            extra_headers={"User-Agent": "DroverHand"},
            close_tool_objects=True,
        )
    if kind == "xai_signin":
        return RenewingResponsesClient(
            token,
            transport("https://api.x.ai/v1", allow_private_network=False),
            model,
            current.access_token,
        )
    if kind == "openai_signin":
        default_effort = plan_default_effort(model, json.loads(row["model_facts"] or "{}"))
        if current.details.get("flow") == "code":
            account = current.details.get("account_id")
            if account is None:
                raise ProviderError("The ChatGPT sign-in has no account.")
            return RenewingResponsesClient(
                token,
                transport("https://chatgpt.com/backend-api", allow_private_network=False),
                model,
                current.access_token,
                responses_path="/codex/responses",
                models_path=f"/codex/models?client_version={CATALOG_CLIENT_VERSION}",
                extra_headers={
                    "chatgpt-account-id": account,
                    "originator": "drover",
                    "OpenAI-Beta": "responses=experimental",
                },
                plan="code",
                default_effort=default_effort,
            )
        return RenewingResponsesClient(
            token,
            transport("https://api.openai.com/v1", allow_private_network=False),
            model,
            current.access_token,
            plan="browser",
            default_effort=default_effort,
        )
    if kind == "anthropic_signin":
        settings = _runner_settings()
        profile = current.details.get("profile")
        if not profile:
            raise ProviderError("The Claude sign-in has ended.")
        return ClaudeRunnerClient(
            transport(settings[0], allow_private_network=True).for_model_stream(),
            profile,
            model,
            settings[1],
        )
    raise ProviderError("That model sign-in kind is not implemented.")


# ModelCredentials.RefreshLead: an access token that runs out sooner than this is renewed first.
REFRESH_LEAD = timedelta(minutes=5)
# The kinds whose access token this server renews (each has a refresh protocol).
_RENEWED = frozenset({"openai_signin", "xai_signin", "copilot_signin"})


class RunToken:
    """One person's sign-in for the calls of one run (ModelCredential with its SignIn handle).

    ready() answers from memory while the token is far from its end: no lock, no database read.
    Only a token within REFRESH_LEAD of its end goes to the locked renewal, which reads the row
    again (another run may have renewed it) before it asks the provider.
    """

    def __init__(
        self,
        pool: DatabasePool,
        vault: Vault,
        space_id: UUID,
        user_id: UUID,
        credential_id: UUID,
        secret_id: UUID,
        kind: str,
        tokens: OAuthTokens,
        revealed: Callable[[str], None] | None = None,
    ) -> None:
        self._pool = pool
        self._vault = vault
        self._space_id = space_id
        self._user_id = user_id
        self._credential_id = credential_id
        self._secret_id = secret_id
        self._kind = kind
        self._gate = asyncio.Lock()
        self._revealed = revealed
        self._tokens = tokens
        if revealed is not None:
            revealed(tokens.access_token)

    @property
    def tokens(self) -> OAuthTokens:
        return self._tokens

    @tokens.setter
    def tokens(self, value: OAuthTokens) -> None:
        # Every token this run is handed is told first, before any call can carry it.
        if self._revealed is not None and value.access_token != self._tokens.access_token:
            self._revealed(value.access_token)
        self._tokens = value

    @property
    def ends(self) -> bool:
        return self.tokens.expires_at is not None

    def _runs_out_soon(self) -> bool:
        ends = self.tokens.expires_at
        return ends is not None and ends <= datetime.now(UTC) + REFRESH_LEAD

    async def ready(self) -> str:
        """ModelCredentials.Ready: one caller renews at a time, so parallel calls share it."""
        if self._kind not in _RENEWED or not self._runs_out_soon():
            return self.tokens.access_token
        async with self._gate:
            if self._runs_out_soon():
                self.tokens, _ = await _refresh_tokens(
                    self._pool,
                    self._vault,
                    self._space_id,
                    self._user_id,
                    self._credential_id,
                    cast("OAuthSignInKind", self._kind),
                )
        return self.tokens.access_token

    async def recover(self, rejected: str) -> str | None:
        """RenewingChatClient.Recover, with ModelCredentials.EndAfterRejection."""
        async with self._gate:
            if self.tokens.expires_at is None:
                # A key the provider made has no end: its refusal is the sign-in being over.
                await _mark_ended(
                    self._pool, self._space_id, self._user_id, self._credential_id, self._secret_id
                )
                raise SignInEndedError
            if self._kind not in _RENEWED:
                return None
            if self.tokens.access_token != rejected:
                return self.tokens.access_token
            self.tokens, _ = await _refresh_tokens(
                self._pool,
                self._vault,
                self._space_id,
                self._user_id,
                self._credential_id,
                cast("OAuthSignInKind", self._kind),
                force=True,
                rejected=rejected,
            )
            value = self.tokens.access_token
            return None if value == rejected else value


def _protocol_attempt(attempt: _Attempt) -> ProtocolAttempt:
    return ProtocolAttempt(
        cast("OAuthSignInKind", attempt.kind),
        attempt.redirect_uri,
        attempt.state,
        attempt.nonce,
        attempt.verifier,
        attempt.kept,
    )


def _server_return(attempt_id: UUID) -> str | None:
    public = os.environ.get("DROVER_PUBLIC_URL", "").strip().rstrip("/")
    if not public:
        return None
    try:
        parsed = urlsplit(public)
    except ValueError:
        return None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        return None
    return f"{public}/api/model-sign-in/return/{attempt_id}"


def _display_name(kind: SignInKind) -> str:
    return {
        "openai_signin": "ChatGPT plan",
        "anthropic_signin": "Claude plan",
        "openrouter_signin": "OpenRouter",
        "poe_signin": "Poe",
        "xai_signin": "Grok plan",
        "copilot_signin": "GitHub Copilot",
    }[kind]


def _tokens(value: object) -> OAuthTokens:
    if not isinstance(value, dict):
        raise ProviderError("The model sign-in could not be read.")
    # ModelCredentials.Write used JsonSerializerDefaults.Web before the Python migration.
    access = value.get("access_token", value.get("accessToken"))
    refresh = value.get("refresh_token", value.get("refreshToken"))
    expires = value.get("expires_at", value.get("expiresAt"))
    label = value.get("account_label", value.get("accountLabel"))
    if not isinstance(access, str) or not access:
        raise ProviderError("The model sign-in has ended.")
    if refresh is not None and not isinstance(refresh, str):
        raise ProviderError("The model sign-in could not be read.")
    if label is not None and not isinstance(label, str):
        raise ProviderError("The model sign-in could not be read.")
    expires_at: datetime | None = None
    if expires is not None:
        if not isinstance(expires, str):
            raise ProviderError("The model sign-in could not be read.")
        try:
            expires_at = datetime.fromisoformat(expires)
        except ValueError:
            raise ProviderError("The model sign-in could not be read.") from None
        if expires_at.tzinfo is None:
            raise ProviderError("The model sign-in could not be read.")
    return OAuthTokens(access, refresh, expires_at, _details(value), label)


def _tokens_json(value: OAuthTokens) -> str:
    return json.dumps(
        {
            "access_token": value.access_token,
            "refresh_token": value.refresh_token,
            "expires_at": value.expires_at.isoformat() if value.expires_at is not None else None,
            "details": value.details,
            "account_label": value.account_label,
        },
        separators=(",", ":"),
    )


async def _refresh_tokens(
    pool: DatabasePool,
    vault: Vault,
    space_id: UUID,
    user_id: UUID,
    credential_id: UUID,
    kind: OAuthSignInKind,
    *,
    force: bool = False,
    not_renewed_since: datetime | None = None,
    rejected: str | None = None,
) -> tuple[OAuthTokens, bool]:
    lock_key = int.from_bytes(credential_id.bytes[:8], "big", signed=True)
    async with pool.acquire() as connection:
        await connection.execute("SELECT pg_advisory_lock($1)", lock_key)
        try:
            transaction = connection.transaction()
            await transaction.start()
            try:
                await _set_tenant(connection, space_id, user_id)
                row = await connection.fetchrow(
                    """SELECT c.secret_id,c.renewed_at,c.status,s.ciphertext
                         FROM model_connection_credentials c
                         JOIN secrets s ON s.id=c.secret_id
                        WHERE c.id=$1 AND c.audience_user_id=$2
                          AND c.status IN ('active','needs_sign_in')""",
                    credential_id,
                    user_id,
                )
            finally:
                await transaction.rollback()
            if row is None:
                raise ProviderError("The model sign-in is unavailable.")
            if row["status"] == "needs_sign_in":
                # Another call found it over while this one waited for the lock.
                raise SignInEndedError
            old_secret_id = cast("UUID", row["secret_id"])
            try:
                raw = vault.open(
                    space_id,
                    old_secret_id,
                    user_id,
                    "oauth_tokens",
                    cast("bytes", row["ciphertext"]),
                )
                current = _tokens(json.loads(raw))
            except (json.JSONDecodeError, ValueError):
                raise ProviderError("The model sign-in could not be read.") from None
            if (
                not_renewed_since is not None
                and row["renewed_at"] is not None
                and row["renewed_at"] >= not_renewed_since
            ):
                return current, False
            if rejected is not None and current.access_token != rejected:
                # RenewingChatClient.Recover: another call renewed the refused token already.
                return current, False
            if not force and (
                current.expires_at is None or current.expires_at > datetime.now(UTC) + REFRESH_LEAD
            ):
                return current, False

            # The cross-process advisory lock stays held, but no database transaction is open
            # while the provider rotates the refresh token.
            try:
                value = await refresh_protocol(kind, current)
            except SignInEndedError:
                # On the connection that holds the lock: no second pool connection is taken.
                async with connection.transaction():
                    await _set_tenant(connection, space_id, user_id)
                    await connection.execute(_MARK_ENDED, credential_id, old_secret_id, user_id)
                raise
            secret_id = uuid4()
            transaction = connection.transaction()
            await transaction.start()
            try:
                await _set_tenant(connection, space_id, user_id)
                await connection.execute(
                    """INSERT INTO secrets
                       (id,space_id,audience_user_id,kind,ciphertext,created_by_user_id)
                       VALUES($1,$2,$3,'oauth_tokens',$4,$3)""",
                    secret_id,
                    space_id,
                    user_id,
                    vault.seal(
                        space_id,
                        secret_id,
                        user_id,
                        "oauth_tokens",
                        _tokens_json(value),
                    ),
                )
                changed = await connection.execute(
                    """UPDATE model_connection_credentials
                          SET secret_id=$3,account_label=$4,status='active',expires_at=$6,
                              renewed_at=now(),renew_attempted_at=NULL
                        WHERE id=$1 AND secret_id=$2 AND audience_user_id=$5""",
                    credential_id,
                    old_secret_id,
                    secret_id,
                    value.account_label,
                    user_id,
                    value.expires_at,
                )
                if changed != "UPDATE 1":
                    raise ProviderError("The model sign-in changed while it was renewed.")
                await connection.execute(
                    "DELETE FROM secrets WHERE id=$1 AND kind='oauth_tokens'", old_secret_id
                )
                await transaction.commit()
            except BaseException:
                await transaction.rollback()
                raise
            return value, True
        finally:
            await connection.execute("SELECT pg_advisory_unlock($1)", lock_key)


_MARK_ENDED = """UPDATE model_connection_credentials SET status='needs_sign_in'
    WHERE id=$1 AND secret_id=$2 AND audience_user_id=$3 AND status='active'"""


async def _mark_ended(
    pool: DatabasePool, space_id: UUID, user_id: UUID, credential_id: UUID, secret_id: UUID
) -> None:
    """ModelCredentials.MarkEnded: the provider said the sign-in is over. A sign-in made again
    while the provider answered holds a new secret and is not the one that ended."""
    scope = TenantScope(pool.raw_pool, TenantContext(space_id, user_id))
    async with scope.begin() as work:
        await work.connection.execute(_MARK_ENDED, credential_id, secret_id, user_id)
        await work.commit()


async def renew_model_credential(
    pool: DatabasePool,
    vault: Vault,
    space_id: UUID,
    user_id: UUID,
    credential_id: UUID,
    kind: OAuthSignInKind,
    not_renewed_since: datetime,
) -> bool:
    """Force one idle credential through the normal locked, CAS-protected rotation path."""
    _, renewed = await _refresh_tokens(
        pool,
        vault,
        space_id,
        user_id,
        credential_id,
        kind,
        force=True,
        not_renewed_since=not_renewed_since,
    )
    return renewed


async def _set_tenant(
    connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
    space_id: UUID,
    user_id: UUID,
) -> None:
    await connection.execute(
        "SELECT set_config('drover.space_id',$1,true),set_config('drover.user_id',$2,true)",
        str(space_id),
        str(user_id),
    )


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
        # A runner that is not configured is unreachable, never a rejected sign-in.
        raise ProviderFailure("unreachable", RUNNER_MISSING)
    return url, secret


def _runner_headers(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}


# The path the device's listener serves (DesktopModelSignInListener.ReturnPath).
_LISTENER_PATH = "/auth/callback"


def accepts_return(kind: SignInKind, value: str | None, *, server_return: str | None) -> bool:
    """AcceptsRedirect of each .NET sign-in. A listener is plain http on a loopback host with no
    user, query or fragment, on any port. ChatGPT takes 127.0.0.1 at the listener's path,
    OpenRouter and Poe any loopback host at that path, Copilot the same or no listener, Grok any
    loopback path or no listener, and Claude (its client makes the page) any listener or none.
    OpenRouter also takes this server's own return address, and needs one of the two."""
    if value is None:
        return kind in ("openai_signin", "xai_signin", "copilot_signin", "anthropic_signin")
    if kind == "openrouter_signin" and server_return is not None and value == server_return:
        return True
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        parsed.port  # noqa: B018 - a port that is not a number raises here
    except ValueError:
        return False
    if (
        parsed.scheme != "http"
        or host not in ("localhost", "127.0.0.1", "::1")
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
    ):
        return False
    if kind == "openai_signin":
        return host == "127.0.0.1" and parsed.path == _LISTENER_PATH
    if kind in ("openrouter_signin", "poe_signin", "copilot_signin"):
        return parsed.path == _LISTENER_PATH
    return kind in ("xai_signin", "anthropic_signin")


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


async def plan_limits(
    pool: DatabasePool, scope: TenantScope, space: UUID, viewer: UUID, vault: Vault, reading: Quotas
) -> bool:
    """False means this sign-in supports only limits reported during a run."""
    async with scope.begin() as work:
        row = await work.connection.fetchrow(
            """SELECT s.id,s.secret_id FROM model_connection_credentials s
               JOIN model_connections c ON c.id=s.model_connection_id
               WHERE c.kind=$4 AND c.id=$1 AND s.audience_user_id=$2 AND c.status<>'disabled'
                 AND s.quota_generation=$3 AND s.status='active'""",
            reading.connection,
            viewer,
            reading.generation,
            reading.kind,
        )
        if not row:
            raise ProviderError("The sign-in is unavailable.")
        current = _tokens(
            json.loads(
                await vault.reveal(work, space, row["secret_id"], "oauth_tokens", audience=viewer)
            )
        )
    kind = reading.kind
    if kind == "openai_signin" and current.details.get("flow") != "code":
        # Browser access is scoped to the OpenAI API, never the ChatGPT account service.
        return False
    if kind in _RENEWED and current.expires_at and current.expires_at <= datetime.now(UTC):
        if not current.refresh_token:
            raise SignInEndedError
        current, _ = await _refresh_tokens(
            pool, vault, space, viewer, row["id"], cast("OAuthSignInKind", kind)
        )
    headers = {"Authorization": f"Bearer {current.access_token}"}
    if kind == "xai_signin":
        url, path = "https://cli-chat-proxy.grok.com/v1", "/billing?format=credits"
        headers["X-XAI-Token-Auth"] = "xai-grok-cli"
    elif kind == "openai_signin":
        account = current.details.get("account_id")
        if not account or current.details.get("flow") != "code":
            raise ProviderError("No ChatGPT account is available.")
        url, path = "https://chatgpt.com/backend-api", "/wham/usage"
        headers.update({"chatgpt-account-id": account, "originator": "drover"})
    elif kind == "copilot_signin":
        url, path = "https://api.github.com", "/copilot_internal/user"
        headers.update(
            {
                "User-Agent": "DroverHand",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2025-05-01",
            }
        )
    elif kind == "anthropic_signin":
        profile = current.details.get("profile")
        if not profile or not _profile(profile):
            raise ProviderError("No Claude profile is available.")
        url, secret = _runner_settings()
        headers = _runner_headers(secret)
        path = f"/v1/profiles/{profile}/usage"
    else:
        return False
    async with SecureTransport(
        url,
        allow_private_network=kind == "anthropic_signin",
        timeout_seconds=7 if kind == "anthropic_signin" else 5,
        quotas=reading if kind == "copilot_signin" else None,
        max_json_bytes=256 * 1024,
    ) as transport:
        response = await transport.request_json("GET", path, headers=headers)
    if response.status == 200:
        reading.plan(response.body)
    return True
