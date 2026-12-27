"""EmbeddingService: what it reads, what it sends, and what it refuses."""

import logging
import os
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID, uuid4

import asyncpg
import pytest
from embedding_space import (
    Embeddings,
    add_connection,
    add_model,
    add_person,
    add_space,
    embedding_server,
    new_key,
)

from drover.data import DatabasePool, tenant_scope_is_open
from drover.models.embeddings import EmbeddingBatch, EmbeddingOptions, EmbeddingService
from drover.policy import DEFAULT
from drover.providers import ProviderConfig, ProviderError
from drover.providers.embeddings import NO_EMBEDDER, EmbeddingRequest, EmbeddingResult
from drover.providers.failures import ProviderFailure, Retries, from_status
from drover.vault import Vault


@dataclass
class Numbered:
    """An embedder that answers with each text's length, and remembers what it was asked."""

    requests: list[EmbeddingRequest] = field(default_factory=list)
    configs: list[ProviderConfig] = field(default_factory=list)
    failure: ProviderFailure | None = None

    async def __call__(
        self, config: ProviderConfig, request: EmbeddingRequest, retries: Retries
    ) -> EmbeddingResult:
        assert not tenant_scope_is_open()
        self.requests.append(request)
        self.configs.append(config)
        if self.failure is not None:
            raise self.failure
        return EmbeddingResult(
            tuple((float(len(text)), 1.0) for text in request.inputs), 2, len(request.inputs)
        )


@dataclass(frozen=True, slots=True)
class Space:
    pool: DatabasePool
    vault: Vault
    id: UUID
    person: UUID
    connection: UUID
    key: str

    def service(
        self, embedder: Numbered, options: EmbeddingOptions | None = None
    ) -> EmbeddingService:
        return EmbeddingService(
            self.pool,
            self.vault,
            DEFAULT,
            options or EmbeddingOptions(),
            {"openai_compatible": embedder},
        )

    async def embed(
        self,
        texts: Sequence[str],
        embedder: Numbered,
        options: EmbeddingOptions | None = None,
        *,
        connection: UUID | None = None,
    ) -> EmbeddingBatch:
        return await self.service(embedder, options).embed(
            self.id, self.person, connection or self.connection, "local-embedder", texts
        )


@pytest.fixture
async def space(database: asyncpg.Connection, app_pool: DatabasePool) -> AsyncIterator[Space]:
    person = await add_person(database)
    space_id = await add_space(database, person)
    vault, key = Vault([os.urandom(32)]), new_key()
    connection = await add_connection(
        database, space_id, "http://models.test/v1", key=(app_pool, vault, person, key)
    )
    yield Space(app_pool, vault, space_id, person, connection, key)


async def test_200_texts_go_out_as_three_requests_and_come_back_in_order(space: Space) -> None:
    embedder = Numbered()
    texts = ["x" * (n + 1) for n in range(200)]

    batch = await space.embed(texts, embedder)

    assert [len(request.inputs) for request in embedder.requests] == [96, 96, 8]
    assert [vector[0] for vector in batch.vectors] == [float(n + 1) for n in range(200)]
    assert (batch.dimensions, batch.input_tokens, batch.cut_inputs) == (2, 200, 0)
    assert embedder.configs[0].api_key == space.key


async def test_a_text_over_8000_characters_is_cut_and_counted(space: Space) -> None:
    embedder = Numbered()

    batch = await space.embed(["a" * 8000, "b" * 8001, "c" * 50_000], embedder)

    assert [len(text) for text in embedder.requests[0].inputs] == [8000, 8000, 8000]
    assert batch.cut_inputs == 2


async def test_the_batch_size_and_the_text_limit_are_settings(space: Space) -> None:
    embedder = Numbered()
    options = EmbeddingOptions(batch_size=10, max_text_characters=None)

    batch = await space.embed(["short"] * 24 + ["d" * 50_000], embedder, options)

    assert [len(request.inputs) for request in embedder.requests] == [10, 10, 5]
    assert len(embedder.requests[-1].inputs[-1]) == 50_000
    assert batch.cut_inputs == 0


async def test_a_kind_without_an_embedder_is_refused_before_any_request(
    space: Space, database: asyncpg.Connection
) -> None:
    embedder = Numbered()
    other = await add_connection(database, space.id, None, kind="anthropic")

    with pytest.raises(ProviderFailure) as refused:
        await space.embed(["text"], embedder, connection=other)

    assert str(refused.value) == NO_EMBEDDER
    assert NO_EMBEDDER == (
        "This kind of connection cannot make embeddings. Use an OpenAI connection or a "
        "compatible endpoint."
    )
    assert not embedder.requests


