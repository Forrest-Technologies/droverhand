"""What every model provider adapter must do: a port of
tests/Drover.Adapters.Conformance/ModelProviderConformance.cs, with ConformanceClaims.cs,
ConformanceScenarios.cs, ProviderUnderTest.cs and ChatWire.cs.

An adapter's rig builds its chat client aimed at a local server that replays the recorded answers in
tests/Drover.Adapters.Tests/Fixtures/<provider>/<scenario>.json, the files the .NET suites read. The
suite asks each adapter the scenarios its claims list (``scenarios_for``): an optional feature's
scenario is listed only where it is claimed, as the .NET suite returns early where it is not.

Ported in part, because the Python adapters have no such API (the owner decides whether to add it):

- Lists_the_models_the_connection_offers: Python's ``ModelInfo`` has no display name, so only the
  ids are checked (present, unique, the test model among them).
- Claims_optional_features_only_where_the_model_record_says_so: not ported. ``ModelInfo`` carries
  no capabilities, so there is no model record to hold a claim against.
- Test_connection_succeeds_with_a_working_key and Reports_an_invalid_key_when_testing_the_connection:
  ``ConnectionTest`` has no failure kind, so the kind is not checked; success and the words are.
- A_bot_set_to_structured_output_asks_for_a_json_object_and_any_other_bot_does_not: Python has no
  ModelSettings on the client; a bot's JSON-only setting reaches an adapter as the chat-completions
  shaped ``response_format`` option ``{"type": "json_object"}`` (the shape drover/agents/watch.py
  uses for a schema), so that is what the suite sends.
- A_provider_describes_itself_with_a_kind_a_name_and_rules_that_match_its_behavior: Python adapters
  have no descriptor, kind or fixed-address property. Only the key rule is held, through the path
  Python builds a client by (``ProviderClientFactory``); see ``a_provider_without_a_key_follows_its_key_rule``.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, fields
from enum import StrEnum
from typing import Any, Protocol

import pytest
from agent_framework import ChatResponse, Content, FunctionTool, Message
from conformance_http import Sent

from drover.providers.failures import ProviderFailure

GREETING_PROMPT = "Say hello."
WEATHER_PROMPT = "What is the weather in Paris?"
STRUCTURED_PROMPT = "Report the weather in Paris."
REASONING_PROMPT = "What is 15 percent of 240?"
PDF_PROMPT = "What does this document say?"
# A one-page PDF with nothing on it. Its bytes only need to reach the wire unchanged.
SAMPLE_PDF = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>"
    b"endobj 3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 100]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
)
WEATHER_SCHEMA = {
    "type": "object",
    "properties": {"city": {"type": "string"}, "summary": {"type": "string"}},
}


class Scenario(StrEnum):
    """ConformanceScenarios: the fixture each scenario is served from."""

    LIST_MODELS = "list_models"
    TEST_CONNECTION = "test_connection"
    PLAIN_REPLY = "plain_reply"
    STREAMING = "streaming"
    TOOL_CALL = "tool_call"
    STRUCTURED_OUTPUT = "structured_output"
    REASONING_TEXT = "reasoning_text"
    PROTECTED_REASONING = "protected_reasoning"
    CACHED_USAGE = "cached_usage"
    PDF_INPUT = "pdf_input"
    RATE_LIMITED = "rate_limited"
    INVALID_KEY = "invalid_key"
    CONTEXT_LENGTH_EXCEEDED = "context_length_exceeded"


@dataclass(frozen=True, slots=True)
class Claims:
    """ConformanceClaims: the optional features an adapter says its test model has."""

    structured_output: bool
    reasoning_text: bool
    protected_reasoning: bool
    cached_usage: bool
    json_object: bool = True
    """The provider answers in JSON with no schema. Where it does not, a JSON-only request is
    refused in words before anything is sent. Checked both ways, so it gates no scenario."""
    pdf_input: bool = False


class StructuredKind(StrEnum):
    NONE = "none"
    JSON_OBJECT = "json_object"
    JSON_SCHEMA = "json_schema"


@dataclass(frozen=True, slots=True)
class StructuredFormat:
    kind: StructuredKind
    schema_name: str | None = None


def _body(request: Sent) -> dict[str, Any]:
    if not request.body:
        return {}
    value = json.loads(request.body)
    return value if isinstance(value, dict) else {}


class Wire(Protocol):
    """IChatWire: how one wire format carries what the suite checks."""

    names_schemas: bool

    def is_model_call(self, request: Sent) -> bool: ...

    def sent_tool_names(self, request: Sent) -> list[str]: ...

    def sent_tool_result(self, request: Sent, call_id: str) -> str | None: ...

    def sent_structured_format(self, request: Sent) -> StructuredFormat: ...

    def sent_protected_reasoning(self, request: Sent) -> list[str]: ...

    def sent_pdfs(self, request: Sent) -> list[str]: ...


class ChatCompletionsWire:
    """ChatCompletionsWire: POST .../chat/completions with messages."""

    names_schemas = True

    def is_model_call(self, request: Sent) -> bool:
        return request.path.endswith("/chat/completions")

    def sent_tool_names(self, request: Sent) -> list[str]:
        return [tool["function"]["name"] for tool in _body(request).get("tools", [])]

    def sent_tool_result(self, request: Sent, call_id: str) -> str | None:
        found = [
            message["content"]
            for message in _body(request)["messages"]
            if message.get("role") == "tool" and message.get("tool_call_id") == call_id
        ]
        assert len(found) <= 1
        return found[0] if found else None

    def sent_structured_format(self, request: Sent) -> StructuredFormat:
        form = _body(request).get("response_format")
        if not isinstance(form, dict):
            return StructuredFormat(StructuredKind.NONE)
        if form.get("type") == "json_schema":
            return StructuredFormat(StructuredKind.JSON_SCHEMA, form["json_schema"]["name"])
        if form.get("type") == "json_object":
            return StructuredFormat(StructuredKind.JSON_OBJECT)
        return StructuredFormat(StructuredKind.NONE)

    def sent_protected_reasoning(self, request: Sent) -> list[str]:
        return []

    def sent_pdfs(self, request: Sent) -> list[str]:
        return []


class ResponsesWire:
    """Support/ResponsesWire.cs: POST .../responses with input items."""

    names_schemas = True

    def is_model_call(self, request: Sent) -> bool:
        return request.path.endswith("/responses")

    def sent_tool_names(self, request: Sent) -> list[str]:
        return [
            tool["name"]
            for tool in _body(request).get("tools", [])
            if tool.get("type") == "function"
        ]

    @staticmethod
    def items(request: Sent, kind: str) -> list[dict[str, Any]]:
        listed = _body(request).get("input")
        if not isinstance(listed, list):
            return []
        return [item for item in listed if isinstance(item, dict) and item.get("type") == kind]

    def sent_tool_result(self, request: Sent, call_id: str) -> str | None:
        found = [
            item["output"]
            for item in self.items(request, "function_call_output")
            if item.get("call_id") == call_id
        ]
        assert len(found) <= 1
        return found[0] if found else None

    def sent_structured_format(self, request: Sent) -> StructuredFormat:
        text = _body(request).get("text")
        form = text.get("format") if isinstance(text, dict) else None
        if not isinstance(form, dict):
            return StructuredFormat(StructuredKind.NONE)
        if form.get("type") == "json_schema":
            return StructuredFormat(StructuredKind.JSON_SCHEMA, form.get("name"))
        if form.get("type") == "json_object":
            return StructuredFormat(StructuredKind.JSON_OBJECT)
        return StructuredFormat(StructuredKind.NONE)

    def sent_protected_reasoning(self, request: Sent) -> list[str]:
        return [
            item["encrypted_content"]
            for item in self.items(request, "reasoning")
            if isinstance(item.get("encrypted_content"), str)
        ]

    def sent_pdfs(self, request: Sent) -> list[str]:
        return []


class PlanWire(ResponsesWire):
    """Support/PlanWire.cs: the Responses wire as a ChatGPT plan takes it, function tools grouped
    in a namespace."""

    def sent_tool_names(self, request: Sent) -> list[str]:
        return [
            tool["name"]
            for group in _body(request).get("tools", [])
            if group.get("type") == "namespace"
            for tool in group.get("tools", [])
        ]


class AnthropicWire:
    """Support/AnthropicWire.cs: POST /v1/messages with content blocks."""

    names_schemas = False

    def is_model_call(self, request: Sent) -> bool:
        return request.path.endswith("/v1/messages")

    @staticmethod
    def blocks(request: Sent, *kinds: str) -> list[dict[str, Any]]:
        return [
            block
            for message in _body(request).get("messages", [])
            if isinstance(message.get("content"), list)
            for block in message["content"]
            if block.get("type") in kinds
        ]

    def sent_tool_names(self, request: Sent) -> list[str]:
        return [tool["name"] for tool in _body(request).get("tools", [])]

    def sent_tool_result(self, request: Sent, call_id: str) -> str | None:
        found = [
            block["content"]
            if isinstance(block["content"], str)
            else "".join(part["text"] for part in block["content"])
            for block in self.blocks(request, "tool_result")
            if block.get("tool_use_id") == call_id
        ]
        assert len(found) <= 1
        return found[0] if found else None

    def sent_structured_format(self, request: Sent) -> StructuredFormat:
        config = _body(request).get("output_config")
        form = config.get("format") if isinstance(config, dict) else None
        if isinstance(form, dict) and form.get("type") == "json_schema":
            return StructuredFormat(StructuredKind.JSON_SCHEMA)
        return StructuredFormat(StructuredKind.NONE)

    def sent_protected_reasoning(self, request: Sent) -> list[str]:
        return [
            block["signature"] if block["type"] == "thinking" else block["data"]
            for block in self.blocks(request, "thinking", "redacted_thinking")
        ]

    def sent_pdfs(self, request: Sent) -> list[str]:
        return [
            block["source"]["data"]
            for block in self.blocks(request, "document")
            if block["source"].get("type") == "base64"
            and block["source"].get("media_type") == "application/pdf"
        ]


class GeminiWire:
    """Support/GeminiWire.cs: POST .../models/{model}:generateContent with contents of parts."""

    names_schemas = False

    def is_model_call(self, request: Sent) -> bool:
        return request.path.endswith((":generateContent", ":streamGenerateContent"))

    @staticmethod
    def parts(request: Sent) -> list[dict[str, Any]]:
        return [part for content in _body(request).get("contents", []) for part in content["parts"]]

    def sent_tool_names(self, request: Sent) -> list[str]:
        return [
            declaration["name"]
            for tool in _body(request).get("tools", [])
            for declaration in tool["functionDeclarations"]
        ]

    def sent_tool_result(self, request: Sent, call_id: str) -> str | None:
        found = [
            part["functionResponse"]["response"]["result"]
            for part in self.parts(request)
            if isinstance(part.get("functionResponse"), dict)
            and part["functionResponse"].get("id") == call_id
        ]
        assert len(found) <= 1
        return found[0] if found else None

    def sent_structured_format(self, request: Sent) -> StructuredFormat:
        config = _body(request).get("generationConfig")
        if not isinstance(config, dict) or config.get("responseMimeType") != "application/json":
            return StructuredFormat(StructuredKind.NONE)
        if "responseJsonSchema" in config:
            return StructuredFormat(StructuredKind.JSON_SCHEMA)
        return StructuredFormat(StructuredKind.JSON_OBJECT)

    def sent_protected_reasoning(self, request: Sent) -> list[str]:
        return [
            part["thoughtSignature"] for part in self.parts(request) if "thoughtSignature" in part
        ]

    def sent_pdfs(self, request: Sent) -> list[str]:
        return []


class ChatClient(Protocol):
    def get_response(self, messages: Any, *, stream: bool = ..., options: Any = ...) -> Any: ...

    async def list_models(self) -> Any: ...

    async def test_connection(self) -> Any: ...


@dataclass(frozen=True)
class ProviderUnderTest:
    """ProviderUnderTest: a client wired to the scenario's recorded answers, and what it has sent."""

    create: Callable[[], ChatClient]
    """A chat client for the test model, with the working key. The rig closes every one it made."""
    api_key: str
    model_id: str
    sent: Callable[[], list[Sent]]
    wire: Wire

    def chat_requests(self) -> list[Sent]:
        """The model calls sent so far, leaving out model lists and other reads."""
        return [request for request in self.sent() if self.wire.is_model_call(request)]


