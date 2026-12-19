"""Search through the operator's own SearXNG instance.

Ported from Drover.Adapters.SearXng/SearXngSearch.cs and Drover.Server/Web/WebServiceExtensions.cs.
``GET /search?q=...&format=json`` is read as its JSON answer's ``results``, each a title, an
address and an excerpt. Results without an http or https address are left out. Safe search is
asked for at its moderate level. The answer is read up to the request's byte limit and refused
past it. The instance needs no account and no key, so nothing secret is sent.

The address is the operator's own configuration, which no space, person or bot can change, so it
may be private (a search service beside the server is the usual setup) even where the deployment
forbids private addresses. Every connection still goes through ``guarded_connector``, and the
client follows no redirect and keeps no cookie, so that permission never follows a redirect to
another origin. No retry: a search the model asked for is answered once or refused, inside the
time the policy allows.
"""

import json
import logging
import os
from collections.abc import Mapping
from typing import Final
from urllib.parse import quote, urlsplit

import aiohttp
from yarl import URL

from drover.providers.transport import OutboundBlockedError, guarded_connector, outbound_host
from drover.websearch import (
    WebSearchError,
    WebSearchFailure,
    WebSearchRequest,
    WebSearchResult,
)

ADDRESS_SETTING: Final = "Drover__WebSearch__SearXng__BaseUrl"
_CHUNK = 16 * 1024
_log = logging.getLogger(__name__)


class SearchSettingError(ValueError):
    """The search address cannot be used. The message names the setting, never its value."""


class SearXngSearch:
    """The SearXNG adapter. One aiohttp session per search: see ``search`` for why."""

    def __init__(self, base_url: str, *, allow_private_network: bool = True) -> None:
        address = URL(base_url.strip())
        if address.scheme not in ("http", "https") or not address.host:
            raise SearchSettingError(_bad_setting())
        try:
            outbound_host(str(address), allow_private_network=True)
        except ValueError as error:
            raise SearchSettingError(_bad_setting()) from error
        self._root = str(address).rstrip("/")
        # True for the operator's address. Tests narrow it to prove a refused address maps to Blocked.
        self._allow_private_network = allow_private_network

    @property
    def kind(self) -> str:
        return "searxng"

    def address(self, query: str) -> URL:
        # Uri.EscapeDataString leaves only RFC 3986 unreserved characters unescaped.
        escaped = quote(query, safe="-_.~")
        return URL(
            f"{self._root}/search?q={escaped}&format=json&safesearch=1&pageno=1", encoded=True
        )

    async def search(self, request: WebSearchRequest) -> list[WebSearchResult]:
        # A session per search costs a connector and no extra round trip to a fresh instance
        # (measured in tests/test_web_search.py). It keeps the adapter free of a lifetime to
        # close, as web.fetch is; a pooled session is the change to make if searches get hot.
        try:
            async with (
                aiohttp.ClientSession(
                    connector=guarded_connector(self._allow_private_network),
                    cookie_jar=aiohttp.DummyCookieJar(),
                    trust_env=False,
                ) as session,
                session.get(
                    self.address(request.query),
                    headers={"Accept": "application/json"},
                    allow_redirects=False,
                ) as response,
            ):
                _ensure_answered(response.status)
                raw = await _read(response, request.max_response_bytes)
        except aiohttp.ClientError as failure:
            if _blocked(failure):
                raise WebSearchError(
                    WebSearchFailure.BLOCKED,
                    "This server does not allow requests to private addresses.",
                ) from None
            _log.warning("The search service could not be reached: %s", type(failure).__name__)
            raise WebSearchError(
                WebSearchFailure.UNAVAILABLE, "The search service could not be reached."
            ) from None
        except OutboundBlockedError:
            raise WebSearchError(
                WebSearchFailure.BLOCKED,
                "This server does not allow requests to private addresses.",
            ) from None
        except OSError as failure:
            _log.warning("The search service could not be reached: %s", type(failure).__name__)
            raise WebSearchError(
                WebSearchFailure.UNAVAILABLE, "The search service could not be reached."
            ) from None
        try:
            answer = json.loads(raw)
            return read_results(answer, request.max_results)
        except (ValueError, TypeError, RecursionError):
            raise WebSearchError(
                WebSearchFailure.MALFORMED, "The search service's answer could not be read."
            ) from None


