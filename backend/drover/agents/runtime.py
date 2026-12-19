"""Microsoft Agent Framework runtime behind DroverHand-owned contracts."""

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Protocol, cast, runtime_checkable

from agent_framework import (
    Agent,
    AgentResponseUpdate,
    AgentSession,
    ChatContext,
    ChatMiddleware,
    ChatOptions,
    ChatResponse,
    Content,
    FunctionTool,
    Message,
    ResponseStream,
    SupportsChatGetResponse,
)

from drover.agents.events import (
    AgentEvent,
    ApprovalRequested,
    ReasoningDelta,
    RunFinished,
    StepEstimated,
    TextDelta,
    ToolCallFinished,
    ToolCallRequested,
    UsageRecorded,
)
from drover.agents.fitting import FitOptions, RequestShaper, ShaperProvider
from drover.agents.governance import (
    ToolCallRequest,
    ToolCallSanitizer,
    ToolDefinition,
    ToolGate,
    ToolGovernor,
    build_tools,
    encode_outcome,
)
from drover.agents.history import (
    CanonicalHistory,
    CanonicalMessage,
    FrameworkHistoryProvider,
    MemoryCanonicalHistory,
    to_framework_messages,
)
from drover.agents.lookup import (
    FIND_NAME,
    FIND_SCHEMA,
    READ_DESCRIPTION,
    READ_RESULT_NAME,
    READ_SCHEMA,
    USE_DESCRIPTION,
    USE_NAME,
    USE_SCHEMA,
    VIA,
    LoadResult,
    ToolLookup,
    read_result,
)
from drover.agents.sessions import SessionKey, SessionStore


@dataclass(frozen=True, slots=True)
class ApprovalResponse:
    request_id: str
    approved: bool


class InferenceCheck(Protocol):
    async def before_inference(self) -> Sequence[CanonicalMessage] | None: ...


@runtime_checkable
class JoinedMessages(Protocol):
    """A check whose joined messages are stored once the call that read them returns."""

    async def after_inference(self) -> None: ...


class _BeforeInference(ChatMiddleware):
    def __init__(self, check: InferenceCheck) -> None:
        self.check = check

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        # A check may hand the call messages that joined the run since the last one (a person
        # steering it). They go after the request's own messages, so after any tool results, and
        # the function loop keeps them for every later call of the run.
        joined = await self.check.before_inference()
        if joined:
            if not isinstance(context.messages, list):
                raise TypeError("The framework's request messages are not a list.")
            context.messages.extend(to_framework_messages(joined))
        await call_next()
        if joined and isinstance(self.check, JoinedMessages):
            # StoreChatHistoryAsync: they are stored only when the call returns whole. A streamed
            # call returns when its final response is read, before any tool it asked for runs.
            stored = self.check.after_inference
            if context.stream and isinstance(context.result, ResponseStream):

                async def returned(_: ChatResponse[Any]) -> None:
                    await stored()

                context.stream_result_hooks.append(returned)
            else:
                await stored()


@dataclass(frozen=True, slots=True)
class RunRequest:
    run_id: str
    session_key: SessionKey
    messages: Sequence[CanonicalMessage]
    tools: Sequence[ToolDefinition] = ()
    approvals: Sequence[ApprovalResponse] = ()
    checks: Sequence[InferenceCheck] = ()
    # The tools reached through tools_find and tools_use instead of being listed (see lookup.split).
    unlisted: frozenset[str] = frozenset()
    find_limit: int = 10
    # How each model call's outgoing copy is shortened and fitted. None sends it as it is.
    fit: FitOptions | None = None
    model: str = ""
    # Reads a stored result of this run's own tools for tool_result_read.
    read_result: LoadResult | None = None
    too_long: Callable[[str], Exception] | None = None
    # What the provider raises when it says the request is too long; retried once, shorter.
    refusals: tuple[type[BaseException], ...] = ()
    # The run's own model key or sign-in tokens: removed from tool arguments and results
    # wherever they show. A redaction.Secrets is kept, so a renewed token joins it.
    secrets: Sequence[str] = field(default=(), repr=False)


