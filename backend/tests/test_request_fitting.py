"""The outgoing copy of a model call: spill, earlier results, repeats, estimates and fitting.

Ported from ToolResultSpillTests.cs, EarlierToolResultsTests.cs, RepeatedToolResultsTests.cs and
RequestCompactionTests.cs.
"""

import json
from collections.abc import Mapping
from typing import Any

import pytest
from agent_framework import Content, Message

from drover.agents.fitting import (
    REFERENCE_PROPERTY,
    ContextTooLong,
    calibration,
    fit,
    fold_repeats,
    message_tokens,
    shorten_earlier,
    spill,
    text_tokens,
)


def _result(message: Message) -> object:
    return next(c for c in message.contents if c.type == "function_result").result


def _tool(call: str, result: object) -> Message:
    return Message(role="tool", contents=[Content.from_function_result(call, result=result)])


def _call(
    call: str, name: str, arguments: str | Mapping[str, Any] | None, *, reasoning: str | None = None
) -> Message:
    contents = [Content(type="text_reasoning", text=reasoning)] if reasoning else []
    contents.append(Content.from_function_call(call, name, arguments=arguments))
    return Message(role="assistant", contents=contents)


def _text(role: str, text: str, *, reference: bool = False) -> Message:
    return Message(
        role=role,
        contents=[Content.from_text(text)],
        additional_properties={REFERENCE_PROPERTY: True} if reference else None,
    )


def _fit(
    messages: list[Message], context: int, reserve: int, keep: int, cal: float = 1.0
) -> list[Message]:
    sizes = [message_tokens(m) for m in messages]
    given, _ = fit(
        messages,
        sizes,
        sum(sizes),
        model="sample",
        context=context,
        reserve=reserve,
        keep_recent=keep,
        calibrated=cal,
    )
    return given


# ------------------------------------------------------------------------------- spill


def test_a_long_result_keeps_its_opening_and_end_and_names_the_reader() -> None:
    text = "a" * 7_000 + "m" * 20_000 + "z" * 3_000
    note = _result(spill(_tool("c9", text), 24_000))
    assert isinstance(note, str)
    assert note.startswith(
        "[This result is 30,000 characters long. Its first 6,000 and last 2,000 characters are "
        'shown. Read the rest with tool_result_read and id "c9"'
    )
    assert f"\n{'a' * 6_000}\n[... 22,000 characters left out ...]\n{'z' * 2_000}" in note
    assert "m" * 10 not in note


def test_a_runs_own_framework_result_is_measured_by_its_value() -> None:
    wrapped = json.dumps({"is_error": False, "value": "x" * 40_000})
    first = _result(spill(_tool("c1", wrapped), 24_000))
    second = _result(spill(_tool("c1", wrapped), 24_000))
    assert first == second
    assert isinstance(first, str)
    assert first.startswith("[This result is 40,000 characters long.")


def test_a_short_result_and_a_zero_limit_leave_the_message_as_it_was() -> None:
    short = _tool("c1", "x" * 24_000)
    long = _tool("c2", "x" * 50_000)
    assert spill(short, 24_000) is short
    assert spill(long, 0) is long


# ----------------------------------------------------------------------------- earlier


def test_a_long_earlier_result_keeps_its_opening_and_says_it_was_cut() -> None:
    text = "a" * 600 + "b" * 3_000
    message = _tool("c1", {"value": {"rows": text}, "is_error": False})
    before = _result(message)
    note = _result(shorten_earlier(message, 2_000))
    assert isinstance(note, str)
    assert note.startswith(
        "[This result is from an earlier turn. It was 3,611 characters long; only the first 500 "
        "are shown."
    )
    assert '{"rows":"aaaa' in note
    assert "b" not in note.split("\n", 1)[1]
    assert _result(message) == before, "the given message is not changed"


def test_a_short_earlier_result_and_a_zero_limit_leave_the_message_as_it_was() -> None:
    short = _tool("c1", {"value": {"count": 4}, "is_error": False})
    long = _tool("c2", "x" * 5_000)
    assert shorten_earlier(short, 2_000) is short
    assert shorten_earlier(long, 0) is long


