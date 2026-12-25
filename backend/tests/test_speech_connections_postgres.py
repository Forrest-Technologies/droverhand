"""Speech calls keep their sockets between calls, and nothing of one space's goes with them."""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator, Callable, MutableMapping
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from aiohttp import web
from test_voice_postgres import SyntheticSimli, SyntheticTalkingAvatar, _app, _seed

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.providers import ProviderConfig
from drover.vault import Vault
from drover.voice import providers as speech
from drover.voice.providers import ConnectionSpeechProvider, VoiceProviders


class _SpeechServer:
    def __init__(self) -> None:
        self.sockets: set[object] = set()  # kept, so that no two are taken for one
        self.keys: list[str | None] = []
        self.cookies: list[str | None] = []
        self.listing = asyncio.Event()
        self.closing = asyncio.Event()

    async def transcribe(self, request: web.Request) -> web.Response:
        self.sockets.add(request.transport)
        self.keys.append(request.headers.get("Authorization"))
        self.cookies.append(request.headers.get("Cookie"))
        await request.read()
        answer = web.json_response({"text": "words"})
        answer.set_cookie("seen", "yes")
        return answer

    async def speak(self, request: web.Request) -> web.StreamResponse:
        answer = web.StreamResponse()
        await answer.prepare(request)
        await answer.write(b"first")
        await self.closing.wait()
        return answer

    async def voices(self, request: web.Request) -> web.Response:
        self.listing.set()
        await self.closing.wait()
        return web.json_response({})


@asynccontextmanager
async def _speech_server(idle_seconds: float = 75) -> AsyncIterator[tuple[_SpeechServer, str]]:
    served = _SpeechServer()
    app = web.Application()
    app.router.add_post("/v1/audio/transcriptions", served.transcribe)
    app.router.add_post("/v1/audio/speech", served.speak)
    app.router.add_get("/v1/audio/voices", served.voices)
    runner = web.AppRunner(app, keepalive_timeout=idle_seconds)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        yield served, f"http://127.0.0.1:{runner.addresses[0][1]}/v1/"
    finally:
        served.closing.set()
        await runner.cleanup()


def _providers() -> VoiceProviders:
    return VoiceProviders(None, SyntheticSimli(), SyntheticTalkingAvatar(), ())


async def _connected(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, address: str
) -> tuple[Any, Vault, UUID, str]:
    owner, _, space, _, connection = await _seed(database, app_pool)
    vault, key = Vault([secrets.token_bytes(32)]), secrets.token_urlsafe(32)
    async with TenantScope(app_pool.raw_pool, TenantContext(space, owner.user_id)).begin() as work:
        secret = await vault.store(work, space, owner.user_id, "model_key", key)
        await work.connection.execute(
            """UPDATE model_connections SET auth_kind='api_key',secret_id=$2,base_url=$3
               WHERE id=$1""",
            connection,
            secret,
            address,
        )
        await work.commit()
    return owner, vault, space, key


def _client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://voice.test")


