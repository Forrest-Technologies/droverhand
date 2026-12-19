"""Tool definitions and the mandatory execution gate."""

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, cast

from agent_framework import (
    ChatContext,
    ChatMiddleware,
    ChatResponseUpdate,
    FunctionInvocationContext,
    FunctionMiddleware,
    FunctionTool,
)
from pydantic import BaseModel

from drover.agents.events import ApprovalRule
from drover.redaction import redact_json

type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    tool_id: str
    name: str
    description: str
    input_schema: Mapping[str, object]
    requires_approval: bool = False


@dataclass(frozen=True, slots=True)
class ToolCallRequest:
    run_id: str
    call_id: str
    tool_id: str
    tool_name: str
    arguments: Mapping[str, JsonValue]
    approved: bool


@dataclass(frozen=True, slots=True)
class ToolCallDecision:
    verdict: Literal["run", "refuse"]
    reason: str | None = None
    arguments: Mapping[str, JsonValue] | None = None
    reuse_consent: bool = False
    rule: ApprovalRule | None = None


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    result: JsonValue
    is_error: bool = False


class ChildWaiting(RuntimeError):
    """A delegated agent must resume from its approved checkpoint."""


class ToolGovernor(Protocol):
    async def decide(self, request: ToolCallRequest) -> ToolCallDecision: ...

    async def invoke(self, request: ToolCallRequest) -> ToolOutcome: ...


class ToolGate(FunctionMiddleware):
    """Fail-closed middleware applied to every tool exposed by this runtime."""

    def __init__(
        self,
        run_id: str,
        definitions: Sequence[ToolDefinition],
        governor: ToolGovernor,
    ) -> None:
        self._run_id = run_id
        self._definitions = {definition.name: definition for definition in definitions}
        self._governor = governor
        self._effective_requests: dict[str, ToolCallRequest] = {}
        self._prepared: dict[str, tuple[ToolCallRequest, ToolCallDecision]] = {}

    def effective_request(self, call_id: str) -> ToolCallRequest | None:
        return self._effective_requests.get(call_id)

    def prepared_decision(self, call_id: str) -> ToolCallDecision | None:
        prepared = self._prepared.get(call_id)
        return None if prepared is None else prepared[1]

    async def prepare(self, call_id: str, tool_name: str, arguments: object) -> None:
        definition = self._definitions.get(tool_name)
        if definition is None:
            return
        request = ToolCallRequest(
            run_id=self._run_id,
            call_id=call_id,
            tool_id=definition.tool_id,
            tool_name=definition.name,
            arguments=_without_credentials(_arguments_object(arguments)),
            approved=False,
        )
        decision = await self._governor.decide(request)
        if decision.arguments is not None:
            request = _with_arguments(request, decision.arguments)
        self._prepared[call_id] = (request, decision)
        self._effective_requests[call_id] = request

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        del call_next
        definition = self._definitions.get(context.function.name)
        call_id = context.metadata.get("call_id")
        if definition is None or not isinstance(call_id, str) or not call_id:
            context.result = _error("The tool is not available to this run.")
            return

        prepared = self._prepared.pop(call_id, None)
        if prepared is None or definition.requires_approval:
            request = ToolCallRequest(
                run_id=self._run_id,
                call_id=call_id,
                tool_id=definition.tool_id,
                tool_name=definition.name,
                arguments=_without_credentials(_arguments(context.arguments)),
                approved=definition.requires_approval,
            )
            decision = await self._governor.decide(request)
        else:
            request, decision = prepared
        if decision.verdict != "run":
            self._effective_requests[call_id] = request
            context.result = _error(decision.reason or "Refused.")
            return

        if decision.arguments is not None:
            request = _with_arguments(request, decision.arguments)
        self._effective_requests[call_id] = request
        try:
            outcome = await self._governor.invoke(request)
        except ChildWaiting:
            raise
        except Exception:  # noqa: BLE001 -- the provider boundary must redact unknown failures.
            context.result = _error("The tool failed.")
            return
        # The seatbelt the reference server wears at the same place: whatever a tool answers,
        # nothing shaped like a credential is stored, emitted or shown to the model.
        context.result = _result(
            ToolOutcome(cast("JsonValue", redact_json(outcome.result)), outcome.is_error)
        )


class ToolCallSanitizer(ChatMiddleware):
    """Applies argument rules before calls enter history, approval, or events."""

    def __init__(self, gate: ToolGate) -> None:
        self._gate = gate

    async def process(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        context.stream_transform_hooks.append(self._sanitize)
        await call_next()

    async def _sanitize(self, update: ChatResponseUpdate) -> ChatResponseUpdate:
        for content in update.contents:
            if content.type != "function_call" or content.call_id is None or content.name is None:
                continue
            await self._gate.prepare(content.call_id, content.name, content.arguments)
            effective = self._gate.effective_request(content.call_id)
            if effective is not None:
                content.arguments = dict(effective.arguments)
        return update


def build_tools(definitions: Sequence[ToolDefinition]) -> list[FunctionTool]:
    names: set[str] = set()
    tools: list[FunctionTool] = []
    for definition in definitions:
        if definition.name in names:
            raise ValueError(f"Tool names must be unique: {definition.name}")
        names.add(definition.name)
        tools.append(
            FunctionTool(
                name=definition.name,
                description=definition.description,
                input_model=definition.input_schema,
                approval_mode=(
                    "always_require" if definition.requires_approval else "never_require"
                ),
                func=_unreachable_tool,
            )
        )
    return tools


async def _unreachable_tool(**arguments: JsonValue) -> str:
    del arguments
    raise RuntimeError("Governed tools execute only through ToolGate.")


def _arguments(value: BaseModel | Mapping[str, object]) -> Mapping[str, JsonValue]:
    raw = value.model_dump(mode="json") if isinstance(value, BaseModel) else dict(value)
    return cast("Mapping[str, JsonValue]", raw)


def _without_credentials(arguments: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
    """Arguments as they are decided on, run, stored and shown: with nothing shaped like a
    credential in a key or a value. A secret reaches a tool by its own path, never by the
    model writing it into a call."""
    return cast("Mapping[str, JsonValue]", redact_json(arguments))


def _arguments_object(value: object) -> Mapping[str, JsonValue]:
    if not isinstance(value, Mapping):
        return {}
    return cast("Mapping[str, JsonValue]", dict(value))


def _with_arguments(
    request: ToolCallRequest,
    arguments: Mapping[str, JsonValue],
) -> ToolCallRequest:
    return ToolCallRequest(
        run_id=request.run_id,
        call_id=request.call_id,
        tool_id=request.tool_id,
        tool_name=request.tool_name,
        arguments=arguments,
        approved=request.approved,
    )


def _result(outcome: ToolOutcome) -> str:
    return json.dumps(
        {"value": outcome.result, "is_error": outcome.is_error},
        separators=(",", ":"),
        sort_keys=True,
    )


def _error(reason: str) -> str:
    return _result(ToolOutcome({"error": reason}, is_error=True))
