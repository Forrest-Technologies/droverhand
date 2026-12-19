"""Microsoft Agent Framework client for a signed-in Claude runner profile."""

import json
from asyncio import CancelledError
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from typing import Any, Self, cast

import aiohttp
from agent_framework import (
    BaseChatClient,
    ChatMiddlewareLayer,
    ChatResponse,
    ChatResponseUpdate,
    Content,
    FunctionInvocationLayer,
    FunctionTool,
    Message,
    ResponseStream,
    normalize_tools,
)
from agent_framework.observability import ChatTelemetryLayer

from drover.providers import ConnectionTest, ModelInfo, ProviderError
from drover.providers.transport import SecureTransport


class ClaudeRunnerClient(
    FunctionInvocationLayer, ChatTelemetryLayer, ChatMiddlewareLayer, BaseChatClient
):
    OTEL_PROVIDER_NAME = "drover-claude-runner"

    def __init__(
        self,
        transport: SecureTransport,
        profile: str,
        model: str,
        runner_secret: str,
    ) -> None:
        super().__init__()
        self._transport = transport
        self._profile = profile
        self._model = model
        self._runner_secret = runner_secret

    def _inner_get_response(
        self,
        *,
        messages: Sequence[Message],
        stream: bool,
        options: Mapping[str, Any],
        **kwargs: Any,
    ) -> Awaitable[ChatResponse[Any]] | ResponseStream[ChatResponseUpdate, ChatResponse[Any]]:
        del kwargs
        updates = self._stream(messages, options)
        if stream:
            return self._build_response_stream(updates)

        async def gather() -> ChatResponse[Any]:
            return ChatResponse.from_updates([update async for update in updates])

        return gather()

    async def _stream(
        self,
        messages: Sequence[Message],
        options: Mapping[str, Any],
    ) -> AsyncIterator[ChatResponseUpdate]:
        body, names = _turn(self._model, messages, options)
        blocks: dict[int, dict[str, str]] = {}
        total = 0
        finished = False
        try:
            async with self._transport.stream(
                "POST",
                f"/v1/profiles/{self._profile}/turns",
                headers=self._headers(),
                body=body,
            ) as response:
                if response.status >= 300:
                    raise ProviderError(
                        f"Claude runner request failed with HTTP {response.status}."
                    )
                async for line in response.content:
                    total += len(line)
                    if len(line) > 8 * 1024 * 1024 or total > 32 * 1024 * 1024:
                        raise ProviderError("Claude runner answer exceeds its size limit.")
                    message = _object(json.loads(line))
                    if message.get("type") == "assistant" and message.get("error") is not None:
                        raise ProviderError("Claude refused the turn.")
                    if message.get("type") != "stream_event":
                        continue
                    event = _object(message.get("event"))
                    kind = event.get("type")
                    if kind == "content_block_start":
                        index = event.get("index")
                        block = _object(event.get("content_block"))
                        if isinstance(index, int) and block.get("type") == "tool_use":
                            blocks[index] = {
                                "id": str(block.get("id") or ""),
                                "name": str(block.get("name") or ""),
                                "arguments": "",
                            }
                    elif kind == "content_block_delta":
                        index = event.get("index")
                        delta = _object(event.get("delta"))
                        if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                            yield ChatResponseUpdate(
                                role="assistant", contents=[Content.from_text(delta["text"])]
                            )
                        elif (
                            isinstance(index, int)
                            and index in blocks
                            and isinstance(delta.get("partial_json"), str)
                        ):
                            blocks[index]["arguments"] += delta["partial_json"]
                            if len(blocks[index]["arguments"]) > 1024 * 1024:
                                raise ProviderError("Claude tool call exceeds its size limit.")
                    elif kind == "content_block_stop" and isinstance(event.get("index"), int):
                        index = event["index"]
                        if index in blocks:
                            block = blocks.pop(index)
                            called = block["name"].removeprefix("mcp__drover__")
                            name = names.get(called)
                            if name is None:
                                raise ProviderError("Claude called a tool that was not offered.")
                            yield ChatResponseUpdate(
                                role="assistant",
                                contents=[
                                    Content.from_function_call(
                                        block["id"],
                                        name,
                                        arguments=_arguments(block["arguments"]),
                                    )
                                ],
                            )
                    elif kind == "message_delta":
                        usage = _usage(event.get("usage"))
                        delta = _object(event.get("delta"))
                        yield ChatResponseUpdate(
                            role="assistant",
                            contents=[] if usage is None else [usage],
                            finish_reason=_finish(delta.get("stop_reason")),
                        )
                    elif kind == "message_stop":
                        finished = True
                        break
        except CancelledError:
            raise
        except ProviderError:
            raise
        except (aiohttp.ClientError, OSError, UnicodeDecodeError, ValueError):
            raise ProviderError("Claude runner could not complete the turn.") from None
        if not finished:
            raise ProviderError("Claude runner ended before Claude replied.")

    async def list_models(self) -> Sequence[ModelInfo]:
        try:
            response = await self._transport.request_json(
                "GET",
                f"/v1/profiles/{self._profile}/models",
                headers=self._headers(),
            )
        except (aiohttp.ClientError, OSError, ValueError):
            raise ProviderError("Claude runner could not list models.") from None
        if response.status >= 300 or not isinstance(response.body, dict):
            raise ProviderError("Claude runner could not list models.")
        models = response.body.get("models")
        if not isinstance(models, list):
            raise ProviderError("Claude runner returned a malformed model list.")
        return [
            ModelInfo(item["value"])
            for raw in models
            if isinstance(raw, dict) and isinstance((item := _object(raw)).get("value"), str)
        ]

    async def test_connection(self) -> ConnectionTest:
        try:
            models = await self.list_models()
        except ProviderError as failure:
            return ConnectionTest(False, str(failure))
        return ConnectionTest(True, f"Connected to Claude. The plan lists {len(models)} models.")

    async def aclose(self) -> None:
        await self._transport.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._runner_secret}",
            "Content-Type": "application/json",
        }