type Rig = Callable[[Scenario], AbstractAsyncContextManager[ProviderUnderTest]]


# region Protocol fixtures


def _prompt(text: str) -> list[Message]:
    return [Message(role="user", contents=[Content.from_text(text)])]


def _weather_tool() -> FunctionTool:
    """A declaration only: the suite plays the tool, as the .NET suite does."""
    return FunctionTool(
        name="get_weather",
        description="Weather for a city",
        input_model={"type": "object", "properties": {"city": {"type": "string"}}},
    )


def _contents(response: ChatResponse[Any]) -> list[Content]:
    return [content for message in response.messages for content in message.contents]


def _text(contents: list[Content]) -> str:
    return "".join(content.text or "" for content in contents if content.type == "text")


def _reasoning_text(contents: list[Content]) -> str:
    return "".join(content.text or "" for content in contents if content.type == "text_reasoning")


def _vendor(contents: list[Content]) -> list[object]:
    """Inspects the owned content graph: every item is the framework's Content and carries no
    vendor object in its raw slot."""
    return [
        content
        for content in contents
        if type(content) is not Content or content.raw_representation is not None
    ]


async def _stream(client: ChatClient, messages: list[Message]) -> list[Any]:
    return [update async for update in client.get_response(messages, stream=True)]


def _usage(response: ChatResponse[Any]) -> dict[str, Any]:
    if response.usage_details:
        return dict(response.usage_details)
    found = [content.usage_details for content in _contents(response) if content.type == "usage"]
    return dict(found[0]) if found and found[0] else {}


