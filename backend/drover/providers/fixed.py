"""Fixed-origin OpenAI, Venice, Anthropic, and Gemini clients."""

import json
import time
from asyncio import CancelledError
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from typing import Any, Self, cast
from urllib.parse import quote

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
    AnthropicError,
    ProviderFailure,
    Retries,
    Rule,
    anthropic_failure,
    anthropic_retry_after,
    anthropic_rule,
    compatible_failure,
    compatible_retry_after,
    compatible_rule,
    cut_short,
    failure_for,
    from_limit,
    from_malformed,
    gemini_failure,
    gemini_rule,
    gemini_stream_failure,
    read_json,
    respond,
    transport_failure,
    venice_retry_after,
    venice_rule,
)
from drover.providers.multimodal import InlineImage, ModelInputError, inline_image
from drover.providers.openai_compatible import (
    ConnectionTest,
    ModelInfo,
    OpenAICompatibleChatClient,
    ProviderError,
)
from drover.providers.resilience import CircuitBreaker, breaker_for
from drover.providers.transport import SecureTransport


class FixedProviderClient(
    FunctionInvocationLayer, ChatTelemetryLayer, ChatMiddlewareLayer, BaseChatClient
):
    OTEL_PROVIDER_NAME = "drover-fixed-provider"

    # A JSON fault is a malformed answer to the Anthropic and Gemini adapters and a network fault to the rest.
    MALFORMED_IS_REJECTED = False
    # The named client whose circuit breaker this adapter shares, one per authority (SelectPipelineByAuthority),
    # and the statuses that never count against it (RetryRules.CountsAgainstCircuit).
    PIPELINE = "fixed"
    SPARED: tuple[int, ...] = (429,)

    def __init__(
        self,
        transport: SecureTransport,
        model: str,
        api_key: str,
        *,
        retries: Retries | None = None,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        super().__init__()
        if not api_key:
            raise ValueError("Provider key is required.")
        self.transport = transport
        self.model = model
        self.api_key = api_key
        self.retries = Retries() if retries is None else retries
        self.breaker = breaker or breaker_for(self.PIPELINE, transport.url("/"), time.monotonic)

    def _headers(self) -> dict[str, str]:
        raise NotImplementedError

    def _failure(self, status: int, body: object, headers: Mapping[str, str]) -> ProviderFailure:
        raise NotImplementedError

    def _rule(self) -> Rule:
        raise NotImplementedError

    def _send(self, method: str, path: str, body: object | None) -> Any:
        return respond(
            self.transport,
            method,
            path,
            headers=self._headers(),
            body=body,
            describe=self._failure,
            rule=self._rule(),
            retries=self.retries,
            malformed=self.MALFORMED_IS_REJECTED,
            breaker=self.breaker,
            spared=self.SPARED,
        )

    async def _json(self, method: str, path: str, body: object | None) -> object:
        try:
            async with self._send(method, path, body) as response:
                return await read_json(response)
        except CancelledError:
            raise
        except ProviderError:
            raise
        except _EXPECTED_FAILURES as error:
            raise self._broken(error) from None

    def _broken(self, error: BaseException) -> ProviderFailure:
        return transport_failure(error, malformed=self.MALFORMED_IS_REJECTED)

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
        self, messages: Sequence[Message], options: Mapping[str, Any]
    ) -> ChatResponse[Any]:
        raise NotImplementedError

    def _stream(
        self, messages: Sequence[Message], options: Mapping[str, Any]
    ) -> AsyncIterator[ChatResponseUpdate]:
        raise NotImplementedError

    async def list_models(self) -> Sequence[ModelInfo]:
        raise NotImplementedError

    async def test_connection(self) -> ConnectionTest:
        try:
            models = await self.list_models()
        except ProviderError as failure:
            return ConnectionTest(False, str(failure))
        return ConnectionTest(True, f"Connected. The endpoint lists {len(models)} models.")

    async def aclose(self) -> None:
        await self.transport.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


