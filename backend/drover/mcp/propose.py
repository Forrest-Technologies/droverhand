"""A bot proposes a tool server. Nothing is contacted until a person presses Connect."""

from __future__ import annotations

from urllib.parse import urlsplit
from uuid import UUID

from drover.agents.governance import ToolOutcome
from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.mcp.service import ConnectionBody, McpConnections
from drover.policy import Policy
from drover.providers.transport import OutboundBlockedError, outbound_host, private_literal
from drover.vault import Vault
from drover.worker.ledger import Claim

PROPOSE = "tools.propose_connection"
_OFF = "This server does not allow adding tool servers."
_MEMBER = "Only an owner or admin can add a tool server. Ask one of them to add it in Tools."
_QUERY = "Give the address without its query. A key is added in Tools."
_ADDRESS = "Give the tool server an https address."
_LOCAL = "A local address can be connected only where this space allows private addresses."
_CONNECTED = "Connected. A person decides which of its tools you may use."
_SIGN_IN = "Connected. Sign in to list its tools."


async def refusal(
    work: TenantWork,
    policy: Policy,
    space: UUID,
    user: UUID,
    arguments: dict[str, object],
) -> str | None:
    """Why no person is asked about this proposal, or None to ask. Contacts nothing."""
    if not policy.enabled("AllowToolConnections"):
        return _OFF
    role = await work.connection.fetchval(
        "SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2", space, user
    )
    if role not in {"owner", "admin"}:
        return _MEMBER
    parsed = _address(arguments.get("url"), policy)
    if not parsed.startswith(("http://", "https://")):
        return parsed
    name = arguments.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 60:
        return "Give the tool server a name of up to 60 characters."
    existing = await work.connection.fetchval(
        "SELECT name FROM tool_connections WHERE url=$1 AND status<>'disabled'", parsed
    )
    if existing:
        return f"{existing} is already connected."
    return None


async def connect(
    pool: DatabasePool,
    vault: Vault | None,
    policy: Policy,
    claim: Claim,
    arguments: dict[str, object],
) -> ToolOutcome:
    """Create the connection from the stored address after a person approved the call."""
    if vault is None:
        return ToolOutcome({"error": "Tool connections are not available on this server."}, True)
    async with TenantScope(pool.raw_pool, TenantContext(claim.space, claim.user)).begin() as work:
        problem = await refusal(work, policy, claim.space, claim.user, arguments)
        await work.commit()
    if problem:
        return ToolOutcome({"error": problem}, True)
    url = arguments.get("url")
    name = arguments.get("name")
    if not isinstance(url, str) or not isinstance(name, str):
        return ToolOutcome({"error": _ADDRESS}, True)
    try:
        created = await McpConnections(pool, vault, policy).create(
            claim.space,
            claim.user,
            ConnectionBody(name=name.strip(), url=url.strip(), authKind="none", trust="untrusted"),
        )
    except ValueError as failure:
        return ToolOutcome({"error": str(failure)}, True)
    connection_id = created.connection.get("id")
    sign_in = created.connection.get("signIn")
    if sign_in in {"needs_sign_in", "needs_reconnect"}:
        return ToolOutcome(
            {
                "message": _SIGN_IN,
                "connectionId": str(connection_id),
                "signIn": sign_in if isinstance(sign_in, str) else "needs_sign_in",
            }
        )
    if created.problem:
        return ToolOutcome({"error": created.problem, "connectionId": str(connection_id)}, True)
    return ToolOutcome({"message": _CONNECTED, "connectionId": str(connection_id)})


def _address(value: object, policy: Policy) -> str:
    if not isinstance(value, str) or not value.strip():
        return _ADDRESS
    url = value.strip()
    parsed = urlsplit(url)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return _QUERY
    if not parsed.hostname or parsed.scheme not in {"http", "https"}:
        return _ADDRESS
    private = policy.enabled("AllowPrivateAddresses")
    local = (
        private_literal(url)
        or parsed.hostname in {"localhost"}
        or parsed.hostname.endswith(".local")
    )
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local and private):
        return _ADDRESS
    if local and not private:
        return _LOCAL
    try:
        outbound_host(url, allow_private_network=private)
    except (ValueError, OutboundBlockedError):
        return _LOCAL if local else _ADDRESS
    return url