async def _failure(call: Awaitable[Any]) -> ProviderFailure:
    with pytest.raises(ProviderFailure) as raised:
        await call
    return raised.value


async def _drain(client: ChatClient, messages: list[Message]) -> None:
    async for update in client.get_response(messages, stream=True):
        assert update.contents is not None


def _secret_free(failure: BaseException, key: str) -> None:
    assert key not in str(failure)
    assert failure.__cause__ is None, "the vendor's exception stays inside the adapter"


# endregion
# region Model listing


async def lists_the_models_the_connection_offers(rig: Rig) -> None:
    async with rig(Scenario.LIST_MODELS) as subject:
        models = await subject.create().list_models()

    ids = [model.model_id for model in models]
    assert ids
    assert all(ids)
    assert len(set(ids)) == len(ids)
    assert subject.model_id in ids


async def test_connection_succeeds_with_a_working_key(rig: Rig) -> None:
    async with rig(Scenario.TEST_CONNECTION) as subject:
        result = await subject.create().test_connection()

    assert result.ok, result.message
    assert result.message.strip()


# endregion
# region Chat


async def answers_a_plain_message(rig: Rig) -> None:
    async with rig(Scenario.PLAIN_REPLY) as subject:
        response = await subject.create().get_response(_prompt(GREETING_PROMPT))

    assert _text(_contents(response)).strip()
    assert not _vendor(_contents(response)), "no vendor object may leave the adapter"


