"""Tool definitions and the mandatory execution gate."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal, Protocol, cast, runtime_checkable

from agent_framework import (
    ChatContext,
    ChatMiddleware,
    ChatResponseUpdate,
    Content,
    FunctionInvocationContext,
    FunctionMiddleware,
    FunctionTool,
    MiddlewareFailure,
)
from pydantic import BaseModel

from drover.agents.events import ApprovalRequested, ApprovalRule
from drover.data import database_was_away, statement_was_cancelled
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
    after_batch: Callable[[], Awaitable[bool | None]] | None = None


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    result: JsonValue
    is_error: bool = False
    picture: tuple[bytes, str] | None = field(default=None, repr=False)


# The model is sent a tool's result itself, and a failure as {"error": reason} (ToolGate.cs,
# Finish; ToolCallLedger.Error). Whether a result is a failure never travels in the text: the gate
# records it for the run (RunContext.RecordOutcome, WasError), and a result DroverHand builds for
# the model itself (stored history, a kept session) carries it in this content property, as the
# reference server's MessageParts.ToolResult carries it in FunctionResultContent.Exception.
ERROR_PROPERTY = "drover_is_error"


class ToolOutcomes:
    """Whether each of this run's tool results is a failure, by call id (RunContext.WasError)."""

    __slots__ = ("_errors", "_pictures")

    def __init__(self) -> None:
        self._errors: dict[str, bool] = {}
        self._pictures: dict[str, tuple[bytes, str]] = {}

    def take_pictures(self) -> dict[str, tuple[bytes, str]]:
        pictures, self._pictures = self._pictures, {}
        return pictures

    def record(
        self, call_id: str, is_error: bool, picture: tuple[bytes, str] | None = None
    ) -> None:
        if picture and not is_error:
            self._pictures[call_id] = picture
        self._errors[call_id] = is_error

    def known(self, call_id: str | None) -> bool | None:
        return None if call_id is None else self._errors.get(call_id)


