"""Every Python model sign-in kind through the model sign-in suites (model_signin_suite.py), offline.

Ports the .NET classes that derive the sign-in suites (tests/Drover.Adapters.Tests):
OpenAIPlanSignInConformanceTests, OpenRouterSignInConformanceTests, PoeSignInConformanceTests and
Copilot/CopilotPlanSignInConformanceTests (browser); XaiPlanSignInConformanceTests,
OpenAIPlanCodeSignInConformanceTests and Copilot/CopilotPlanPollSignInConformanceTests (poll);
ClaudeCodeSignInConformanceTests (by client), with their claims.

Each provider is a stand-in played here over https at its real host names, as the .NET rigs play
OpenAIPlanAuthServer, CopilotAuthServer, XaiPlanAuthServer and FakeClaudeRunner in memory: the
sign-in still builds its own requests for its own addresses, and only the connector of
drover/providers/transport.py is swapped for one that reaches the stand-in and trusts its
certificate alone. Every token, key and code is random and made here.

No .NET rig gives PastedApproval, so no kind claims the pasted flow and its three scenarios are
asked of none.
"""

from __future__ import annotations

import base64
import json
import secrets
import socket
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import cache
from typing import Any, cast
from urllib.parse import parse_qsl, urlsplit

import aiohttp
import pytest
from aiohttp import web
from aiohttp.abc import AbstractResolver, ResolveResult
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

pytest.register_assert_rewrite("model_signin_suite")

from model_signin_suite import (
    BROWSER,
    BY_CLIENT,
    POLL,
    Answer,
    ClientRequest,
    ClientRig,
    MakeRig,
    PollRig,
    SignInClaims,
    SignInRig,
    TokenRequest,
    browser_scenarios_for,
    poll_scenarios_for,
)
from standin_tls import certificate

from drover.providers import transport
from drover.signins import protocols, service
from drover.signins.protocols import (
    OAuthTokens,
    PollPending,
    ProtocolAttempt,
    ProtocolStep,
    SignInKind,
    begin_protocol,
    finish_protocol,
    refresh_protocol,
    revoke_protocol,
)

_HOSTS = (
    "auth.openai.com",
    "openrouter.ai",
    "poe.com",
    "api.poe.com",
    "auth.x.ai",
    "github.com",
    "api.github.com",
)

_OPENAI_ENDED = (
    "invalid_grant",
    "invalid_refresh_token",
    "token_expired",
    "refresh_token_expired",
    "refresh_token_invalidated",
    "refresh_token_reused",
)
_COPILOT_ENDED = ("invalid_grant", "bad_refresh_token", "401", "403")
_XAI_ENDED = (
    "invalid_grant",
    "refresh_token_expired",
    "refresh_token_invalidated",
    "refresh_token_reused",
)

# The claims each .NET class makes (EndedAnswers, RefreshesTokens).
BROWSER_KINDS: dict[str, tuple[SignInKind, str, SignInClaims]] = {
    "openai_browser": (
        "openai_signin",
        "http://127.0.0.1:1455/auth/callback",
        SignInClaims(ended_answers=_OPENAI_ENDED),
    ),
    "openrouter": (
        "openrouter_signin",
        "http://localhost:1455/auth/callback",
        SignInClaims(refreshes_tokens=False),
    ),
    "poe": (
        "poe_signin",
        "http://localhost:53694/auth/callback",
        SignInClaims(refreshes_tokens=False),
    ),
    "copilot_browser": (
        "copilot_signin",
        "http://127.0.0.1:1455/auth/callback",
        SignInClaims(ended_answers=_COPILOT_ENDED),
    ),
}

POLL_KINDS: dict[str, tuple[SignInKind, SignInClaims]] = {
    "xai": ("xai_signin", SignInClaims(ended_answers=_XAI_ENDED)),
    "openai_code": ("openai_signin", SignInClaims(ended_answers=_OPENAI_ENDED)),
    "copilot_device": ("copilot_signin", SignInClaims(ended_answers=_COPILOT_ENDED)),
}


# The providers' sign-in servers