class OpenAIResponsesClient(FixedProviderClient):
    OTEL_PROVIDER_NAME = "drover-openai"
    PIPELINE = "openai"

    def __init__(
        self,
        transport: SecureTransport,
        model: str,
        api_key: str,
        *,
        responses_path: str = "/responses",
        models_path: str = "/models",
        extra_headers: Mapping[str, str] | None = None,
        retries: Retries | None = None,
        retry_rate_limits: bool = True,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        if breaker is None and not retry_rate_limits:
            breaker = breaker_for("openai-plan", transport.url("/"), time.monotonic)
        super().__init__(transport, model, api_key, retries=retries, breaker=breaker)
        self._responses_path = responses_path
        self._models_path = models_path
        self._extra_headers = dict(extra_headers or {})
        self._retry_rate_limits = retry_rate_limits

    def _headers(self) -> dict[str, str]:
        return {**_bearer(self.api_key), **self._extra_headers}

    def _failure(self, status: int, body: object, headers: Mapping[str, str]) -> ProviderFailure:
        return compatible_failure(status, body, headers, compatible_retry_after(headers))

    def _rule(self) -> Rule:
        return compatible_rule(rate_limits=self._retry_rate_limits)

    async def _complete(
        self, messages: Sequence[Message], options: Mapping[str, Any]
    ) -> ChatResponse[Any]:
        answer = _object(
            await self._json(
                "POST",
                self._responses_path,
                _responses_body(self.model, messages, options, stream=False),
            )
        )
        if answer.get("status") == "failed":
            raise failure_for(_object(answer.get("error")).get("code"))
        return ChatResponse.from_updates([_responses_update(answer)])

    async def _stream(
        self, messages: Sequence[Message], options: Mapping[str, Any]
    ) -> AsyncIterator[ChatResponseUpdate]:
        completed = False
        try:
            async with self._send(
                "POST",
                self._responses_path,
                _responses_body(self.model, messages, options, stream=True),
            ) as response:
                async for data in _sse(response):
                    event = _object(json.loads(data))
                    kind = event.get("type")
                    if kind == "response.output_text.delta" and isinstance(event.get("delta"), str):
                        yield ChatResponseUpdate(
                            role="assistant", contents=[Content.from_text(event["delta"])]
                        )
                    elif kind == "response.reasoning_summary_text.delta" and isinstance(
                        event.get("delta"), str
                    ):
                        yield ChatResponseUpdate(
                            role="assistant",
                            contents=[Content(type="text_reasoning", text=event["delta"])],
                        )
                    elif kind == "response.output_item.done":
                        item = _object(event.get("item"))
                        call = _response_call(item)
                        if call is not None:
                            yield ChatResponseUpdate(role="assistant", contents=[call])
                    elif kind == "response.completed":
                        completed = True
                        answer = _object(event.get("response"))
                        usage = _openai_usage(answer.get("usage"))
                        yield ChatResponseUpdate(
                            role="assistant",
                            contents=[] if usage is None else [usage],
                            finish_reason="stop",
                        )
                    elif kind == "response.failed":
                        failed = _object(event.get("response"))
                        raise failure_for(_object(failed.get("error")).get("code"))
                    elif kind == "error":
                        raise failure_for(event.get("code"))
        except CancelledError:
            raise
        except ProviderError:
            raise
        except _EXPECTED_FAILURES as error:
            raise self._broken(error) from None
        if not completed:
            raise cut_short()

    async def list_models(self) -> Sequence[ModelInfo]:
        return _model_list(await self._json("GET", self._models_path, None))


class VeniceClient(OpenAICompatibleChatClient):
    PIPELINE = "venice"

    def _rule(self) -> Rule:
        return venice_rule

    def _failure(self, status: int, body: object, headers: Mapping[str, str]) -> ProviderFailure:
        return compatible_failure(status, body, headers, venice_retry_after(headers))

    async def _venice_json(self, path: str, headers: dict[str, str]) -> object:
        try:
            async with respond(
                self._transport,
                "GET",
                path,
                headers=headers,
                body=None,
                describe=self._failure,
                rule=self._rule(),
                retries=self._retries,
                malformed=False,
                breaker=self._breaker,
            ) as response:
                return await read_json(response)
        except CancelledError:
            raise
        except ProviderError:
            raise
        except _EXPECTED_FAILURES as error:
            raise transport_failure(error, malformed=False) from None

    async def list_models(self) -> Sequence[ModelInfo]:
        found: dict[str, ModelInfo] = {}
        for kind in ("text", "image"):
            answer = await self._venice_json(f"/models?type={kind}", {"Accept": "application/json"})
            for model in _model_list(answer):
                found[model.model_id] = model
        return list(found.values())

    async def test_connection(self) -> ConnectionTest:
        if not self._api_key:
            return ConnectionTest(False, "Paste a Venice inference key to finish setup.")
        try:
            answer = await self._venice_json("/api_keys/rate_limits", self._headers())
            data = _object(answer).get("data")
            if not isinstance(data, dict):
                raise from_malformed()
            if data.get("accessPermitted") is False:
                return ConnectionTest(
                    False,
                    "Venice accepted the key, but it is not allowed to run models.",
                )
        except ProviderError as failure:
            return ConnectionTest(False, str(failure))
        return ConnectionTest(True, "Connected to Venice.")


class AnthropicClient(FixedProviderClient):
    OTEL_PROVIDER_NAME = "drover-anthropic"
    MALFORMED_IS_REJECTED = True
    PIPELINE = "anthropic"
    SPARED = (429, 529)

    def _failure(self, status: int, body: object, headers: Mapping[str, str]) -> ProviderFailure:
        return anthropic_failure(status, AnthropicError.of(body), anthropic_retry_after(headers))

    def _rule(self) -> Rule:
        return anthropic_rule

    def _headers(self) -> dict[str, str]:
        return {
            **_bearer(self.api_key),
            "anthropic-version": "2026-10-21",
        }

    async def _complete(
        self, messages: Sequence[Message], options: Mapping[str, Any]
    ) -> ChatResponse[Any]:
        answer = await self._json(
            "POST", "/v1/messages", _anthropic_body(self.model, messages, options, stream=False)
        )
        return ChatResponse.from_updates([_anthropic_update(_object(answer))])

    async def _stream(
        self, messages: Sequence[Message], options: Mapping[str, Any]
    ) -> AsyncIterator[ChatResponseUpdate]:
        calls: dict[int, dict[str, str]] = {}
        completed = False
        try:
            async with self._send(
                "POST", "/v1/messages", _anthropic_body(self.model, messages, options, stream=True)
            ) as response:
                async for data in _sse(response):
                    event = _object(json.loads(data))
                    kind = event.get("type")
                    if kind == "content_block_start":
                        index = event.get("index")
                        block = _object(event.get("content_block"))
                        if isinstance(index, int) and block.get("type") == "tool_use":
                            calls[index] = {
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
                        elif delta.get("type") == "thinking_delta" and isinstance(
                            delta.get("thinking"), str
                        ):
                            yield ChatResponseUpdate(
                                role="assistant",
                                contents=[Content(type="text_reasoning", text=delta["thinking"])],
                            )
                        elif (
                            isinstance(index, int)
                            and index in calls
                            and isinstance(delta.get("partial_json"), str)
                        ):
                            calls[index]["arguments"] += delta["partial_json"]
                    elif kind == "content_block_stop" and isinstance(event.get("index"), int):
                        call = calls.pop(event["index"], None)
                        if call is not None:
                            yield ChatResponseUpdate(
                                role="assistant",
                                contents=[
                                    Content.from_function_call(
                                        call["id"],
                                        call["name"],
                                        arguments=_arguments(call["arguments"]),
                                    )
                                ],
                            )
                    elif kind == "message_delta":
                        usage = _anthropic_usage(event.get("usage"))
                        delta = _object(event.get("delta"))
                        yield ChatResponseUpdate(
                            role="assistant",
                            contents=[] if usage is None else [usage],
                            finish_reason=_finish(delta.get("stop_reason")),
                        )
                    elif kind == "message_stop":
                        completed = True
                    elif kind == "error":
                        raise anthropic_failure(None, AnthropicError.of(event), None)
        except CancelledError:
            raise
        except ProviderError:
            raise
        except _EXPECTED_FAILURES as error:
            raise self._broken(error) from None
        if not completed:
            raise cut_short()

    async def list_models(self) -> Sequence[ModelInfo]:
        models: list[ModelInfo] = []
        after: str | None = None
        for _ in range(100):
            path = "/v1/models?limit=1000"
            if after is not None:
                path = f"{path}&after_id={quote(after, safe='')}"
            root = _object(await self._json("GET", path, None))
            models.extend(_model_list(root))
            if len(models) > 10_000:
                raise from_limit("model list")
            last = root.get("last_id")
            if root.get("has_more") is not True or not isinstance(last, str) or last == after:
                return models
            after = last
        raise from_limit("model list")


class GeminiClient(FixedProviderClient):
    OTEL_PROVIDER_NAME = "drover-gemini"
    MALFORMED_IS_REJECTED = True
    PIPELINE = "gemini"

    def _failure(self, status: int, body: object, headers: Mapping[str, str]) -> ProviderFailure:
        del headers
        return gemini_failure(status, body)

    def _rule(self) -> Rule:
        return gemini_rule

    def _headers(self) -> dict[str, str]:
        return {"Content-Type": "application/json", "x-goog-api-key": self.api_key}

    def _path(self, stream: bool) -> str:
        method = "streamGenerateContent?alt=sse" if stream else "generateContent"
        return f"/v1beta/models/{quote(self.model, safe='')}:{method}"

    async def _complete(
        self, messages: Sequence[Message], options: Mapping[str, Any]
    ) -> ChatResponse[Any]:
        answer = await self._json("POST", self._path(False), _gemini_body(messages, options))
        return ChatResponse.from_updates([_gemini_update(_object(answer))])

    async def _stream(
        self, messages: Sequence[Message], options: Mapping[str, Any]
    ) -> AsyncIterator[ChatResponseUpdate]:
        completed = False
        try:
            async with self._send(
                "POST", self._path(True), _gemini_body(messages, options)
            ) as response:
                async for data in _sse(response):
                    event = _object(json.loads(data))
                    if "error" in event:
                        raise gemini_stream_failure(event.get("error"))
                    update = _gemini_update(event)
                    completed |= update.finish_reason is not None
                    yield update
        except CancelledError:
            raise
        except ProviderError:
            raise
        except _EXPECTED_FAILURES as error:
            raise self._broken(error) from None
        if not completed:
            raise cut_short()

    async def list_models(self) -> Sequence[ModelInfo]:
        models: list[ModelInfo] = []
        token: str | None = None
        for _ in range(100):
            path = "/v1beta/models?pageSize=1000"
            if token is not None:
                path = f"{path}&pageToken={quote(token, safe='')}"
            root = _object(await self._json("GET", path, None))
            data = root.get("models")
            if data is not None and not isinstance(data, list):
                raise from_malformed()
            if isinstance(data, list):
                models.extend(
                    ModelInfo(item["name"].removeprefix("models/"))
                    for raw in data
                    if isinstance(raw, dict) and isinstance((item := _object(raw)).get("name"), str)
                )
            if len(models) > 10_000:
                raise from_limit("model list")
            next_token = root.get("nextPageToken")
            if not isinstance(next_token, str) or not next_token or next_token == token:
                return models
            token = next_token
        raise from_limit("model list")


async def _sse(response: aiohttp.ClientResponse) -> AsyncIterator[str]:
    total = 0
    async for line in response.content:
        total += len(line)
        if len(line) > 1024 * 1024 or total > 16 * 1024 * 1024:
            raise from_limit("answer")
        text = line.decode("utf-8").strip()
        if text.startswith("data:"):
            data = text[5:].strip()
            if data and data != "[DONE]":
                yield data


def _responses_body(
    model: str,
    messages: Sequence[Message],
    options: Mapping[str, Any],
    *,
    stream: bool,
) -> dict[str, object]:
    body: dict[str, object] = {
        "model": options.get("model") or model,
        "input": [item for message in messages for item in _responses_input(message)],
        "store": False,
        "stream": stream,
    }
    if options.get("max_tokens") is not None:
        body["max_output_tokens"] = options["max_tokens"]
    tools = _function_tools(options)
    if tools:
        body["tools"] = [tool["function"] for tool in tools]
    return body


def _responses_input(message: Message) -> list[dict[str, object]]:
    values: list[dict[str, object]] = []
    message_content = _responses_message_content(message)
    if message_content:
        values.append({"role": message.role, "content": message_content})
    for content in message.contents:
        if content.type == "function_call":
            values.append(
                {
                    "type": "function_call",
                    "call_id": content.call_id,
                    "name": content.name,
                    "arguments": json.dumps(content.arguments, separators=(",", ":")),
                }
            )
        elif content.type == "function_result":
            values.append(
                {
                    "type": "function_call_output",
                    "call_id": content.call_id,
                    "output": _result_text(content.result),
                }
            )
    return values


def _responses_message_content(message: Message) -> str | list[dict[str, str]] | None:
    text = "".join(content.text or "" for content in message.contents if content.type == "text")
    blocks: list[dict[str, str]] = []
    has_image = False
    for content in message.contents:
        if content.type == "text" and content.text:
            blocks.append({"type": "input_text", "text": content.text})
            continue
        image = _provider_image(content)
        if image is None:
            continue
        if message.role != "user":
            raise ProviderError("Inline images are accepted in user messages only.")
        has_image = True
        blocks.append({"type": "input_image", "image_url": image.data_uri})
    return blocks if has_image else text or None


def _responses_update(body: dict[str, Any]) -> ChatResponseUpdate:
    contents: list[Content] = []
    output = body.get("output")
    if isinstance(output, list):
        for raw in output:
            item = _object(raw)
            call = _response_call(item)
            if call is not None:
                contents.append(call)
            blocks = item.get("content")
            if isinstance(blocks, list):
                for raw_block in blocks:
                    block = _object(raw_block)
                    if block.get("type") == "output_text" and isinstance(block.get("text"), str):
                        contents.append(Content.from_text(block["text"]))
    usage = _openai_usage(body.get("usage"))
    if usage is not None:
        contents.append(usage)
    return ChatResponseUpdate(role="assistant", contents=contents, finish_reason="stop")


def _response_call(item: dict[str, Any]) -> Content | None:
    if (
        item.get("type") == "function_call"
        and isinstance(item.get("call_id"), str)
        and isinstance(item.get("name"), str)
    ):
        return Content.from_function_call(
            item["call_id"], item["name"], arguments=_arguments(item.get("arguments"))
        )
    return None


def _anthropic_body(
    model: str,
    messages: Sequence[Message],
    options: Mapping[str, Any],
    *,
    stream: bool,
) -> dict[str, object]:
    system = _system_text(messages)
    body: dict[str, object] = {
        "model": options.get("model") or model,
        "max_tokens": options.get("max_tokens") or 4096,
        "messages": [
            value
            for message in messages
            if message.role != "system"
            for value in _anthropic_message(message)
        ],
        "stream": stream,
    }
    if system:
        body["system"] = system
    tools = _function_tools(options)
    if tools:
        body["tools"] = [
            {
                "name": value["function"]["name"],
                "description": value["function"]["description"],
                "input_schema": value["function"]["parameters"],
            }
            for value in tools
        ]
    return body


def _anthropic_message(message: Message) -> list[dict[str, object]]:
    role = "assistant" if message.role == "assistant" else "user"
    blocks: list[dict[str, object]] = []
    for content in message.contents:
        if content.type == "text" and content.text:
            blocks.append({"type": "text", "text": content.text})
        elif (image := _provider_image(content)) is not None:
            if message.role != "user":
                raise ProviderError("Inline images are accepted in user messages only.")
            blocks.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": image.media_type,
                        "data": image.encoded,
                    },
                }
            )
        elif content.type == "function_call":
            blocks.append(
                {
                    "type": "tool_use",
                    "id": content.call_id,
                    "name": content.name,
                    "input": content.arguments,
                }
            )
        elif content.type == "function_result":
            blocks.append(
                {
                    "type": "tool_result",
                    "tool_use_id": content.call_id,
                    "content": _result_text(content.result),
                }
            )
    return [] if not blocks else [{"role": role, "content": blocks}]


