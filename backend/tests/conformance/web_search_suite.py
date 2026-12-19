"""What every web search adapter must do: a port of
tests/Drover.Adapters.Conformance/Web/WebSearchConformance.cs.

An adapter's rig builds its search aimed at a service that answers as a scenario says. The suite
holds the promises the web.search tool rests on: results are titles, web addresses and excerpts,
best first and never more than asked; an answer larger than allowed is refused, not read; every
failure is a ``WebSearchError`` whose message never repeats the query or the service's answer.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import unquote_plus, urlsplit

import pytest

from drover.websearch import WebSearch, WebSearchError, WebSearchFailure, WebSearchRequest

QUERY = "barn report 7f3a"
GENEROUS = 1024 * 1024


class SearchServiceAnswer(StrEnum):
    """How the search service answers. The adapter's rig turns each into its service's answer."""

    RESULTS = "results"
    """Three results, best first: two web pages and one entry without a web address."""
    NO_RESULTS = "no_results"
    REFUSED = "refused"
    """As a service whose JSON output is turned off or that asks for a key refuses."""
    BUSY = "busy"
    """The service is busy and asks to be tried later."""
    UNAVAILABLE = "unavailable"
    MALFORMED = "malformed"
    """The answer is not the service's JSON."""
    UNREACHABLE = "unreachable"
    BLOCKED = "blocked"
    """This server's outbound policy refuses the service's address before any request leaves."""


@dataclass(frozen=True)
class SearchRig:
    """A search aimed at a service that answers as asked, and the addresses it sent requests to."""

    search: WebSearch
    sent: Callable[[], list[str]]


type Rig = Callable[[SearchServiceAnswer], AbstractAsyncContextManager[SearchRig]]


# region Results


async def the_search_has_a_kind(rig: Rig) -> None:
    async with rig(SearchServiceAnswer.RESULTS) as subject:
        assert subject.search.kind.strip()


async def results_are_titles_web_addresses_and_excerpts_best_first(rig: Rig) -> None:
    async with rig(SearchServiceAnswer.RESULTS) as subject:
        results = await subject.search.search(WebSearchRequest(QUERY, 10, GENEROUS))

    assert len(results) == 2, "an entry without an http or https address is left out"
    for result in results:
        address = urlsplit(result.url)
        assert result.title and address.scheme in ("http", "https") and address.netloc
    assert results[0].snippet.strip()


async def no_more_results_are_returned_than_were_asked_for(rig: Rig) -> None:
    async with rig(SearchServiceAnswer.RESULTS) as subject:
        everything = await subject.search.search(WebSearchRequest(QUERY, 10, GENEROUS))
        one = await subject.search.search(WebSearchRequest(QUERY, 1, GENEROUS))

    assert one == [everything[0]], "the best result comes first"


async def the_query_reaches_the_service(rig: Rig) -> None:
    async with rig(SearchServiceAnswer.RESULTS) as subject:
        await subject.search.search(WebSearchRequest(QUERY, 5, GENEROUS))
        sent = subject.sent()

    assert len(sent) == 1
    assert QUERY in unquote_plus(urlsplit(sent[0]).query)


async def a_search_that_finds_nothing_is_an_empty_list(rig: Rig) -> None:
    async with rig(SearchServiceAnswer.NO_RESULTS) as subject:
        assert await subject.search.search(WebSearchRequest(QUERY, 5, GENEROUS)) == []


# endregion
# region Failures

FAILURES = (
    (SearchServiceAnswer.REFUSED, WebSearchFailure.REFUSED),
    (SearchServiceAnswer.BUSY, WebSearchFailure.UNAVAILABLE),
    (SearchServiceAnswer.UNAVAILABLE, WebSearchFailure.UNAVAILABLE),
    (SearchServiceAnswer.UNREACHABLE, WebSearchFailure.UNAVAILABLE),
    (SearchServiceAnswer.MALFORMED, WebSearchFailure.MALFORMED),
    (SearchServiceAnswer.BLOCKED, WebSearchFailure.BLOCKED),
)


def a_failure_is_a_search_error_that_never_repeats_the_query(
    answer: SearchServiceAnswer, failure: WebSearchFailure
) -> Callable[[Rig], Awaitable[None]]:
    async def check(rig: Rig) -> None:
        async with rig(answer) as subject:
            with pytest.raises(WebSearchError) as thrown:
                await subject.search.search(WebSearchRequest(QUERY, 5, GENEROUS))

        assert thrown.value.failure is failure
        assert str(thrown.value).strip()
        assert QUERY not in str(thrown.value)

    return check


async def an_answer_larger_than_allowed_is_refused_not_read(rig: Rig) -> None:
    async with rig(SearchServiceAnswer.RESULTS) as subject:
        with pytest.raises(WebSearchError) as thrown:
            await subject.search.search(WebSearchRequest(QUERY, 5, 64))

    assert thrown.value.failure is WebSearchFailure.TOO_LARGE


async def cancellation_throws_and_is_never_reported_as_a_failure(rig: Rig) -> None:
    async with rig(SearchServiceAnswer.RESULTS) as subject:
        # Cancelled before it runs, as .NET passes a token that is already cancelled.
        search = asyncio.create_task(subject.search.search(WebSearchRequest(QUERY, 5, GENEROUS)))
        search.cancel()

        with pytest.raises(asyncio.CancelledError):
            await search


# endregion

CHECKS: dict[str, Callable[[Rig], Awaitable[None]]] = {
    "the_search_has_a_kind": the_search_has_a_kind,
    "results_are_titles_web_addresses_and_excerpts_best_first": (
        results_are_titles_web_addresses_and_excerpts_best_first
    ),
    "no_more_results_are_returned_than_were_asked_for": (
        no_more_results_are_returned_than_were_asked_for
    ),
    "the_query_reaches_the_service": the_query_reaches_the_service,
    "a_search_that_finds_nothing_is_an_empty_list": a_search_that_finds_nothing_is_an_empty_list,
    **{
        f"a_failure_is_a_search_error_that_never_repeats_the_query[{answer}]": (
            a_failure_is_a_search_error_that_never_repeats_the_query(answer, failure)
        )
        for answer, failure in FAILURES
    },
    "an_answer_larger_than_allowed_is_refused_not_read": (
        an_answer_larger_than_allowed_is_refused_not_read
    ),
    "cancellation_throws_and_is_never_reported_as_a_failure": (
        cancellation_throws_and_is_never_reported_as_a_failure
    ),
}
"""Every check, by the .NET test's name."""
