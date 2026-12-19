"""Conversation-summary planning and prompt boundary proofs."""

import secrets
from uuid import uuid4

import pytest

from drover.redaction import redact
from drover.worker.summaries import (
    INSTRUCTION,
    MAX_SUMMARY_TOKENS,
    SummaryMessage,
    _fit,
    _tokens,
    framing,
    plan_summary,
)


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


def test_a_pass_is_fitted_by_what_is_sent_after_the_key_is_removed() -> None:
    """ConversationSummarizer.FitSummary estimates Request(pass, new Redactor([key])): the
    framing as sent, with the connection's key already replaced by the mark."""
    key = secrets.token_urlsafe(96)
    messages = (
        _message(1, text=" ".join([key] * 20)),
        _message(2, "assistant", "noted"),
    )
    plan = plan_summary(None, None, None, messages, token_threshold=1, keep_recent=0)
    assert plan is not None
    sent = redact(framing(plan), [key])
    context = _tokens(INSTRUCTION) + _tokens(sent) + MAX_SUMMARY_TOKENS

    assert len(_fit(plan, context, [key]).covered) == 2
    # Counted with the key in it, the first message alone does not fit.
    with pytest.raises(ValueError, match="too large"):
        _fit(plan, context, [])