async def test_a_model_not_marked_as_embedding_is_tried_and_its_own_failure_comes_back(
    space: Space, database: asyncpg.Connection
) -> None:
    await add_model(database, space.id, space.connection, capabilities={"embeddings": False})
    failure = from_status(400)
    embedder = Numbered(failure=failure)

    with pytest.raises(ProviderFailure) as raised:
        await space.embed(["text"], embedder)

    assert raised.value is failure
    assert len(embedder.requests) == 1


async def test_no_text_is_refused_before_anything_is_read(space: Space) -> None:
    embedder = Numbered()
    with pytest.raises(ProviderFailure):
        await space.embed([], embedder)
    assert not embedder.requests


async def test_the_price_of_the_catalog_entry_gives_the_cost(
    space: Space, database: asyncpg.Connection
) -> None:
    unpriced = await space.embed(["a", "b"], Numbered())
    assert unpriced.cost is None

    await add_model(
        database, space.id, space.connection, pricing={"input_per_million": 0.02, "currency": "EUR"}
    )
    priced = await space.embed(["a", "b"], Numbered())

    assert priced.cost == Decimal("0.00000004")
    assert priced.currency == "EUR"


async def test_another_spaces_connection_is_not_available(
    space: Space, database: asyncpg.Connection
) -> None:
    stranger = await add_person(database)
    elsewhere = await add_space(database, stranger)
    embedder = Numbered()
    with pytest.raises(ProviderError):
        await space.service(embedder).embed(
            elsewhere, stranger, space.connection, "local-embedder", ["text"]
        )
    with pytest.raises(ProviderError):
        await space.embed(["text"], embedder, connection=uuid4())
    assert not embedder.requests


async def _served(
    database: asyncpg.Connection, pool: DatabasePool, server: Embeddings, *, private: bool
) -> tuple[EmbeddingService, UUID, UUID, UUID, str]:
    person = await add_person(database)
    settings: dict[str, object] = {} if private else {"allow_private_addresses": False}
    space = await add_space(database, person, settings)
    vault, key = Vault([os.urandom(32)]), new_key()
    connection = await add_connection(database, space, server.url, key=(pool, vault, person, key))
    return EmbeddingService(pool, vault, DEFAULT), space, person, connection, key


async def test_the_private_address_rule_of_the_space_applies(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with embedding_server(("tent",)) as server:
        service, space, person, connection, _ = await _served(
            database, app_pool, server, private=False
        )
        with pytest.raises(ProviderFailure) as refused:
            await service.embed(space, person, connection, "local-embedder", ["the tent"])
        assert "private addresses" in str(refused.value)
        assert not server.requests

        service, space, person, connection, _ = await _served(
            database, app_pool, server, private=True
        )
        batch = await service.embed(space, person, connection, "local-embedder", ["the tent"])
        assert batch.vectors == ((1.0, 0.1),)


async def test_the_key_and_the_texts_are_in_no_log_line(
    database: asyncpg.Connection, app_pool: DatabasePool, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        async with embedding_server(("tent",)) as server:
            service, space, person, connection, key = await _served(
                database, app_pool, server, private=True
            )
            await service.embed(space, person, connection, "local-embedder", ["secret tent"])
            server.refuse = 400
            with pytest.raises(ProviderFailure) as refused:
                await service.embed(space, person, connection, "local-embedder", ["secret tent"])

    said = caplog.text + str(refused.value)
    assert key not in said
    assert "secret tent" not in said


def test_the_settings_are_read_from_the_environment() -> None:
    prefix = "Drover__Models__Embeddings__"
    assert EmbeddingOptions.load({}) == EmbeddingOptions(96, 8000)
    assert EmbeddingOptions.load(
        {prefix + "BatchSize": "10", prefix + "MaxTextCharacters": "No limit"}
    ) == EmbeddingOptions(10, None)


@pytest.mark.parametrize("name", ["BatchSize", "MaxTextCharacters"])
@pytest.mark.parametrize("value", ["0", "-1", "many", ""])
def test_a_setting_out_of_range_stops_the_server_with_its_name(name: str, value: str) -> None:
    setting = f"Drover__Models__Embeddings__{name}"
    with pytest.raises(ValueError, match=f"^{setting} must be a whole number of 1 or more"):
        EmbeddingOptions.load({setting: value})
