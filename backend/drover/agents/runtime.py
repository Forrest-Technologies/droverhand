"""Microsoft Agent Framework runtime behind DroverHand-owned contracts."""

import json
from collections.abc import (
    AsyncIterable,
    AsyncIterator,
    Awaitable,
    Callable,
    Iterator,
    Mapping,
    Sequence,
)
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
    FunctionInvocationLayer,
    FunctionTool,
    Message,
    MiddlewareFailure,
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
from drover.agents.fitting import FitOptions, RequestShaper, RunBudget, ShaperProvider
from drover.agents.governance import (
    ERROR_PROPERTY,
    JsonValue,
    MetaCall,
    MetaTool,
    ToolCallRequest,
    ToolCallSanitizer,
    ToolDefinition,
    ToolGate,
    ToolGovernor,
    ToolOutcome,
    ToolOutcomes,
    build_tools,
    ended_by_rule,
    legacy_result,
    model_text,
    tool_result,
)
from drover.agents.history import (
    CanonicalHistory,
    CanonicalMessage,
    FrameworkHistoryProvider,
    MemoryCanonicalHistory,
    RunHistory,
    ToolCallPart,
    to_framework_messages,
)
from drover.agents.lookup import (
    FIND_NAME,
    FIND_SCHEMA,
    READ_DESCRIPTION,
    READ_RESULT_NAME,
    READ_SCHEMA,
    SKILL_DESCRIPTION,
    SKILL_LOAD_NAME,
    SKILL_SCHEMA,
    USE_DESCRIPTION,
    USE_NAME,
    USE_SCHEMA,
    VIA,
    LoadResult,
    LoadSkill,
    ToolLookup,
    load_skill,
    read_result,
)
from drover.agents.sessions import SessionKey, SessionStore
from drover.policy import UNLIMITED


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


class _AskedHistory:
    """The history each model call's reply is stored through, with each call the reply asks for
    as the gate let it run: the real tool behind a lookup, its arguments as decided
    (PostgresChatHistoryProvider stores the reply as the function loop received it)."""

    def __init__(self, history: CanonicalHistory, gate: ToolGate) -> None:
        self._history = history
        self._gate = gate

    async def load(self) -> Sequence[CanonicalMessage]:
        return await self._history.load()

    async def append(self, messages: Sequence[CanonicalMessage]) -> None:
        await self._history.append([self._asked(message) for message in messages])

    def _asked(self, message: CanonicalMessage) -> CanonicalMessage:
        if not any(isinstance(part, ToolCallPart) for part in message.parts):
            return message
        parts = []
        for part in message.parts:
            effective = (
                self._gate.effective_request(part.call_id)
                if isinstance(part, ToolCallPart)
                else None
            )
            if isinstance(part, ToolCallPart) and effective is not None:
                part = replace(part, arguments=effective.arguments)
            parts.append(part)
        return replace(message, parts=parts)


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
    reasoning_effort: str | None = None
    # Reads a stored result of this run's own tools for tool_result_read.
    read_result: LoadResult | None = None
    # Reads a skill of this run's bot for skill_load. None when the bot has no skill on.
    load_skill: LoadSkill | None = None
    too_long: Callable[[str], Exception] | None = None
    # What the provider raises when it says the request is too long; retried once, shorter.
    refusals: tuple[type[BaseException], ...] = ()
    # The run's own model key or sign-in tokens: removed from tool arguments and results
    # wherever they show. A redaction.Secrets is kept, so a renewed token joins it.
    secrets: Sequence[str] = field(default=(), repr=False)
    # Told each model call's estimated input and whether it was shortened, before the call.
    estimated: Callable[[int, bool], None] | None = None
    # The held calls already settled (refused before anyone was asked, now or before the run
    # resumed, or declined), by model call id: each result as its row keeps it, and whether it
    # failed. Every model call is given these, whatever the framework made for them.
    settled: Mapping[str, tuple[JsonValue, bool]] = field(default_factory=dict)
    budget: Callable[[], RunBudget | None] | None = None


