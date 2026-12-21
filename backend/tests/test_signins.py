"""Offline sign-in and Claude runner client proofs."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from agent_framework import Content, Message, ResponseStream
from aiohttp import web
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.providers.transport import JsonResponse, SecureTransport
from drover.signins import protocols
from drover.signins.protocols import (
    OAuthTokens,
    ProtocolAttempt,
    ProtocolOrigins,
    begin_protocol,
    finish_protocol,
    refresh_protocol,
)
from drover.signins.runner import ClaudeRunnerClient
from drover.signins.service import ModelSignIns, _runner_begin, _runner_finish
from drover.vault import Vault


@asynccontextmanager
async def _runner_server() -> AsyncIterator[tuple[str, list[dict[str, Any]]]]:
    seen: list[dict[str, Any]] = []
    profile = "a" * 32

    async def begin(request: web.Request) -> web.Response:
        seen.append({"path": request.path, "authorization": request.headers.get("Authorization")})
        return web.json_response({"profile": profile, "address": "https://claude.example/sign-in"})

    async def finish(request: web.Request) -> web.Response:
        seen.append(
            {
                "path": request.path,
                "authorization": request.headers.get("Authorization"),
                "body": await request.json(),
            }
        )
        return web.json_response({"signedIn": True})

    async def turn(request: web.Request) -> web.StreamResponse:
        seen.append(
            {
                "path": request.path,
                "authorization": request.headers.get("Authorization"),
                "body": await request.json(),
            }
        )
        response = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
        await response.prepare(request)
        for event in (
            {
                "type": "stream_event",
                "event": {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "Hello"},
                },
            },
            {
                "type": "stream_event",
                "event": {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn"},
                    "usage": {"output_tokens": 1},
                },
            },
            {"type": "stream_event", "event": {"type": "message_stop"}},
        ):
            await response.write(json.dumps(event, separators=(",", ":")).encode() + b"\n")
        return response

    async def models(request: web.Request) -> web.Response:
        return web.json_response({"models": [{"value": "claude-test"}]})

    app = web.Application()
    app.router.add_post("/v1/sign-ins", begin)
    app.router.add_post("/v1/sign-ins/{profile}/code", finish)
    app.router.add_post("/v1/profiles/{profile}/turns", turn)
    app.router.add_get("/v1/profiles/{profile}/models", models)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    server = cast("Any", site._server)
    assert server is not None
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", seen
    finally:
        await runner.cleanup()


async def test_openrouter_attempt_uses_pkce_and_is_caller_scoped() -> None:
    service = ModelSignIns(
        cast("DatabasePool", object()),
        cast("Vault", object()),
        DEFAULT,
    )
    space = uuid4()
    user = uuid4()

    started = await service.begin(
        space,
        user,
        "openrouter_signin",
        "http://127.0.0.1:1455/auth/callback",
    )

    query = parse_qs(urlsplit(started.address).query)
    assert started.wait == "return"
    assert query["code_challenge_method"] == ["S256"]
    assert query["callback_url"] == ["http://localhost:1455/auth/callback"]
    assert await service.read(space, uuid4(), started.attempt_id) is None
    assert service.cancel(space, uuid4(), started.attempt_id) == "not_found"
    assert service.cancel(space, user, started.attempt_id) == "not_found"


async def test_runner_signin_handoff_and_maf_stream_are_bounded_and_authenticated(
    monkeypatch: Any,
) -> None:
    secret = "r" * 32
    async with _runner_server() as (origin, seen):
        monkeypatch.setenv("DROVER_CLAUDE_RUNNER_URL", origin)
        monkeypatch.setenv("DROVER_CLAUDE_RUNNER_SECRET", secret)

        profile, address = await _runner_begin()
        await _runner_finish(profile, "one#two")
        client = ClaudeRunnerClient(
            SecureTransport(origin, allow_private_network=True),
            profile,
            "claude-test",
            secret,
        )
        async with client:
            stream = cast(
                "ResponseStream[Any, Any]",
                client.get_response(
                    [Message(role="user", contents=[Content.from_text("Hi")])],
                    stream=True,
                ),
            )
            updates = [update async for update in stream]
            models = await client.list_models()

    assert address == "https://claude.example/sign-in"
    assert "".join(update.text for update in updates) == "Hello"
    assert models[0].model_id == "claude-test"
    assert all(item["authorization"] == f"Bearer {secret}" for item in seen)
    assert seen[2]["body"]["content"][1]["text"].startswith('{"turns":')


@asynccontextmanager
async def _oauth_server() -> AsyncIterator[tuple[str, list[dict[str, object]]]]:
    seen: list[dict[str, object]] = []
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def encoded(number: int) -> str:
        size = (number.bit_length() + 7) // 8
        return base64.urlsafe_b64encode(number.to_bytes(size)).rstrip(b"=").decode()

    async def keys(request: web.Request) -> web.Response:
        del request
        numbers = private.public_key().public_numbers()
        return web.json_response(
            {
                "keys": [
                    {"kid": "test", "kty": "RSA", "n": encoded(numbers.n), "e": encoded(numbers.e)}
                ]
            }
        )

    def id_token(audience: str, nonce: str | None = None) -> str:
        header = (
            base64.urlsafe_b64encode(
                json.dumps({"alg": "RS256", "kid": "test"}, separators=(",", ":")).encode()
            )
            .rstrip(b"=")
            .decode()
        )
        claims: dict[str, object] = {
            "iss": "https://auth.openai.com",
            "aud": audience,
            "sub": "person-1",
            "email": "person@example.test",
            "exp": int(time.time()) + 300,
        }
        if nonce is not None:
            claims["nonce"] = nonce
        payload = (
            base64.urlsafe_b64encode(json.dumps(claims, separators=(",", ":")).encode())
            .rstrip(b"=")
            .decode()
        )
        signature = private.sign(
            f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256()
        )
        return f"{header}.{payload}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode()}"

    async def answer(request: web.Request) -> web.Response:
        body: object
        if request.content_type == "application/json":
            body = await request.json()
        else:
            body = dict(await request.post())
        seen.append({"path": request.path, "body": body})
        if request.path == "/token":
            return web.json_response({"api_key": "poe-token", "api_key_expires_in": 60})
        if request.path == "/oauth2/device/code":
            return web.json_response(
                {
                    "device_code": "x-device",
                    "user_code": "X-CODE",
                    "verification_uri": "https://x.ai/activate",
                    "interval": 2,
                    "expires_in": 600,
                }
            )
        if request.path == "/login/device/code":
            return web.json_response(
                {
                    "device_code": "gh-device",
                    "user_code": "GH-CODE",
                    "verification_uri": "https://github.com/login/device",
                    "interval": 3,
                    "expires_in": 600,
                }
            )
        if request.path == "/api/accounts/deviceauth/usercode":
            return web.json_response(
                {"device_auth_id": "oa-device", "user_code": "OA-CODE", "interval": "4"}
            )
        if request.path == "/api/accounts/deviceauth/token":
            return web.json_response(
                {"authorization_code": "oa-auth", "code_verifier": "oa-verifier"}
            )
        if request.path in ("/oauth2/token", "/login/oauth/access_token"):
            return web.json_response(
                {
                    "access_token": f"token-{request.path}",
                    "refresh_token": "refresh",
                    "expires_in": 3600,
                }
            )
        if request.path in ("/oauth/token", "/api/accounts/oauth/token"):
            fields = cast("dict[str, str]", body)
            payload = (
                base64.urlsafe_b64encode(
                    json.dumps(
                        {"https://api.openai.com/auth": {"chatgpt_account_id": "account-1"}}
                    ).encode()
                )
                .rstrip(b"=")
                .decode()
            )
            return web.json_response(
                {
                    "access_token": f"header.{payload}.signature",
                    "refresh_token": "refresh",
                    "expires_in": 3600,
                    "id_token": id_token(
                        fields["client_id"],
                        "browser-nonce" if request.path.startswith("/api/") else None,
                    ),
                    **(
                        {"scope": "openid chatgpt.tokens.use.direct"}
                        if request.path.startswith("/api/")
                        else {}
                    ),
                }
            )
        raise web.HTTPNotFound()

    app = web.Application()
    app.router.add_get("/.well-known/jwks.json", keys)
    for path in (
        "/token",
        "/oauth2/device/code",
        "/oauth2/token",
        "/login/device/code",
        "/login/oauth/access_token",
        "/api/accounts/deviceauth/usercode",
        "/api/accounts/deviceauth/token",
        "/oauth/token",
        "/api/accounts/oauth/token",
    ):
        app.router.add_post(path, answer)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    server = cast("Any", site._server)
    assert server is not None
    origin = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    try:
        yield origin, seen
    finally:
        await runner.cleanup()


async def test_offline_oauth_protocols_keep_provider_contracts(
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("DROVER_POE_CLIENT_ID", "poe-client")
    monkeypatch.setenv("DROVER_COPILOT_CLIENT_ID", "github-client")
    async with _oauth_server() as (origin, seen):
        monkeypatch.setattr(
            protocols,
            "ORIGINS",
            ProtocolOrigins(
                openai_auth=origin,
                openrouter=origin,
                poe_auth=origin,
                poe_api=origin,
                xai_auth=origin,
                github=origin,
                allow_private_network=True,
            ),
        )
        poe = ProtocolAttempt(
            "poe_signin", "http://localhost:53694/auth/callback", "state", "nonce", "verifier"
        )
        poe_step = await begin_protocol(poe)
        poe_tokens = await finish_protocol(poe, "code=one&state=state")

        xai = ProtocolAttempt("xai_signin", None, "state", "nonce", "verifier")
        xai_step = await begin_protocol(xai)
        xai_tokens = await finish_protocol(
            ProtocolAttempt("xai_signin", None, "state", "nonce", "verifier", xai_step.kept),
            "",
        )

        copilot = ProtocolAttempt("copilot_signin", None, "state", "nonce", "verifier")
        copilot_step = await begin_protocol(copilot)
        copilot_tokens = await finish_protocol(
            ProtocolAttempt(
                "copilot_signin", None, "state", "nonce", "verifier", copilot_step.kept
            ),
            "",
        )

        openai = ProtocolAttempt("openai_signin", None, "state", "nonce", "verifier")
        openai_step = await begin_protocol(openai)
        openai_tokens = await finish_protocol(
            ProtocolAttempt("openai_signin", None, "state", "nonce", "verifier", openai_step.kept),
            "",
        )
        renewed_xai = await refresh_protocol(
            "xai_signin", OAuthTokens("old", "refresh", details={"account": "same"})
        )
        browser = ProtocolAttempt(
            "openai_signin",
            "http://127.0.0.1:1455/auth/callback",
            "browser-state",
            "browser-nonce",
            "browser-verifier",
            {"host_id": "urn:uuid:00000000-0000-4000-8000-000000000001"},
        )
        browser_step = await begin_protocol(browser)
        browser_tokens = await finish_protocol(
            browser,
            "code=browser-code&state=browser-state&client_id=issued-client",
        )

    assert "code_challenge_method=S256" in poe_step.address
    assert poe_tokens.access_token == "poe-token"  # noqa: S105
    assert xai_step.wait == copilot_step.wait == openai_step.wait == "poll"
    assert xai_tokens.refresh_token == copilot_tokens.refresh_token == "refresh"  # noqa: S105
    assert openai_tokens.details == {
        "flow": "code",
        "account_id": "account-1",
        "subject": "person-1",
    }
    assert renewed_xai.access_token == "token-/oauth2/token"  # noqa: S105
    assert renewed_xai.details == {"account": "same"}
    assert "nonce=browser-nonce" in browser_step.address
    assert browser_tokens.details["client_id"] == "issued-client"
    assert browser_tokens.account_label == "person@example.test"
    requests = {cast("str", item["path"]): cast("dict[str, str]", item["body"]) for item in seen}
    first_xai = next(
        cast("dict[str, str]", item["body"]) for item in seen if item["path"] == "/oauth2/token"
    )
    assert first_xai["grant_type"] == "urn:ietf:params:oauth:grant-type:device_code"
    assert requests["/login/oauth/access_token"]["device_code"] == "gh-device"
    assert requests["/oauth/token"]["redirect_uri"].endswith("/deviceauth/callback")


# Ports of the refresh rules in OpenAIPlanSignIn.PostToken, XaiPlanSignIn.Refresh and
# CopilotPlanSignIn.Failure, and of RunExecutor.CodeFor for a sign-in lost while loading.


@pytest.mark.parametrize(
    ("kind", "status", "body", "ended"),
    [
        ("openai_signin", 400, {"error": "invalid_grant"}, True),
        ("openai_signin", 401, {"error": {"code": "refresh_token_reused"}}, True),
        ("openai_signin", 400, {"error_code": "token_expired"}, True),
        ("openai_signin", 400, {"error": "invalid_request"}, False),
        ("openai_signin", 500, {"error": "invalid_grant"}, False),
        ("xai_signin", 400, {"error": "invalid_grant"}, True),
        ("xai_signin", 403, {"error": "refresh_token_expired"}, True),
        ("xai_signin", 401, {"error": "unauthorized_client"}, False),
        ("copilot_signin", 400, {"error": "bad_refresh_token"}, True),
        ("copilot_signin", 401, {}, True),
        ("copilot_signin", 400, {"error": "incorrect_client_credentials"}, False),
        ("copilot_signin", 200, {"error": "bad_refresh_token"}, False),
    ],
)
def test_a_refused_refresh_ends_the_sign_in_only_where_the_provider_says_so(
    kind: protocols.SignInKind, status: int, body: dict[str, object], ended: bool
) -> None:
    assert protocols._refresh_ended(kind, JsonResponse(status, body)) is ended


async def test_a_refresh_with_no_token_left_and_an_end_passed_has_ended() -> None:
    lapsed = protocols.OAuthTokens("a", None, datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(protocols.SignInEndedError):
        await protocols.refresh_protocol("poe_signin", lapsed)
    lasting = protocols.OAuthTokens("a", None, None)
    assert await protocols.refresh_protocol("poe_signin", lasting) is lasting


async def test_a_lost_sign_in_is_the_runs_error_alone_with_the_other_servers_sentences() -> None:
    from drover.worker.meter import Refused
    from drover.worker.runtime import signed_in

    async def fail(error: Exception) -> None:
        raise error

    with pytest.raises(Refused) as ended:
        await signed_in(fail(protocols.SignInEndedError()), "ChatGPT")
    assert (ended.value.code, ended.value.message, ended.value.status_reason) == (
        "sign_in_ended",
        "Your ChatGPT sign-in has ended. Sign in again.",
        None,
    )
    with pytest.raises(Refused) as unreachable:
        await signed_in(fail(protocols.SignInUnreachableError()), "ChatGPT")
    assert (unreachable.value.code, unreachable.value.message) == (
        "unreachable",
        "ChatGPT could not renew your sign-in just now. Try again shortly.",
    )