async def test_one_socket_serves_calls_to_one_speech_connection(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    async with _speech_server() as (served, address):
        owner, vault, space, key = await _connected(database, app_pool, address)
        providers = _providers()
        async with _client(_app(app_pool, vault, owner, providers)) as client:
            for _ in range(3):
                answer = await client.post(
                    f"/api/spaces/{space}/voice/transcribe",
                    content=b"audio",
                    headers={"content-type": "audio/wav"},
                )
                assert answer.status_code == 200, answer.text
        assert len(served.sockets) == 1
        assert served.keys == [f"Bearer {key}"] * 3
        # The server's cookie is never kept, so it cannot travel to the next caller.
        assert served.cookies == [None] * 3
        await providers.close()


async def test_a_call_given_up_while_voices_are_listed_leaves_nothing_in_use(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    async with _speech_server() as (served, address):
        owner, vault, space, _ = await _connected(database, app_pool, address)
        providers = _providers()
        async with _client(_app(app_pool, vault, owner, providers)) as client:
            reading = asyncio.create_task(
                client.post(f"/api/spaces/{space}/voice/speak", json={"text": "Read this."})
            )
            async with asyncio.timeout(30):
                await served.listing.wait()
            assert providers.connections.in_use == 1
            reading.cancel()
            await asyncio.gather(reading, return_exceptions=True)
        assert providers.connections.in_use == 0
        await providers.close()


def _config(address: str, key: str, *, private: bool = True) -> ProviderConfig:
    return ProviderConfig(
        "openai_compatible", "speech-model", address, key, allow_private_network=private
    )


_PERSON = UUID(int=1)


async def _words(
    providers: VoiceProviders, space: UUID, address: str, key: str, person: UUID = _PERSON
) -> str:
    provider = ConnectionSpeechProvider(
        _config(address, key), (providers.connections, space, person)
    )
    try:
        return await provider.transcribe(b"audio", "audio/wav", "speech-model")
    finally:
        await provider.close()


async def test_two_keys_of_one_person_share_a_socket_and_each_request_carries_its_own() -> None:
    async with _speech_server() as (served, address):
        providers, space = _providers(), uuid4()
        keys = [secrets.token_urlsafe(16) for _ in range(2)]
        for key in keys:
            assert await _words(providers, space, address, key) == "words"
        assert len(served.sockets) == 1
        assert served.keys == [f"Bearer {key}" for key in keys]
        assert served.cookies == [None, None]
        await providers.close()


async def test_two_spaces_never_share_a_socket() -> None:
    # A late answer left on a kept socket would be read as the answer to the next call on it.
    async with _speech_server() as (served, address):
        providers, spaces = _providers(), [uuid4(), uuid4()]
        for space in spaces * 2:
            assert await _words(providers, space, address, "the same key") == "words"
        assert len(served.sockets) == 2
        await providers.close()


async def test_two_people_of_one_space_never_share_a_socket() -> None:
    # What one person dictates in a private conversation is not for the space's other members.
    async with _speech_server() as (served, address):
        providers, space, people = _providers(), uuid4(), [uuid4(), uuid4()]
        for person in people * 2:
            assert await _words(providers, space, address, "the same key", person) == "words"
        assert len(served.sockets) == 2
        await providers.close()


async def test_a_socket_the_server_is_about_to_close_is_not_used_again() -> None:
    # A common server closes an idle socket after five seconds, and a POST sent as it does fails.
    async with _speech_server(idle_seconds=5) as (served, address):
        providers, space = _providers(), uuid4()
        assert await _words(providers, space, address, "key") == "words"
        await asyncio.sleep(4.5)
        assert await _words(providers, space, address, "key") == "words"
        assert len(served.sockets) == 2
        await providers.close()


@pytest.mark.parametrize("sending", ["http.response.start", "http.response.body"])
async def test_a_reading_given_up_as_it_starts_leaves_nothing_in_use(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, sending: str
) -> None:
    async with _speech_server() as (_, address):
        owner, vault, space, _ = await _connected(database, app_pool, address)
        providers = _providers()
        reached = asyncio.Event()
        body = json.dumps({"text": "Read this.", "voice": "one"}).encode()

        async def receive() -> dict[str, object]:
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message: MutableMapping[str, Any]) -> None:
            if message["type"] == sending:
                reached.set()
                await asyncio.Event().wait()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "https",
            "path": f"/api/spaces/{space}/voice/speak",
            "query_string": b"",
            "headers": [(b"host", b"voice.test"), (b"content-type", b"application/json")],
        }
        app = _app(app_pool, vault, owner, providers)
        reading = asyncio.create_task(app(scope, receive, send))
        async with asyncio.timeout(30):
            await reached.wait()
        assert providers.connections.in_use == 1
        reading.cancel()
        await asyncio.gather(reading, return_exceptions=True)
        assert providers.connections.in_use == 0
        await providers.close()


async def test_the_outbound_guard_is_not_shared_between_rules() -> None:
    providers, space = _providers(), uuid4()
    address = "https://speech.example.test/v1/"
    kept = (providers.connections, space, _PERSON)
    strict = ConnectionSpeechProvider(_config(address, "a", private=False), kept)
    loose = ConnectionSpeechProvider(_config(address, "b"), kept)
    assert strict._http is not loose._http
    await strict.close()
    await loose.close()
    await providers.close()


@pytest.mark.parametrize("ending", ["idle_beyond_the_limit", "shutdown"])
async def test_clients_are_closed(monkeypatch: pytest.MonkeyPatch, ending: str) -> None:
    monkeypatch.setattr(speech, "_IDLE_CLIENTS", 1)
    providers = _providers()
    address = "https://speech.example.test/v1/"

    def opened() -> tuple[ConnectionSpeechProvider, Callable[[], bool]]:
        # A space of its own, so a client of its own.
        kept = (providers.connections, uuid4(), _PERSON)
        provider = ConnectionSpeechProvider(_config(address, "key"), kept)
        session = provider._http._client()
        return provider, lambda: session.closed

    busy, busy_closed = opened()
    first, first_closed = opened()
    second, second_closed = opened()
    await first.close()
    await second.close()
    if ending == "idle_beyond_the_limit":
        # The idle one taken longest ago goes; one in use stays however old it is.
        assert first_closed() and not second_closed() and not busy_closed()
        await busy.close()
    await providers.close()
    assert first_closed() and second_closed() and busy_closed()
