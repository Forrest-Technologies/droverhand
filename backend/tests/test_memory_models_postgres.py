"""The memory service's way to a model: who chooses it, what reaches it, and what it costs."""

import asyncio
import json
import logging
import os
import re
import secrets
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.fernet import Fernet
from embedding_space import add_bot, add_connection, add_member, add_model

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool, tenant_scope_is_open
from drover.memory import model_choice
from drover.memory import relay as relay_module
from drover.memory.model_choice import NOTHING_CHOSEN
from drover.memory.relay import RelaySettings, serve_relay
from drover.models.embeddings import EmbeddingOptions
from drover.policy import DEFAULT, Policy
from drover.providers import ProviderConfig
from drover.providers import embeddings as embeddings_module
from drover.providers.embeddings import NO_EMBEDDER, EmbeddingRequest, EmbeddingResult
from drover.providers.failures import Retries
from drover.sandboxes.network_guard import SandboxRange
from drover.vault import Vault

_MIGRATION = Path(relay_module.__file__).parents[1] / (
    "schema/python/20261225160000_MemoryModels.sql"
)
_THINKING = _MIGRATION.with_name("20261226110000_MemoryThinking.sql")
_PRIVATE = "a private sentence nobody else may read"
_CHAT = {"messages": [{"role": "user", "content": _PRIVATE}]}


@dataclass
class Provider:
    """A compatible endpoint that answers as recorded and remembers what it was sent."""

    url: str = ""
    calls: list[tuple[str, str | None, dict[str, Any]]] = field(default_factory=list)
    size: int = 3
    status: int = 200
    hold: asyncio.Event | None = None
    refuses: tuple[str | None, ...] = ()
    """The reasoning levels it answers 400 to. None is a request that names none."""

    arrived: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(0))

    async def answer(self, request: web.Request) -> web.StreamResponse:
        assert not tenant_scope_is_open()
        body = await request.json()
        self.calls.append((request.path, request.headers.get("Authorization"), body))
        self.arrived.release()
        if self.hold is not None:
            await self.hold.wait()
        if self.status != 200:
            return web.json_response({"error": {"message": f"echo {body}"}}, status=self.status)
        if request.path.endswith("/embeddings"):
            data = [
                {"index": index, "embedding": [0.5] * self.size}
                for index, _ in enumerate(body["input"])
            ]
            return web.json_response({"data": data, "usage": {"prompt_tokens": 7}})
        # As a provider that writes a long answer only as a stream.
        if body.get("reasoning_effort") in self.refuses or not body["stream"]:
            return web.json_response({"error": {"message": "Not supported."}}, status=400)
        reply = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await reply.prepare(request)
        for event in (
            {"choices": [{"delta": {"role": "assistant", "content": '{"facts":'}}]},
            {"choices": [{"delta": {"content": '["one"]}'}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 200}},
        ):
            await reply.write(f"data: {json.dumps(event)}\n\n".encode())
        await reply.write(b"data: [DONE]\n\n")
        return reply


@asynccontextmanager
async def _serving() -> AsyncIterator[Provider]:
    provider = Provider()
    app = web.Application()
    app.router.add_post("/v1/chat/completions", provider.answer)
    app.router.add_post("/v1/embeddings", provider.answer)
    server = TestServer(app)
    await server.start_server()
    provider.url = str(server.make_url("/v1"))
    try:
        yield provider
    finally:
        await server.close()


@pytest.fixture
async def provider() -> AsyncIterator[Provider]:
    async with _serving() as served:
        yield served


@dataclass(frozen=True, slots=True)
class World:
    """A server with its owner, and another person who owns a space of their own."""

    database: asyncpg.Connection
    pool: DatabasePool
    vault: Vault
    tickets: Tickets
    owner: Identity
    space: UUID
    connection: UUID
    key: str
    other: Identity
    other_space: UUID
    secret: str

    def api(self, who: Identity, policy: Policy = DEFAULT) -> httpx.AsyncClient:
        app = create_app(
            self.pool, self.tickets, vault=self.vault, policy=policy, memory_relay=True
        )
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
            headers={"Authorization": f"Bearer {self.tickets.issue('access', who)}"},
        )

    def choice(self, model: str, **more: object) -> dict[str, object]:
        return {
            "spaceId": str(self.space),
            "connectionId": str(self.connection),
            "model": model,
            **more,
        }

    async def choose(self, use: str = "chat", model: str = "chat-model") -> None:
        async with self.api(self.owner) as client:
            answer = await client.put(f"/api/memory-models/{use}", json=self.choice(model))
        assert answer.status_code == 200, answer.text

    @asynccontextmanager
    async def relay(
        self, sandboxes: SandboxRange | None = None
    ) -> AsyncIterator[httpx.AsyncClient]:
        settings = RelaySettings("127.0.0.1", 0, self.secret)
        async with (
            serve_relay(
                settings, self.pool, self.vault, DEFAULT, EmbeddingOptions(), sandboxes
            ) as port,
            httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}/v1",
                headers={"Authorization": f"Bearer {self.secret}"},
                timeout=20,
            ) as client,
        ):
            yield client


