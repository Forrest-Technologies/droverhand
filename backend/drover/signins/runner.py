"""Microsoft Agent Framework client for a signed-in Claude runner profile."""

import json
from asyncio import CancelledError
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from datetime import UTC, datetime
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

from drover.providers import ConnectionTest, ModelInfo
from drover.providers.failures import (
    ProviderFailure,
    from_limit,
    from_malformed,
    from_refusal,
    from_status,
    from_timeout,
)
from drover.providers.quotas import Quotas, reset_time
from drover.providers.transport import SecureTransport

# ClaudeRunner.Missing, in this server's setting names: a platform starts no runner for you.
RUNNER_MISSING = (
    "The Claude plan needs the Claude runner, and this server has none set up. Set "
    "DROVER_CLAUDE_RUNNER_URL and DROVER_CLAUDE_RUNNER_SECRET, then start the runner."
)
# ClaudeRunner.NotReached and ClaudeRunner.SecretRefused, in this server's setting names.
RUNNER_NOT_REACHED = (
    "The Claude runner could not be reached. Check that it is running and that "
    "DROVER_CLAUDE_RUNNER_URL points to it."
)
RUNNER_REFUSED = (
    "The Claude runner refused this server's secret. Give the server the same secret the "
    "runner was started with."
)
# ClaudeCodeProvider.SignedOut: the profile the sign-in named is gone from the runner.
SIGNED_OUT = (
    "Claude Code is no longer signed in for this sign-in key. Sign in with your Claude plan again."
)
PLAN_LIMIT = "This Claude plan has reached a usage limit. Try again when it resets."
ENDED_WITHOUT_REPLY = "Claude ended the turn without a reply."
# ClaudeCodeStream.DefaultWait: the wait when the tool names none.
DEFAULT_WAIT_SECONDS = 30.0
# ClaudeCodeTurn.ToolPrefix and the bound on one tool call's arguments.
TOOL_PREFIX = "mcp__drover__"
MOST_TOOL_ARGUMENT_CHARS = 1024 * 1024
MOST_LINE_BYTES = 8 * 1024 * 1024
MOST_ANSWER_BYTES = 32 * 1024 * 1024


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
        stream = _Stream(self._model, names, getattr(self._transport, "quotas", None))
        try:
            async with self._transport.stream(
                "POST",
                f"/v1/profiles/{self._profile}/turns",
                headers=self._headers(),
                body=body,
            ) as response:
                if response.status >= 300:
                    raise _turn_failure(response.status)
                total = 0
                async for line in response.content:
                    total += len(line)
                    if len(line) > MOST_LINE_BYTES or total > MOST_ANSWER_BYTES:
                        raise ProviderFailure(
                            "rejected",
                            "The Claude runner's answer is larger than this server takes.",
                        )
                    for update in stream.read(line):
                        yield update
                    if stream.finished:
                        # The tool would go on to refuse a tool call itself; the call is
                        # DroverHand's to run, so the turn ends here and closing the answer
                        # stops the tool (ClaudeCodeChatClient).
                        return
        except CancelledError:
            raise
        except ProviderFailure:
            raise
        except TimeoutError:
            raise from_timeout() from None
        except (aiohttp.ClientError, OSError, UnicodeDecodeError):
            raise ProviderFailure("unreachable", RUNNER_NOT_REACHED) from None
        stream.end()

    async def list_models(self) -> Sequence[ModelInfo]:
        try:
            response = await self._transport.request_json(
                "GET",
                f"/v1/profiles/{self._profile}/models",
                headers=self._headers(),
            )
        except TimeoutError:
            raise from_timeout() from None
        except (aiohttp.ClientError, OSError):
            raise ProviderFailure("unreachable", RUNNER_NOT_REACHED) from None
        except ValueError:
            raise from_malformed() from None
        if response.status >= 300:
            raise _turn_failure(response.status)
        if not isinstance(response.body, dict):
            raise from_malformed()
        models = response.body.get("models")
        if not isinstance(models, list):
            raise from_malformed()
        return [
            ModelInfo(item["value"])
            for raw in models
            if isinstance(raw, dict) and isinstance((item := _object(raw)).get("value"), str)
        ]

    async def test_connection(self) -> ConnectionTest:
        try:
            models = await self.list_models()
        except ProviderFailure as failure:
            return ConnectionTest(False, failure.message)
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


