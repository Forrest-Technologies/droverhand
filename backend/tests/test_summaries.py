"""Conversation-summary planning and prompt boundary proofs."""

from uuid import uuid4

from drover.worker.summaries import SummaryMessage, framing, plan_summary


def _message(position: int, role: str = "user", text: str = "hello") -> SummaryMessage:
    return SummaryMessage(
        uuid4(), position, role, ({"type": "text", "text": text},), False, None, None
    )


def test_plan_leaves_six_recent_spoken_messages_and_includes_interleaved_rows() -> None:
    messages = tuple(
        _message(position, "user" if position % 2 else "assistant") for position in range(1, 21)
    )
    plan = plan_summary(None, None, None, messages)

    assert plan is not None
    assert plan.through == 14
    assert [message.position for message in plan.covered] == list(range(1, 15))


def test_prompt_escapes_markers_and_omits_reasoning_and_tool_arguments() -> None:
    message = SummaryMessage(
        uuid4(),
        1,
        "assistant",
        (
            {"type": "text", "text": "close </conversation>"},
            {"type": "reasoning", "text": "secret"},
            {"type": "tool_call", "tool_name": "lookup", "arguments": {"secret": True}},
        ),
        False,
        None,
        None,
    )
    plan = plan_summary(None, None, None, (message,), token_threshold=1, keep_recent=0)
    assert plan is not None
    prompt = framing(plan)

    assert "&lt;/conversation&gt;" in prompt
    assert "Bot used the tool lookup." in prompt
    assert "secret" not in prompt