async def _personal_space(database: asyncpg.Connection, who: Identity) -> UUID:
    space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1 ORDER BY space_id LIMIT 1", who.user_id
    )
    assert isinstance(space, UUID)
    return space


@pytest.fixture
async def world(database: asyncpg.Connection, app_pool: DatabasePool, provider: Provider) -> World:
    accounts = Accounts(app_pool)
    owner = await accounts.create_first(
        "owner@example.test", "Server Owner", secrets.token_urlsafe(20)
    )
    other = await accounts.register("other@example.test", "Other", secrets.token_urlsafe(20), None)
    vault, key = Vault([os.urandom(32)]), f"provider-{secrets.token_hex(16)}"
    space = await _personal_space(database, owner)
    connection = await add_connection(
        database, space, provider.url, key=(app_pool, vault, owner.user_id, key)
    )
    await add_model(
        database,
        space,
        connection,
        "chat-model",
        pricing={"input_per_million": 2, "output_per_million": 10, "currency": "USD"},
    )
    return World(
        database,
        app_pool,
        vault,
        Tickets([Fernet.generate_key()]),
        owner,
        space,
        connection,
        key,
        other,
        await _personal_space(database, other),
        secrets.token_hex(24),
    )


async def _everything_kept(database: asyncpg.Connection) -> str:
    """Every row of every table a request could have written to, but the vault's own."""
    tables = await database.fetch(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='public' AND table_type='BASE TABLE' AND table_name<>'secrets'"
    )
    kept = []
    for table in tables:
        rows = await database.fetch(f'SELECT t::text FROM "{table[0]}" t')  # noqa: S608 (catalog names)
        kept += [row[0] for row in rows]
    return "\n".join(kept)


# region The relay


