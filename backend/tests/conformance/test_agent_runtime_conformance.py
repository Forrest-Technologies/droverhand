"""The Microsoft Agent Framework runtime (drover.agents.AgentRuntime) through the agent runtime
suite (agent_runtime_suite.py), offline, against a scripted model.

Ports PostgresAgentRuntimeTests.cs's harness at the Python runtime's boundary: a host is a new
``AgentRuntime`` and a new model client over the shared script; the stores outlive a host, and the
session is kept as the JSON text the PostgreSQL store keeps, so nothing but what is stored crosses
from one host to the next. The model sees each request as the provider adapters send it: a tool
message reads ``<call id> = <the result text the provider is sent>``.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from typing import Any
from uuid import uuid4

import pytest
from agent_framework import (
    BaseChatClient,
    ChatMiddlewareLayer,
    ChatResponse,
    ChatResponseUpdate,
    Content,
    FunctionInvocationLayer,
    Message,
    ResponseStream,
)
from agent_framework.observability import ChatTelemetryLayer

pytest.register_assert_rewrite("agent_runtime_suite")

from agent_runtime_suite import (
    CHECKS,
    Host,
    PauseOutput,
    Rig,
    Run,
    ScriptedModel,
    SeenMessage,
    TextOutput,
    ToolSpec,
    first_request,
)

from drover.agents import AgentRuntime, MemoryCanonicalHistory, SessionKey
from drover.agents.history import CanonicalMessage, TextPart


class _StoredSessions:
    """A session store that keeps only the JSON text, as PostgresSessionStore does."""

    def __init__(self) -> None:
        self._rows: dict[SessionKey, str] = {}

    async def load(self, key: SessionKey) -> dict[str, object] | None:
        row = self._rows.get(key)
        return None if row is None else dict(json.loads(row))

    async def save(self, key: SessionKey, value: dict[str, object]) -> None:
        self._rows[key] = json.dumps(value, separators=(",", ":"))

    async def delete(self, key: SessionKey) -> None:
        self._rows.pop(key, None)


def _seen(message: Message) -> SeenMessage:
    parts: list[str] = []
    for content in message.contents:
        if content.type == "text" and content.text:
            parts.append(content.text)
        elif content.type == "function_call":
            parts.append(f"call {content.call_id} {content.name}")
        elif content.type == "function_result":
            result = content.result
            text = result if isinstance(result, str) else json.dumps(result, separators=(",", ":"))
            parts.append(f"{content.call_id} = {text}")
    return SeenMessage(str(message.role), " | ".join(parts))


class _ScriptedClient(
    FunctionInvocationLayer, ChatTelemetryLayer, ChatMiddlewareLayer, BaseChatClient
):
    OTEL_PROVIDER_NAME = "drover-tests"

    def __init__(self, model: ScriptedModel) -> None:
        super().__init__()
        self._model = model

    def _inner_get_response(
        self,
        *,
        messages: Sequence[Message],
        stream: bool,
        options: Mapping[str, Any],
        **kwargs: Any,
    ) -> Awaitable[ChatResponse[Any]] | ResponseStream[ChatResponseUpdate, ChatResponse[Any]]:
        del options, kwargs
        model = self._model
        model.requests.append([_seen(message) for message in messages])
        if not model.turns:
            raise AssertionError("The scripted model received an unexpected call.")
        turn = model.turns.pop(0)

        async def updates() -> AsyncIterator[ChatResponseUpdate]:
            for index, output in enumerate(turn):
                if isinstance(output, PauseOutput):
                    model.paused.set()
                    await _forever()
                    continue
                last = index == len(turn) - 1
                if isinstance(output, TextOutput):
                    content = Content.from_text(output.text)
                else:
                    content = Content.from_function_call(
                        output.call_id, output.name, arguments=output.arguments
                    )
                yield ChatResponseUpdate(
                    role="assistant",
                    contents=[content],
                    message_id="m1",
                    finish_reason="stop" if last else None,
                )

        if stream:
            return self._build_response_stream(updates())

        async def whole() -> ChatResponse[Any]:
            return ChatResponse.from_updates([update async for update in updates()])

        return whole()


async def _forever() -> None:
    import asyncio

    await asyncio.Event().wait()


def _rig() -> Rig:
    async def new_run(text: str, tools: Sequence[ToolSpec]) -> Run:
        key = SessionKey(str(uuid4()), str(uuid4()), str(uuid4()), str(uuid4()))
        history = MemoryCanonicalHistory([CanonicalMessage("user", [TextPart(text)])])
        return Run(first_request(str(uuid4()), key, text, tools), _StoredSessions(), history)

    def start_host(model: ScriptedModel) -> Host:
        return Host(AgentRuntime(), _ScriptedClient(model))

    return Rig(new_run, start_host)


RIGS: dict[str, Callable[[], Rig]] = {"agent_framework": _rig}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("runtime", list(RIGS))
async def test_passes_the_agent_runtime_suite(runtime: str, check: str) -> None:
    await CHECKS[check](RIGS[runtime]())
