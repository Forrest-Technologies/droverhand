"""Fixed-origin OpenAI, Venice, Anthropic, and Gemini clients."""

import json
import re
import time
from asyncio import CancelledError
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Mapping, Sequence
from contextlib import aclosing
from typing import Any, Literal, Self, cast
from urllib.parse import quote
from uuid import uuid4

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
    from_refusal,
    gemini_failure,
    gemini_rule,
    gemini_stream_failure,
    read_json,
    refusal_reason,
    respond,
    single_attempt,
    transport_failure,
    venice_retry_after,
    venice_rule,
)
from drover.providers.multimodal import InlineImage, ModelInputError, inline_image, inline_pdf
from drover.providers.openai_compatible import (
    ConnectionTest,
    ModelInfo,
    OpenAICompatibleChatClient,
    ProviderError,
    answer_lines,
    function_parameters,
)
from drover.providers.resilience import CircuitBreaker, breaker_for
from drover.providers.transport import SecureTransport

# ResponsesRules.Plan and PlanByCode: a ChatGPT plan signed in in the browser, or by code.
type Plan = Literal["browser", "code"]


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

    def _send(self, method: str, path: str, body: object | None, *, stream: bool = False) -> Any:
        return respond(
            self.transport.for_model_stream() if stream else self.transport,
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


# Existing connections can run before the next catalog refresh. Defaults from
# openai/codex@219674a394f68f29af6b2a10225c5bd176c9b74c, codex-rs/models-manager/models.json.
_PLAN_LEVELS = {"minimal", "low", "medium", "high", "xhigh", "max", "ultra"}
_PLAN_DEFAULTS = {
    "gpt-6.3-astra": "low",
    "gpt-6.2-sol": "low",
    "gpt-6.2-astra": "low",
    "gpt-6-astra": "low",
    "gpt-6.1-sol": "low",
    "gpt-6.1-terra": "low",
    "gpt-6-sol": "medium",
    "gpt-6-luna": "medium",
    "gpt-5.6-sol": "low",
    "gpt-5.6-terra": "medium",
    "gpt-5.6-luna": "medium",
    "gpt-5.5": "medium",
}


def plan_default_effort(model: str, capabilities: Mapping[str, object]) -> str | None:
    """An omitted effort can itself be rejected. Honor the effective catalog, including overrides."""
    if capabilities.get("reasoning") is False:
        return None
    levels = capabilities.get("reasoning_efforts")
    default = capabilities.get("default_reasoning_effort") or _PLAN_DEFAULTS.get(model)
    if not isinstance(default, str) or default not in _PLAN_LEVELS:
        return None
    if isinstance(levels, list) and not any(
        isinstance(level, str) and level.lower() == default for level in levels
    ):
        return None
    return default


# https://developers.openai.com/api/docs/guides/deployment-checklist
# These API models require Responses for tools and reject the "none" effort.
def openai_api_efforts(model: str) -> tuple[str, ...]:
    name = re.sub(r"-[0-9]{4}-[0-9]{2}-[0-9]{2}$", "", model)
    if name in {"gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.3-astra"}:
        return ("medium", "low", "high", "xhigh", "max")
    return ()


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
        plan: Plan | None = None,
        default_effort: str | None = None,
        api_efforts: tuple[str, ...] | None = None,
    ) -> None:
        if breaker is None and not retry_rate_limits:
            breaker = breaker_for("openai-plan", transport.url("/"), time.monotonic)
        super().__init__(transport, model, api_key, retries=retries, breaker=breaker)
        self._responses_path = responses_path
        self._models_path = models_path
        self._extra_headers = dict(extra_headers or {})
        self._retry_rate_limits = retry_rate_limits
        # ResponsesRules: None is a key's whole wire; a plan streams every call and is shaped as it requires.
        self._plan = plan
        self._api_efforts = api_efforts
        self._default_effort = api_efforts[0] if api_efforts else default_effort
        self._summary_refused = False
        self._effort_refused = False

    def _headers(self) -> dict[str, str]:
        return {**_bearer(self.api_key), **self._extra_headers}

    def _failure(self, status: int, body: object, headers: Mapping[str, str]) -> ProviderFailure:
        failure = compatible_failure(status, body, headers, compatible_retry_after(headers))
        if status == 400 and failure.kind == "rejected":
            field = _refused_reasoning(body)
            if field:
                return _ReasoningRefused(failure, field)
        return failure

    def _rule(self) -> Rule:
        return compatible_rule(rate_limits=self._retry_rate_limits)

    def _body(
        self, messages: Sequence[Message], options: Mapping[str, Any], *, stream: bool
    ) -> dict[str, object]:
        body = _responses_body(
            self.model,
            messages,
            options,
            stream=stream,
            # Optional reasoning summaries can be refused. A single attempt cannot
            # recover by dropping the field on a retry.
            summary=not self._summary_refused and not single_attempt.get(),
        )
        effort = None if self._effort_refused else options.get("reasoning_effort")
        if self._api_efforts is not None and effort not in self._api_efforts:
            effort = None
        effort = effort or self._default_effort
        if effort:
            body["reasoning"] = {**_object(body.get("reasoning")), "effort": effort}
        return body if self._plan is None else _plan_body(body, self._plan)

    async def _responses(self, body: dict[str, object]) -> AsyncIterator[ChatResponseUpdate]:
        try:
            async with aclosing(self._attempt(body)) as updates:
                async for update in updates:
                    yield update
            return
        except _ReasoningRefused as refused:
            reasoning = _object(body.get("reasoning"))
            if (
                single_attempt.get()
                or not reasoning
                or (refused.field == "summary" and "summary" not in reasoning)
            ):
                raise refused.failure from None
            # A summary alone can trigger the provider's implicit effort validation.
            self._summary_refused = True
            self._effort_refused |= refused.field == "effort"
            retry = body.copy()
            retry.pop("reasoning")
            if refused.field == "effort":
                if self._default_effort == reasoning.get("effort"):
                    self._default_effort = next(
                        (
                            level
                            for level in self._api_efforts or ()
                            if level in ("medium", "low") and level != reasoning.get("effort")
                        ),
                        None,
                    )
                if self._default_effort:
                    retry["reasoning"] = {"effort": self._default_effort}
            elif "effort" in reasoning:
                retry["reasoning"] = {"effort": reasoning["effort"]}
        try:
            async with aclosing(self._attempt(retry)) as updates:
                async for update in updates:
                    yield update
        except _ReasoningRefused as final:
            if not self._api_efforts or final.field != "effort":
                raise final.failure from None
            first = reasoning.get("effort", "omitted")
            second = _object(retry.get("reasoning")).get("effort", "omitted")
            detail = f"OpenAI API key effort attempts: {first}, {second}."
            raise ProviderFailure(
                final.kind,
                f"{final.message}. {detail}",
                status=final.status,
                reason=f"{final.reason or 'reasoning_effort'}. {detail}",
            ) from None

    async def _complete(
        self, messages: Sequence[Message], options: Mapping[str, Any]
    ) -> ChatResponse[Any]:
        body = self._body(messages, options, stream=self._plan is not None)
        return ChatResponse.from_updates([update async for update in self._responses(body)])

    def _stream(
        self, messages: Sequence[Message], options: Mapping[str, Any]
    ) -> AsyncIterator[ChatResponseUpdate]:
        return self._responses(self._body(messages, options, stream=True))

    async def _attempt(self, body: dict[str, object]) -> AsyncGenerator[ChatResponseUpdate]:
        if not body["stream"]:
            answer = _object(await self._json("POST", self._responses_path, body))
            if answer.get("status") == "failed" and not (
                single_attempt.get() and isinstance(answer.get("usage"), dict)
            ):
                raise _response_failure(
                    _object(answer.get("error")), starting=not answer.get("output")
                )
            yield _responses_update(answer)
            return
        completed = False
        starting = True
        try:
            async with self._send("POST", self._responses_path, body, stream=True) as response:
                async for data in _sse(response):
                    event = _object(json.loads(data))
                    kind = event.get("type")
                    if kind == "codex.rate_limits" and self._plan:
                        if self.transport.quotas:
                            self.transport.quotas.codex(event.get("rate_limits"))
                        continue
                    # Signed-in plans stream even a single answer. Keep the cost of
                    # an unfinished attempt without publishing its partial text.
                    if single_attempt.get() and kind in ("response.incomplete", "response.failed"):
                        usage = _openai_usage(_object(event.get("response")).get("usage"))
                        if usage is not None:
                            yield ChatResponseUpdate(
                                role="assistant",
                                contents=[usage],
                                finish_reason=_finish("incomplete"),
                            )
                            return
                    if kind in ("response.failed", "error"):
                        source = (
                            _object(event.get("response")) if kind == "response.failed" else event
                        )
                        error = _object(source.get("error")) or source
                        raise _response_failure(
                            error, starting=starting and not source.get("output")
                        )
                    # Only opening metadata can precede a replayable refusal.
                    if kind not in ("response.created", "response.in_progress"):
                        starting = False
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
                        sealed = item.get("encrypted_content")
                        if item.get("type") == "reasoning" and isinstance(sealed, str):
                            # The summary's words came as deltas; the sealed reasoning comes whole at the item's end.
                            yield ChatResponseUpdate(
                                role="assistant",
                                contents=[Content(type="text_reasoning", protected_data=sealed)],
                            )
                    elif kind == "response.completed":
                        completed = True
                        answer = _object(event.get("response"))
                        usage = _openai_usage(answer.get("usage"))
                        yield ChatResponseUpdate(
                            role="assistant",
                            contents=[] if usage is None else [usage],
                            finish_reason=_finish(
                                "stop" if _responses_finished(answer) else "incomplete"
                            ),
                        )
        except CancelledError:
            raise
        except ProviderError:
            raise
        except _EXPECTED_FAILURES as error:
            raise self._broken(error) from None
        if not completed:
            raise cut_short()

    async def list_models(self) -> Sequence[ModelInfo]:
        answer = await self._json("GET", self._models_path, None)
        return _model_list(answer) if self._plan is None else _plan_models(answer)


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