class SettledResults(ChatMiddleware):
    """PostgresChatHistoryProvider.ProvideChatHistoryAsync with ToolCallLedger.PreferRows: each
    model call is given the result a settled call's row says, in place of whatever the framework
    made for it, and the call is answered from its row when the framework made nothing. The
    originals are put back afterwards; the run stores its results from the rows itself."""

    def __init__(self, settled: Mapping[str, tuple[JsonValue, bool]]) -> None:
        self._settled = settled

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        original = context.messages
        context.messages = self._preferred(original)
        try:
            await call_next()
        finally:
            context.messages = original

    def _result(self, call_id: str) -> Content:
        value, is_error = self._settled[call_id]
        return Content.from_function_result(
            call_id,
            result=model_text(value),
            additional_properties={ERROR_PROPERTY: is_error},
        )

    def _preferred(self, messages: Sequence[Message]) -> list[Message]:
        answered = {
            content.call_id
            for message in messages
            for content in message.contents
            if content.type == "function_result"
        }
        shown: list[Message] = []
        for message in messages:
            contents = [
                self._result(content.call_id)
                if content.type == "function_result"
                and content.call_id is not None
                and content.call_id in self._settled
                else content
                for content in message.contents
            ]
            missing = [
                content.call_id
                for content in message.contents
                if content.type == "function_call"
                and content.call_id is not None
                and content.call_id in self._settled
                and content.call_id not in answered
            ]
            shown.append(
                message
                if all(a is b for a, b in zip(contents, message.contents, strict=True))
                else Message(
                    role=message.role,
                    contents=contents,
                    author_name=message.author_name,
                    message_id=message.message_id,
                    additional_properties=dict(message.additional_properties or {}),
                )
            )
            if missing:
                shown.append(
                    Message(role="tool", contents=[self._result(call) for call in missing])
                )
        return shown


def lookup_tools(
    request: RunRequest,
) -> tuple[ToolLookup | None, list[MetaTool]]:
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
    meta: list[MetaTool] = []
    if lookup is not None:
        found = lookup

        async def find(arguments: Mapping[str, JsonValue]) -> ToolOutcome:
            return found.find(arguments)

        async def use(arguments: Mapping[str, JsonValue]) -> ToolOutcome:
            return found.use(arguments)

        meta.append(_meta(FIND_NAME, lookup.find_description, FIND_SCHEMA, find))
        meta.append(_meta(USE_NAME, USE_DESCRIPTION, USE_SCHEMA, use))
    load = request.read_result
    # A run with no tools has no results to read, and is offered nothing.
    if (
        load is not None
        and request.fit is not None
        and request.fit.spill_characters > 0
        and (request.tools or request.load_skill is not None)
    ):
        reader = load

        async def read(arguments: Mapping[str, JsonValue]) -> ToolOutcome:
            return await read_result(arguments, reader)

        meta.append(_meta(READ_RESULT_NAME, READ_DESCRIPTION, READ_SCHEMA, read))
    if request.load_skill is not None:
        skills = request.load_skill

        async def load_one(arguments: Mapping[str, JsonValue]) -> ToolOutcome:
            return await load_skill(arguments, skills)

        meta.append(_meta(SKILL_LOAD_NAME, SKILL_DESCRIPTION, SKILL_SCHEMA, load_one))
    return lookup, meta


def _meta(name: str, description: str, schema: object, call: MetaCall) -> MetaTool:
    return MetaTool(
        FunctionTool(
            name=name,
            description=description,
            input_model=cast("dict[str, object]", schema),
            approval_mode="never_require",
            func=_answered_by_the_gate,
        ),
        call,
    )


async def _answered_by_the_gate(**arguments: object) -> str:
    del arguments
    raise RuntimeError("Lookup tools are answered only through ToolGate.")


