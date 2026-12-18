"""Offline sign-in and Claude runner client proofs."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from agent_framework import Content, Message, ResponseStream
from aiohttp import web

from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.providers.transport import SecureTransport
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
    assert service.read(space, uuid4(), started.attempt_id) is None
    assert not service.cancel(space, uuid4(), started.attempt_id)
    assert service.cancel(space, user, started.attempt_id)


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
