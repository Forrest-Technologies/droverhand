"""Every adapter that turns texts into vectors through the one suite (embedder_suite.py), offline."""

import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

pytest.register_assert_rewrite("embedder_suite")

from conformance_http import Exchange, RecordedServer, Sent, exchange, load
from embedder_suite import CHECKS, INPUTS, EmbedderUnderTest, Rig, Scenario

from drover.providers import ProviderConfig
from drover.providers.embeddings import EMBEDDERS
from drover.providers.failures import ProviderFailure


def _answering(*items: object, **rest: object) -> list[Exchange]:
    body = {"data": list(items), **rest}
    return [exchange({"method": "POST", "path": "/embeddings", "body": body})]


def _item(index: int, *numbers: object) -> dict[str, object]:
    return {"index": index, "embedding": list(numbers)}


_INLINE = {
    Scenario.WITHOUT_USAGE: _answering(_item(0, 1.0), _item(1, 2.0), _item(2, 3.0)),
    Scenario.ONE_MISSING: _answering(_item(0, 1.0), _item(1, 2.0)),
    Scenario.MIXED_LENGTHS: _answering(_item(0, 1.0), _item(1, 2.0, 2.5), _item(2, 3.0)),
}


def _dimensions(sent: Sent) -> object:
    return json.loads(sent.body).get("dimensions")


@asynccontextmanager
async def _serving(exchanges: list[Exchange]) -> AsyncIterator[EmbedderUnderTest]:
    """The operator's own endpoint, on a private address the operator allowed."""
    server = RecordedServer(exchanges)
    root = (await server.start()).rstrip("/")
    key = f"embedding-test-{secrets.token_hex(16)}"
    try:
        yield EmbedderUnderTest(
            EMBEDDERS["openai_compatible"],
            ProviderConfig("openai_compatible", "local-embedder", root + "/v1", key, True),
            lambda: server.sent,
            _dimensions,
        )
    finally:
        await server.close()


@asynccontextmanager
async def compatible(scenario: Scenario) -> AsyncIterator[EmbedderUnderTest]:
    exchanges = _INLINE.get(scenario) or load("openai-compatible", scenario.value)
    async with _serving(exchanges) as subject:
        yield subject


ADAPTERS: dict[str, Rig] = {"openai_compatible": compatible}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_embedder_suite(adapter: str, check: str) -> None:
    await CHECKS[check](ADAPTERS[adapter])


def test_every_adapter_has_a_rig() -> None:
    assert set(ADAPTERS) == set(EMBEDDERS)


async def test_the_compatible_wire() -> None:
    async with compatible(Scenario.EMBEDDINGS) as subject:
        result = await subject.ask(dimensions=4)
        (sent,) = subject.sent()

    assert (sent.method, sent.path) == ("POST", "/v1/embeddings")
    assert sent.headers["Authorization"] == f"Bearer {subject.config.api_key}"
    assert json.loads(sent.body) == {
        "model": "local-embedder",
        "input": list(INPUTS),
        "encoding_format": "float",
        "dimensions": 4,
    }
    assert result.vectors[0] == (0.25, -0.5, 0.125, 1.0)
    assert result.input_tokens == 21


@pytest.mark.parametrize(
    "items",
    [
        (_item(0, 1.0), _item(0, 2.0), _item(2, 3.0)),
        (_item(0, 1.0), _item(1, 2.0), _item(3, 3.0)),
        (_item(0, 1.0), _item(1, 2.0), _item(2, "3.0")),
        (_item(0, 1.0), _item(1, 2.0), _item(2, 1e999)),
        (_item(0), _item(1), _item(2)),
        ("one", "two", "three"),
    ],
    ids=["index twice", "index out of range", "text", "infinite", "empty", "not objects"],
)
async def test_refuses_an_answer_that_is_not_vectors(items: tuple[object, ...]) -> None:
    async with _serving(_answering(*items)) as subject:
        failure = await subject.refused()
    assert failure.kind == "rejected"


async def test_an_answer_without_indexes_keeps_its_own_order() -> None:
    items = [{"embedding": [float(n)]} for n in range(3)]
    async with _serving(_answering(*items)) as subject:
        assert (await subject.ask()).vectors == ((0.0,), (1.0,), (2.0,))


async def test_an_address_the_deployment_blocks_is_never_called() -> None:
    async with compatible(Scenario.EMBEDDINGS) as subject:
        blocked = ProviderConfig(
            "openai_compatible", "local-embedder", subject.config.base_url, None, False
        )
        with pytest.raises(ProviderFailure) as raised:
            await EmbedderUnderTest(subject.embed, blocked, subject.sent, _dimensions).ask()
        assert raised.value.kind == "rejected"
        assert not subject.sent()