async def streams_a_reply_in_several_parts(rig: Rig) -> None:
    async with rig(Scenario.STREAMING) as subject:
        updates = await _stream(subject.create(), _prompt(GREETING_PROMPT))

    assert sum(1 for update in updates if _text(list(update.contents))) > 1
    assert _text([content for update in updates for content in update.contents]).strip()
    assert not _vendor([content for update in updates for content in update.contents])


async def completes_a_tool_call_round_trip(rig: Rig) -> None:
    async with rig(Scenario.TOOL_CALL) as subject:
        client = subject.create()
        options = {"tools": [_weather_tool()]}
        conversation = _prompt(WEATHER_PROMPT)

        first = await client.get_response(conversation, options=options)
        calls = [content for content in _contents(first) if content.type == "function_call"]
        assert len(calls) == 1
        call = calls[0]
        assert call.name == "get_weather"
        arguments = call.parse_arguments() or {}
        assert arguments.get("city") == "Paris"

        conversation = [
            *conversation,
            *first.messages,
            Message(
                role="tool",
                contents=[
                    Content.from_function_result(call.call_id or "", result="Sunny, 21 degrees")
                ],
            ),
        ]
        second = await client.get_response(conversation, options=options)
        assert _text(_contents(second)).strip()

        chats = subject.chat_requests()
        assert len(chats) == 2
        assert "get_weather" in subject.wire.sent_tool_names(chats[0])
        assert subject.wire.sent_tool_result(chats[1], call.call_id or "") == "Sunny, 21 degrees"