def _anthropic_update(body: dict[str, Any]) -> ChatResponseUpdate:
    contents: list[Content] = []
    blocks = body.get("content")
    if isinstance(blocks, list):
        for raw in blocks:
            block = _object(raw)
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                contents.append(Content.from_text(block["text"]))
            elif block.get("type") == "thinking" and isinstance(block.get("thinking"), str):
                contents.append(Content(type="text_reasoning", text=block["thinking"]))
            elif (
                block.get("type") == "tool_use"
                and isinstance(block.get("id"), str)
                and isinstance(block.get("name"), str)
            ):
                contents.append(
                    Content.from_function_call(
                        block["id"], block["name"], arguments=_arguments(block.get("input"))
                    )
                )
    usage = _anthropic_usage(body.get("usage"))
    if usage is not None:
        contents.append(usage)
    return ChatResponseUpdate(
        role="assistant",
        contents=contents,
        finish_reason=_finish(body.get("stop_reason")),
    )


def _gemini_body(messages: Sequence[Message], options: Mapping[str, Any]) -> dict[str, object]:
    body: dict[str, object] = {
        "contents": [
            value
            for message in messages
            if message.role != "system"
            for value in _gemini_message(message)
        ]
    }
    system = _system_text(messages)
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    generation: dict[str, object] = {}
    if options.get("temperature") is not None:
        generation["temperature"] = options["temperature"]
    if options.get("max_tokens") is not None:
        generation["maxOutputTokens"] = options["max_tokens"]
    if generation:
        body["generationConfig"] = generation
    tools = _function_tools(options)
    if tools:
        body["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": value["function"]["name"],
                        "description": value["function"]["description"],
                        "parametersJsonSchema": value["function"]["parameters"],
                    }
                    for value in tools
                ]
            }
        ]
    return body