async def test_a_chat_and_an_embedding_request_reach_the_chosen_connection_and_the_key_stays_here(
    world: World, provider: Provider, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    await world.choose()
    await world.choose("embedding", "embed-model")
    provider.calls.clear()

    async with world.relay() as client:
        chat = await client.post(
            "/chat/completions",
            json={
                **_CHAT,
                "model": "any",
                "temperature": 0.1,
                "response_format": {"type": "json_object"},
            },
        )
        embedding = await client.post(
            "/embeddings",
            json={"input": ["one", "two"], "model": "any", "encoding_format": "float"},
        )
        provider.status = 401
        refused = await client.post("/chat/completions", json=_CHAT)

    assert chat.status_code == 200, chat.text
    assert chat.json()["choices"][0]["message"]["content"] == '{"facts":["one"]}'
    assert chat.json()["usage"]["total_tokens"] == 1200
    assert [item["index"] for item in embedding.json()["data"]] == [0, 1]
    assert embedding.json()["data"][0]["embedding"] == [0.5, 0.5, 0.5]
    # A memory service learns that the model changed, and not which one it is.
    assert re.fullmatch("memory-[0-9a-f]{16}", embedding.json()["model"])
    assert chat.json()["model"] == "memory"
    (chat_path, chat_key, sent), (embed_path, embed_key, embedded), _ = provider.calls
    assert (chat_path, embed_path) == ("/v1/chat/completions", "/v1/embeddings")
    assert chat_key == embed_key == f"Bearer {world.key}"
    assert (sent["model"], embedded["model"]) == ("chat-model", "embed-model")
    assert sent["response_format"] == {"type": "json_object"}
    # A provider's words can repeat the text, so a failure is said in this server's own.
    assert refused.status_code == 502
    assert _PRIVATE not in refused.text
    assert refused.headers["x-should-retry"] == "false"
    everywhere = "\n".join(
        [
            chat.text,
            embedding.text,
            refused.text,
            str(chat.headers),
            caplog.text,
            await _everything_kept(world.database),
        ]
    )
    assert world.key not in everywhere
    assert world.secret not in everywhere
    assert _PRIVATE not in caplog.text
    assert _PRIVATE not in await _everything_kept(world.database)


async def test_a_wrong_or_missing_secret_or_another_path_gets_nothing(
    world: World, provider: Provider
) -> None:
    await world.choose()
    provider.calls.clear()
    async with world.relay() as client:
        for given in (
            "",
            "Bearer",
            world.secret,
            f"Bearer {world.secret}x",
            f"Basic {world.secret}",
        ):
            for path in ("/chat/completions", "/embeddings", "/models", "/../api/session"):
                answer = await client.post(path, json=_CHAT, headers={"Authorization": given})
                assert (answer.status_code, answer.content) == (401, b"")
        # A person's own session is not the secret either.
        session = world.tickets.issue("access", world.owner)
        answer = await client.post(
            "/chat/completions", json=_CHAT, headers={"Authorization": f"Bearer {session}"}
        )
        assert (answer.status_code, answer.content) == (401, b"")
        for method, path in (
            ("GET", "/chat/completions"),
            ("GET", "/models"),
            ("POST", "/chat/completions/"),
            ("POST", "/completions"),
            ("GET", "/../api/session"),
            ("GET", "/../health/live"),
        ):
            answer = await client.request(method, path)
            assert (answer.status_code, answer.content) == (404, b"")
    assert not provider.calls


async def test_the_public_port_does_not_serve_the_relay_and_its_secret_opens_nothing_there(
    world: World, provider: Provider
) -> None:
    await world.choose()
    provider.calls.clear()
    async with world.api(world.owner) as client:
        headers = {"Authorization": f"Bearer {world.secret}"}
        for path in ("/v1/chat/completions", "/v1/embeddings", "/chat/completions", "/embeddings"):
            for sent in (headers, {}):
                answer = await client.post(path, json=_CHAT, headers=sent)
                assert (answer.status_code, answer.content) == (404, b"")
        for path in ("/api/memory-models", "/api/session", f"/api/spaces/{world.space}/usage"):
            assert (await client.get(path, headers=headers)).status_code == 401
    assert not provider.calls


async def test_a_sandbox_network_address_does_not_reach_the_relay(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandboxes = SandboxRange("10.213.0.0/16")
    # The listener is on this machine's own address, so the range is made to hold that one.
    monkeypatch.setattr(SandboxRange, "admits", lambda _self, local: local != "127.0.0.1")
    async with world.relay(sandboxes) as client:
        with pytest.raises(httpx.TransportError):
            await client.post("/chat/completions", json=_CHAT)


async def test_a_request_that_names_another_model_address_or_key_goes_to_the_chosen_one(
    world: World, provider: Provider
) -> None:
    await world.choose()
    await world.choose("embedding", "embed-model")
    provider.calls.clear()
    async with _serving() as elsewhere, world.relay() as client:
        named = {"model": "expensive", "base_url": elsewhere.url, "api_key": "another-key"}
        chat = await client.post("/chat/completions", json={**_CHAT, **named})
        embedding = await client.post("/embeddings", json={"input": "one", **named})
        assert not elsewhere.calls

    assert (chat.status_code, embedding.status_code) == (200, 200)
    assert [(key, body["model"]) for _, key, body in provider.calls] == [
        (f"Bearer {world.key}", "chat-model"),
        (f"Bearer {world.key}", "embed-model"),
    ]
    assert not {"base_url", "api_key"} & provider.calls[0][2].keys()


async def test_with_nothing_chosen_or_a_removed_connection_the_relay_refuses_in_words(
    world: World, provider: Provider
) -> None:
    async def refused(client: httpx.AsyncClient) -> None:
        for path, body in (("/chat/completions", _CHAT), ("/embeddings", {"input": "one"})):
            answer = await client.post(path, json=body)
            assert answer.status_code == 503
            assert answer.json()["error"]["message"] == NOTHING_CHOSEN
            assert answer.headers["x-should-retry"] == "false"

    async with world.relay() as client:
        await refused(client)
        await world.choose()
        await world.choose("embedding", "embed-model")
        assert (await client.post("/chat/completions", json=_CHAT)).status_code == 200
        async with world.api(world.owner) as api:
            removed = await api.delete(
                f"/api/spaces/{world.space}/model-connections/{world.connection}"
            )
            assert removed.status_code == 204, removed.text
            view = (await api.get("/api/memory-models")).json()
        await refused(client)

    assert view["embedding"]["connectionId"] is None
    assert view["embedding"]["ready"] is False
    # The size stays, so another one still has to be confirmed.
    assert view["embedding"]["dimensions"] == 3


async def test_a_choice_stops_working_when_the_person_no_longer_administers_the_space(
    world: World,
) -> None:
    await world.choose()
    await add_member(world.database, world.space, world.other.user_id, "owner")
    await world.database.execute(
        "UPDATE memberships SET role='member' WHERE space_id=$1 AND user_id=$2",
        world.space,
        world.owner.user_id,
    )
    async with world.relay() as client, world.api(world.owner) as api:
        assert (await client.post("/chat/completions", json=_CHAT)).status_code == 503
        view = (await api.get("/api/memory-models")).json()["chat"]
    assert (view["ready"], view["connectionId"], view["connectionName"]) == (False, None, None)


async def test_a_request_past_a_limit_is_refused_before_a_model_is_asked(
    world: World, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    await world.choose()
    await world.choose("embedding", "embed-model")
    provider.calls.clear()
    async with world.relay() as client:
        huge = {"messages": [{"role": "user", "content": "x" * relay_module.MAX_BODY_BYTES}]}
        assert (await client.post("/chat/completions", json=huge)).status_code == 413
        assert (await client.post("/chat/completions", content=b"[]")).status_code == 400
        assert (
            await client.post("/chat/completions", json={**_CHAT, "tools": []})
        ).status_code == 400
        # A size other than the one that was confirmed.
        wrong = await client.post("/embeddings", json={"input": "one", "dimensions": 9})
        assert wrong.status_code == 400
        assert not provider.calls

        provider.hold, provider.arrived = asyncio.Event(), asyncio.Semaphore(0)
        waiting = [
            asyncio.create_task(client.post("/chat/completions", json=_CHAT))
            for _ in range(relay_module.CHATS_AT_ONCE)
        ]
        async with asyncio.timeout(10):
            for _ in waiting:
                await provider.arrived.acquire()
        full = await client.post("/chat/completions", json=_CHAT)
        assert (full.status_code, full.headers["retry-after"]) == (429, "2")
        provider.hold.set()
        assert {(await answer).status_code for answer in waiting} == {200}
        assert (await client.post("/chat/completions", json=_CHAT)).status_code == 200


async def test_a_model_that_does_not_answer_in_time_is_given_up(
    world: World, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    await world.choose()
    provider.hold = asyncio.Event()
    monkeypatch.setattr(relay_module, "CALL_SECONDS", 0.2)
    async with world.relay() as client:
        answer = await client.post("/chat/completions", json=_CHAT)
    provider.hold.set()
    assert answer.status_code == 504


async def test_vectors_of_another_size_than_the_confirmed_one_are_not_handed_over(
    world: World, provider: Provider
) -> None:
    await world.choose("embedding", "embed-model")
    provider.size = 4
    async with world.relay() as client:
        answer = await client.post("/embeddings", json={"input": "one"})
    assert (answer.status_code, answer.json()["error"]["code"]) == (502, "size_changed")


# endregion
# region Who chooses


async def test_an_owner_of_another_space_can_neither_see_nor_change_the_choice(
    world: World, provider: Provider
) -> None:
    await world.choose()
    theirs = await add_connection(world.database, world.other_space, provider.url)
    # Owning the very space the choice is kept in is not enough either.
    await add_member(world.database, world.space, world.other.user_id, "owner")
    async with world.api(world.other) as client:
        answers = [
            await client.get("/api/memory-models"),
            await client.put("/api/memory-models/chat", json=world.choice("mine")),
            await client.put(
                "/api/memory-models/chat",
                json={
                    "spaceId": str(world.other_space),
                    "connectionId": str(theirs),
                    "model": "mine",
                },
            ),
            await client.delete("/api/memory-models/chat"),
        ]
    assert [(a.status_code, a.content) for a in answers] == [(404, b"")] * 4
    async with world.api(world.owner) as client:
        kept = (await client.get("/api/memory-models")).json()["chat"]
    assert (kept["model"], kept["spaceId"]) == ("chat-model", str(world.space))


async def test_the_server_owner_chooses_only_from_a_space_they_administer(
    world: World, provider: Provider
) -> None:
    theirs = await add_connection(world.database, world.other_space, provider.url)
    choice = {"spaceId": str(world.other_space), "connectionId": str(theirs), "model": "m"}
    async with world.api(world.owner) as client:
        assert (await client.put("/api/memory-models/chat", json=choice)).status_code == 404
        # Another space's connection under their own space is not there either.
        mixed = {**choice, "spaceId": str(world.space)}
        assert (await client.put("/api/memory-models/chat", json=mixed)).status_code == 404
        await add_member(world.database, world.other_space, world.owner.user_id, "member")
        assert (await client.put("/api/memory-models/chat", json=choice)).status_code == 404
        await world.database.execute(
            "UPDATE memberships SET role='admin' WHERE space_id=$1 AND user_id=$2",
            world.other_space,
            world.owner.user_id,
        )
        await world.choose()
        moved = await client.put("/api/memory-models/chat", json=choice)
        assert moved.json()["chat"]["spaceId"] == str(world.other_space)
    # One choice for each use: the space it moved from holds none.
    assert await world.database.fetchval("SELECT count(*) FROM memory_models") == 1


async def test_a_plan_sign_in_and_a_kind_without_embeddings_cannot_be_chosen(
    world: World, provider: Provider
) -> None:
    plan = await add_connection(world.database, world.space, None, kind="anthropic_signin")
    keyless = await add_connection(world.database, world.space, None, kind="anthropic")
    async with world.api(world.owner) as client:
        for connection, use, words in (
            (plan, "chat", "plan sign-in"),
            (plan, "embedding", "plan sign-in"),
            (keyless, "embedding", "cannot make embeddings"),
        ):
            body = {**world.choice("m"), "connectionId": str(connection)}
            answer = await client.put(f"/api/memory-models/{use}", json=body)
            assert answer.status_code == 400
            assert words in answer.json()["title"]
        assert (
            await client.put("/api/memory-models/other", json=world.choice("m"))
        ).status_code == 404
    assert not provider.calls


async def test_an_openai_connection_makes_the_vectors_of_memory(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its adapter passes the conformance suite. Here it is what the choice and the relay call."""
    sent: list[tuple[ProviderConfig, tuple[str, ...]]] = []

    async def answer(
        config: ProviderConfig, request: EmbeddingRequest, retries: Retries
    ) -> EmbeddingResult:
        assert not tenant_scope_is_open()
        sent.append((config, request.inputs))
        return EmbeddingResult(tuple((0.5, 0.25) for _ in request.inputs), 2, 7)

    monkeypatch.setattr(embeddings_module, "embed_compatible", answer)
    key = f"openai-{secrets.token_hex(16)}"
    openai = await add_connection(
        world.database,
        world.space,
        None,
        kind="openai",
        key=(world.pool, world.vault, world.owner.user_id, key),
    )
    body = {**world.choice("text-embedding-3-small"), "connectionId": str(openai)}
    async with world.api(world.owner) as client:
        answered = await client.put("/api/memory-models/embedding", json=body)
    assert answered.status_code == 200, answered.text
    assert answered.json()["embedding"]["dimensions"] == 2
    async with world.relay() as client:
        vectors = await client.post("/embeddings", json={"input": "one"})
    assert vectors.json()["data"][0]["embedding"] == [0.5, 0.25]
    assert [inputs for _, inputs in sent] == [("memory",), ("one",)]
    assert {(c.base_url, c.api_key, c.allow_private_network) for c, _ in sent} == {
        ("https://api.openai.com/v1", key, False)
    }


async def test_only_a_kind_that_makes_embeddings_can_have_a_model_marked_so(world: World) -> None:
    marked = {"model": "a-model", "capabilities": {"embeddings": True}}
    async with world.api(world.owner) as client:
        for kind, status in (("openai", 200), ("openai_compatible", 200), ("anthropic", 400)):
            connection = await add_connection(world.database, world.space, None, kind=kind)
            answer = await client.put(
                f"/api/spaces/{world.space}/model-connections/{connection}/model-settings",
                json=marked,
            )
            assert answer.status_code == status, answer.text
            if status == 400:
                assert answer.json()["title"] == NO_EMBEDDER


async def test_another_embedding_model_or_size_needs_a_confirmation_in_the_request(
    world: World, provider: Provider
) -> None:
    await world.choose("embedding", "embed-model")
    async with world.api(world.owner) as client:

        async def put(model: str, **more: object) -> httpx.Response:
            return await client.put(
                "/api/memory-models/embedding", json=world.choice(model, **more)
            )

        assert (await put("embed-model")).status_code == 200
        asked = len(provider.calls)
        refused = await put("larger-model")
        assert refused.status_code == 409
        assert "embed-model" in refused.json()["title"]
        assert len(provider.calls) == asked
        provider.size = 5
        # The same name can stand for another size on another connection.
        assert (await put("embed-model")).status_code == 409
        kept = (await client.get("/api/memory-models")).json()["embedding"]
        assert (kept["model"], kept["dimensions"]) == ("embed-model", 3)
        changed = (await put("larger-model", confirm=True)).json()["embedding"]
        assert (changed["model"], changed["dimensions"]) == ("larger-model", 5)
        # Turning it off is no way around the question.
        assert (await client.delete("/api/memory-models/embedding")).status_code == 204
        assert (await put("embed-model")).status_code == 409
        provider.status = 400
        failed = await put("embed-model", confirm=True)
        assert failed.status_code == 400
    actions = await world.database.fetch(
        "SELECT action,data FROM audit_log WHERE action LIKE 'model.memory%' ORDER BY created_at,id"
    )
    assert [row["action"] for row in actions] == [
        "model.memory_chosen",
        "model.memory_chosen",
        "model.memory_turned_off",
    ]
    assert json.loads(actions[1]["data"])["changes"]["dimensions"] == {"before": 3, "after": 5}


@pytest.mark.parametrize(
    ("refuses", "kept"), [((), "none"), (("none",), "low"), (("none", "low"), None)]
)
async def test_a_chat_model_is_kept_with_the_least_thinking_it_accepts(
    world: World, provider: Provider, refuses: tuple[str, ...], kept: str | None
) -> None:
    provider.refuses = refuses
    await world.choose()
    tests = [body for _, _, body in provider.calls]
    async with world.relay() as client:
        assert (await client.post("/chat/completions", json=_CHAT)).status_code == 200

    assert [body.get("reasoning_effort") for body in tests] == [*refuses, kept]
    # It is tested as it is used: with all the room of a long answer, and in the JSON form.
    assert {body["max_tokens"] for body in tests} == {model_choice.MAX_OUTPUT_TOKENS}
    assert all(body["response_format"] == {"type": "json_object"} for body in tests)
    assert provider.calls[-1][2].get("reasoning_effort") == kept
    assert ("reasoning_effort" in provider.calls[-1][2]) is (kept is not None)
    # The answered test and the call are paid for. A refusal is not.
    purposes = await world.database.fetch("SELECT purpose FROM usage_records")
    assert [row["purpose"] for row in purposes] == ["memory", "memory"]


@pytest.mark.parametrize(("status", "asked"), [(400, 3), (401, 1)])
async def test_a_chat_model_that_does_not_answer_is_not_saved(
    world: World, provider: Provider, status: int, asked: int
) -> None:
    await world.choose()
    provider.calls.clear()
    provider.status = status
    async with world.api(world.owner) as client:
        refused = await client.put("/api/memory-models/chat", json=world.choice("wrong-name"))
        view = (await client.get("/api/memory-models")).json()["chat"]
    assert refused.status_code == 400
    assert "did not answer" in refused.json()["title"]
    assert "echo" not in refused.text
    assert len(provider.calls) == asked
    assert view["model"] == "chat-model"


async def test_a_chat_model_that_takes_too_long_is_not_saved(
    world: World, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider.hold = asyncio.Event()
    monkeypatch.setattr(model_choice, "_TEST_SECONDS", 0.2)
    async with world.api(world.owner) as client:
        refused = await client.put("/api/memory-models/chat", json=world.choice("slow"))
        view = (await client.get("/api/memory-models")).json()["chat"]
    provider.hold.set()
    assert (refused.status_code, view) == (400, None)


async def test_a_choice_from_before_the_test_leaves_the_thinking_to_the_provider(
    world: World, provider: Provider
) -> None:
    await world.choose()
    database = world.database
    await database.execute("ALTER TABLE memory_models DROP COLUMN reasoning_effort")
    for _ in range(2):
        async with database.transaction():
            await database.execute("SET LOCAL ROLE drover_owner")
            await database.execute(_THINKING.read_text(encoding="utf-8"))
    async with world.relay() as client:
        assert (await client.post("/chat/completions", json=_CHAT)).status_code == 200
    assert "reasoning_effort" not in provider.calls[-1][2]


async def test_a_deployment_without_a_memory_service_has_no_choice_to_make(world: World) -> None:
    await world.choose()
    policy = Policy.resolve(overrides={"AllowMemoryService": "false"})
    async with world.api(world.owner, policy) as client:
        assert (await client.get("/api/memory-models")).status_code == 404
        chosen = await client.put("/api/memory-models/chat", json=world.choice("m"))
        assert chosen.status_code == 404


async def test_a_server_without_an_embedding_model_serves_chats_and_says_what_is_missing(
    world: World,
) -> None:
    async with world.api(world.owner) as client:
        nothing = (await client.get("/api/memory-models")).json()
        assert nothing == {"listening": True, "chat": None, "embedding": None}
        await world.choose()
        bot = await add_bot(world.database, world.space, world.connection, world.owner.user_id)
        assert (await client.get("/health/ready")).status_code == 200
        thread = await client.put(f"/api/spaces/{world.space}/bots/{bot}/main-thread")
        sent = await client.post(
            f"/api/spaces/{world.space}/threads/{thread.json()['id']}/messages",
            json={"text": "Hello"},
        )
        assert sent.is_success, sent.text
        view = (await client.get("/api/memory-models")).json()
    assert view["chat"]["ready"] is True
    assert view["embedding"] is None
    async with world.relay() as relay:
        assert (await relay.post("/chat/completions", json=_CHAT)).status_code == 200
        assert (await relay.post("/embeddings", json={"input": "one"})).status_code == 503


# endregion
# region The server owner


async def test_the_first_account_is_the_server_owner_and_nobody_else_can_become_it(
    world: World,
) -> None:
    owners = await world.database.fetch("SELECT user_id FROM server_owner")
    assert [row["user_id"] for row in owners] == [world.owner.user_id]


async def _migrate_again(database: asyncpg.Connection) -> None:
    async with database.transaction():
        await database.execute("SET LOCAL ROLE drover_owner")
        await database.execute(_MIGRATION.read_text(encoding="utf-8"))


async def test_an_existing_server_gets_its_oldest_account_as_the_owner(world: World) -> None:
    database = world.database
    await database.execute("DELETE FROM server_owner")
    await database.execute(
        "UPDATE tools SET first_seen_at=now()-interval '1 year' WHERE space_id=$1",
        world.other_space,
    )

    await _migrate_again(database)

    assert await database.fetchval("SELECT user_id FROM server_owner") == world.other.user_id
    # It is decided once: a later run changes nothing.
    await database.execute("UPDATE tools SET first_seen_at=now() WHERE space_id<>$1", world.space)
    await _migrate_again(database)
    assert await database.fetchval("SELECT user_id FROM server_owner") == world.other.user_id


async def test_a_server_with_no_account_has_no_owner_until_first_setup(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    await _migrate_again(database)
    assert await database.fetchval("SELECT count(*) FROM server_owner") == 0
    first = await Accounts(app_pool).create_first(
        "first@example.test", "First", secrets.token_urlsafe(20)
    )
    assert await database.fetchval("SELECT user_id FROM server_owner") == first.user_id


# endregion
# region What it costs


async def _usage(client: httpx.AsyncClient, space: UUID) -> Mapping[str, Any]:
    answer = await client.get(
        f"/api/spaces/{space}/usage", params={"period": "today", "zone": "UTC"}
    )
    assert answer.status_code == 200, answer.text
    found: dict[str, Any] = answer.json()
    return found


async def test_the_cost_appears_once_in_usage_and_in_the_owning_space_only(
    world: World,
) -> None:
    await world.choose()
    # The test call of the choice is a cost of its own.
    await world.database.execute("DELETE FROM usage_records")
    async with world.relay() as client:
        assert (await client.post("/chat/completions", json=_CHAT)).status_code == 200
    await add_member(world.database, world.space, world.other.user_id, "member")

    async with world.api(world.owner) as client:
        mine = await _usage(client, world.space)
        initiative = await client.get(f"/api/spaces/{world.space}/me/initiative")
    async with world.api(world.other) as client:
        member = await _usage(client, world.space)
        elsewhere = await _usage(client, world.other_space)

    # 1000 tokens in at 2 a million and 200 out at 10.
    assert mine["crew"] == []
    assert Decimal(str(mine["memory"]["cost"])) == Decimal("0.004")
    assert (mine["memory"]["inputTokens"], mine["memory"]["outputTokens"]) == (1000, 200)
    # The space pays for the relay. The owner's daily initiative limit is untouched.
    assert initiative.status_code == 200, initiative.text
    spend = initiative.json()["spend"]
    assert Decimal(str(spend["cost"])) == 0
    assert (spend["inputTokens"], spend["outputTokens"]) == (0, 0)
    # A member sees their own runs, and this was nobody's.
    assert (member["memory"], elsewhere["memory"]) == (None, None)
    (row,) = await world.database.fetch("SELECT * FROM usage_records")
    assert (row["space_id"], row["purpose"], row["model"]) == (world.space, "memory", "chat-model")
    assert [row[name] for name in ("bot_id", "run_id", "root_run_id", "principal_user_id")] == [
        None
    ] * 4


async def test_memory_usage_leaves_every_other_total_as_it_was(world: World) -> None:
    bot = await add_bot(world.database, world.space, world.connection, world.owner.user_id)

    async def spend(currency: str, bot_id: UUID | None, cost: str) -> None:
        await world.database.execute(
            """INSERT INTO usage_records(id,space_id,bot_id,model_connection_id,model,input_tokens,
                   output_tokens,cached_tokens,cost,currency,purpose)
               VALUES($1,$2,$3,$4,'chat-model',10,1,0,$5,$6,$7)""",
            uuid4(),
            world.space,
            bot_id,
            world.connection,
            Decimal(cost),
            currency,
            None if bot_id else "memory",
        )

    await spend("USD", bot, "0.5")
    async with world.api(world.owner) as client:
        before = await _usage(client, world.space)
        # More memory rows than bot rows, in another currency: the report stays in the bots'.
        for _ in range(3):
            await spend("EUR", None, "0.1")
        after = await _usage(client, world.space)
        runs = await client.get(
            f"/api/spaces/{world.space}/usage/bots/{bot}/runs",
            params={"period": "today", "zone": "UTC"},
        )

    assert before["memory"] is None
    assert (after["currency"], after["crew"]) == (before["currency"], before["crew"])
    assert after["memory"]["cost"] is None
    assert after["memory"]["uncountedCurrencies"] == "EUR"
    assert runs.json()["runs"] == []


@pytest.mark.parametrize(("bot", "purpose"), [(False, None), (False, "other"), (True, "memory")])
async def test_only_memory_usage_may_name_no_bot(
    world: World, bot: bool, purpose: str | None
) -> None:
    who = await add_bot(world.database, world.space, world.connection, world.owner.user_id)
    with pytest.raises(asyncpg.CheckViolationError):
        await world.database.execute(
            """INSERT INTO usage_records(id,space_id,bot_id,model,input_tokens,output_tokens,
                   cached_tokens,currency,purpose) VALUES($1,$2,$3,'m',1,1,0,'USD',$4)""",
            uuid4(),
            world.space,
            who if bot else None,
            purpose,
        )


# endregion
