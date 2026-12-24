"""What every adapter that turns texts into vectors must do.

An adapter joins by giving a rig that serves one recorded answer for each scenario and records what
reached it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from enum import StrEnum

import pytest
from conformance_http import Sent

from drover.providers import ProviderConfig
from drover.providers.embeddings import Embed, EmbeddingRequest, EmbeddingResult
from drover.providers.failures import ProviderFailure, Retries

INPUTS = ("The tent is in the attic.", "Lunch is at one.", "The van needs new tyres.")
ROOM = 64 * 1024


class Scenario(StrEnum):
    """The answer each scenario is served."""

    EMBEDDINGS = "embeddings"
    SHUFFLED = "embeddings_shuffled"
    TOO_LARGE = "embeddings_too_large"
    WITHOUT_USAGE = "without_usage"
    ONE_MISSING = "one_missing"
    MIXED_LENGTHS = "mixed_lengths"
    RATE_LIMITED = "rate_limited"
    INVALID_KEY = "invalid_key"


@dataclass(frozen=True, slots=True)
class EmbedderUnderTest:
    embed: Embed
    config: ProviderConfig
    sent: Callable[[], Sequence[Sent]]
    requested_dimensions: Callable[[Sent], object]

    async def ask(
        self,
        inputs: tuple[str, ...] = INPUTS,
        *,
        dimensions: int | None = None,
        room: int = ROOM,
    ) -> EmbeddingResult:
        async def at_once(_: float) -> None:
            return None

        return await self.embed(
            self.config, EmbeddingRequest(inputs, room, dimensions), Retries(sleep=at_once)
        )

    async def refused(self, **options: object) -> ProviderFailure:
        with pytest.raises(ProviderFailure) as raised:
            await self.ask(**options)  # type: ignore[arg-type]
        said = str(raised.value)
        assert self.config.api_key and self.config.api_key not in said
        assert not any(text in said for text in INPUTS)
        return raised.value


type Rig = Callable[[Scenario], AbstractAsyncContextManager[EmbedderUnderTest]]


async def returns_one_vector_for_each_input_in_input_order(rig: Rig) -> None:
    async with rig(Scenario.EMBEDDINGS) as subject:
        in_order = await subject.ask()
    async with rig(Scenario.SHUFFLED) as subject:
        shuffled = await subject.ask()

    assert len(in_order.vectors) == len(INPUTS)
    assert len(set(in_order.vectors)) == len(INPUTS)
    assert shuffled.vectors == in_order.vectors


async def every_vector_has_the_reported_length(rig: Rig) -> None:
    async with rig(Scenario.EMBEDDINGS) as subject:
        result = await subject.ask()
    assert result.dimensions > 0
    assert {len(vector) for vector in result.vectors} == {result.dimensions}

    async with rig(Scenario.MIXED_LENGTHS) as subject:
        assert (await subject.refused()).kind == "rejected"


async def sends_and_honors_requested_dimensions(rig: Rig) -> None:
    async with rig(Scenario.EMBEDDINGS) as subject:
        plain = await subject.ask()
        assert subject.requested_dimensions(subject.sent()[-1]) is None

        asked = await subject.ask(dimensions=plain.dimensions)
        assert subject.requested_dimensions(subject.sent()[-1]) == plain.dimensions
        assert asked.dimensions == plain.dimensions

        # An answer of another length is not what was asked for.
        assert (await subject.refused(dimensions=plain.dimensions + 1)).kind == "rejected"


async def refuses_an_empty_list_before_any_request(rig: Rig) -> None:
    async with rig(Scenario.EMBEDDINGS) as subject:
        assert (await subject.refused(inputs=())).kind == "rejected"
        assert not subject.sent()


async def reports_the_tokens_used_when_the_provider_says_so(rig: Rig) -> None:
    async with rig(Scenario.EMBEDDINGS) as subject:
        tokens = (await subject.ask()).input_tokens
        assert tokens is not None and tokens > 0
    async with rig(Scenario.WITHOUT_USAGE) as subject:
        assert (await subject.ask()).input_tokens is None


async def rejects_an_answer_past_the_byte_limit(rig: Rig) -> None:
    async with rig(Scenario.TOO_LARGE) as subject:
        failure = await subject.refused(room=512)
    assert failure.kind == "rejected"
    assert "larger than this server accepts" in str(failure)


async def rejects_a_vector_count_that_differs_from_the_input_count(rig: Rig) -> None:
    async with rig(Scenario.ONE_MISSING) as subject:
        failure = await subject.refused()
    assert failure.kind == "rejected"
    assert str(failure) == "The provider answered in a form DroverHand does not understand."


async def reports_a_rate_limit_as_retry_later(rig: Rig) -> None:
    async with rig(Scenario.RATE_LIMITED) as subject:
        assert (await subject.refused()).kind == "retry_later"


async def reports_an_invalid_key(rig: Rig) -> None:
    async with rig(Scenario.INVALID_KEY) as subject:
        assert (await subject.refused()).kind == "invalid_key"


CHECKS: dict[str, Callable[[Rig], Awaitable[None]]] = {
    check.__name__: check
    for check in (
        returns_one_vector_for_each_input_in_input_order,
        every_vector_has_the_reported_length,
        sends_and_honors_requested_dimensions,
        refuses_an_empty_list_before_any_request,
        reports_the_tokens_used_when_the_provider_says_so,
        rejects_an_answer_past_the_byte_limit,
        rejects_a_vector_count_that_differs_from_the_input_count,
        reports_a_rate_limit_as_retry_later,
        reports_an_invalid_key,
    )
}