def _gemini_message(message: Message) -> list[dict[str, object]]:
    parts: list[dict[str, object]] = []
    for content in message.contents:
        if content.type == "text" and content.text:
            parts.append({"text": content.text})
        elif (image := _provider_image(content)) is not None:
            if message.role != "user":
                raise ProviderError("Inline images are accepted in user messages only.")
            parts.append(
                {
                    "inlineData": {
                        "mimeType": image.media_type,
                        "data": image.encoded,
                    }
                }
            )
        elif content.type == "function_call":
            parts.append({"functionCall": {"name": content.name, "args": content.arguments}})
        elif content.type == "function_result":
            parts.append(
                {
                    "functionResponse": {
                        "name": content.name or "tool",
                        "response": {"result": content.result},
                    }
                }
            )
    role = "model" if message.role == "assistant" else "user"
    return [] if not parts else [{"role": role, "parts": parts}]


def _gemini_update(body: dict[str, Any]) -> ChatResponseUpdate:
    contents: list[Content] = []
    finish: object = None
    candidates = body.get("candidates")
    if isinstance(candidates, list) and candidates:
        candidate = _object(candidates[0])
        finish = candidate.get("finishReason")
        parts = _object(candidate.get("content")).get("parts")
        if isinstance(parts, list):
            for raw in parts:
                part = _object(raw)
                if isinstance(part.get("text"), str):
                    contents.append(
                        Content(type="text_reasoning", text=part["text"])
                        if part.get("thought") is True
                        else Content.from_text(part["text"])
                    )
                call = _object(part.get("functionCall"))
                if isinstance(call.get("name"), str):
                    call_id = str(call.get("id") or f"gemini-{len(contents)}")
                    contents.append(
                        Content.from_function_call(
                            call_id, call["name"], arguments=_arguments(call.get("args"))
                        )
                    )
    usage = _gemini_usage(body.get("usageMetadata"))
    if usage is not None:
        contents.append(usage)
    return ChatResponseUpdate(role="assistant", contents=contents, finish_reason=_finish(finish))