def model_text(value: JsonValue) -> str:
    """A tool's result as the model is sent it: compact JSON, as the reference server's
    providers serialize the result element."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def tool_result(content: Content, outcomes: ToolOutcomes | None = None) -> tuple[object, bool]:
    """A function result's value and whether it is a failure.

    The flag comes from the content's own property, or from the run's record. A result with
    neither was made before results were sent as themselves: ``{"is_error":..,"value":..}``
    (kept sessions written by earlier versions), or is the framework's own plain-text error.
    """
    value = _decoded(content.result)
    marked = (content.additional_properties or {}).get(ERROR_PROPERTY)
    flag = marked if isinstance(marked, bool) else None
    if flag is None and outcomes is not None:
        flag = outcomes.known(content.call_id)
    if flag is not None:
        return value, flag
    return legacy_result(value)


def legacy_result(value: object) -> tuple[object, bool]:
    """The value and flag of a result in the wrapper earlier versions sent the model."""
    if isinstance(value, dict) and "value" in value and isinstance(value.get("is_error"), bool):
        return value["value"], value["is_error"]
    return value, False


def _decoded(result: object) -> object:
    if not isinstance(result, str):
        return result
    try:
        return json.loads(result)
    except json.JSONDecodeError:
        return result


type MetaCall = Callable[[Mapping[str, JsonValue]], Awaitable[ToolOutcome]]


@dataclass(frozen=True, slots=True)
class MetaTool:
    """A lookup tool and what answers it. Only the gate calls it, so its outcome is recorded."""

    tool: FunctionTool
    call: MetaCall


class ChildWaiting(RuntimeError):
    """A delegated agent must resume from its approved checkpoint."""


class RunEnded(Exception):
    """A rule ended the run at a tool call (RunSession.EndByRule): no further call starts, the
    calls running beside it are cancelled, and the model is not called again. ``ending`` is how
    the run ends, which the worker reports."""

    def __init__(self, ending: Exception) -> None:
        super().__init__(str(ending))
        self.ending = ending


def ended_by_rule(failure: BaseException) -> RunEnded | None:
    """The rule's end a framework failure carries out of the tool loop, if that is what it is."""
    seen: BaseException | None = failure
    for _ in range(8):
        if seen is None:
            return None
        if isinstance(seen, RunEnded):
            return seen
        seen = seen.__cause__ or seen.__context__
    return None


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
        meta: Sequence[MetaTool] = (),
        secrets: Sequence[str] = (),
        outcomes: ToolOutcomes | None = None,
    ) -> None:
        self._run_id = run_id
        # The run's own model key, removed wherever it shows, as the session's Redactor removes
        # it (RunExecutor: new Redactor([loaded.Credential.Value])). Kept, not copied: a
        # sign-in token renewed during the run joins it (redaction.Secrets).
        self._secrets = secrets
        self._definitions = {definition.name: definition for definition in definitions}
        self._governor = governor
        self._recorder = governor if isinstance(governor, CallRecorder) else None
        # Lookup tools: they read only this run's own granted tools, its own stored results or the
        # skills a person switched on for this bot, and call nothing, so they pass without a grant
        # (ToolGate.cs, MetaFunction). Known by
        # the function object itself, never by name.
        self._meta = {id(found.tool): found.call for found in meta}
        self.outcomes = outcomes if outcomes is not None else ToolOutcomes()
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
        try:
            await self._in_order(context)
        except MiddlewareFailure:
            raise
        except Exception as error:
            if not _outage(error):
                raise
            # The framework would tell the model that the tool failed. What the call did may not
            # be recorded, so nothing goes on from here: the run is taken up again later.
            raise MiddlewareFailure("The database was away during a tool call.") from error

    async def _in_order(self, context: FunctionInvocationContext) -> None:
        definition = self._definitions.get(context.function.name)
        if definition is not None and definition.read_only:
            await self._gate(context)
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
            await self._gate(context)
        finally:
            mine.set_result(None)
            self._writes.remove(mine)

    async def _gate(self, context: FunctionInvocationContext) -> None:
        # Nothing here calls the framework's function: a catalog tool runs through the governor,
        # and a lookup tool through what answers it, so every outcome is recorded.
        call_id = context.metadata.get("call_id")
        if not isinstance(call_id, str) or not call_id:
            call_id = None
        meta = self._meta.get(id(context.function))
        if meta is not None:
            self._finish(context, call_id, await meta(_arguments(context.arguments)))
            return
        definition = self._definitions.get(context.function.name)
        if definition is None or call_id is None:
            self._finish(context, call_id, _failure("The tool is not available to this run."))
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
            self._finish(context, call_id, _failure(decision.reason or "Refused."))
            # RunGovernor.Decide marks the call refused, and its end says so.
            try:
                await self.refused(
                    call_id, definition.name, decision.reason or "Refused.", held=None
                )
            except RunEnded as ended:
                # The framework's fail-closed escape: the batch is cancelled and no call starts.
                raise MiddlewareFailure("A rule ended the run.") from ended
            return

        if decision.arguments is not None:
            request = _with_arguments(request, decision.arguments)
        self._effective_requests[call_id] = request
        try:
            outcome = await self._governor.invoke(request)
        except ChildWaiting:
            raise
        except RunEnded as ended:
            # The tool ran and a rule on its result ended the run; nothing else starts.
            raise MiddlewareFailure("A rule ended the run.") from ended
        except Exception as error:
            # The provider boundary must redact unknown failures.
            if _outage(error):
                raise
            self._finish(context, call_id, _failure("The tool failed."))
            return
        # The seatbelt the reference server wears at the same place: whatever a tool answers,
        # nothing shaped like a credential is stored, emitted or shown to the model.
        self._finish(
            context,
            call_id,
            replace(outcome, result=cast("JsonValue", redact_json(outcome.result, self._secrets))),
        )

    def _finish(
        self, context: FunctionInvocationContext, call_id: str | None, outcome: ToolOutcome
    ) -> None:
        """The model is sent the result; whether it failed is recorded beside it (Finish)."""
        if call_id is not None:
            self.outcomes.record(call_id, outcome.is_error, outcome.picture)
        context.result = model_text(outcome.result)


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


def _outage(error: Exception) -> bool:
    """Whether a tool call met a database that was away. A search whose own time limit ran out has
    only failed: tried again it would cost the model calls before it, and run out again."""
    return database_was_away(error) and not statement_was_cancelled(error)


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


def _failure(reason: str) -> ToolOutcome:
    return ToolOutcome({"error": reason}, is_error=True)