def test_a_text_result_is_cut_without_its_quotes() -> None:
    note = _result(shorten_earlier(_tool("c1", {"value": "x" * 900, "is_error": True}), 400))
    assert isinstance(note, str)
    assert "It was 900 characters long; only the first 400 are shown." in note
    assert note.endswith("\n" + "x" * 400)


# ----------------------------------------------------------------------------- repeats


def test_repeated_polling_keeps_recent_messages_and_saves_input() -> None:
    payload = "x" * 4000
    messages = [_text("user", "Check progress.")]
    full = folded_total = message_tokens(messages[0])
    for index in range(1, 11):
        call = f"call{index}"
        messages.append(_call(call, "progress", {}, reasoning="Check again."))
        messages.append(_tool(call, payload))
        full += sum(message_tokens(m) for m in messages)
        folded_total += sum(message_tokens(m) for m in fold_repeats(list(messages), 6))
    folded = fold_repeats(messages, 6)
    results = [_result(m) for m in folded if m.role == "tool"]
    assert folded_total < full * 52 // 100
    assert len(results) == 10
    assert all("identical" in str(r) for r in results[:7])
    assert folded[-6:] == messages[-6:]
    assert [m for m in folded if m.role != "tool"] == [m for m in messages if m.role != "tool"]
    assert all(_result(m) == payload for m in messages if m.role == "tool")
    assert sum(message_tokens(m) for m in folded) < sum(message_tokens(m) for m in messages) / 3


def test_only_unambiguous_identical_successive_exchanges_are_folded() -> None:
    payload = "x" * 4000
    earlier = [_call("one", "check", {}), _tool("one", payload)]

    def unchanged(call: Message, response: Message, *between: Message) -> None:
        messages = [*earlier, *between, call, response]
        assert fold_repeats(messages, 1) is messages

    unchanged(_call("two", "other", {}), _tool("two", payload))
    unchanged(_call("two", "check", {"page": 2}), _tool("two", payload))
    unchanged(_call("two", "check", {}), _tool("two", "y" * 4000))
    unchanged(_call("two", "check", {}), _tool("two", {"value": payload, "is_error": True}))
    unchanged(_call("two", "check", {}), _tool("wrong", payload))
    unchanged(_call("one", "check", {}), _tool("one", payload))
    unchanged(_call("two", "check", {}), _tool("two", payload), _text("user", "Check again."))
    earlier[0] = Message(
        role="assistant",
        contents=[
            Content.from_function_call("one", "check", arguments={}),
            Content.from_function_call("parallel", "check", arguments={}),
        ],
    )
    unchanged(_call("two", "check", {}), _tool("two", payload))


# --------------------------------------------------------------------------------- fit


def test_a_short_reply_is_kept_when_the_notice_would_make_the_request_larger() -> None:
    messages = [_text("user", "Start"), _text("assistant", "OK"), _text("user", "Continue")]
    sizes = [message_tokens(m) for m in messages]
    raw = sum(sizes)
    given, estimate = fit(
        messages,
        sizes,
        raw,
        model="sample",
        context=raw + 1,
        reserve=5,
        keep_recent=1,
        calibrated=1,
    )
    assert given is messages
    assert estimate == raw


def test_the_recent_window_keeps_the_entire_parallel_tool_exchange() -> None:
    data = "x" * 1_000
    messages = [
        _text("user", "Start"),
        _text("assistant", "a" * 2_000),
        _text("user", "Compare the two files"),
        Message(
            role="assistant",
            contents=[
                Content(type="text_reasoning", text="Compare", protected_data="signature"),
                Content.from_function_call("one", "read", arguments={}),
                Content.from_function_call("two", "read", arguments={}),
            ],
        ),
        _tool("one", data),
        _tool("two", data),
    ]
    compact = _fit(messages, 1_000, 50, 1)
    assert compact[-3:] == messages[-3:]
    assert messages[1] not in compact


