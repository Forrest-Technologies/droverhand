"""How long a provider's answer may take, and how long one line of it may be."""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import aiohttp
import asyncpg
import pytest
from agent_framework import Content, Message, ResponseStream
from aiohttp import web
from aiohttp.base_protocol import BaseProtocol

from drover.data import DatabasePool
from drover.policy import DEFAULT, Policy
from drover.providers import (
    AnthropicClient,
    GeminiClient,
    OpenAICompatibleChatClient,
    OpenAIResponsesClient,
    ProviderClientFactory,
    ProviderConfig,
    resilience,
    transport,
)
from drover.providers.failures import ProviderFailure
from drover.providers.openai_compatible import answer_lines
from drover.providers.transport import SecureTransport
from drover.signins.protocols import OAuthTokens
from drover.signins.runner import ClaudeRunnerClient
from drover.signins.service import ModelSignIns, _Attempt, load_signed_in_provider
from drover.vault import Vault

type _Client = (
    OpenAICompatibleChatClient
    | OpenAIResponsesClient
    | AnthropicClient
    | GeminiClient
    | ClaudeRunnerClient
)
type _Write = Callable[[bytes], Awaitable[None]]

_PROVIDERS = ("compatible", "responses", "anthropic", "gemini")
_WHOLE_ANSWER_SECONDS = 0.3


@pytest.fixture(autouse=True)
def _own_breakers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resilience, "_BREAKERS", {})


@asynccontextmanager
async def _server(answer: Callable[[_Write], Awaitable[None]]) -> AsyncIterator[str]:
    async def handle(request: web.Request) -> web.StreamResponse:
        await request.read()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await answer(response.write)
        return response

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handle)
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = cast("Any", site._server).sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


def _client(provider: str, origin: str, **limits: float) -> _Client:
    settings: dict[str, Any] = {"timeout_seconds": _WHOLE_ANSWER_SECONDS, **limits}
    found = SecureTransport(origin, allow_private_network=True, **settings)
    key = secrets.token_urlsafe(12)
    if provider == "responses":
        return OpenAIResponsesClient(found, "model-test", key)
    if provider == "anthropic":
        return AnthropicClient(found, "model-test", key)
    if provider == "gemini":
        return GeminiClient(found, "model-test", key)
    return OpenAICompatibleChatClient(found, "model-test", key)


def _piece(provider: str, text: str) -> bytes:
    """One streamed event that says ``text``."""
    event: dict[str, object]
    if provider == "responses":
        event = {"type": "response.output_text.delta", "delta": text}
    elif provider in ("anthropic", "runner"):
        event = {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": text},
        }
    elif provider == "gemini":
        event = {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}}]}
    else:
        event = {"choices": [{"delta": {"content": text}, "finish_reason": None}]}
    if provider == "runner":
        return json.dumps({"type": "stream_event", "event": event}).encode() + b"\n"
    return f"data: {json.dumps(event)}\n\n".encode()


def _end(provider: str) -> bytes:
    if provider == "responses":
        return b'data: {"type":"response.completed","response":{}}\n\n'
    if provider == "anthropic":
        return b'data: {"type":"message_stop"}\n\n'
    if provider == "gemini":
        return b'data: {"candidates":[{"content":{"parts":[]},"finishReason":"STOP"}]}\n\n'
    if provider == "runner":
        return b'{"type":"stream_event","event":{"type":"message_stop"}}\n'
    return b"data: [DONE]\n\n"


def _slow(provider: str) -> Callable[[_Write], Awaitable[None]]:
    """An answer written for longer than a whole answer may take, never silent for that long."""

    async def answer(write: _Write) -> None:
        for number in range(6):
            await write(_piece(provider, str(number)))
            await asyncio.sleep(_WHOLE_ANSWER_SECONDS / 3)
        await write(_end(provider))

    return answer


async def _read(client: _Client) -> str:
    stream = cast(
        "ResponseStream[Any, Any]",
        client.get_response(
            [Message(role="user", contents=[Content.from_text("Say hello.")])], stream=True
        ),
    )
    return "".join([update.text async for update in stream])


@pytest.mark.parametrize("provider", _PROVIDERS)
async def test_a_stream_is_read_to_its_end_past_the_time_a_whole_answer_may_take(
    provider: str,
) -> None:
    async with _server(_slow(provider)) as origin, _client(provider, origin) as client:
        assert await _read(client) == "012345"