def lookup_tools(
    request: RunRequest,
) -> tuple[ToolLookup | None, list[FunctionTool]]:
    """The lookup over the run's unlisted tools, and the meta tools offered beside the catalog."""
    lookup = (
        ToolLookup(
            [tool for tool in request.tools if tool.name in request.unlisted],
            [tool.name for tool in request.tools if tool.name not in request.unlisted],
            request.find_limit,
        )
        if request.unlisted
        else None
    )
    meta: list[FunctionTool] = []
    if lookup is not None:
        found = lookup

        async def find(**arguments: object) -> str:
            return encode_outcome(found.find(arguments))

        async def use(**arguments: object) -> str:
            return encode_outcome(found.use(arguments))

        meta.append(_meta(FIND_NAME, lookup.find_description, FIND_SCHEMA, find))
        meta.append(_meta(USE_NAME, USE_DESCRIPTION, USE_SCHEMA, use))
    load = request.read_result
    # A run with no tools has no results to read, and is offered nothing.
    if (
        load is not None
        and request.fit is not None
        and request.fit.spill_characters > 0
        and request.tools
    ):
        reader = load

        async def read(**arguments: object) -> str:
            return encode_outcome(await read_result(arguments, reader))

        meta.append(_meta(READ_RESULT_NAME, READ_DESCRIPTION, READ_SCHEMA, read))
    return lookup, meta


def _meta(
    name: str,
    description: str,
    schema: object,
    func: Callable[..., Awaitable[str]],
) -> FunctionTool:
    return FunctionTool(
        name=name,
        description=description,
        input_model=cast("dict[str, object]", schema),
        approval_mode="never_require",
        func=func,
    )


class AgentRuntime:
    """Runs the framework loop while retaining DroverHand's authority boundaries."""

    async def execute(
        self,
        request: RunRequest,
        client: SupportsChatGetResponse[ChatOptions[None]],
        governor: ToolGovernor,
        sessions: SessionStore,
        history: CanonicalHistory | None = None,
    ) -> AsyncIterator[AgentEvent]:
        session = await self._load_session(request.session_key, sessions)
        canonical = history or MemoryCanonicalHistory()
        inputs = (
            [self._approval_message(session, request.approvals)]
            if request.approvals
            else to_framework_messages(request.messages)
        )

        lookup, meta = lookup_tools(request)
        tools = build_tools(request.tools)
        _reject_duplicates([*(t.name for t in tools), *(t.name for t in meta)])
        gate = ToolGate(request.run_id, request.tools, governor, meta, request.secrets)
        shaper = (
            RequestShaper(
                request.fit or FitOptions(request.run_id, 0, 0),
                model=request.model,
                lookup=lookup,
                too_long=request.too_long,
                refusals=request.refusals,
            )
            if request.fit is not None or lookup is not None
            else None
        )
        estimated = 0
        agent = Agent(
            client=client,
            tools=[*tools, *meta],
            middleware=[
                *(_BeforeInference(check) for check in request.checks),
                # Inside the sanitizer: stream hooks run innermost first (the framework applies
                # them in reverse), so a tools_use call becomes the real call before the gate
                # prepares it, and every event names the real tool (ToolLookupChatClient sits
                # below AgentEventTranslator).
                ToolCallSanitizer(gate),
                *([shaper.resolver] if shaper is not None else []),
                gate,
            ],
            # The shaper itself runs as provider middleware: after history is loaded for each call.
            context_providers=[
                FrameworkHistoryProvider(canonical),
                *([ShaperProvider(shaper)] if shaper is not None else []),
            ],
            require_per_service_call_history_persistence=True,
        )
        waiting: dict[str, ApprovalRequested] = {}
        pending_calls: dict[str, Content] = {}
        while True:
            automatic: list[ApprovalResponse] = []
            async for update in agent.run(inputs, session=session, stream=True):
                if shaper is not None:
                    for step in shaper.estimates[estimated:]:
                        yield StepEstimated(step.tokens, step.shortened)
                    estimated = len(shaper.estimates)
                for event in self._translate(update, gate, pending_calls, lookup):
                    if isinstance(event, ApprovalRequested):
                        decision = gate.prepared_decision(event.call_id)
                        if decision is not None and decision.verdict == "refuse":
                            automatic.append(ApprovalResponse(event.request_id, False))
                            # A held call refused before anyone is asked (RefusesBeforeAsking).
                            await gate.refused(
                                event.call_id,
                                event.tool_name,
                                decision.reason or "Refused.",
                                held=event,
                            )
                            continue
                        if decision is not None and decision.reuse_consent:
                            automatic.append(ApprovalResponse(event.request_id, True))
                            continue
                        if decision is not None and decision.rule is not None:
                            event = replace(event, rule=decision.rule)
                        # Partial responses cause MAF to repeat outstanding cards.
                        # Never persist a duplicate or substitute a different call.
                        if event.request_id in waiting:
                            if waiting[event.request_id] != event:
                                raise ValueError("Pending approval changed during replay")
                            continue
                        waiting[event.request_id] = event
                    yield event
            if not automatic:
                break
            inputs = [self._approval_message(session, automatic)]
        for call in pending_calls.values():
            yield _requested(call, None)
        # A cancelled or failed turn must never replace a resumable checkpoint.
        await sessions.save(request.session_key, cast("dict[str, object]", session.to_dict()))

        yield RunFinished("waiting" if waiting else "completed")

    @staticmethod
    async def _load_session(key: SessionKey, sessions: SessionStore) -> AgentSession:
        stored = await sessions.load(key)
        if stored is None:
            return AgentSession()
        try:
            return AgentSession.from_dict(stored)
        except (KeyError, TypeError, ValueError):
            await sessions.delete(key)
            return AgentSession()

    @staticmethod
    def _approval_message(
        session: AgentSession,
        responses: Sequence[ApprovalResponse],
    ) -> Message:
        pending = _pending_approvals(session)
        contents: list[Content] = []
        for response in responses:
            call = pending.get(response.request_id)
            if call is None:
                raise ValueError(f"Unknown approval request: {response.request_id}")
            contents.append(
                Content.from_function_approval_response(
                    response.approved,
                    response.request_id,
                    call,
                )
            )
        return Message(role="user", contents=contents)

    @staticmethod
    def _translate(
        update: AgentResponseUpdate,
        gate: ToolGate,
        pending_calls: dict[str, Content],
        lookup: ToolLookup | None = None,
    ) -> list[AgentEvent]:
        events: list[AgentEvent] = []
        for content in update.contents:
            if content.type == "text" and content.text:
                events.append(TextDelta(content.text, update.message_id))
            elif content.type == "text_reasoning" and content.text:
                events.append(ReasoningDelta(content.text, update.message_id))
            elif content.type == "function_call":
                pending_calls[_required(content.call_id, "function call id")] = content
            elif content.type == "function_result":
                call_id = _required(content.call_id, "function result call id")
                call = pending_calls.pop(call_id, None)
                if call is not None:
                    events.append(_requested(call, gate.effective_request(call_id)))
                result, is_error = _tool_result(content.result)
                events.append(
                    ToolCallFinished(
                        call_id,
                        is_error,
                        _json(result),
                    )
                )
            elif content.type == "function_approval_request":
                call = content.function_call
                if call is None:
                    raise ValueError("Approval request has no function call.")
                call_id = _required(call.call_id, "approval call id")
                pending_calls.pop(call_id, None)
                events.append(_requested(call, None))
                events.append(
                    ApprovalRequested(
                        _required(content.id, "approval request id"),
                        call_id,
                        _required(call.name, "approval function name"),
                        _json(call.arguments),
                        via=VIA if lookup is not None and lookup.holds(call.name) else None,
                    )
                )
            elif content.type == "usage" and content.usage_details is not None:
                usage = content.usage_details
                events.append(
                    UsageRecorded(
                        usage.get("input_token_count") or 0,
                        usage.get("output_token_count") or 0,
                        (usage.get("cache_read_input_token_count") or 0)
                        + (usage.get("cache_creation_input_token_count") or 0),
                        usage.get("reasoning_output_token_count") or 0,
                    )
                )
        return events