async def returns_structured_output_where_claimed(rig: Rig) -> None:
    async with rig(Scenario.STRUCTURED_OUTPUT) as subject:
        options = {
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "weather_report", "schema": WEATHER_SCHEMA},
            }
        }
        response = await subject.create().get_response(_prompt(STRUCTURED_PROMPT), options=options)
        report = json.loads(_text(_contents(response)))

        assert isinstance(report, dict)
        assert report.get("city") == "Paris"
        chats = subject.chat_requests()
        assert len(chats) == 1
        assert subject.wire.sent_structured_format(chats[0]) == StructuredFormat(
            StructuredKind.JSON_SCHEMA, "weather_report" if subject.wire.names_schemas else None
        )


async def a_json_only_request_asks_for_a_json_object_and_any_other_does_not(
    rig: Rig, claims: Claims
) -> None:
    async with rig(Scenario.PLAIN_REPLY) as plain, rig(Scenario.PLAIN_REPLY) as structured:
        await plain.create().get_response(_prompt(GREETING_PROMPT))
        chats = plain.chat_requests()
        assert len(chats) == 1
        assert plain.wire.sent_structured_format(chats[0]).kind is StructuredKind.NONE, (
            "a request that did not ask for it sends no response format"
        )

        asked = structured.create().get_response(
            _prompt(GREETING_PROMPT), options={"response_format": {"type": "json_object"}}
        )
        if claims.json_object:
            await asked
            chats = structured.chat_requests()
            assert len(chats) == 1
            assert structured.wire.sent_structured_format(chats[0]).kind is (
                StructuredKind.JSON_OBJECT
            )
        else:
            failure = await _failure(asked)
            assert failure.kind == "rejected"
            assert "JSON" in failure.message
            assert not structured.chat_requests(), (
                "a provider that takes no bare JSON request is not sent one"
            )


async def returns_reasoning_text_where_claimed(rig: Rig) -> None:
    async with rig(Scenario.REASONING_TEXT) as subject:
        client = subject.create()
        whole = await client.get_response(_prompt(REASONING_PROMPT))
        assert _reasoning_text(_contents(whole)).strip()
        assert _text(_contents(whole)).strip()

        updates = await _stream(client, _prompt(REASONING_PROMPT))
        streamed = [content for update in updates for content in update.contents]
        assert _reasoning_text(streamed).strip()
        assert _text(streamed).strip()


