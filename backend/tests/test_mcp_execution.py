from __future__ import annotations

from typing import Self
from uuid import uuid4

import pytest

from drover.mcp import (
    GovernedMcp,
    McpAuthorizationError,
    McpCallStamp,
    McpEndpoint,
    PreparedMcpInvocation,
)
from drover.policy import DEFAULT
from drover.vault import Vault


class _ScriptedClient:
    endpoint: McpEndpoint | None = None

    def __init__(self, endpoint: McpEndpoint) -> None:
        type(self).endpoint = endpoint

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def call_tool(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
        assert name == "documents.read"
        assert arguments == {"document": "one"}
        return {
            "isError": False,
            "content": [{"text": "token-secret must not escape"}],
            "token-secret": "nested token-secret",
        }


async def test_invocation_scrubs_credentials_and_hides_prepared_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("drover.mcp.execution.McpClient", _ScriptedClient)
    prepared = PreparedMcpInvocation(
        uuid4(),
        "documents.read",
        McpEndpoint(
            uuid4(),
            "https://tools.example.test/mcp",
            {"authorization": "Bearer token-secret"},
        ),
        {"document": "one"},
        ("token-secret",),
        True,
    )
    assert "token-secret" not in repr(prepared)

    result = await GovernedMcp(Vault([b"e" * 32]), DEFAULT).invoke(prepared)

    assert result.result == {
        "isError": False,
        "content": [{"text": "[redacted] must not escape"}],
        "[redacted]": "nested [redacted]",
    }
    assert result.is_error is False
    assert result.taints_run is True


def test_call_stamp_hides_arguments_and_rejects_oversize_json() -> None:
    stamp = McpCallStamp(
        uuid4(),
        uuid4(),
        "documents.read",
        "hash",
        {"password": "do-not-show"},
    )
    assert "do-not-show" not in repr(stamp)
    from drover.mcp.execution import _encode_arguments

    with pytest.raises(McpAuthorizationError):
        _encode_arguments({"value": "x" * (64 * 1024)})


def test_scripted_client_is_typed() -> None:
    assert _ScriptedClient.endpoint is None or isinstance(_ScriptedClient.endpoint, McpEndpoint)