def _turn(
    model: str,
    messages: Sequence[Message],
    options: Mapping[str, Any],
) -> tuple[dict[str, object], dict[str, str]]:
    system = "\n\n".join(message.text for message in messages if message.role == "system")
    transcript: list[dict[str, object]] = []
    for message in messages:
        if message.role == "system":
            continue
        entry: dict[str, object] = {"role": message.role}
        if message.text:
            entry["text"] = message.text
        calls = [
            {
                "id": content.call_id,
                "name": content.name,
                "input": content.arguments,
            }
            for content in message.contents
            if content.type == "function_call"
        ]
        results = [
            {
                "tool_call_id": content.call_id,
                "output": content.result,
                "is_error": False,
            }
            for content in message.contents
            if content.type == "function_result"
        ]
        if calls:
            entry["tool_calls"] = calls
        if results:
            entry["results"] = results
        transcript.append(entry)
    tools: list[dict[str, object]] = []
    names: dict[str, str] = {}
    for index, tool in enumerate(normalize_tools(options.get("tools") or [])):
        if not isinstance(tool, FunctionTool):
            raise ProviderError("Claude runner supports function tools only.")
        wire = tool.name if _tool_name(tool.name) else f"tool_{index}"
        names[wire] = tool.name
        tools.append(
            {
                "name": wire,
                "description": tool.description,
                "inputSchema": tool.parameters(),
            }
        )
    content = [
        {
            "type": "text",
            "text": "The conversation so far follows as JSON. Answer its last turn or call a tool.",
        },
        {"type": "text", "text": json.dumps({"turns": transcript}, separators=(",", ":"))},
    ]
    return (
        {
            "model": options.get("model") or model,
            "system": system or None,
            "tools": tools,
            "content": content,
        },
        names,
    )


def _tool_name(value: str) -> bool:
    return 1 <= len(value) <= 50 and all(
        character.isascii() and (character.isalnum() or character in "_-") for character in value
    )


def _usage(raw: object) -> Content | None:
    if not isinstance(raw, dict):
        return None
    usage = _object(raw)
    return Content(
        type="usage",
        usage_details={
            "input_token_count": _integer(usage.get("input_tokens")),
            "output_token_count": _integer(usage.get("output_tokens")),
            "cache_read_input_token_count": _integer(usage.get("cache_read_input_tokens")),
            "cache_creation_input_token_count": _integer(usage.get("cache_creation_input_tokens")),
        },
    )


def _arguments(raw: str) -> Mapping[str, Any]:
    value = json.loads(raw or "{}")
    return cast("Mapping[str, Any]", value) if isinstance(value, dict) else {}


def _finish(raw: object) -> Any:
    if raw == "tool_use":
        return "tool_calls"
    if raw in ("max_tokens", "model_context_window_exceeded"):
        return "length"
    if raw == "refusal":
        return "content_filter"
    return "stop"


def _integer(value: object) -> int:
    return value if isinstance(value, int) else 0


def _object(value: object) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}