def test_a_pasted_context_heading_does_not_pin_an_old_message() -> None:
    messages = [
        _text("user", "Start"),
        _text("user", "[Project files]\n" + "x" * 4_000),
        _text("user", "Continue"),
    ]
    compact = _fit(messages, 300, 50, 1)
    assert messages[0] in compact
    assert messages[2] in compact
    assert messages[1] not in compact


def test_a_reference_message_is_never_dropped_as_an_exchange() -> None:
    messages = [
        _text("user", "Start"),
        _text("user", "[Summary]\n" + "x" * 400, reference=True),
        _text("assistant", "y" * 4_000),
        _text("user", "Continue"),
    ]
    compact = _fit(messages, 400, 50, 1)
    assert messages[1] in compact
    assert messages[2] not in compact


def test_reference_material_takes_no_place_in_the_recent_window() -> None:
    messages = [
        _text("user", "Start"),
        _text("assistant", "y" * 4_000),
        _text("assistant", "z" * 400),
        _text("user", "[Facts]", reference=True),
        _text("user", "Continue"),
    ]
    compact = _fit(messages, 400, 50, 2)
    assert messages[2] in compact and messages[3] in compact
    assert messages[1] not in compact


def test_oversized_history_loses_a_tool_exchange_and_keeps_the_original_transcript() -> None:
    messages = [
        _text("system", "Follow the rules."),
        _text("user", "Original task"),
        _call("one", "lookup", {}),
        _tool("one", "x" * 4000),
        _text("user", "Continue"),
    ]
    compact = _fit(messages, 300, 50, 1)
    assert messages[1] in compact
    assert messages[4] in compact
    results = [c for m in compact for c in m.contents if c.type == "function_result"]
    assert len(results) == 1
    assert "left out" in str(results[0].result)
    assert compact[0] is messages[0]
    assert compact[1].text == "Earlier parts of this conversation were left out to fit this model."
    assert len(messages) == 5


def test_a_fitting_request_passes_and_an_indivisible_oversize_request_explains() -> None:
    messages = [_text("user", "x" * 500)]
    assert _fit(messages, 1000, 50, 1) is messages
    with pytest.raises(ContextTooLong, match="Send a shorter message or fewer files"):
        _fit(messages, 100, 50, 1)


@pytest.mark.parametrize("keep", range(1, 10))
def test_dropped_tool_groups_keep_calls_and_results_paired(keep: int) -> None:
    messages = [_text("user", "Goal")]
    for number in range(1, 11):
        messages.append(_call(str(number), "lookup", "x" * 500))
        messages.append(_tool(str(number), str(number)))
    given = _fit(messages, 1400, 100, keep)
    calls = [c.call_id for m in given for c in m.contents if c.type == "function_call"]
    results = [c.call_id for m in given for c in m.contents if c.type == "function_result"]
    assert calls == results
    assert given[-keep:] == messages[-keep:]


def test_token_estimates_include_images_and_calibration_stays_bounded() -> None:
    assert message_tokens(_text("user", "abc")) == 5
    image = Message(
        role="user",
        contents=[Content.from_text("abcd"), Content.from_data(b"\x00", "image/png")],
    )
    assert message_tokens(image) == 1606
    assert calibration(1, 100) == 0.5
    assert calibration(100, 1) == 2
    assert text_tokens(16) == 5


def test_compaction_returns_the_exact_estimate_without_rescanning() -> None:
    messages = [
        _text("system", "Follow the rules."),
        _text("user", "Original task"),
        Message(
            role="assistant",
            contents=[
                Content(type="text_reasoning", text="r" * 2_000, protected_data="protected"),
                Content.from_function_call("one", "lookup", arguments="a" * 500),
            ],
        ),
        _tool("one", "x" * 4_000),
        _text("user", "Continue"),
    ]
    sizes = [message_tokens(m) for m in messages]
    compacted, estimate = fit(
        messages,
        sizes,
        sum(sizes),
        model="sample",
        context=700,
        reserve=50,
        keep_recent=1,
        calibrated=1,
    )
    assert compacted is not messages
    assert estimate == sum(message_tokens(m) for m in compacted)