async def sends_protected_reasoning_back_unchanged_in_a_tool_loop_where_claimed(rig: Rig) -> None:
    async with rig(Scenario.PROTECTED_REASONING) as subject:
        client = subject.create()
        options = {"tools": [_weather_tool()]}
        conversation = _prompt(WEATHER_PROMPT)

        first = await client.get_response(conversation, options=options)
        contents = _contents(first)
        reasoning = [
            content.protected_data
            for content in contents
            if content.type == "text_reasoning" and content.protected_data is not None
        ]
        calls = [content for content in contents if content.type == "function_call"]
        assert reasoning, "the reply carries protected reasoning"
        assert len(calls) == 1

        conversation = [
            *conversation,
            *first.messages,
            Message(
                role="tool",
                contents=[
                    Content.from_function_result(calls[0].call_id or "", result="Sunny, 21 degrees")
                ],
            ),
        ]
        await client.get_response(conversation, options=options)

        chats = subject.chat_requests()
        assert len(chats) == 2
        assert subject.wire.sent_protected_reasoning(chats[0]) == [], (
            "nothing was there to send back on the first call"
        )
        assert subject.wire.sent_protected_reasoning(chats[1]) == reasoning, (
            "the provider needs its own reasoning back exactly as it gave it"
        )


async def reports_cached_input_as_part_of_input_where_claimed(rig: Rig) -> None:
    async with rig(Scenario.CACHED_USAGE) as subject:
        response = await subject.create().get_response(_prompt(GREETING_PROMPT))

    usage = _usage(response)
    cached = usage.get("cache_read_input_token_count") or 0
    assert cached > 0
    assert (usage.get("input_token_count") or 0) >= cached, "input tokens include the cached ones"


async def sends_a_pdf_as_a_document_where_claimed(rig: Rig) -> None:
    async with rig(Scenario.PDF_INPUT) as subject:
        messages = [
            Message(
                role="user",
                contents=[
                    Content.from_text(PDF_PROMPT),
                    Content.from_data(SAMPLE_PDF, "application/pdf"),
                ],
            )
        ]
        response = await subject.create().get_response(messages)

        assert _text(_contents(response)).strip()
        chats = subject.chat_requests()
        assert len(chats) == 1
        assert subject.wire.sent_pdfs(chats[0]) == [base64.b64encode(SAMPLE_PDF).decode()], (
            "the PDF goes as itself, not as its text"
        )


# endregion
# region Failures


async def maps_a_rate_limit_to_retry_later(rig: Rig) -> None:
    async with rig(Scenario.RATE_LIMITED) as subject:
        failure = await _failure(subject.create().get_response(_prompt(GREETING_PROMPT)))

    assert failure.kind == "retry_later"
    assert failure.retry_after is not None
    _secret_free(failure, subject.api_key)


async def maps_a_rate_limit_while_streaming_to_retry_later(rig: Rig) -> None:
    async with rig(Scenario.RATE_LIMITED) as subject:
        failure = await _failure(_drain(subject.create(), _prompt(GREETING_PROMPT)))

    assert failure.kind == "retry_later"


async def a_context_length_refusal_is_recognized(rig: Rig) -> None:
    async with rig(Scenario.CONTEXT_LENGTH_EXCEEDED) as subject:
        failure = await _failure(subject.create().get_response(_prompt(GREETING_PROMPT)))

    assert failure.kind == "too_long"


async def maps_an_invalid_key_to_a_setup_message(rig: Rig) -> None:
    async with rig(Scenario.INVALID_KEY) as subject:
        failure = await _failure(subject.create().get_response(_prompt(GREETING_PROMPT)))

    assert failure.kind == "invalid_key"
    assert "key" in failure.message
    _secret_free(failure, subject.api_key)


