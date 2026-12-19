"""Every Python tool source through the one tool source suite (tool_source_suite.py), offline.

Ports McpToolSourceConformanceTests.cs: the MCP source is pointed at the stand-in tool server in
tool_server.py on the loopback address, as the .NET suite points it at SdkToolServer. The source
is built as the product builds it (``McpToolSource``, one per event loop in the product) and closed
with the rig. A new source joins by adding a rig. ToolSourceConformance.cs has no optional
features, so every source is asked every scenario.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest

pytest.register_assert_rewrite("tool_source_suite")

from tool_server import ServerGeneration, ToolServer, ToolServerSpec
from tool_source_suite import CHECKS, Rig, ToolSource, endpoint

from drover.mcp.client import McpEndpoint, McpError, McpFailure
from drover.mcp.source import McpToolSource


@asynccontextmanager
async def mcp() -> AsyncIterator[ToolSource]:
    source = McpToolSource()
    try:
        yield source
    finally:
        await source.aclose()


ADAPTERS: dict[str, Rig] = {"mcp": mcp}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_tool_source_suite(adapter: str, check: str) -> None:
    await CHECKS[check](ADAPTERS[adapter])


def test_every_source_is_asked_every_scenario() -> None:
    """ToolSourceConformance.cs has no claims: the parametrization asks each source all of it,
    every case of its theories included."""
    assert len(CHECKS) == 62
    assert all(callable(check) for check in CHECKS.values())


# The MCP source's own checks.


async def test_a_kept_session_sends_only_the_request() -> None:
    """What a use costs: the first opens the session (the probe, the handshake and its
    notification) and sends the request; every later use sends the request alone."""
    async with (
        mcp() as source,
        ToolServer(ToolServerSpec(ServerGeneration.SESSION_BASED)) as server,
    ):
        found = endpoint(server)
        await source.call_tool(found, "echo", {"text": "x"})
        opened = server.requests
        await source.call_tool(found, "echo", {"text": "y"})

        assert server.handshakes == 1
        assert opened == 4
        assert server.requests == opened + 1


async def test_a_stateless_server_is_sent_the_request_alone_after_the_first_use() -> None:
    async with mcp() as source, ToolServer(ToolServerSpec(ServerGeneration.STATELESS)) as server:
        found = endpoint(server)
        await source.call_tool(found, "echo", {"text": "x"})
        opened = server.requests
        await source.call_tool(found, "echo", {"text": "y"})

        assert opened == 2, "the probe and the request"
        assert server.requests == opened + 1


async def test_a_tool_server_at_a_private_address_is_blocked_when_the_policy_forbids_it() -> None:
    # Failures.Translate: the address policy's refusal is Blocked, not a server that is down.
    found = McpEndpoint(uuid4(), "http://localhost:9/")

    async with mcp() as source:
        with pytest.raises(McpError) as raised:
            await source.list_tools(found)

    assert raised.value.failure is McpFailure.BLOCKED