def _anthropic_info(item: dict[str, Any]) -> ModelInfo:
    thinking = _object(_object(item.get("capabilities")).get("thinking"))
    adaptive = _object(_object(thinking.get("types")).get("adaptive"))
    limit = _integer(item.get("max_tokens"))
    return ModelInfo(
        item["id"],
        reasoning_efforts=_listed_efforts(item),
        max_output_tokens=limit if limit > 0 else None,
        reasoning=adaptive.get("supported") is True,
    )


class AnthropicClient(FixedProviderClient):
    max_output_tokens: int | None = None
    reasoning: bool | None = None
    lookup_model = False

    async def _body(
        self, messages: Sequence[Message], options: Mapping[str, Any], *, stream: bool
    ) -> dict[str, object]:
        if self.lookup_model:
            entry = _object(
                await self._json("GET", f"/v1/models/{quote(self.model, safe='')}", None)
            )
            if entry.get("id") != self.model:
                raise from_malformed()
            info = _anthropic_info(entry)
            if info.max_output_tokens is not None:
                self.max_output_tokens = min(
                    self.max_output_tokens or info.max_output_tokens, info.max_output_tokens
                )
            self.reasoning = info.reasoning
            self.lookup_model = False
        if self.reasoning is False:
            options = {**options, "reasoning_effort": None}
        body = _anthropic_body(self.model, messages, options, stream=stream)
        if self.max_output_tokens is not None:
            body["max_tokens"] = min(
                self.max_output_tokens, options.get("max_tokens") or self.max_output_tokens
            )
        if self.reasoning:
            body["thinking"] = {"type": "adaptive", "display": "summarized"}
        return body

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
            "POST", "/v1/messages", await self._body(messages, options, stream=False)
        )
        return ChatResponse.from_updates([_anthropic_update(_object(answer))])

    async def _stream(
        self, messages: Sequence[Message], options: Mapping[str, Any]
    ) -> AsyncIterator[ChatResponseUpdate]:
        calls: dict[int, dict[str, str]] = {}
        counted: dict[str, int] = {}
        completed = False
        try:
            async with self._send(
                "POST",
                "/v1/messages",
                await self._body(messages, options, stream=True),
                stream=True,
            ) as response:
                async for data in _sse(response):
                    event = _object(json.loads(data))
                    kind = event.get("type")
                    if kind == "message_start":
                        # The input counts come at the start and the output at the end; each is the larger seen.
                        _count(counted, _object(event.get("message")).get("usage"))
                    elif kind == "content_block_start":
                        index = event.get("index")
                        block = _object(event.get("content_block"))
                        if isinstance(index, int) and block.get("type") == "tool_use":
                            calls[index] = {
                                "id": str(block.get("id") or ""),
                                "name": str(block.get("name") or ""),
                                "arguments": "",
                            }
                        elif block.get("type") == "redacted_thinking":
                            redacted = _anthropic_reasoning(block)
                            if redacted is not None:
                                yield ChatResponseUpdate(role="assistant", contents=[redacted])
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
                        elif delta.get("type") == "signature_delta" and isinstance(
                            delta.get("signature"), str
                        ):
                            # A streamed thinking block opens with an empty signature and gets its own at its end.
                            yield ChatResponseUpdate(
                                role="assistant",
                                contents=[
                                    Content(
                                        type="text_reasoning", protected_data=delta["signature"]
                                    )
                                ],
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
                        _count(counted, event.get("usage"))
                        usage = _anthropic_usage(counted) if counted else None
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
            data = root.get("data")
            if not isinstance(data, list):
                raise from_malformed()
            models.extend(
                _anthropic_info(item)
                for item in data
                if isinstance(item, dict) and isinstance(item.get("id"), str)
            )
            if len(models) > 10_000:
                raise from_limit("model list")
            last = root.get("last_id")
            if root.get("has_more") is not True or not isinstance(last, str) or last == after:
                return models
            after = last
        raise from_limit("model list")


# The model list only says whether thinking is supported. It does not list
# the levels. https://aistudio.google.com/docs/thinking#thinking-levels
_GEMINI_LEVELS: dict[str, tuple[str, ...]] = {
    "gemini-4-carbon": ("low", "medium", "high"),
    "gemini-4-neon": ("low", "medium", "high", "xhigh"),
    "gemini-helium": ("minimal", "low", "medium", "high", "xhigh"),
    "gemini-4-hydrogen": ("low", "medium", "high", "xhigh"),
    "gemini-3.8-flash": ("low", "medium", "high"),
    "gemini-3.6-flash": ("minimal", "low", "medium", "high"),
    "gemini-3.5-flash-lite": ("minimal", "low", "medium", "high"),
    "gemini-3.1-pro-preview": ("low", "medium", "high"),
    "gemini-3.1-flash-lite": ("minimal", "low", "medium", "high"),
    "gemini-nano-banana-3": ("minimal", "medium", "high"),
    "gemini-nano-banana-2.1": ("minimal", "medium", "high"),
    "gemini-3.1-flash-lite-image": ("minimal", "high"),
    "gemini-3-flash-preview": ("minimal", "low", "medium", "high"),
    "gemini-3-pro-preview": ("low", "high"),
    "gemini-2.5-flash-lite": ("low", "medium", "high"),
    "gemini-robotics-er-2-preview": ("minimal", "low", "medium", "high"),
}


def gemini_efforts(model: str) -> tuple[str, ...]:
    return _GEMINI_LEVELS.get(model, ())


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
                "POST", self._path(True), _gemini_body(messages, options), stream=True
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
                for raw in data:
                    item = _object(raw)
                    name = item.get("name")
                    if isinstance(name, str):
                        model = name.removeprefix("models/")
                        levels = () if item.get("thinking") is False else _GEMINI_LEVELS.get(model)
                        models.append(ModelInfo(model, reasoning_efforts=levels))
            if len(models) > 10_000:
                raise from_limit("model list")
            next_token = root.get("nextPageToken")
            if not isinstance(next_token, str) or not next_token or next_token == token:
                return models
            token = next_token
        raise from_limit("model list")


async def _sse(response: aiohttp.ClientResponse) -> AsyncIterator[str]:
    async for line in answer_lines(response):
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
    summary: bool = True,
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
        body["tools"] = [
            {
                "type": "function",
                **tool["function"],
                "parameters": function_parameters(tool["function"]["parameters"]),
            }
            for tool in tools
        ]
    form = _responses_format(options.get("response_format"))
    if form is not None:
        body["text"] = {"format": form}
    if summary:
        # ResponsesChatClient.ShapeRequest: a summary is asked for so reasoning has words; a model that does not
        # reason ignores it. No include: with store false each reasoning item carries encrypted_content by default.
        body["reasoning"] = {"summary": "auto"}
    return body


def _responses_format(raw: object) -> dict[str, object] | None:
    """The chat-completions shaped response_format as the Responses wire's text.format."""
    form = _object(raw)
    if form.get("type") == "json_object":
        return {"type": "json_object"}
    if form.get("type") != "json_schema":
        return None
    schema = _object(form.get("json_schema"))
    value: dict[str, object] = {
        "type": "json_schema",
        "name": schema.get("name") or "response",
        "schema": schema.get("schema") or {},
    }
    if isinstance(schema.get("strict"), bool):
        value["strict"] = schema["strict"]
    return value


def _responses_input(message: Message) -> list[dict[str, object]]:
    # Reasoning goes back only as the provider sealed it, ahead of the items it led to (ResponsesChatClient
    # .ToChatMessages): words with nothing sealed are for people, and with store false nothing matches them.
    values: list[dict[str, object]] = [
        {
            "type": "reasoning",
            "summary": [{"type": "summary_text", "text": content.text}] if content.text else [],
            "encrypted_content": content.protected_data,
        }
        for content in message.contents
        if content.type == "text_reasoning" and content.protected_data is not None
    ]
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


def _responses_finished(body: dict[str, Any]) -> bool:
    if body.get("status") not in (None, "completed"):
        return False
    output = body.get("output")
    if isinstance(output, list):
        for raw in output:
            item = _object(raw)
            if item.get("type") == "message" and item.get("status") not in (None, "completed"):
                return False
            blocks = item.get("content")
            if isinstance(blocks, list) and any(
                _object(block).get("type") == "refusal" for block in blocks
            ):
                return False
    return True


def _responses_update(body: dict[str, Any]) -> ChatResponseUpdate:
    contents: list[Content] = []
    finished = _responses_finished(body)
    output = body.get("output")
    if isinstance(output, list):
        for raw in output:
            item = _object(raw)
            if item.get("type") == "reasoning":
                reasoning = _response_reasoning(item)
                if reasoning is not None:
                    contents.append(reasoning)
                continue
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
    # An incomplete response still carries billable usage and may include partial text.
    return ChatResponseUpdate(
        role="assistant",
        contents=contents,
        finish_reason=_finish("stop" if finished else "incomplete"),
    )


def _response_reasoning(item: dict[str, Any]) -> Content | None:
    """A reasoning item: its summary's words, and the sealed reasoning that goes back unchanged."""
    summary = item.get("summary")
    words = (
        "".join(
            part["text"]
            for part in summary
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
        if isinstance(summary, list)
        else ""
    )
    sealed = item.get("encrypted_content")
    if not words and not isinstance(sealed, str):
        return None
    return Content(
        type="text_reasoning",
        text=words or None,
        protected_data=sealed if isinstance(sealed, str) else None,
    )


# PlanRequestShaping.refusedFields: "Unsupported fields: Omit ..." and the conversation link the plan also forbids.
_PLAN_REFUSED = (
    "background",
    "conversation",
    "max_output_tokens",
    "max_tool_calls",
    "metadata",
    "moderation",
    "multi_agent",
    "prompt",
    "prompt_cache_retention",
    "safety_identifier",
    "temperature",
    "top_logprobs",
    "top_p",
    "truncation",
    "user",
    "previous_response_id",
)
# PlanRequestShaping.ToolNamespace: the namespace a browser plan's function tools are offered in.
_PLAN_NAMESPACE = "drover"


def _plan_body(body: dict[str, object], plan: Plan) -> dict[str, object]:
    """PlanRequestShaping.ShapeBody: the request as a person's ChatGPT plan takes it."""
    for field in _PLAN_REFUSED:
        body.pop(field, None)
    body["store"] = False
    body["stream"] = True
    items = body.get("input")
    if isinstance(items, list):
        instructions = body.get("instructions")
        words: list[str] = [instructions] if isinstance(instructions, str) else []
        kept: list[object] = []
        for item in items:
            if isinstance(item, dict) and item.get("role") == "system" and "type" not in item:
                words.append(_plan_text(item.get("content")))
            else:
                kept.append(item)
        body["input"] = kept
        items = kept
        joined = "\n\n".join(word for word in words if word)
        if joined:
            body["instructions"] = joined
    if plan == "code":
        body.setdefault("instructions", "")
        body["include"] = ["reasoning.encrypted_content"]
        return body
    tools = body.get("tools")
    if isinstance(tools, list):
        functions = [tool for tool in tools if _object(tool).get("type") in ("function", "custom")]
        if functions:
            body["tools"] = [
                {
                    "type": "namespace",
                    "name": _PLAN_NAMESPACE,
                    "description": "The tools this bot may use.",
                    "tools": functions,
                },
                *(tool for tool in tools if tool not in functions),
            ]
            names = {_object(tool).get("name") for tool in functions}
            for item in items if isinstance(items, list) else []:
                call = _object(item)
                if call.get("type") == "function_call" and call.get("name") in names:
                    call["namespace"] = _PLAN_NAMESPACE
    return body


def _plan_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part["text"]
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


def _plan_models(body: object) -> Sequence[ModelInfo]:
    """OpenAIPlanProvider.ParseModels: the entries meant for a picker, in the provider's order."""
    models = _object(body).get("models")
    if not isinstance(models, list):
        raise from_malformed()
    seen: set[str] = set()
    listed: list[ModelInfo] = []
    for raw in models:
        model = _object(raw)
        slug = model.get("slug")
        if model.get("visibility") != "list" or not isinstance(slug, str) or not slug:
            continue
        if slug not in seen:
            seen.add(slug)
            levels = model.get("supported_reasoning_levels")
            efforts = None
            if isinstance(levels, list):
                efforts = tuple(
                    dict.fromkeys(
                        effort.strip().lower()
                        for level in levels
                        if isinstance(effort := _object(level).get("effort"), str)
                        and effort.strip()
                    )
                )
            raw_default = model.get("default_reasoning_level")
            default = raw_default.strip().lower() if isinstance(raw_default, str) else None
            if default not in _PLAN_LEVELS:
                default = None
            if efforts is None and default:
                efforts = (default,)
            listed.append(
                ModelInfo(slug, reasoning_efforts=efforts, default_reasoning_effort=default)
            )
    return listed


class _ReasoningRefused(ProviderFailure):
    def __init__(self, failure: ProviderFailure, field: str) -> None:
        self.field = field
        super().__init__(
            failure.kind,
            failure.message,
            retry_after=failure.retry_after,
            status=failure.status,
            reason=failure.reason,
        )
        self.failure = failure


def _response_failure(error: dict[str, Any], *, starting: bool) -> ProviderFailure:
    code = error.get("code") or error.get("type")
    failure = failure_for(code)
    if failure.kind != "rejected":
        return failure
    body = {"error": error}
    failure = failure.with_reason(refusal_reason(body))
    if (
        starting
        and error.get("param")
        and code
        in (
            "invalid_request_error",
            "unsupported_value",
            "unsupported_parameter",
            "invalid_value",
        )
    ):
        field = _refused_reasoning(body)
        if field:
            return _ReasoningRefused(failure, field)
    return failure


def _refused_reasoning(body: object) -> str | None:
    error = _object(_object(body).get("error"))
    param = error.get("param")
    if param in ("reasoning", "reasoning.effort", "reasoning_effort"):
        return "effort"
    if param in ("reasoning.summary", "reasoning_summary"):
        return "summary"
    message = error.get("message")
    if not param and isinstance(message, str):
        said = message.lower()
        if "reasoning.effort" in said or "reasoning_effort" in said:
            return "effort"
        if "reasoning.summary" in said or "reasoning summaries" in said:
            return "summary"
    return None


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
    form = _object(options.get("response_format"))
    if form.get("type") == "json_object":
        # AnthropicChatClient.RefuseWhatTheProviderCannotTake: JSON is given only to a schema.
        raise from_refusal(
            "This provider answers in JSON only to a schema. Turn off the JSON-only reply for this bot."
        )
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
    if form.get("type") == "json_schema":
        # The provider's schema request has no name: output_config.format with the schema alone.
        schema = _object(form.get("json_schema")).get("schema") or {}
        body["output_config"] = {"format": {"type": "json_schema", "schema": schema}}
    if effort := options.get("reasoning_effort"):
        body["output_config"] = {**_object(body.get("output_config")), "effort": effort}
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
        elif content.type == "text_reasoning":
            # Every thinking block goes back as it came; reasoning with no signature (words kept in a thread's
            # history) is left out, because the provider refuses an unsigned block.
            if message.role == "assistant" and content.protected_data:
                blocks.append(
                    {"type": "redacted_thinking", "data": content.protected_data}
                    if (content.additional_properties or {}).get(_REDACTED)
                    else {
                        "type": "thinking",
                        "thinking": content.text or "",
                        "signature": content.protected_data,
                    }
                )
        elif (pdf := _provider_pdf(content)) is not None:
            if message.role != "user":
                raise ProviderError("Files are accepted in user messages only.")
            blocks.append(
                {
                    "type": "document",
                    "source": {"type": "base64", "media_type": "application/pdf", "data": pdf},
                }
            )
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
            elif block.get("type") in ("thinking", "redacted_thinking"):
                reasoning = _anthropic_reasoning(block)
                if reasoning is not None:
                    contents.append(reasoning)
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
    # GeminiRequest.Contents: each response names the call it answers, and turns of one role are one turn.
    names = {
        content.call_id: content.name
        for message in messages
        for content in message.contents
        if content.type == "function_call" and content.call_id and content.name
    }
    turns: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "system":
            continue
        for value in _gemini_message(message, names):
            if turns and turns[-1]["role"] == value["role"]:
                turns[-1]["parts"].extend(value["parts"])
            else:
                turns.append(value)
    body: dict[str, object] = {"contents": turns}
    system = _system_text(messages)
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    generation: dict[str, object] = {}
    if options.get("temperature") is not None:
        generation["temperature"] = options["temperature"]
    if options.get("max_tokens") is not None:
        generation["maxOutputTokens"] = options["max_tokens"]
    if effort := options.get("reasoning_effort"):
        generation["thinkingConfig"] = {
            "thinkingLevel": "XHIGH" if effort == "max" else str(effort).upper()
        }
    form = _object(options.get("response_format"))
    if form.get("type") in ("json_object", "json_schema"):
        generation["responseMimeType"] = "application/json"
    if form.get("type") == "json_schema":
        # The provider's schema request has no name.
        generation["responseJsonSchema"] = _object(form.get("json_schema")).get("schema") or {}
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


# GeminiReply.MadeUpPrefix: the id made here for a call the provider gave none, never sent back.
_MADE_UP = "gemini-call-"


def _gemini_message(message: Message, names: Mapping[str, str]) -> list[dict[str, Any]]:
    parts: list[dict[str, object]] = []
    # GeminiRequest.ModelParts: a thought signature goes back on the part it came before, unchanged and in order.
    signature: str | None = None
    for content in message.contents:
        part: dict[str, object] | None = None
        if content.type == "text_reasoning":
            if message.role == "assistant" and content.protected_data:
                signature = content.protected_data
            continue
        if content.type == "text" and content.text:
            part = {"text": content.text}
        elif (image := _provider_image(content)) is not None:
            if message.role != "user":
                raise ProviderError("Inline images are accepted in user messages only.")
            part = {"inlineData": {"mimeType": image.media_type, "data": image.encoded}}
        elif content.type == "function_call":
            call: dict[str, object] = {"name": content.name, "args": content.arguments}
            if content.call_id and not content.call_id.startswith(_MADE_UP):
                call["id"] = content.call_id
            part = {"functionCall": call}
        elif content.type == "function_result":
            answer: dict[str, object] = {
                "name": content.name or names.get(content.call_id or "", "tool"),
                "response": content.result
                if isinstance(content.result, dict)
                else {"result": content.result},
            }
            if content.call_id and not content.call_id.startswith(_MADE_UP):
                answer["id"] = content.call_id
            part = {"functionResponse": answer}
        if part is None:
            continue
        if signature is not None and message.role == "assistant":
            part["thoughtSignature"] = signature
            signature = None
        parts.append(part)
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
                signature = part.get("thoughtSignature")
                sealed = signature if isinstance(signature, str) and signature else None
                text = part.get("text")
                if part.get("thought") is True:
                    contents.append(
                        Content(
                            type="text_reasoning",
                            text=text if isinstance(text, str) else None,
                            protected_data=sealed,
                        )
                    )
                    continue
                if sealed is not None:
                    # GeminiReply.AddPart: the signature comes directly before the content of its part.
                    contents.append(Content(type="text_reasoning", protected_data=sealed))
                call = _object(part.get("functionCall"))
                if isinstance(call.get("name"), str):
                    call_id = call.get("id")
                    contents.append(
                        Content.from_function_call(
                            call_id
                            if isinstance(call_id, str) and call_id
                            else f"{_MADE_UP}{uuid4().hex}",
                            call["name"],
                            arguments=_arguments(call.get("args")),
                        )
                    )
                elif isinstance(text, str) and text:
                    contents.append(Content.from_text(text))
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


def _provider_pdf(content: Content) -> str | None:
    try:
        return inline_pdf(content.type, content.uri, content.media_type)
    except ModelInputError as failure:
        raise ProviderError(str(failure)) from None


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


def _listed_efforts(item: dict[str, Any]) -> tuple[str, ...] | None:
    # Anthropic lists a support flag per level. Venice lists the choices in the model spec.
    effort = _object(_object(item.get("capabilities")).get("effort"))
    levels = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
    if effort.get("supported") is True:
        return tuple(
            level for level in levels if _object(effort.get(level)).get("supported") is True
        )
    capabilities = _object(_object(item.get("model_spec")).get("capabilities"))
    options = capabilities.get("reasoningEffortOptions")
    if capabilities.get("supportsReasoningEffort") is True and isinstance(options, list):
        return tuple(level for level in levels if level in options)
    return None


def _model_list(body: object) -> Sequence[ModelInfo]:
    data = _object(body).get("data")
    if not isinstance(data, list):
        raise from_malformed()
    return [
        ModelInfo(item["id"], item.get("owned_by"), reasoning_efforts=_listed_efforts(item))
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


# Marks reasoning whose words the provider withheld, so it goes back as redacted_thinking.
_REDACTED = "reasoning_not_available"


def _anthropic_reasoning(block: dict[str, Any]) -> Content | None:
    """A thinking block with its signature, or a redacted one with its data, to send back unchanged."""
    if block.get("type") == "redacted_thinking":
        data = block.get("data")
        if not isinstance(data, str) or not data:
            return None
        return Content(
            type="text_reasoning", protected_data=data, additional_properties={_REDACTED: True}
        )
    words = block.get("thinking")
    signature = block.get("signature")
    if not isinstance(words, str):
        return None
    return Content(
        type="text_reasoning",
        text=words,
        protected_data=signature if isinstance(signature, str) and signature else None,
    )


def _count(counted: dict[str, int], raw: object) -> None:
    """AnthropicChatClient.Merge: each count is the larger of what the stream has said."""
    for name, value in _object(raw).items():
        if isinstance(value, int) and not isinstance(value, bool):
            counted[name] = max(value, counted.get(name, 0))


def _anthropic_usage(raw: object) -> Content | None:
    """Usage in DroverHand's meaning: input is every input token, cache reads and writes included, and the cache
    reads are the cached input (AnthropicChatClient.RenameCacheWrites)."""
    if not isinstance(raw, dict):
        return None
    usage = _object(raw)
    read = _integer(usage.get("cache_read_input_tokens"))
    written = _integer(usage.get("cache_creation_input_tokens"))
    return Content(
        type="usage",
        usage_details={
            "input_token_count": _integer(usage.get("input_tokens")) + read + written,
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
            "output_token_count": _integer(usage.get("candidatesTokenCount"))
            + _integer(usage.get("thoughtsTokenCount")),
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
