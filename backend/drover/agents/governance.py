"""Tool definitions and the mandatory execution gate."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, cast, runtime_checkable

from agent_framework import (
    ChatContext,
    ChatMiddleware,
    ChatResponseUpdate,
    FunctionInvocationContext,
    FunctionMiddleware,
    FunctionTool,
)
from pydantic import BaseModel

from drover.agents.events import ApprovalRequested, ApprovalRule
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
    # A tool server's tool, as opposed to a built-in one. Past the run's direct limit only these
    # are left out of what the model is sent, and reached through tools_find and tools_use.
    defined_by_server: bool = False
    # The tool connection a server's tool comes from, as tools_find names it to the model.
    group: str | None = None
    # A tool that only reads (ToolSensitivity.Read). Any other tool waits for the calls before it
    # that may write, so writes run in the order the model asked for them (ToolGate.cs).
    read_only: bool = False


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


@runtime_checkable
class RefusalRecorder(Protocol):
    """A governor that writes the end of a call the gate refused (RunSession.CompleteTool)."""

    async def refused(
        self, call: str, model_name: str, reason: str, *, held: ApprovalRequested | None
    ) -> None: ...


@runtime_checkable
class CallRecorder(Protocol):
    """A governor that notes a call no gate decides as the model asks for it (a lookup tool or a
    name no run tool has): AgentEventTranslator writes ToolCallRequested for every
    FunctionCallContent, and RunSession.RequestTool says it once."""

    def asked(self, call: str, model_name: str, arguments: Mapping[str, JsonValue]) -> None: ...


class ToolGate(FunctionMiddleware):
    """Fail-closed middleware applied to every tool exposed by this runtime."""

    def __init__(
        self,
        run_id: str,
        definitions: Sequence[ToolDefinition],
        governor: ToolGovernor,
        meta: Sequence[FunctionTool] = (),
        secrets: Sequence[str] = (),
    ) -> None:
        self._run_id = run_id
        # The run's own model key, removed wherever it shows, as the session's Redactor removes
        # it (RunExecutor: new Redactor([loaded.Credential.Value])). Kept, not copied: a
        # sign-in token renewed during the run joins it (redaction.Secrets).
        self._secrets = secrets
        self._definitions = {definition.name: definition for definition in definitions}
        self._governor = governor
        self._recorder = governor if isinstance(governor, CallRecorder) else None
        # Lookup tools: they read only this run's own granted tools or its own stored results
        # and call nothing, so they pass without a grant (ToolGate.cs, MetaFunction). Known by
        # the function object itself, never by name.
        self._meta = frozenset(id(tool) for tool in meta)
        self._effective_requests: dict[str, ToolCallRequest] = {}
        self._prepared: dict[str, tuple[ToolCallRequest, ToolCallDecision]] = {}
        self._writes: list[asyncio.Future[None]] = []

    def effective_request(self, call_id: str) -> ToolCallRequest | None:
        return self._effective_requests.get(call_id)

    def prepared_decision(self, call_id: str) -> ToolCallDecision | None:
        prepared = self._prepared.get(call_id)
        return None if prepared is None else prepared[1]

    async def refused(
        self, call_id: str, tool_name: str, reason: str, *, held: ApprovalRequested | None
    ) -> None:
        """The end of a call the gate refused; ``held`` is the approval request of a held call
        refused before a person was asked."""
        if isinstance(self._governor, RefusalRecorder):
            await self._governor.refused(call_id, tool_name, reason, held=held)

    async def prepare(self, call_id: str, tool_name: str, arguments: object) -> None:
        definition = self._definitions.get(tool_name)
        if definition is None:
            # No gate decides it, but the model asked for it now: it is requested in order with
            # the calls the gate does decide.
            if self._recorder is not None:
                self._recorder.asked(
                    call_id,
                    tool_name,
                    _without_credentials(_arguments_object(arguments), self._secrets),
                )
            return
        request = ToolCallRequest(
            run_id=self._run_id,
            call_id=call_id,
            tool_id=definition.tool_id,
            tool_name=definition.name,
            arguments=_without_credentials(_arguments_object(arguments), self._secrets),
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
        definition = self._definitions.get(context.function.name)
        if definition is not None and definition.read_only:
            await self._gate(context, call_next)
            return
        # The framework runs a batch's calls at once. A call that can change something waits
        # for every earlier such call of the run to finish, so writes happen in the order the
        # model asked for them; reads never wait (ToolGate.cs, WaitForEarlierCalls). The ticket
        # is taken before the first await, so calls queue in the order the batch started them.
        earlier = tuple(self._writes)
        mine = asyncio.get_running_loop().create_future()
        self._writes.append(mine)
        try:
            if earlier:
                await asyncio.wait(earlier)
            await self._gate(context, call_next)
        finally:
            mine.set_result(None)
            self._writes.remove(mine)

    async def _gate(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        if id(context.function) in self._meta:
            await call_next()
            return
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
                arguments=_without_credentials(_arguments(context.arguments), self._secrets),
                approved=definition.requires_approval,
            )
            decision = await self._governor.decide(request)
        else:
            request, decision = prepared
        if decision.verdict != "run":
            self._effective_requests[call_id] = request
            context.result = _error(decision.reason or "Refused.")
            # RunGovernor.Decide marks the call refused, and its end says so.
            await self.refused(call_id, definition.name, decision.reason or "Refused.", held=None)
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
            ToolOutcome(
                cast("JsonValue", redact_json(outcome.result, self._secrets)), outcome.is_error
            )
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


def _without_credentials(
    arguments: Mapping[str, JsonValue], secrets: Sequence[str] = ()
) -> Mapping[str, JsonValue]:
    """Arguments as they are decided on, run, stored and shown: with nothing shaped like a
    credential in a key or a value. A secret reaches a tool by its own path, never by the
    model writing it into a call."""
    return cast("Mapping[str, JsonValue]", redact_json(arguments, secrets))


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


def encode_outcome(outcome: ToolOutcome) -> str:
    """A tool's outcome as the framework carries it to the model and back to the runtime."""
    return _result(outcome)


def _result(outcome: ToolOutcome) -> str:
    return json.dumps(
        {"value": outcome.result, "is_error": outcome.is_error},
        separators=(",", ":"),
        sort_keys=True,
    )


def _error(reason: str) -> str:
    return _result(ToolOutcome({"error": reason}, is_error=True))
