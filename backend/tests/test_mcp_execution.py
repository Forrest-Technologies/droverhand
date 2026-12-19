from __future__ import annotations

import time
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
from drover.mcp.execution import MAX_TOOL_RESULT_CHARACTERS, model_result, tool_result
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
            "content": [
                {"type": "text", "text": "token-secret must not escape"},
                {"type": "image", "data": "token-secret", "mimeType": "image/png"},
            ],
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

    # McpToolSource.ToJson: the text blocks joined, a block of another kind named, never sent.
    assert result.result == "[redacted] must not escape\n[image content is not shown]"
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


def test_a_result_is_its_structured_content_when_the_server_sent_some() -> None:
    """McpToolSource.ToJson: structured content wins, also for a result that is an error."""
    structured = {"recorded": True, "items": [1, "two", None]}
    assert (
        tool_result(
            {"content": [{"type": "text", "text": "ignored"}], "structuredContent": structured}
        )
        == structured
    )
    assert tool_result({"isError": True, "content": [], "structuredContent": {"error": "no"}}) == {
        "error": "no"
    }
    assert tool_result({"structuredContent": None, "content": []}) == ""
    assert tool_result({}) == ""
    assert (
        tool_result(
            {
                "content": [
                    {"type": "text", "text": "one"},
                    {"type": "resource_link", "uri": "file:///x"},
                    {"type": "audio", "data": "", "mimeType": "audio/wav"},
                    {"type": "text", "text": "two"},
                ]
            }
        )
        == "one\n[resource_link content is not shown]\n[audio content is not shown]\ntwo"
    )


def test_a_result_too_long_for_a_model_is_cut_and_says_so() -> None:
    """RunGovernor.Cut: the text, or the JSON text of anything else, cut in UTF-16 units."""
    limit = MAX_TOOL_RESULT_CHARACTERS
    assert model_result("x" * limit) == "x" * limit
    assert model_result({"a": 1}) == {"a": 1}
    cut = model_result("x" * (limit + 5))
    assert cut == (
        "x" * limit
        + f"\n[The result was {limit + 5} characters long. Only the first {limit} are shown.]"
    )
    # Every character outside ASCII is two UTF-16 units here, so half of them fit.
    wide = model_result("\U0001f600" * limit)
    assert isinstance(wide, str)
    assert wide.startswith("\U0001f600" * (limit // 2) + "\n[The result was ")
    assert f"was {2 * limit} characters long" in wide
    # A structured result is measured as the JSON text .NET writes: compact, non-ASCII escaped.
    big = {"text": "é" * (limit // 6)}
    measured = model_result(big)
    assert isinstance(measured, str)
    assert measured.startswith('{"text":"\\u00E9')
    assert measured.endswith(f"Only the first {limit} are shown.]")


async def test_the_renewal_gates_of_credentials_nothing_uses_are_let_go_of() -> None:
    """The per-credential gate map stays bounded: a gate nothing holds, that renewed nothing a
    moment ago and whose credential keeps no link, is let go of when the map is full."""
    from drover.mcp import source as kept

    tools = kept.McpToolSource()
    endpoints = [
        McpEndpoint(uuid4(), "https://tools.example.test/mcp", {}, credential_key=uuid4())
        for _ in range(kept._GATE_SWEEP)
    ]
    for endpoint in endpoints:
        tools._gate(endpoint)
    busy, fresh = tools._gate(endpoints[0]), tools._gate(endpoints[1])
    busy.users = 1
    fresh.renewed_at = time.monotonic()
    locked = tools._gate(endpoints[2])
    await locked.lock.acquire()

    tools._gate(McpEndpoint(uuid4(), "https://tools.example.test/mcp", {}))

    assert len(tools._gates) == 4
    assert {busy, fresh, locked} <= set(tools._gates.values())
    locked.lock.release()