@pytest.mark.parametrize("provider", _PROVIDERS)
async def test_a_stream_that_falls_silent_is_a_provider_that_took_too_long(
    provider: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport, "_STREAM_SILENCE_SECONDS", 0.1)

    async def answer(write: _Write) -> None:
        await write(_piece(provider, "Hel"))
        await asyncio.sleep(30)

    async with _server(answer) as origin, _client(provider, origin) as client:
        with pytest.raises(ProviderFailure) as raised:
            async with asyncio.timeout(10):
                await _read(client)
    assert raised.value.kind == "unreachable"
    assert "took too long" in raised.value.message


@pytest.mark.parametrize("trickle", [b" ", b": keep-alive\n\n"], ids=["bytes", "comments"])
@pytest.mark.parametrize("provider", _PROVIDERS)
async def test_a_stream_that_never_ends_is_a_provider_that_took_too_long(
    provider: str, trickle: bytes
) -> None:
    async def answer(write: _Write) -> None:
        await write(_piece(provider, "Hel"))
        while True:
            await write(trickle)
            await asyncio.sleep(0.02)

    async with (
        _server(answer) as origin,
        _client(provider, origin, model_stream_seconds=0.3) as client,
    ):
        with pytest.raises(ProviderFailure) as raised:
            async with asyncio.timeout(5):
                await _read(client)
    assert raised.value.kind == "unreachable"
    assert "took too long" in raised.value.message


async def test_a_stream_has_limits_on_connecting_on_silence_and_on_the_whole() -> None:
    async with SecureTransport(
        "https://example.invalid", allow_private_network=False, model_stream_seconds=60
    ) as found:
        limits = found.for_model_stream()._stream_timeout
        assert limits.connect and limits.sock_connect and limits.sock_read
        assert limits.total == 60
        assert found._stream_timeout.total == 120, "only a model stream may take this long"


@pytest.mark.parametrize("kind", ["openai_compatible", "openai", "venice", "anthropic", "gemini"])
async def test_every_kind_of_provider_is_held_to_the_deployments_limit(kind: Any) -> None:
    client = ProviderClientFactory.create(
        ProviderConfig(
            kind, "model-test", "https://example.invalid", secrets.token_hex(8), stream_seconds=60
        )
    )
    async with client:
        name = "_transport" if isinstance(client, OpenAICompatibleChatClient) else "transport"
        found = getattr(client, name)
        assert found.for_model_stream()._stream_timeout.total == 60


@pytest.mark.parametrize("provider", _PROVIDERS)
async def test_an_answer_that_is_not_streamed_keeps_its_time_limit(provider: str) -> None:
    async def answer(write: _Write) -> None:
        for _ in range(100):
            await write(b" ")
            await asyncio.sleep(_WHOLE_ANSWER_SECONDS / 6)

    async with _server(answer) as origin, _client(provider, origin) as client:
        with pytest.raises(ProviderFailure) as raised:
            async with asyncio.timeout(3):
                await client.get_response(
                    [Message(role="user", contents=[Content.from_text("Say hello.")])]
                )
    assert "took too long" in raised.value.message


