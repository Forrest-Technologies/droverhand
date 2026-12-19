"""RunSession.Preview: the start of a tool's result as the live conversation shows it."""

from __future__ import annotations

from drover.agents.governance import JsonValue
from drover.redaction import MARK, Secrets
from drover.worker.tools import preview


def test_a_string_is_shown_as_it_is_and_anything_else_as_compact_dotnet_json() -> None:
    assert preview("plain <text> é", ()) == "plain <text> é"
    assert preview({"a": [1, "é<"], "b": None}, ()) == '{"a":[1,"\\u00E9\\u003C"],"b":null}'


def test_it_is_redacted_before_it_is_cut() -> None:
    key = "run-key-" + "k" * 30
    # The key straddles the cut: cutting first would leave its start in the preview.
    text = "x" * 480 + key
    assert preview(text, Secrets([key])) == "x" * 480 + MARK
    text = "x" * 485 + key
    assert preview({"echo": text}, Secrets([key])) == '{"echo":"' + "x" * 485 + MARK[:6]


def test_it_is_cut_at_500_utf16_units_as_dotnet_cuts_it() -> None:
    assert preview("y" * 600, ()) == "y" * 500
    # Each emoji is two UTF-16 units: 250 of them fill the preview.
    assert preview("😀" * 300, ()) == "😀" * 250
    # A pair cut in two leaves a lone half, which System.Text.Json writes as U+FFFD.
    assert preview("y" + "😀" * 300, ()) == "y" + "😀" * 249 + "\ufffd"


def test_a_card_is_shown_whole() -> None:
    card: JsonValue = {"kind": "board", "title": "z" * 900}
    assert len(preview(card, (), "conversation_show")) > 900
    assert len(preview(card, (), "other_tool")) == 500
