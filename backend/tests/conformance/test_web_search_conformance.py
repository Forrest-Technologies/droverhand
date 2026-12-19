"""Every Python web search adapter through the one web search suite (web_search_suite.py), offline.

Ports SearXngConformanceTests.cs: the SearXNG adapter is served the recorded answers of its JSON
search API in tests/Drover.Adapters.Tests/Fixtures/searxng. A new adapter joins by adding a rig.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import pytest

pytest.register_assert_rewrite("web_search_suite")

from conformance_http import RecordedServer, load
from web_search_suite import CHECKS, Rig, SearchRig, SearchServiceAnswer

from drover.websearch.searxng import SearXngSearch


@asynccontextmanager
async def searxng(answer: SearchServiceAnswer) -> AsyncIterator[SearchRig]:
    if answer is SearchServiceAnswer.UNREACHABLE:
        # Nothing listens on port 1 of the loopback address.
        yield SearchRig(SearXngSearch("http://127.0.0.1:1/"), list)
        return
    if answer is SearchServiceAnswer.BLOCKED:
        # The checked connector refuses a private address before any request leaves, as the
        # operator's address would be refused where the policy forbids it.
        yield SearchRig(SearXngSearch("http://127.0.0.1:9/", allow_private_network=False), list)
        return
    server = RecordedServer(load("searxng", answer.value))
    root = await server.start()
    try:
        yield SearchRig(
            SearXngSearch(root),
            lambda: [f"{root.rstrip('/')}{sent.path}?{sent.query}" for sent in server.sent],
        )
    finally:
        await server.close()


ADAPTERS: dict[str, Rig] = {"searxng": searxng}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_web_search_suite(adapter: str, check: str) -> None:
    run: Callable[[Rig], Awaitable[None]] = CHECKS[check]
    await run(ADAPTERS[adapter])