@cache
def _identity_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _id_token(audience: str, nonce: str | None) -> str:
    claims: dict[str, object] = {
        "iss": "https://auth.openai.com",
        "aud": audience,
        "sub": "person-test-subject",
        "https://api.openai.com/auth": {"chatgpt_account_id": "account-test"},
        "email": "person@example.test",
        "exp": int(time.time()) + 300,
    }
    if nonce is not None:
        claims["nonce"] = nonce
    header = _b64(json.dumps({"alg": "RS256", "kid": "test-key"}).encode())
    payload = _b64(json.dumps(claims).encode())
    signature = _identity_key().sign(
        f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256()
    )
    return f"{header}.{payload}.{_b64(signature)}"


def _random() -> str:
    return secrets.token_urlsafe(24)


@dataclass
class Provider:
    """Every provider's sign-in server, answering as the .NET stand-ins do. ``device`` is the
    person on the provider's page: waiting, approved or refused."""

    answer: Answer = Answer.RENEWED
    ended: str | None = None
    device: str = "waiting"
    reachable: bool = True
    received: list[TokenRequest] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    codes: set[str] = field(default_factory=set)
    nonces: dict[str, str] = field(default_factory=dict)
    refresh_tokens: dict[str, bool] = field(default_factory=dict)

    def saw(self, address: str) -> None:
        """The provider's page was opened: it keeps the attempt's nonce for its ID token."""
        query = dict(parse_qsl(urlsplit(address).query))
        if "nonce" in query:
            self.nonces[query["state"]] = query["nonce"]

    def approval(self, state: str) -> str:
        code = _random()
        self.codes.add(code)
        if state in self.nonces:
            self.nonces[code] = self.nonces[state]
        return f"code={code}&state={state}"

    @staticmethod
    def refusal(state: str) -> str:
        return f"error=access_denied&state={state}"

    def tokens(self, *, id_token: str | None = None) -> dict[str, object]:
        refresh = _random()
        self.refresh_tokens[refresh] = False
        answer: dict[str, object] = {
            "access_token": _random(),
            "refresh_token": refresh,
            "token_type": "Bearer",
            "expires_in": 3600,
            "scope": "openid profile email offline_access chatgpt.tokens.use.direct",
        }
        if id_token is not None:
            answer["id_token"] = id_token
        return answer

    def exchange(self, fields: dict[str, str]) -> bool:
        code = fields.get("code", "")
        self.received.append(TokenRequest("authorization_code", code, fields.get("code_verifier")))
        if code not in self.codes:
            return False
        self.codes.discard(code)
        return True

    def refresh(self, kind: str, fields: dict[str, str]) -> web.Response:
        token = fields.get("refresh_token")
        self.received.append(TokenRequest("refresh_token", refresh_token=token))
        if self.answer is Answer.ENDED:
            ended = self.ended or "invalid_grant"
            if kind == "copilot" and ended in ("401", "403"):
                return web.Response(status=int(ended))
            if kind == "openai" and ended != "invalid_grant":
                return web.json_response({"error": {"code": ended}}, status=400)
            return web.json_response({"error": ended}, status=400)
        if self.answer is Answer.SERVER_ERROR:
            return web.json_response({}, status=502 if kind == "copilot" else 500)
        if token is None or self.refresh_tokens.get(token, True):
            return web.json_response({"error": "refresh_token_reused"}, status=400)
        self.refresh_tokens[token] = True
        return web.json_response(self.tokens())

    def device_grant(self, fields: dict[str, str]) -> web.Response:
        if self.device == "refused":
            return web.json_response({"error": "access_denied"}, status=400)
        if self.device == "waiting":
            return web.json_response({"error": "authorization_pending"}, status=400)
        self.received.append(TokenRequest(fields["grant_type"], fields.get("device_code")))
        return web.json_response(self.tokens())


async def _fields(request: web.Request) -> dict[str, str]:
    if request.content_type == "application/json":
        return cast("dict[str, str]", await request.json())
    return {name: str(value) for name, value in (await request.post()).items()}


