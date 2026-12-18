"""OpenAI-compatible Microsoft Agent Framework client."""

import json
from asyncio import CancelledError
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from dataclasses import dataclass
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

from drover.providers.multimodal import ModelInputError, inline_image
from drover.providers.transport import JsonResponse, SecureTransport


class ProviderError(RuntimeError):
    pass


_TRANSPORT_FAILURES = (aiohttp.ClientError, OSError, UnicodeDecodeError, ValueError)


@dataclass(frozen=True, slots=True)
class ModelInfo:
    model_id: str
    owned_by: str | None = None


@dataclass(frozen=True, slots=True)
class ConnectionTest:
    ok: bool
    message: str


class OpenAICompatibleChatClient(
    FunctionInvocationLayer, ChatTelemetryLayer, ChatMiddlewareLayer, BaseChatClient
):
    OTEL_PROVIDER_NAME = "drover-openai-compatible"

    def __init__(
        self,
        transport: SecureTransport,
        model: str,
        api_key: str | None,
        *,
        extra_headers: Mapping[str, str] | None = None,
        close_tool_objects: bool = False,
    ) -> None:
        super().__init__()
        self._transport = transport
        self._model = model
        self._api_key = api_key
        self._extra_headers = dict(extra_headers or {})
        self._close_tool_objects = close_tool_objects

    def _inner_get_response(
        self,
        *,
        messages: Sequence[Message],
        stream: bool,
        options: Mapping[str, Any],
        **kwargs: Any,
    ) -> Awaitable[ChatResponse[Any]] | ResponseStream[ChatResponseUpdate, ChatResponse[Any]]:
        del kwargs
        if stream:
            return self._build_response_stream(self._stream(messages, options))
        return self._complete(messages, options)

    async def _complete(
        self,
        messages: Sequence[Message],
        options: Mapping[str, Any],
    ) -> ChatResponse[Any]:
        try:
            response = await self._transport.request_json(
                "POST",
                "/chat/completions",
                headers=self._headers(),
                body=_request_body(
                    self._model,
                    messages,
                    options,
                    stream=False,
                    close_tool_objects=self._close_tool_objects,
                ),
            )
        except CancelledError:
            raise
        except _TRANSPORT_FAILURES:
            raise ProviderError("Provider request could not be completed.") from None
        _require_success(response)
        return ChatResponse.from_updates([_response_update(_object(response.body))])

    async def _stream(
        self,
        messages: Sequence[Message],
        options: Mapping[str, Any],
    ) -> AsyncIterator[ChatResponseUpdate]:
        tool_calls: dict[int, dict[str, str]] = {}
        total_bytes = 0
        done = False
        try:
            async with self._transport.stream(
                "POST",
                "/chat/completions",
                headers=self._headers(),
                body=_request_body(
                    self._model,
                    messages,
                    options,
                    stream=True,
                    close_tool_objects=self._close_tool_objects,
                ),
            ) as response:
                if response.status >= 400 or 300 <= response.status < 400:
                    await response.content.read(64 * 1024)
                    raise ProviderError(f"Provider request failed with HTTP {response.status}.")
                async for line in response.content:
                    total_bytes += len(line)
                    if len(line) > 1024 * 1024 or total_bytes > 16 * 1024 * 1024:
                        raise ProviderError("Provider stream exceeds its size limit.")
                    text = line.decode("utf-8").strip()
                    if not text.startswith("data:"):
                        continue
                    data = text[5:].strip()
                    if data == "[DONE]":
                        done = True
                        break
                    event = _object(json.loads(data))
                    usage = _usage(event.get("usage"))
                    if usage is not None:
                        yield ChatResponseUpdate(role="assistant", contents=[usage])
                    choices = event.get("choices")
                    if not isinstance(choices, list) or not choices:
                        continue
                    choice = _object(choices[0])
                    delta = _object(choice.get("delta"))
                    contents: list[Content] = []
                    if isinstance(delta.get("content"), str) and delta["content"]:
                        contents.append(Content.from_text(delta["content"]))
                    reasoning = delta.get("reasoning_content")
                    if isinstance(reasoning, str) and reasoning:
                        contents.append(Content(type="text_reasoning", text=reasoning))
                    _accumulate_tool_calls(tool_calls, delta.get("tool_calls"))
                    finish = choice.get("finish_reason")
                    if finish is not None:
                        contents.extend(_tool_contents(tool_calls))
                        tool_calls.clear()
                    if contents or finish is not None:
                        yield ChatResponseUpdate(
                            role="assistant",
                            contents=contents,
                            finish_reason=cast("Any", finish),
                        )
        except CancelledError:
            raise
        except ProviderError:
            raise
        except _TRANSPORT_FAILURES:
            raise ProviderError("Provider stream could not be completed.") from None
        if not done:
            raise ProviderError("Provider stream ended before its completion marker.")

    async def list_models(self) -> Sequence[ModelInfo]:
        try:
            response = await self._transport.request_json("GET", "/models", headers=self._headers())
        except CancelledError:
            raise
        except _TRANSPORT_FAILURES:
            raise ProviderError("Provider model discovery could not be completed.") from None
        _require_success(response)
        data = _object(response.body).get("data")
        if not isinstance(data, list):
            raise ProviderError("Provider model list is malformed.")
        return [
            ModelInfo(item["id"], item.get("owned_by"))
            for raw in data
            if isinstance(raw, dict)
            and isinstance((item := _object(raw)).get("id"), str)
            and (item.get("owned_by") is None or isinstance(item.get("owned_by"), str))
        ]

    async def test_connection(self) -> ConnectionTest:
        try:
            models = await self.list_models()
        except ProviderError as failure:
            return ConnectionTest(False, str(failure))
        return ConnectionTest(True, f"Connected. The endpoint lists {len(models)} models.")

    async def aclose(self) -> None:
        await self._transport.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            **self._extra_headers,
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers


def _request_body(
    model: str,
    messages: Sequence[Message],
    options: Mapping[str, Any],
    *,
    stream: bool,
    close_tool_objects: bool,
) -> dict[str, object]:
    body: dict[str, object] = {
        "model": options.get("model") or model,
        "messages": [item for message in messages for item in _message_json(message)],
        "stream": stream,
    }
    for key in (
        "temperature",
        "top_p",
        "max_tokens",
        "stop",
        "seed",
        "frequency_penalty",
        "presence_penalty",
        "response_format",
        "user",
    ):
        if options.get(key) is not None:
            body[key] = options[key]
    tools = normalize_tools(options.get("tools") or [])
    if tools:
        body["tools"] = _tools_json(tools, close_tool_objects=close_tool_objects)
        body["tool_choice"] = _tool_choice(options.get("tool_choice"))
    if stream:
        body["stream_options"] = {"include_usage": True}
    return body


def _tools_json(tools: Sequence[object], *, close_tool_objects: bool) -> list[dict[str, object]]:
    values: list[dict[str, object]] = []
    for tool in tools:
        if not isinstance(tool, FunctionTool):
            raise ProviderError("OpenAI-compatible chat supports function tools only.")
        values.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": _close_objects(tool.parameters())
                    if close_tool_objects
                    else tool.parameters(),
                },
            }
        )
    return values


def _close_objects(value: object) -> object:
    if isinstance(value, list):
        return [_close_objects(item) for item in value]
    if not isinstance(value, dict):
        return value
    closed = {str(key): _close_objects(item) for key, item in value.items()}
    if closed.get("type") == "object" and "additionalProperties" not in closed:
        closed["additionalProperties"] = False
    return closed


def _message_json(message: Message) -> list[dict[str, object]]:
    content_value = _message_content(message)
    calls = [content for content in message.contents if content.type == "function_call"]
    results = [content for content in message.contents if content.type == "function_result"]
    values: list[dict[str, object]] = []
    if calls or message.role != "tool":
        value: dict[str, object] = {"role": message.role, "content": content_value}
        if calls:
            value["tool_calls"] = [
                {
                    "id": call.call_id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.arguments, separators=(",", ":")),
                    },
                }
                for call in calls
            ]
        values.append(value)
    values.extend(
        {
            "role": "tool",
            "tool_call_id": result.call_id,
            "content": result.result
            if isinstance(result.result, str)
            else json.dumps(result.result, separators=(",", ":")),
        }
        for result in results
    )
    return values