async def reports_an_invalid_key_when_testing_the_connection(rig: Rig) -> None:
    async with rig(Scenario.INVALID_KEY) as subject:
        result = await subject.create().test_connection()

    assert not result.ok
    assert "key" in result.message
    assert subject.api_key not in result.message


# endregion

type Check = Callable[[Rig, Claims], Awaitable[None]]


def _plain(check: Callable[[Rig], Awaitable[None]]) -> Check:
    async def run(rig: Rig, claims: Claims) -> None:
        del claims
        await check(rig)

    return run


# Each scenario with the claim that lists it, or None for one every adapter is asked.
CHECKS: dict[str, tuple[Check, str | None]] = {
    "lists_the_models_the_connection_offers": (
        _plain(lists_the_models_the_connection_offers),
        None,
    ),
    "test_connection_succeeds_with_a_working_key": (
        _plain(test_connection_succeeds_with_a_working_key),
        None,
    ),
    "answers_a_plain_message": (_plain(answers_a_plain_message), None),
    "streams_a_reply_in_several_parts": (_plain(streams_a_reply_in_several_parts), None),
    "completes_a_tool_call_round_trip": (_plain(completes_a_tool_call_round_trip), None),
    "returns_structured_output_where_claimed": (
        _plain(returns_structured_output_where_claimed),
        "structured_output",
    ),
    "a_json_only_request_asks_for_a_json_object_and_any_other_does_not": (
        a_json_only_request_asks_for_a_json_object_and_any_other_does_not,
        None,
    ),
    "returns_reasoning_text_where_claimed": (
        _plain(returns_reasoning_text_where_claimed),
        "reasoning_text",
    ),
    "sends_protected_reasoning_back_unchanged_in_a_tool_loop_where_claimed": (
        _plain(sends_protected_reasoning_back_unchanged_in_a_tool_loop_where_claimed),
        "protected_reasoning",
    ),
    "reports_cached_input_as_part_of_input_where_claimed": (
        _plain(reports_cached_input_as_part_of_input_where_claimed),
        "cached_usage",
    ),
    "sends_a_pdf_as_a_document_where_claimed": (
        _plain(sends_a_pdf_as_a_document_where_claimed),
        "pdf_input",
    ),
    "maps_a_rate_limit_to_retry_later": (_plain(maps_a_rate_limit_to_retry_later), None),
    "maps_a_rate_limit_while_streaming_to_retry_later": (
        _plain(maps_a_rate_limit_while_streaming_to_retry_later),
        None,
    ),
    "a_context_length_refusal_is_recognized": (
        _plain(a_context_length_refusal_is_recognized),
        None,
    ),
    "maps_an_invalid_key_to_a_setup_message": (
        _plain(maps_an_invalid_key_to_a_setup_message),
        None,
    ),
    "reports_an_invalid_key_when_testing_the_connection": (
        _plain(reports_an_invalid_key_when_testing_the_connection),
        None,
    ),
}

_GATES = {field.name for field in fields(Claims)}
assert {gate for _, gate in CHECKS.values() if gate is not None} <= _GATES


def scenarios_for(claims: Claims) -> list[str]:
    """The scenarios an adapter with these claims is asked: one gated by a claim is listed only
    where it is claimed, as the .NET suite returns early where it is not."""
    return [
        name for name, (_, gate) in CHECKS.items() if gate is None or getattr(claims, gate) is True
    ]


async def run(name: str, rig: Rig, claims: Claims) -> None:
    check, _ = CHECKS[name]
    await check(rig, claims)


__all__ = [
    "CHECKS",
    "AnthropicWire",
    "ChatCompletionsWire",
    "Claims",
    "GeminiWire",
    "PlanWire",
    "ProviderUnderTest",
    "ResponsesWire",
    "Rig",
    "Scenario",
    "run",
    "scenarios_for",
]