class InferenceOptions(ChatOptions[None], total=False):
    reasoning_effort: str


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
        # The framework otherwise silently returns after 40 round trips, even mid-tool loop.
        # The live meter owns the ceiling across calls, approvals and restarts.
        if isinstance(client, FunctionInvocationLayer):
            client.function_invocation_configuration["max_iterations"] = UNLIMITED
        canonical = history or MemoryCanonicalHistory()
        # The request holds the whole conversation, read from DroverHand's own messages, the
        # answer that asked for a held call included. An approval run carries on from it and
        # hands the person's answers as its input (AgentRuntime.ApprovalMessages).
        held = held_turn(session, request)
        if request.approvals:
            run_history = RunHistory([*to_framework_messages(request.messages), *held])
            inputs = [self._approval_message(session, request.approvals)]
        else:
            run_history = RunHistory()
            inputs = to_framework_messages(request.messages)

        lookup, meta = lookup_tools(request)
        tools = build_tools(request.tools)
        _reject_duplicates([*(t.name for t in tools), *(m.tool.name for m in meta)])
        outcomes = ToolOutcomes()
        gate = ToolGate(request.run_id, request.tools, governor, meta, request.secrets, outcomes)
        shaper = (
            RequestShaper(
                request.fit or FitOptions(request.run_id, 0, 0),
                model=request.model,
                lookup=lookup,
                too_long=request.too_long,
                refusals=request.refusals,
                outcomes=outcomes,
                estimated=request.estimated,
                budget=request.budget,
            )
            if request.fit is not None or lookup is not None or request.budget is not None
            else None
        )
        estimated = 0
        agent = Agent(
            client=client,
            default_options=InferenceOptions(reasoning_effort=request.reasoning_effort)
            if request.reasoning_effort
            else None,
            tools=[*tools, *(m.tool for m in meta)],
            middleware=[
                *(_BeforeInference(check) for check in request.checks),
                SettledResults(request.settled),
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
                # Loads, so the framework adds no history of its own to the session.
                run_history,
                FrameworkHistoryProvider(_AskedHistory(canonical, gate), outcomes),
                *([ShaperProvider(shaper)] if shaper is not None else []),
            ],
            require_per_service_call_history_persistence=True,
        )
        waiting: dict[str, ApprovalRequested] = {}
        pending_calls: dict[str, Content] = {}
        while True:
            automatic: list[ApprovalResponse] = []
            deferred: dict[str, tuple[ApprovalRequested, Callable[[], Awaitable[bool | None]]]] = {}
            async for update in _until_ended(agent.run(inputs, session=session, stream=True)):
                if shaper is not None:
                    for step in shaper.estimates[estimated:]:
                        yield StepEstimated(step.tokens, step.shortened)
                    estimated = len(shaper.estimates)
                for event in self._translate(update, gate, pending_calls, lookup):
                    if shaper is not None and isinstance(event, UsageRecorded):
                        event = replace(event, context=shaper.context_use(event.input_tokens))
                    if isinstance(event, ApprovalRequested):
                        decision = gate.prepared_decision(event.call_id)
                        # A partial answer can release calls that waited on a sibling.
                        # On resume the in-memory gate no longer has their decisions.
                        if decision is None and request.approvals:
                            await gate.prepare(
                                event.call_id, event.tool_name, json.loads(event.arguments)
                            )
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
                        if decision is not None and decision.after_batch:
                            deferred[event.request_id] = (
                                replace(event, rule=decision.rule),
                                decision.after_batch,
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
            # Finish sibling tools before reusing consent. With partial responses the
            # framework repeats the still outstanding approvals on the next pass.
            if not automatic:
                for deferred_call, reuse in deferred.values():
                    allowed = await reuse()
                    if allowed is None:
                        continue
                    if allowed:
                        automatic.append(ApprovalResponse(deferred_call.request_id, True))
                    elif deferred_call.request_id not in waiting:
                        waiting[deferred_call.request_id] = deferred_call
                        yield deferred_call
            if not automatic:
                break
            inputs = [self._approval_message(session, automatic)]
        for call in pending_calls.values():
            yield _requested(call, None)
        # A cancelled or failed turn must never replace a resumable checkpoint.
        await sessions.save(
            request.session_key,
            mark_results(cast("dict[str, object]", session.to_dict()), outcomes),
        )

        yield RunFinished("waiting" if waiting else "completed")

    @staticmethod
    async def _load_session(key: SessionKey, sessions: SessionStore) -> AgentSession:
        stored = await sessions.load(key)
        if stored is None:
            return AgentSession()
        try:
            return AgentSession.from_dict(migrate_results(without_history(stored)))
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
                result, is_error = tool_result(content, gate.outcomes)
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


# Where the framework kept its own copy of the conversation before RunHistory replaced it.
_FRAMEWORK_HISTORY = "in_memory"
# The model's answer that asked for the calls a person is deciding, as earlier versions kept it.
_HELD_TURN = "drover_held_turn"


def held_turn(session: AgentSession, request: RunRequest) -> list[Message]:
    """The answer that asked, from a session a run waited with under an earlier version, which
    kept it here because the thread's messages did not. The worker now stores that answer when
    the run waits, as the reference server stores it when its model call returns
    (PostgresChatHistoryProvider.StoreChatHistoryAsync), so a run that resumes reads it from its
    rows and no session holds it. One that does is given it after the rows, once: it is taken
    from the session here. An answer one of whose calls the rows already hold is the rows' to
    tell."""
    raw = session.state.pop(_HELD_TURN, None)
    if not request.approvals or not isinstance(raw, list):
        return []
    # The session restores a kept message as a Message.
    held = [
        item if isinstance(item, Message) else Message.from_dict(item)
        for item in raw
        if isinstance(item, (Message, dict))
    ]
    kept = {
        part.call_id
        for message in request.messages
        if message.run_id == request.run_id
        for part in message.parts
        if isinstance(part, ToolCallPart)
    }
    if any(
        content.type == "function_call" and content.call_id in kept
        for message in held
        for content in message.contents
    ):
        return []
    return held


def without_history(stored: dict[str, object]) -> dict[str, object]:
    """A kept session without the framework's own copy of the conversation. An earlier version
    let the framework keep one, which was replayed in front of every later run's request; the
    conversation is read from DroverHand's own messages alone. Its last answer is kept as the
    held turn, so a run that waited under that version resumes as it would have."""
    state = stored.get("state")
    if not isinstance(state, dict):
        return stored
    kept = state.pop(_FRAMEWORK_HISTORY, None)
    messages = kept.get("messages") if isinstance(kept, dict) else None
    if isinstance(messages, list) and _HELD_TURN not in state:
        start = len(messages)
        while (
            start > 0
            and isinstance(messages[start - 1], dict)
            and messages[start - 1].get("role") == "assistant"
        ):
            start -= 1
        if start < len(messages):
            state[_HELD_TURN] = messages[start:]
    return stored


def migrate_results(stored: dict[str, object]) -> dict[str, object]:
    """A kept session as this version reads it: a result an earlier version kept as
    ``{"is_error":..,"value":..}`` becomes the result itself, its flag a content property. The
    model is then sent every result as the reference server sends it, old ones included."""
    for content in _results(stored):
        properties = content.get("additional_properties")
        if isinstance(properties, dict) and ERROR_PROPERTY in properties:
            continue
        text = content.get("result")
        # Earlier versions sent {"is_error":..,"value":..} from the gate, and {"value": ..,
        # "is_error": ..} for a stored result; nothing else they kept is a JSON object.
        if not isinstance(text, str) or not text.startswith("{"):
            continue
        try:
            decoded = json.loads(text)
        except json.JSONDecodeError:
            continue
        value, is_error = legacy_result(decoded)
        if value is decoded:
            continue
        result = model_text(cast("JsonValue", value))
        content["result"] = result
        content["items"] = [{"type": "text", "text": result}]
        content["additional_properties"] = {
            **(properties if isinstance(properties, dict) else {}),
            ERROR_PROPERTY: is_error,
        }
    return stored


def mark_results(session: dict[str, object], outcomes: ToolOutcomes) -> dict[str, object]:
    """The session to keep, with each of this run's results carrying whether it failed, so a
    later host reads the flag without the run's record."""
    for content in _results(session):
        is_error = outcomes.known(cast("str | None", content.get("call_id")))
        if is_error is None:
            continue
        properties = content.get("additional_properties")
        content["additional_properties"] = {
            **(properties if isinstance(properties, dict) else {}),
            ERROR_PROPERTY: is_error,
        }
    return session


def _results(value: object) -> Iterator[dict[str, object]]:
    """Every function result in a session's JSON, wherever its history keeps it."""
    if isinstance(value, dict):
        if value.get("type") == "function_result":
            yield cast("dict[str, object]", value)
            return
        for item in value.values():
            yield from _results(item)
    elif isinstance(value, list):
        for item in value:
            yield from _results(item)


async def _until_ended(
    updates: AsyncIterable[AgentResponseUpdate],
) -> AsyncIterator[AgentResponseUpdate]:
    """The run's updates. A rule that ended the run at a tool call leaves the framework's tool loop
    as its fail-closed escape; it is handed on as the rule's end (RunSession.EndByRule)."""
    try:
        async for update in updates:
            yield update
    except MiddlewareFailure as failure:
        ended = ended_by_rule(failure)
        if ended is None:
            raise
        raise ended from None
