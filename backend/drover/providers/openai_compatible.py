"""OpenAI-compatible Microsoft Agent Framework client."""

import asyncio
import json
import time
from asyncio import CancelledError
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from contextlib import suppress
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

from drover.providers.failures import (
    NO_RETRIES,
    ProviderError,
    ProviderFailure,
    ProviderTooLong,
    Retries,
    Rule,
    compatible_failure,
    compatible_retry_after,
    compatible_rule,
    cut_short,
    from_limit,
    from_malformed,
    read_json,
    respond,
    says_too_long,
    transport_failure,
)
from drover.providers.multimodal import ModelInputError, inline_image
from drover.providers.resilience import CircuitBreaker, breaker_for
from drover.providers.transport import SecureTransport

# How long the end of a body may take after its last line.
_END_SECONDS = 0.05

# Re-exported: callers import these names from here.
__all__ = [
    "ConnectionTest",
    "ModelInfo",
    "OpenAICompatibleChatClient",
    "ProviderError",
    "ProviderFailure",
    "ProviderTooLong",
    "says_too_long",
]


@dataclass(frozen=True, slots=True)
class ModelInfo:
    model_id: str
    owned_by: str | None = None
    reasoning_efforts: tuple[str, ...] | None = None
    default_reasoning_effort: str | None = None
    max_output_tokens: int | None = None
    reasoning: bool | None = None


@dataclass(frozen=True, slots=True)
class ConnectionTest:
    ok: bool
    message: str


class OpenAICompatibleChatClient(
    FunctionInvocationLayer, ChatTelemetryLayer, ChatMiddlewareLayer, BaseChatClient
):
    OTEL_PROVIDER_NAME = "drover-openai-compatible"
    # The named client whose circuit breaker this adapter shares, one per authority (SelectPipelineByAuthority).
    PIPELINE = "openai-compatible"

    def __init__(
        self,
        transport: SecureTransport,
        model: str,
        api_key: str | None,
        *,
        extra_headers: Mapping[str, str] | None = None,
        close_tool_objects: bool = False,
        retries: Retries | None = None,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        super().__init__()
        self._transport = transport
        self._model = model
        self._api_key = api_key
        self._extra_headers = dict(extra_headers or {})
        self._close_tool_objects = close_tool_objects
        self._retries = Retries() if retries is None else retries
        self._breaker = breaker or breaker_for(self.PIPELINE, transport.url("/"), time.monotonic)

    def _rule(self) -> Rule:
        return compatible_rule()

    def _failure(self, status: int, body: object, headers: Mapping[str, str]) -> ProviderFailure:
        return compatible_failure(status, body, headers, compatible_retry_after(headers))

    def _send(
        self,
        method: str,
        path: str,
        body: object | None,
        *,
        retry: bool = True,
        stream: bool = False,
    ) -> Any:
        return respond(
            self._transport.for_model_stream() if stream else self._transport,
            method,
            path,
            headers=self._headers(),
            body=body,
            describe=self._failure,
            rule=self._rule(),
            retries=self._retries if retry else NO_RETRIES,
            malformed=False,
            breaker=self._breaker,
        )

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
        body = _request_body(
            self._model,
            messages,
            options,
            stream=False,
            close_tool_objects=self._close_tool_objects,
        )
        try:
            async with self._send("POST", "/chat/completions", body) as response:
                answer = await read_json(response)
        except CancelledError:
            raise
        except _TRANSPORT_FAILURES as error:
            raise transport_failure(error, malformed=False) from None
        return ChatResponse.from_updates([_response_update(_object(answer))])

    async def _stream(
        self,
        messages: Sequence[Message],
        options: Mapping[str, Any],
    ) -> AsyncIterator[ChatResponseUpdate]:
        # The .NET adapter streams through the OpenAI SDK (2.15.0, ProtocolChatClient): a chunk without choices,
        # an {"error":...} chunk among them, yields nothing (StreamingChatCompletionUpdate.Serialization.cs keeps the
        # unknown member aside). The SDK also ends cleanly without [DONE] (Utility/AsyncSseUpdateCollection.cs);
        # this port keeps refusing an answer cut off before [DONE], which tests/test_providers_openai_compatible.py
        # requires, so a cut-off answer is never taken as whole.
        tool_calls: dict[int, dict[str, str]] = {}
        done = False
        body = _request_body(
            self._model,
            messages,
            options,
            stream=True,
            close_tool_objects=self._close_tool_objects,
        )
        try:
            async with self._send("POST", "/chat/completions", body, stream=True) as response:
                async for line in answer_lines(response):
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
                if done:
                    await _read_out(response)
        except CancelledError:
            raise
        except ProviderError:
            raise
        except _TRANSPORT_FAILURES as error:
            raise transport_failure(error, malformed=False) from None
        if not done:
            raise cut_short()

    async def list_models(self) -> Sequence[ModelInfo]:
        try:
            async with self._send("GET", "/models", None) as response:
                answer = await read_json(response)
        except CancelledError:
            raise
        except ProviderError:
            raise
        except _TRANSPORT_FAILURES as error:
            raise transport_failure(error, malformed=False) from None
        data = _object(answer).get("data")
        if not isinstance(data, list):
            raise from_malformed()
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


async def _read_out(response: aiohttp.ClientResponse) -> None:
    """Wait a moment for the end of a body whose last line was read. It often comes in a packet of
    its own, and only a connection whose answer was read to its end can serve another call. A
    provider that does not send it loses the connection, and the answer is whole either way."""
    with suppress(TimeoutError, aiohttp.ClientError):
        async with asyncio.timeout(_END_SECONDS):
            while not response.content.at_eof():
                await response.content.readany()


async def answer_lines(response: aiohttp.ClientResponse) -> AsyncIterator[bytes]:
    """A streamed answer's lines, each at most 1 MiB and together at most 16 MiB, with their ends.

    The last line may have none. aiohttp's own ``readline`` joins a line anew for every piece it
    arrives in, which holds the event loop for seconds when a long line comes in small ones.
    """
    total = 0
    pending = bytearray()
    async for piece in response.content.iter_any():
        searched, start = len(pending), 0
        pending += piece
        while end := pending.find(b"\n", max(searched, start)) + 1:
            total = _within_limits(end - start, total)
            yield bytes(pending[start:end])
            start = end
        del pending[:start]
        _within_limits(len(pending), total)
    if pending:
        yield bytes(pending)


def _within_limits(line: int, total: int) -> int:
    """The answer's length with this line, or a refusal when the line or the answer is too long."""
    if line > 1024 * 1024 or total + line > 16 * 1024 * 1024:
        raise from_limit("answer")
    return total + line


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
        "reasoning_effort",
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
        parameters = function_parameters(tool.parameters())
        values.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": _close_objects(parameters) if close_tool_objects else parameters,
                },
            }
        )
    return values


def function_parameters(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Function parameters must be an object without root-level composition.

    Project only the outgoing schema. Nested alternatives (including card rows), the
    catalog, the argument checks and the tool's own validation stay intact.
    """
    return {k: v for k, v in schema.items() if k not in {"oneOf", "anyOf", "allOf", "not"}}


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
        raise from_malformed()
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
        finish_reason=(
            "content_filter" if message.get("refusal") else cast("Any", choice.get("finish_reason"))
        ),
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


_TRANSPORT_FAILURES = (aiohttp.ClientError, OSError, ValueError)


def _integer(value: object) -> int:
    return value if isinstance(value, int) else 0


def _object(value: object) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}