def load(env: Mapping[str, str] | None = None) -> SearXngSearch | None:
    """The configured search service, or None: a server without one has no web.search."""
    text = (os.environ if env is None else env).get(ADDRESS_SETTING, "")
    if not text.strip():
        return None
    return SearXngSearch(text)


def read_results(answer: object, limit: int) -> list[WebSearchResult]:
    if not isinstance(answer, dict) or not isinstance(answer.get("results"), list):
        raise TypeError("The answer has no results list.")
    found: list[WebSearchResult] = []
    for result in answer["results"]:
        if len(found) >= limit:
            break
        read = _read_result(result)
        if read is not None:
            found.append(read)
    return found


def _read_result(result: object) -> WebSearchResult | None:
    if not isinstance(result, dict):
        return None
    address = _text(result, "url")
    if not address:
        return None
    try:
        url = URL(address)
    except (ValueError, TypeError):
        return None
    host = url.host
    if url.scheme not in ("http", "https") or not host or not url.is_absolute():
        return None
    if url.raw_path in ("", "/"):
        # Uri.AbsoluteUri always has a path; yarl leaves a lone root out when printing.
        url = url.with_path("/", encoded=True)
    absolute = _absolute(address, url)
    shown = URL(absolute, encoded=True).raw_host or host
    return WebSearchResult(
        _text(result, "title") or shown, absolute, _text(result, "content") or ""
    )


def _absolute(address: str, url: URL) -> str:
    """Uri.AbsoluteUri: the path and query escaped, the host as written, so a name given in
    Unicode stays in Unicode and one given in its ASCII form stays in that form."""
    text = str(url)
    written = urlsplit(address).hostname or ""
    if written.isascii() or not url.raw_host or not url.host:
        return text
    scheme = f"{url.scheme}://"
    return scheme + text[len(scheme) :].replace(url.raw_host, url.host, 1)


def _text(element: dict[object, object], name: str) -> str | None:
    value = element.get(name)
    return value.strip() if isinstance(value, str) else None


def _ensure_answered(status: int) -> None:
    if status == 200:
        return
    if status in (401, 403):
        # SearXNG answers 403 when its JSON output is not turned on in its settings.
        raise WebSearchError(
            WebSearchFailure.REFUSED,
            "The search service refused the request. Its JSON output may be turned off in its "
            "settings (search.formats).",
        )
    if status == 429:
        raise WebSearchError(
            WebSearchFailure.UNAVAILABLE, "The search service is busy. Try again in a minute."
        )
    raise WebSearchError(
        WebSearchFailure.UNAVAILABLE, f"The search service answered with status {status}."
    )


async def _read(response: aiohttp.ClientResponse, limit: int) -> bytes:
    if response.content_length is not None and response.content_length > limit:
        raise _too_large(limit)
    buffer = bytearray()
    async for chunk in response.content.iter_chunked(_CHUNK):
        if len(buffer) + len(chunk) > limit:
            raise _too_large(limit)
        buffer.extend(chunk)
    return bytes(buffer)


def _too_large(limit: int) -> WebSearchError:
    return WebSearchError(
        WebSearchFailure.TOO_LARGE,
        f"The search service's answer was larger than this server reads ({limit} bytes).",
    )


def _blocked(failure: BaseException) -> bool:
    seen: BaseException | None = failure
    for _ in range(8):
        if seen is None:
            return False
        if isinstance(seen, OutboundBlockedError):
            return True
        os_error = getattr(seen, "os_error", None)
        if isinstance(os_error, OutboundBlockedError):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def _bad_setting() -> str:
    return (
        f"{ADDRESS_SETTING} must be the http or https address of a SearXNG instance. Correct it, "
        "or remove it to run without web search."
    )