def _message_content(message: Message) -> str | list[dict[str, object]] | None:
    text = "".join(content.text or "" for content in message.contents if content.type == "text")
    blocks: list[dict[str, object]] = []
    has_image = False
    for content in message.contents:
        if content.type == "text" and content.text:
            blocks.append({"type": "text", "text": content.text})
            continue
        try:
            image = inline_image(content.type, content.uri, content.media_type)
        except ModelInputError as failure:
            raise ProviderError(str(failure)) from None
        if image is None:
            continue
        if message.role != "user":
            raise ProviderError("Inline images are accepted in user messages only.")
        has_image = True
        blocks.append(
            {
                "type": "image_url",
                "image_url": {"url": image.data_uri, "detail": "auto"},
            }
        )
    return blocks if has_image else text or None


def _response_update(body: dict[str, Any]) -> ChatResponseUpdate:
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ProviderError("Provider response has no choices.")
    choice = _object(choices[0])
    message = _object(choice.get("message"))
    contents: list[Content] = []
    if isinstance(message.get("content"), str) and message["content"]:
        contents.append(Content.from_text(message["content"]))
    reasoning = message.get("reasoning_content")
    if isinstance(reasoning, str) and reasoning:
        contents.append(Content(type="text_reasoning", text=reasoning))
    contents.extend(_tool_contents_from_response(message.get("tool_calls")))
    usage = _usage(body.get("usage"))
    if usage is not None:
        contents.append(usage)
    return ChatResponseUpdate(
        role="assistant",
        contents=contents,
        finish_reason=cast("Any", choice.get("finish_reason")),
    )


def _tool_contents_from_response(raw: object) -> list[Content]:
    if not isinstance(raw, list):
        return []
    contents: list[Content] = []
    for value in raw:
        item = _object(value)
        function = _object(item.get("function"))
        if not isinstance(item.get("id"), str) or not isinstance(function.get("name"), str):
            continue
        contents.append(
            Content.from_function_call(
                item["id"],
                function["name"],
                arguments=_arguments(function.get("arguments")),
            )
        )
    return contents


def _accumulate_tool_calls(found: dict[int, dict[str, str]], raw: object) -> None:
    if not isinstance(raw, list):
        return
    for value in raw:
        item = _object(value)
        index = item.get("index")
        if not isinstance(index, int):
            continue
        current = found.setdefault(index, {"id": "", "name": "", "arguments": ""})
        if isinstance(item.get("id"), str):
            current["id"] += item["id"]
        function = _object(item.get("function"))
        if isinstance(function.get("name"), str):
            current["name"] += function["name"]
        if isinstance(function.get("arguments"), str):
            current["arguments"] += function["arguments"]


def _tool_contents(found: dict[int, dict[str, str]]) -> list[Content]:
    return [
        Content.from_function_call(
            value["id"],
            value["name"],
            arguments=_arguments(value["arguments"]),
        )
        for _, value in sorted(found.items())
        if value["id"] and value["name"]
    ]


def _usage(raw: object) -> Content | None:
    if not isinstance(raw, dict):
        return None
    details = _object(raw)
    prompt_details = _object(details.get("prompt_tokens_details"))
    completion_details = _object(details.get("completion_tokens_details"))
    return Content(
        type="usage",
        usage_details={
            "input_token_count": _integer(details.get("prompt_tokens")),
            "output_token_count": _integer(details.get("completion_tokens")),
            "cache_read_input_token_count": _integer(prompt_details.get("cached_tokens")),
            "reasoning_output_token_count": _integer(completion_details.get("reasoning_tokens")),
        },
    )


def _tool_choice(raw: object) -> object:
    if raw is None:
        return "auto"
    if isinstance(raw, str):
        return raw
    if isinstance(raw, Mapping) and isinstance(raw.get("required_function_name"), str):
        return {"type": "function", "function": {"name": raw["required_function_name"]}}
    if isinstance(raw, Mapping) and isinstance(raw.get("mode"), str):
        return raw["mode"]
    return "auto"


def _arguments(raw: object) -> Mapping[str, Any]:
    if isinstance(raw, Mapping):
        return cast("Mapping[str, Any]", raw)
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        if isinstance(value, dict):
            return cast("Mapping[str, Any]", value)
    return {}


def _integer(value: object) -> int:
    return value if isinstance(value, int) else 0


def _object(value: object) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _require_success(response: JsonResponse) -> None:
    if response.status >= 400 or 300 <= response.status < 400:
        raise ProviderError(f"Provider request failed with HTTP {response.status}.")