def _function_tools(options: Mapping[str, Any]) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    for tool in normalize_tools(options.get("tools") or []):
        if not isinstance(tool, FunctionTool):
            raise ProviderError("This provider supports function tools only.")
        values.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters(),
                },
            }
        )
    return values


def _provider_image(content: Content) -> InlineImage | None:
    try:
        return inline_image(content.type, content.uri, content.media_type)
    except ModelInputError as failure:
        raise ProviderError(str(failure)) from None


def _system_text(messages: Sequence[Message]) -> str:
    text: list[str] = []
    for message in messages:
        if message.role != "system":
            continue
        for content in message.contents:
            if _provider_image(content) is not None:
                raise ProviderError("Inline images are accepted in user messages only.")
        text.append(message.text)
    return "\n".join(text)


def _model_list(body: object) -> Sequence[ModelInfo]:
    data = _object(body).get("data")
    if not isinstance(data, list):
        raise from_malformed()
    return [
        ModelInfo(item["id"], item.get("owned_by"))
        for raw in data
        if isinstance(raw, dict)
        and isinstance((item := _object(raw)).get("id"), str)
        and (item.get("owned_by") is None or isinstance(item.get("owned_by"), str))
    ]


def _openai_usage(raw: object) -> Content | None:
    if not isinstance(raw, dict):
        return None
    usage = _object(raw)
    return Content(
        type="usage",
        usage_details={
            "input_token_count": _integer(usage.get("input_tokens")),
            "output_token_count": _integer(usage.get("output_tokens")),
            "reasoning_output_token_count": _integer(
                _object(usage.get("output_tokens_details")).get("reasoning_tokens")
            ),
            "cache_read_input_token_count": _integer(
                _object(usage.get("input_tokens_details")).get("cached_tokens")
            ),
        },
    )