def _app(provider: Provider) -> web.Application:
    async def keys(_: web.Request) -> web.Response:
        numbers = _identity_key().public_key().public_numbers()
        key = {
            "kid": "test-key",
            "kty": "RSA",
            "n": _b64(numbers.n.to_bytes((numbers.n.bit_length() + 7) // 8)),
            "e": _b64(numbers.e.to_bytes(3)),
        }
        return web.json_response({"keys": [key]})

    async def openai_token(request: web.Request) -> web.Response:
        fields = await _fields(request)
        if fields.get("grant_type") == "refresh_token":
            return provider.refresh("openai", fields)
        if not provider.exchange(fields):
            return web.json_response({"error": "invalid_grant"}, status=400)
        nonce = provider.nonces.get(fields["code"]) if request.path.startswith("/api/") else None
        return web.json_response(provider.tokens(id_token=_id_token(fields["client_id"], nonce)))

    async def openai_user_code(_: web.Request) -> web.Response:
        return web.json_response(
            {"device_auth_id": _random(), "user_code": "ABCD-1234", "interval": "5"}
        )

    async def openai_device_token(_: web.Request) -> web.Response:
        if provider.device == "refused":
            return web.json_response({"error": "access_denied"}, status=400)
        if provider.device == "waiting":
            return web.json_response({"error": "deviceauth_authorization_pending"}, status=403)
        code = _random()
        provider.codes.add(code)
        return web.json_response({"authorization_code": code, "code_verifier": _random()})

    async def openrouter_keys(request: web.Request) -> web.Response:
        if not provider.exchange(await _fields(request)):
            return web.json_response({"error": "invalid_code"}, status=400)
        return web.json_response({"key": _random()})

    async def poe_token(request: web.Request) -> web.Response:
        if not provider.exchange(await _fields(request)):
            return web.json_response({"error": "invalid_grant"}, status=400)
        return web.json_response({"api_key": _random(), "api_key_expires_in": 315_360_000})

    async def device_code(request: web.Request) -> web.Response:
        page = (
            "https://github.com/login/device"
            if request.host == "github.com"
            else ("https://accounts.x.ai/device")
        )
        return web.json_response(
            {
                "device_code": _random(),
                "user_code": "WXYZ-5678",
                "verification_uri": page,
                "interval": 5,
                "expires_in": 900,
            }
        )

    async def xai_token(request: web.Request) -> web.Response:
        fields = await _fields(request)
        if fields.get("grant_type") == "refresh_token":
            return provider.refresh("xai", fields)
        return provider.device_grant(fields)

    async def github_token(request: web.Request) -> web.Response:
        fields = await _fields(request)
        grant = fields.get("grant_type")
        if grant == "refresh_token":
            return provider.refresh("copilot", fields)
        if grant == "authorization_code":
            if not provider.exchange(fields):
                return web.json_response({"error": "bad_verification_code"})
            return web.json_response(provider.tokens())
        return provider.device_grant(fields)

    async def accepted(_: web.Request) -> web.Response:
        return web.Response(status=200)

    app = web.Application()
    app.router.add_get("/.well-known/jwks.json", keys)
    app.router.add_post("/oauth/token", openai_token)
    app.router.add_post("/api/accounts/oauth/token", openai_token)
    app.router.add_post("/api/accounts/deviceauth/usercode", openai_user_code)
    app.router.add_post("/api/accounts/deviceauth/token", openai_device_token)
    app.router.add_post("/oauth/revoke", accepted)
    app.router.add_post("/api/accounts/oauth/revoke", accepted)
    app.router.add_post("/api/v1/auth/keys", openrouter_keys)
    app.router.add_post("/token", poe_token)
    app.router.add_post("/oauth2/device/code", device_code)
    app.router.add_post("/login/device/code", device_code)
    app.router.add_post("/oauth2/token", xai_token)
    app.router.add_post("/login/oauth/access_token", github_token)
    app.router.add_delete("/applications/{client}/grant", accepted)
    return app


class _Loopback(AbstractResolver):
    """The providers' host names at the stand-in; none at all while the provider is unreachable."""

    def __init__(self, provider: Provider, port: int) -> None:
        self._provider = provider
        self._port = port

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        assert host in _HOSTS, host
        if not self._provider.reachable:
            raise OSError("The made-up provider cannot be reached.")
        return [
            ResolveResult(
                hostname=host,
                host="127.0.0.1",
                port=self._port,
                family=socket.AF_INET,
                proto=socket.IPPROTO_TCP,
                flags=0,
            )
        ]

    async def close(self) -> None:
        return None


@asynccontextmanager
async def _provider(answer: Answer, ended: str | None) -> AsyncIterator[Provider]:
    provider = Provider(answer, ended)
    server_context, client_context = certificate(_HOSTS)
    runner = web.AppRunner(_app(provider))
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=server_context)
    await site.start()
    port = cast("Any", site._server).sockets[0].getsockname()[1]

    def connector(_: bool, **options: Any) -> aiohttp.TCPConnector:
        options.pop("ttl_dns_cache", None)
        return aiohttp.TCPConnector(
            resolver=_Loopback(provider, port), ssl=client_context, **options
        )

    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(transport, "guarded_connector", connector)
            patch.setattr(protocols, "ORIGINS", protocols.ProtocolOrigins())
            patch.setenv("DROVER_POE_CLIENT_ID", _random())
            patch.setenv("DROVER_COPILOT_CLIENT_ID", _random())
            patch.setenv("DROVER_COPILOT_CLIENT_SECRET", _random())
            yield provider
    finally:
        await runner.cleanup()


@dataclass
class _SignIn:
    """A kind's module functions behind the suite's SignInUnderTest."""

    kind: SignInKind
    provider: Provider

    def display_name(self) -> str:
        return service._display_name(self.kind)

    def accepts(self, redirect_uri: str | None) -> bool:
        return service.accepts_return(self.kind, redirect_uri, server_return=None)

    async def begin(self, attempt: ProtocolAttempt) -> ProtocolStep:
        step = await begin_protocol(attempt)
        self.provider.saw(step.address)
        return step

    async def finish(self, attempt: ProtocolAttempt, answer: str) -> OAuthTokens | None:
        try:
            return await finish_protocol(attempt, answer)
        except PollPending:
            return None

    async def refresh(self, tokens: OAuthTokens) -> OAuthTokens:
        if self.provider.answer is Answer.UNREACHABLE:
            self.provider.reachable = False
        return await refresh_protocol(self.kind, tokens)

    async def revoke(self, tokens: OAuthTokens) -> None:
        await revoke_protocol(self.kind, tokens)


def _browser(kind: SignInKind, redirect_uri: str) -> MakeRig[SignInRig]:
    @asynccontextmanager
    async def make(answer: Answer, ended: str | None) -> AsyncIterator[SignInRig]:
        async with _provider(answer, ended) as provider:
            yield SignInRig(
                _SignIn(kind, provider),
                redirect_uri,
                provider.approval,
                provider.refusal,
                lambda: list(provider.received),
                {"host_id": "urn:uuid:00000000-0000-4000-8000-00000000000a"}
                if kind == "openai_signin"
                else {},
            )

    return make


def _poll(kind: SignInKind) -> MakeRig[PollRig]:
    @asynccontextmanager
    async def make(answer: Answer, ended: str | None) -> AsyncIterator[PollRig]:
        async with _provider(answer, ended) as provider:

            def approve() -> None:
                provider.device = "approved"

            def refuse() -> None:
                provider.device = "refused"

            yield PollRig(_SignIn(kind, provider), approve, refuse, lambda: list(provider.received))

    return make


_BROWSER_ASKED = [
    (name, scenario)
    for name, (_, _, claims) in BROWSER_KINDS.items()
    for scenario in browser_scenarios_for(claims)
]
_POLL_ASKED = [
    (name, scenario)
    for name, (_, claims) in POLL_KINDS.items()
    for scenario in poll_scenarios_for(claims)
]


@pytest.mark.parametrize(("kind", "scenario"), _BROWSER_ASKED)
async def test_passes_the_model_sign_in_suite(kind: str, scenario: str) -> None:
    signin, redirect_uri, claims = BROWSER_KINDS[kind]
    check, _ = BROWSER[scenario]
    await check(_browser(signin, redirect_uri), claims)


@pytest.mark.parametrize(("kind", "scenario"), _POLL_ASKED)
async def test_passes_the_model_sign_in_poll_suite(kind: str, scenario: str) -> None:
    signin, claims = POLL_KINDS[kind]
    check, _ = POLL[scenario]
    await check(_poll(signin), claims)


def test_every_kind_is_asked_exactly_the_scenarios_it_claims() -> None:
    """What each kind claims decides what it is asked, and nothing else does."""
    browser = {name: {s for k, s in _BROWSER_ASKED if k == name} for name in BROWSER_KINDS}
    poll = {name: {s for k, s in _POLL_ASKED if k == name} for name in POLL_KINDS}
    pasted = {name for name, (_, gate) in BROWSER.items() if gate == "pastes"}
    for name, (_, _, claims) in BROWSER_KINDS.items():
        assert not claims.pastes
        assert browser[name].isdisjoint(pasted), name
        ends = "every_answer_that_the_sign_in_is_over_ends_it" in browser[name]
        assert ends is bool(claims.ended_answers), name
        assert len(browser[name]) == len(BROWSER) - len(pasted) - (0 if ends else 1), name
    assert "every_answer_that_the_sign_in_is_over_ends_it" not in browser["openrouter"]
    assert "every_answer_that_the_sign_in_is_over_ends_it" not in browser["poe"]
    for name in POLL_KINDS:
        assert poll[name] == set(POLL), name


# ModelSignInByClientConformance, against a stand-in of the Claude runner


@asynccontextmanager
async def _runner(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[ClientRig]:
    received: list[ClientRequest] = []
    accepted = f"{secrets.token_hex(16)}#{secrets.token_hex(16)}"
    refused = f"{secrets.token_hex(16)}#{secrets.token_hex(16)}"
    secret = secrets.token_urlsafe(32)

    def authorized(request: web.Request) -> None:
        if request.headers.get("Authorization") != f"Bearer {secret}":
            raise web.HTTPUnauthorized

    async def start(request: web.Request) -> web.Response:
        authorized(request)
        profile = secrets.token_hex(16)
        received.append(ClientRequest("start", profile))
        return web.json_response(
            {"profile": profile, "address": f"https://claude.ai/oauth/authorize?p={profile}"}
        )

    async def code(request: web.Request) -> web.Response:
        authorized(request)
        pasted = cast("dict[str, str]", await request.json())["code"]
        received.append(ClientRequest("code", request.match_info["profile"], pasted))
        return web.json_response({}, status=200 if pasted == accepted else 400)

    async def remove(request: web.Request) -> web.Response:
        authorized(request)
        received.append(ClientRequest("remove", request.match_info["profile"]))
        return web.Response(status=204)

    app = web.Application()
    app.router.add_post("/v1/sign-ins", start)
    app.router.add_post("/v1/sign-ins/{profile}/code", code)
    app.router.add_delete("/v1/profiles/{profile}", remove)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = cast("Any", site._server).sockets[0].getsockname()[1]
    monkeypatch.setenv("DROVER_CLAUDE_RUNNER_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("DROVER_CLAUDE_RUNNER_SECRET", secret)
    try:
        yield ClientRig(
            "anthropic_signin",
            lambda: service._display_name("anthropic_signin"),
            lambda uri: service.accepts_return("anthropic_signin", uri, server_return=None),
            service._runner_begin,
            service._runner_finish,
            service._runner_delete,
            lambda: list(received),
            accepted,
            refused,
        )
    finally:
        await runner.cleanup()


@pytest.mark.parametrize("scenario", list(BY_CLIENT))
async def test_passes_the_model_sign_in_by_client_suite(
    scenario: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _runner(monkeypatch) as rig:
        await BY_CLIENT[scenario](rig)
