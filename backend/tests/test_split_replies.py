"""A reply that arrives in several pieces is read to its end."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from drover.git.github import GitHubHost, GitHubSettings
from drover.git.hosts import GitHostError
from drover.push import expo_channel
from drover.push.expo_channel import ExpoPushChannel, PushOutcome
from drover.sandboxes import e2b_adapter

Serve = Callable[..., Awaitable[str]]


@pytest.fixture
async def serve() -> AsyncIterator[Serve]:
    """A server that answers every request with the pieces it was given, one at a time."""
    servers: list[TestServer] = []

    async def start(*pieces: bytes, status: int = 200) -> str:
        async def answer(request: web.Request) -> web.StreamResponse:
            response = web.StreamResponse(status=status)
            response.content_type = "application/json"
            await response.prepare(request)
            for piece in pieces:
                await response.write(piece)
                await asyncio.sleep(0.05)
            await response.write_eof()
            return response

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", answer)
        server = TestServer(app)
        await server.start_server()
        servers.append(server)
        return str(server.make_url("/"))

    yield start
    for server in servers:
        await server.close()


def _host(address: str, monkeypatch: pytest.MonkeyPatch) -> GitHubHost:
    # The host takes HTTPS addresses only, and the test server speaks HTTP.
    monkeypatch.setattr(GitHubHost, "_validate_address", lambda *_: None)
    return GitHubHost(GitHubSettings(api_address=address))


def _split(value: object, pieces: int = 4) -> list[bytes]:
    encoded = json.dumps(value).encode()
    size = len(encoded) // pieces + 1
    return [encoded[start : start + size] for start in range(0, len(encoded), size)]


async def test_a_repository_list_in_pieces_is_read_whole(
    serve: Serve, monkeypatch: pytest.MonkeyPatch
) -> None:
    repositories = [
        {
            "full_name": f"octo/repository-{number}",
            "owner": {"login": "octo"},
            "name": f"repository-{number}",
            "clone_url": f"https://github.com/octo/repository-{number}.git",
            "private": False,
            "default_branch": "main",
        }
        for number in range(20)
    ]
    address = await serve(*_split(repositories))
    host = _host(address, monkeypatch)

    found = await host.list_repositories("token:octo", "a-token")

    assert len(found) == 20


async def test_a_github_answer_over_the_cap_is_still_refused(
    serve: Serve, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Valid JSON, so only its size can refuse it.
    piece = b" " * (512 * 1024)
    address = await serve(b"[", piece, piece, piece, b"]")
    host = _host(address, monkeypatch)

    with pytest.raises(GitHostError):
        await host.list_repositories("token:octo", "a-token")


async def test_an_expo_ticket_in_pieces_is_not_sent_again(
    serve: Serve, monkeypatch: pytest.MonkeyPatch
) -> None:
    address = await serve(*_split({"data": {"status": "ok", "id": "ticket-1"}}))
    monkeypatch.setattr(expo_channel, "SEND_ADDRESS", address)
    # The channel refuses a private address, which is where this server is.
    monkeypatch.setattr(expo_channel, "guarded_connector", lambda **_: aiohttp.TCPConnector())

    result = await ExpoPushChannel().send("ExponentPushToken[sample-split]")

    assert result.outcome is PushOutcome.DELIVERED


async def test_a_sandbox_answer_in_pieces_is_read_whole(serve: Serve) -> None:
    address = await serve(*_split({"sandboxID": "one", "state": "running"}))

    async with aiohttp.ClientSession() as session, session.get(address) as response:
        value = await e2b_adapter._read_json(response)

    assert value == {"sandboxID": "one", "state": "running"}


async def test_a_sandbox_error_in_pieces_keeps_its_code(serve: Serve) -> None:
    address = await serve(*_split({"message": "Paused.", "error_code": "paused"}), status=409)

    async with aiohttp.ClientSession() as session, session.get(address) as response:
        _, code, _, _ = await e2b_adapter._answer_parts(response)

    assert code == "paused"


async def test_a_sandbox_error_whose_body_never_ends_keeps_its_code_without_a_long_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def answer(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(status=409)
        await response.prepare(request)
        await response.write(json.dumps({"error_code": "paused"}).encode())
        await asyncio.sleep(30)
        return response

    application = web.Application()
    application.router.add_get("/", answer)
    server = TestServer(application)
    await server.start_server()
    monkeypatch.setattr(e2b_adapter, "_ERROR_BODY_SECONDS", 0.3)
    try:
        async with (
            aiohttp.ClientSession() as session,
            session.get(str(server.make_url("/"))) as response,
            asyncio.timeout(5),
        ):
            status, code, _, _ = await e2b_adapter._answer_parts(response)
    finally:
        await server.close()

    assert (status, code) == (409, "paused")
