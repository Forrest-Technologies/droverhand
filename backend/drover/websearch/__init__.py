"""Search the web for a bot through the one search service the operator configured.

A bot reaches the service only through the ``web.search`` tool, after its grant and the tool
gate. What comes back is a third party's text and is treated as untrusted wherever it goes.
Ported from Drover.Domain/Web (IWebSearch, WebSearchRequest, WebSearchResult,
WebSearchException, WebSearchFailure).
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class WebSearchFailure(StrEnum):
    """Why a search could not be answered."""

    # The service is down, busy, slow, or could not be reached. Trying later may work.
    UNAVAILABLE = "Unavailable"
    # The service refused the request: its configuration does not allow it, or it asked for a key.
    REFUSED = "Refused"
    # The answer was not the shape the adapter reads.
    MALFORMED = "Malformed"
    # The answer was larger than the request allows.
    TOO_LARGE = "TooLarge"
    # This server's outbound policy refused the service's address before any request left.
    BLOCKED = "Blocked"


class WebSearchError(Exception):
    """A search failed. The message is the adapter's own plain words for the person and the model.

    It never holds the service's answer, a key, or the query.
    """

    def __init__(self, failure: WebSearchFailure, message: str) -> None:
        super().__init__(message)
        self.failure = failure


@dataclass(frozen=True, slots=True)
class WebSearchRequest:
    """One search. An answer past ``max_response_bytes`` is refused as too large, not cut."""

    query: str
    max_results: int
    max_response_bytes: int


@dataclass(frozen=True, slots=True)
class WebSearchResult:
    """The page's title, its absolute http or https address, and the service's excerpt. All untrusted."""

    title: str
    url: str
    snippet: str


class WebSearch(Protocol):
    """Runs one search and returns at most ``max_results`` results, best first.

    A service that cannot answer raises ``WebSearchError``; an empty list is a search that found
    nothing. Cancellation propagates; it is never reported as a failure.
    """

    @property
    def kind(self) -> str: ...

    async def search(self, request: WebSearchRequest) -> list[WebSearchResult]: ...


__all__ = [
    "WebSearch",
    "WebSearchError",
    "WebSearchFailure",
    "WebSearchRequest",
    "WebSearchResult",
]