async def test_a_claude_plan_stream_is_read_past_the_time_a_whole_answer_may_take(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    space, user = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,
           security_stamp,email_confirmed,phone_number_confirmed,two_factor_enabled,lockout_enabled,
           access_failed_count) VALUES($1,$2,$3,$2,$3,$4,false,false,false,true,0)""",
        user,
        f"{user.hex}@streams.test",
        f"{user.hex}@streams.test".upper(),
        secrets.token_hex(16),
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'personal','Streams',$2)",
        space,
        f"streams-{space.hex}",
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'owner')",
        uuid4(),
        space,
        user,
    )
    vault = Vault([secrets.token_bytes(32)])
    connection = await ModelSignIns(app_pool, vault, DEFAULT)._store(
        _Attempt(
            attempt_id=uuid4(),
            space_id=space,
            user_id=user,
            kind="anthropic_signin",
            address="https://claude.example/sign-in",
            redirect_uri=None,
            wait="paste",
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
            state="state",
            nonce="nonce",
            verifier="verifier",
        ),
        OAuthTokens("profile", details={"profile": "a" * 32}),
    )
    build = SecureTransport.__init__

    def hurried(self: SecureTransport, base_url: str, **settings: Any) -> None:
        build(self, base_url, **{**settings, "timeout_seconds": _WHOLE_ANSWER_SECONDS})

    monkeypatch.setattr(SecureTransport, "__init__", hurried)
    monkeypatch.setenv("DROVER_CLAUDE_RUNNER_SECRET", secrets.token_hex(32))
    async with _server(_slow("runner")) as origin:
        monkeypatch.setenv("DROVER_CLAUDE_RUNNER_URL", origin)
        client = await load_signed_in_provider(
            app_pool, vault, DEFAULT, space, user, connection, "claude-test"
        )
        assert isinstance(client, ClaudeRunnerClient)
        async with client:
            assert await _read(client) == "012345"
            assert client._transport._stream_timeout.total == 30 * 60
        short = Policy.resolve(overrides={"MaxModelStreamMinutes": "2"})
        async with await load_signed_in_provider(
            app_pool, vault, short, space, user, connection, "claude-test"
        ) as client:
            assert cast("Any", client)._transport._stream_timeout.total == 120


@pytest.mark.parametrize("provider", _PROVIDERS)
async def test_a_line_longer_than_the_http_librarys_limit_is_read(provider: str) -> None:
    text = "x" * (900 * 1024)

    async def answer(write: _Write) -> None:
        await write(_piece(provider, text) + _end(provider))

    async with _server(answer) as origin, _client(provider, origin) as client:
        assert await _read(client) == text


@pytest.mark.parametrize("provider", _PROVIDERS)
async def test_a_line_longer_than_this_servers_limit_is_refused(provider: str) -> None:
    async def answer(write: _Write) -> None:
        await write(_piece(provider, "x" * (1024 * 1024)) + _end(provider))

    async with _server(answer) as origin, _client(provider, origin) as client:
        with pytest.raises(ProviderFailure) as raised:
            await _read(client)
    assert raised.value.kind == "rejected"
    assert "larger than this server accepts" in raised.value.message


_MIB = 1024 * 1024


class _Arriving:
    """A body read one piece at a time. aiohttp's own reader hands on everything that has
    arrived as one piece, so pieces fed to it beforehand are never read apart."""

    def __init__(self, pieces: Iterable[bytes]) -> None:
        self._pieces = pieces

    async def iter_any(self) -> AsyncIterator[bytes]:
        for piece in self._pieces:
            yield piece


class _Answer:
    def __init__(self, pieces: Iterable[bytes]) -> None:
        self.content = _Arriving(pieces)


def _arrived(answer: bytes) -> aiohttp.StreamReader:
    """The whole answer in aiohttp's own reader, to compare with how it reads lines."""
    loop = asyncio.get_running_loop()
    reader = aiohttp.StreamReader(BaseProtocol(loop), limit=2**30, loop=loop)
    reader.feed_data(answer)
    reader.feed_eof()
    return reader


async def _lines(pieces: Iterable[bytes]) -> list[bytes]:
    return [line async for line in answer_lines(cast("Any", _Answer(pieces)))]


@pytest.mark.parametrize(
    "answer",
    [
        b"",
        b"\n",
        b"\n\n\r\n",
        b"data: one\r\n\r\ndata: two\n",
        b"data: one\ndata: no newline at the end",
        "data: né \U0001f600\n\ndata: \u2028 is no line end\n".encode(),
        b"a\rb\x0bc\x85\n",
        b"x" * (_MIB - 1) + b"\nnext\n",
        b"x" * _MIB,
    ],
    ids=["empty", "newline", "blank", "crlf", "cut", "characters", "controls", "limit", "last"],
)
async def test_lines_are_the_same_however_the_answer_arrives(answer: bytes) -> None:
    whole = _arrived(answer)
    expected = []
    while line := await whole.readline(max_line_length=_MIB):
        expected.append(line)
    assert b"".join(expected) == answer

    for size in (1, 2, 3, 7, 4096) if len(answer) < 1000 else (4093, 65536, len(answer)):
        pieces = [answer[at : at + size] for at in range(0, len(answer), size)]
        assert await _lines(pieces) == expected


@pytest.mark.parametrize("ending", [b"\n", b""], ids=["ended", "open"])
@pytest.mark.parametrize("size", [4096, 2 * _MIB])
async def test_the_lines_before_one_that_is_too_long_are_read(size: int, ending: bytes) -> None:
    answer = b"data: first\n" + b"x" * (_MIB + 1 - len(ending)) + ending
    read = []
    with pytest.raises(ProviderFailure, match="larger than this server accepts"):
        async for line in answer_lines(
            cast("Any", _Answer(answer[at : at + size] for at in range(0, len(answer), size)))
        ):
            read.append(line)
    assert read == [b"data: first\n"]


async def test_a_long_line_that_arrives_byte_by_byte_costs_little() -> None:
    line = b"x" * (_MIB // 2) + b"\n"
    pieces = [line[at : at + 1] for at in range(len(line))]
    answer = _Answer(pieces)

    before = time.process_time()
    read = [found async for found in answer_lines(cast("Any", answer))]
    spent = time.process_time() - before

    assert read == [line]
    # Joining the line anew for every byte takes ten seconds and more.
    assert spent < 3
