"""Microsoft Agent Framework runtime behind DroverHand-owned contracts."""

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Protocol, cast

from agent_framework import (
    Agent,
    AgentResponseUpdate,
    AgentSession,
    ChatContext,
    ChatMiddleware,
    ChatOptions,
    Content,
    Message,
    SupportsChatGetResponse,
)

from drover.agents.events import (
    AgentEvent,
    ApprovalRequested,
    ReasoningDelta,
    RunFinished,
    TextDelta,
    ToolCallFinished,
    ToolCallRequested,
    UsageRecorded,
)
from drover.agents.governance import (
    ToolCallRequest,
    ToolCallSanitizer,
    ToolDefinition,
    ToolGate,
    ToolGovernor,
    build_tools,
)
from drover.agents.history import (
    CanonicalHistory,
    CanonicalMessage,
    FrameworkHistoryProvider,
    MemoryCanonicalHistory,
    to_framework_messages,
)
from drover.agents.sessions import SessionKey, SessionStore


@dataclass(frozen=True, slots=True)
class ApprovalResponse:
    request_id: str
    approved: bool


class InferenceCheck(Protocol):
    async def before_inference(self) -> None: ...


class _BeforeInference(ChatMiddleware):
    def __init__(self, check: InferenceCheck) -> None:
        self.check = check

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        await self.check.before_inference()
        await call_next()


@dataclass(frozen=True, slots=True)
class RunRequest:
    run_id: str
    session_key: SessionKey
    messages: Sequence[CanonicalMessage]
    tools: Sequence[ToolDefinition] = ()
    approvals: Sequence[ApprovalResponse] = ()
    checks: Sequence[InferenceCheck] = ()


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

        gate = ToolGate(request.run_id, request.tools, governor)
        agent = Agent(
            client=client,
            tools=build_tools(request.tools),
            middleware=[
                *(_BeforeInference(check) for check in request.checks),
                ToolCallSanitizer(gate),
                gate,
            ],
            context_providers=[FrameworkHistoryProvider(canonical)],
            require_per_service_call_history_persistence=True,
        )
        waiting: dict[str, ApprovalRequested] = {}
        pending_calls: dict[str, Content] = {}
        while True:
            automatic: list[ApprovalResponse] = []
            async for update in agent.run(inputs, session=session, stream=True):
                for event in self._translate(update, gate, pending_calls):
                    if isinstance(event, ApprovalRequested):
                        decision = gate.prepared_decision(event.call_id)
                        if decision is not None and decision.verdict == "refuse":
                            automatic.append(ApprovalResponse(event.request_id, False))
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