def _reject_duplicates(names: Sequence[str]) -> None:
    seen: set[str] = set()
    for name in names:
        if name in seen:
            raise ValueError(
                f"Two tools in this run are named {name}. Tool names must be unique, because the "
                "model calls tools by name."
            )
        seen.add(name)


def _pending_approvals(session: AgentSession) -> dict[str, Content]:
    approval = session.state.get("tool_approval")
    if not isinstance(approval, dict):
        return {}
    pending = approval.get("pending_approval_requests")
    if not isinstance(pending, list):
        return {}
    found: dict[str, Content] = {}
    for raw in pending:
        if not isinstance(raw, dict):
            continue
        request = Content.from_dict(raw)
        if request.id is not None and request.function_call is not None:
            found[request.id] = request.function_call
    return found


def _required(value: str | None, label: str) -> str:
    if value is None or not value:
        raise ValueError(f"Framework update has no {label}.")
    return value


def _json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def _requested(
    call: Content,
    effective: ToolCallRequest | None,
) -> ToolCallRequested:
    arguments = effective.arguments if effective is not None else call.arguments
    return ToolCallRequested(
        _required(call.call_id, "function call id"),
        _required(call.name, "function name"),
        _json(arguments),
    )


def _tool_result(value: object) -> tuple[object, bool]:
    decoded: object = value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return value, False
    if isinstance(decoded, dict) and "is_error" in decoded and "value" in decoded:
        return decoded["value"], decoded["is_error"] is True
    return decoded, False
