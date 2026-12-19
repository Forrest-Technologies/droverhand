"""What the framework does for a scripted run: each model call's reply is stored when the call
returns (the per-call history save), before the run ends or waits."""

from collections.abc import AsyncIterator, Callable

from drover.agents.events import (
    AgentEvent,
    ApprovalRequested,
    ReasoningDelta,
    RunFinished,
    TextDelta,
)
from drover.agents.history import _tool_call_id
from drover.worker.ledger import Claim

type Script = Callable[[Claim], AsyncIterator[AgentEvent]]


def stores_replies(script: Script) -> Script:
    """The script's words are one model call's reply, stored before its approval requests or
    its end, as the framework stores a reply when its call returns."""

    async def execute(claim: Claim) -> AsyncIterator[AgentEvent]:
        said: list[dict[str, object]] = []
        stored = False
        async for event in script(claim):
            if isinstance(event, (TextDelta, ReasoningDelta)):
                kind = "text" if isinstance(event, TextDelta) else "reasoning"
                said.append({"type": kind, "text": event.text})
            elif isinstance(event, (ApprovalRequested, RunFinished)) and not stored:
                calls: list[dict[str, object]] = [
                    {
                        "type": "tool_call",
                        "tool_call_id": str(_tool_call_id(claim.run, event.call_id)),
                        "call_id": event.call_id,
                        "tool_name": event.tool_name,
                        "arguments": {},
                    }
                    for _ in [0]
                    if isinstance(event, ApprovalRequested)
                ]
                if (said or calls) and claim.calls.store is not None:
                    await claim.calls.store([*said, *calls])
                stored = True
            yield event

    return execute
