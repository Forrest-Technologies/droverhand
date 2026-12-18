"""MCP server connection, discovery, catalog, and invocation APIs."""

from drover.mcp.client import ListedTool, McpClient, McpEndpoint, McpError
from drover.mcp.oauth import (
    OAuthAttempt,
    OAuthMetadata,
    RegisteredClient,
    begin_oauth,
    discover_oauth,
    exchange_code,
    register_client,
)
from drover.mcp.routes import mcp_routes
from drover.mcp.service import ConnectionBody, McpConnections, McpRefresh

__all__ = [
    "ConnectionBody",
    "ListedTool",
    "McpClient",
    "McpConnections",
    "McpEndpoint",
    "McpError",
    "McpRefresh",
    "OAuthAttempt",
    "OAuthMetadata",
    "RegisteredClient",
    "begin_oauth",
    "discover_oauth",
    "exchange_code",
    "mcp_routes",
    "register_client",
]