def _anthropic_usage(raw: object) -> Content | None:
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


def _gemini_usage(raw: object) -> Content | None:
    if not isinstance(raw, dict):
        return None
    usage = _object(raw)
    return Content(
        type="usage",
        usage_details={
            "input_token_count": _integer(usage.get("promptTokenCount")),
            "output_token_count": _integer(usage.get("candidatesTokenCount")),
            "reasoning_output_token_count": _integer(usage.get("thoughtsTokenCount")),
            "cache_read_input_token_count": _integer(usage.get("cachedContentTokenCount")),
        },
    )


def _arguments(raw: object) -> Mapping[str, Any]:
    if isinstance(raw, Mapping):
        return cast("Mapping[str, Any]", raw)
    if isinstance(raw, str):
        value = json.loads(raw)
        if isinstance(value, dict):
            return cast("Mapping[str, Any]", value)
    return {}


def _result_text(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))


def _bearer(key: str) -> dict[str, str]:
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
    }


def _finish(value: object) -> Any:
    if not isinstance(value, str):
        return None
    return "stop" if value in ("end_turn", "STOP", "stop") else value


def _integer(value: object) -> int:
    return value if isinstance(value, int) else 0


def _object(value: object) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


_EXPECTED_FAILURES = (
    aiohttp.ClientError,
    OSError,
    UnicodeDecodeError,
    ValueError,
)