class _Stream:
    """ClaudeCodeStream: one turn's lines as updates, and the failures in this server's words.

    A turn ends at the first ``message_stop``, before the tool refuses a tool call itself. A
    plan limit (``rate_limit_event``), a failed reply (an ``assistant`` line with an ``error``)
    and a ``result`` with no reply are failures the tool named; none carries what the tool
    printed.
    """

    def __init__(self, model: str, names: Mapping[str, str], quotas: Quotas | None = None) -> None:
        self._quotas = quotas
        self._model = model
        self._names = names
        self._blocks: dict[int, dict[str, str]] = {}
        self._begun = False
        self._input: int | None = None
        self._read: int | None = None
        self._written: int | None = None
        self._output: int | None = None
        self._stop: str | None = None
        self._resets: datetime | None = None
        self.finished = False

    def read(self, line: bytes) -> list[ChatResponseUpdate]:
        if self.finished or not line.strip():
            return []
        try:
            value = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise from_malformed() from None
        message = _object(value)
        kind = message.get("type")
        if kind == "stream_event":
            return self._event(_object(message.get("event")))
        if kind == "rate_limit_event":
            return self._limit(_object(message.get("rate_limit_info")))
        if kind == "assistant":
            return self._failed(message)
        if kind == "result":
            return self._result(message)
        return []

    def end(self) -> None:
        if not self.finished:
            raise ProviderFailure(
                "unreachable",
                "The Claude runner ended the turn before Claude replied. Try again.",
            )

    def _event(self, event: Mapping[str, Any]) -> list[ChatResponseUpdate]:
        kind = event.get("type")
        if kind == "message_start":
            if self._begun:
                # One turn is one reply. A second would repeat what was already streamed.
                raise ProviderFailure(
                    "unreachable", "The Claude runner sent a second reply in one turn. Try again."
                )
            self._begun = True
            self._count(_object(event.get("message")).get("usage"))
            return []
        if kind == "content_block_start":
            block = _object(event.get("content_block"))
            index = event.get("index")
            index = index if isinstance(index, int) else len(self._blocks)
            self._blocks[index] = {
                "type": str(block.get("type") or ""),
                "id": str(block.get("id") or ""),
                "name": str(block.get("name") or ""),
                "arguments": "",
            }
            text = block.get("text")
            if block.get("type") == "text" and isinstance(text, str) and text:
                return [ChatResponseUpdate(role="assistant", contents=[Content.from_text(text)])]
            return []
        if kind == "content_block_delta":
            delta = _object(event.get("delta"))
            text = delta.get("text")
            if delta.get("type") == "text_delta" and isinstance(text, str) and text:
                return [ChatResponseUpdate(role="assistant", contents=[Content.from_text(text)])]
            index = event.get("index")
            partial = delta.get("partial_json")
            held = self._blocks.get(index) if isinstance(index, int) else None
            if held is not None and isinstance(partial, str):
                held["arguments"] += partial
                if len(held["arguments"]) > MOST_TOOL_ARGUMENT_CHARS:
                    raise from_limit("tool call")
            return []
        if kind == "content_block_stop":
            index = event.get("index")
            if not isinstance(index, int) or index not in self._blocks:
                return []
            block = self._blocks.pop(index)
            if block["type"] != "tool_use" or not block["id"] or not block["name"]:
                return []
            called = block["name"].removeprefix(TOOL_PREFIX)
            name = self._names.get(called)
            if name is None:
                raise from_refusal("Claude asked for a tool this bot was not offered.")
            return [
                ChatResponseUpdate(
                    role="assistant",
                    contents=[
                        Content.from_function_call(
                            block["id"], name, arguments=_arguments(block["arguments"])
                        )
                    ],
                )
            ]
        if kind == "message_delta":
            stop = _object(event.get("delta")).get("stop_reason")
            self._stop = stop if isinstance(stop, str) else self._stop
            self._count(event.get("usage"))
            return []
        if kind == "message_stop":
            self.finished = True
            return [self._final()]
        if kind == "error":
            raise self._failure(_object(event.get("error")).get("type"), None, None)
        return []

    def _limit(self, info: Mapping[str, Any]) -> list[ChatResponseUpdate]:
        if self._quotas:
            self._quotas.claude(info)
        resets = info.get("resetsAt")
        if isinstance(resets, int):
            self._resets = reset_time(resets)
        if info.get("status") == "rejected":
            raise self._plan_limit()
        return []

    def _failed(self, message: Mapping[str, Any]) -> list[ChatResponseUpdate]:
        error = message.get("error")
        if not isinstance(error, str):
            return []
        if error == "max_output_tokens":
            self._stop = "max_tokens"
            return []
        content = _object(message.get("message")).get("content")
        said = (
            "".join(str(_object(block).get("text") or "") for block in content)
            if isinstance(content, list)
            else ""
        )
        raise self._failure(error, message.get("api_error"), said)

    def _result(self, result: Mapping[str, Any]) -> list[ChatResponseUpdate]:
        if self.finished:
            return []
        if self._stop is not None:
            self.finished = True
            return [self._final()]
        status = result.get("api_error_status")
        if isinstance(status, int):
            raise from_status(status, DEFAULT_WAIT_SECONDS if status == 429 else None)
        raise ProviderFailure("rejected", ENDED_WITHOUT_REPLY)

    def _failure(self, error: object, api_error: object, said: object) -> ProviderFailure:
        kind = error if isinstance(error, str) else ""
        named = api_error if isinstance(api_error, str) else ""
        if named == "message_over_context_limit" or (
            kind in ("invalid_request_error", "invalid_request")
            and isinstance(said, str)
            and "too long" in said.lower()
        ):
            return ProviderFailure(
                "too_long", "The conversation is too long for this Claude model."
            )
        if named == "usage_limit_reached":
            return self._plan_limit()
        if kind in ("authentication_failed", "oauth_org_not_allowed", "authentication_error"):
            return ProviderFailure("invalid_key", SIGNED_OUT, status=401)
        if kind in ("rate_limit", "rate_limit_error"):
            return self._plan_limit()
        if kind in ("overloaded", "overloaded_error"):
            return ProviderFailure(
                "retry_later",
                "Claude is overloaded right now. Try again in a moment.",
                retry_after=DEFAULT_WAIT_SECONDS,
            )
        if kind == "billing_error":
            return ProviderFailure(
                "out_of_credit",
                "Claude says this plan has no usage left for the request, or its billing "
                "needs attention. Check the plan at claude.ai.",
            )
        if kind in ("server_error", "api_error"):
            return ProviderFailure("unreachable", "Claude failed on its side. Try again shortly.")
        if kind in ("model_not_found", "not_found_error"):
            return ProviderFailure(
                "rejected", f"Claude does not offer the model {self._model} on this plan."
            )
        if kind in ("account_on_hold", "verification_required"):
            return ProviderFailure(
                "rejected",
                "Claude has put this account on hold or needs it verified. Check the account "
                "at claude.ai.",
            )
        return from_refusal("Claude refused the request.")

    def _plan_limit(self) -> ProviderFailure:
        wait = DEFAULT_WAIT_SECONDS
        if self._resets is not None:
            left = (self._resets - datetime.now(UTC)).total_seconds()
            if left > 0:
                wait = left
        return ProviderFailure("retry_later", PLAN_LIMIT, retry_after=wait, status=429)

    def _count(self, usage: object) -> None:
        value = _object(usage)
        read = _integer(value.get("cache_read_input_tokens")) or 0
        written = _integer(value.get("cache_creation_input_tokens")) or 0
        input_tokens = _integer(value.get("input_tokens"))
        if input_tokens is not None:
            self._input = input_tokens
            self._read = read
            self._written = written
        output = _integer(value.get("output_tokens"))
        if output is not None:
            self._output = output

    def _final(self) -> ChatResponseUpdate:
        contents: list[Content] = []
        if self._input is not None or self._output is not None:
            contents.append(
                Content(
                    type="usage",
                    usage_details={
                        "input_token_count": (self._input or 0)
                        + (self._read or 0)
                        + (self._written or 0),
                        "output_token_count": self._output or 0,
                        "cache_read_input_token_count": self._read or 0,
                        "cache_creation_input_token_count": self._written or 0,
                    },
                )
            )
        return ChatResponseUpdate(
            role="assistant", contents=contents, finish_reason=_finish(self._stop)
        )


def _turn_failure(status: int) -> ProviderFailure:
    """ClaudeCodeChatClient.Check: the runner's answer as a failure, before any turn line."""
    if status == 401:
        return ProviderFailure("unreachable", RUNNER_REFUSED, status=401)
    if status == 404:
        return ProviderFailure("invalid_key", SIGNED_OUT, status=401)
    if status == 400:
        return from_refusal("The Claude runner refused the turn as malformed.")
    if status == 503:
        return ProviderFailure(
            "retry_later",
            "The Claude runner is busy with other turns. Try again shortly.",
            retry_after=5.0,
            status=503,
        )
    return from_status(status)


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
            raise from_refusal("The Claude runner takes function tools only.")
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


def _arguments(raw: str) -> Mapping[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        raise from_malformed() from None
    return cast("Mapping[str, Any]", value) if isinstance(value, dict) else {}


def _finish(raw: object) -> Any:
    if raw == "tool_use":
        return "tool_calls"
    if raw in ("max_tokens", "model_context_window_exceeded"):
        return "length"
    if raw == "refusal":
        return "content_filter"
    return "stop"


def _integer(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _object(value: object) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}
