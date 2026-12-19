"""Every Python tool source through the one tool source suite (tool_source_suite.py), offline.

Ports McpToolSourceConformanceTests.cs: the MCP source is pointed at the stand-in tool server in
tool_server.py on the loopback address, as the .NET suite points it at SdkToolServer. The source
is used the way the product uses it: one client per use (GovernedMcp.invoke, McpConnections.refresh).
A new source joins by adding a rig. ToolSourceConformance.cs has no optional features, so every
source is asked every scenario.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest

pytest.register_assert_rewrite("tool_source_suite")

from tool_server import ServerGeneration, ToolServer, ToolServerSpec
from tool_source_suite import CHECKS, Listing, Rig, ToolSource, endpoint

from drover.mcp.client import McpClient, McpEndpoint, McpError, McpFailure


class McpSource:
    """The MCP source as the product uses it: a client opened for one use and closed after it."""

    async def list_tools(self, endpoint: McpEndpoint) -> Listing:
        async with McpClient(endpoint) as client:
            tools = await client.list_tools()
            return Listing(tools, client.protocol)

    async def call_tool(
        self, endpoint: McpEndpoint, name: str, arguments: dict[str, object]
    ) -> dict[str, object]:
        async with McpClient(endpoint) as client:
            return await client.call_tool(name, arguments)


@asynccontextmanager
async def mcp() -> AsyncIterator[ToolSource]:
    yield McpSource()


ADAPTERS: dict[str, Rig] = {"mcp": mcp}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_tool_source_suite(adapter: str, check: str) -> None:
    await CHECKS[check](ADAPTERS[adapter])


def test_every_source_is_asked_every_scenario() -> None:
    """ToolSourceConformance.cs has no claims: the parametrization asks each source all of it."""
    assert len(CHECKS) == 39
    assert all(callable(check) for check in CHECKS.values())


# The MCP source's own checks.


async def test_one_use_shakes_hands_and_then_sends_the_request() -> None:
    """What one use costs: the handshake, its notification and the request, on one session.
    .NET keeps the session between uses and sends only the request (see the suite docstring)."""
    async with ToolServer(ToolServerSpec(ServerGeneration.SESSION_BASED)) as server:
        await McpSource().call_tool(endpoint(server), "echo", {"text": "x"})

        assert server.handshakes == 1
        assert server.requests == 3


async def test_a_tool_server_at_a_private_address_is_blocked_when_the_policy_forbids_it() -> None:
    # Failures.Translate: the address policy's refusal is Blocked, not a server that is down.
    found = McpEndpoint(uuid4(), "http://localhost:9/")

    with pytest.raises(McpError) as raised:
        await McpSource().list_tools(found)

    assert raised.value.failure is McpFailure.BLOCKED
