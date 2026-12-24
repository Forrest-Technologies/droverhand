"""JSON is made storable by replacing NUL characters and halves of surrogate pairs, and nothing
that only spells one."""

from __future__ import annotations

import json
import re
from typing import Any

import asyncpg
import pytest

from drover.data import jsonb, storable


@pytest.mark.parametrize(
    ("value", "kept"),
    [
        ({"a": "one\0two"}, {"a": "one\ufffdtwo"}),
        (["\0\0", {"\0key": 1}], ["\ufffd\ufffd", {"\ufffdkey": 1}]),
        ("a path C:\\u0000", "a path C:\\u0000"),
        ("a slash \\\0", "a slash \\\ufffd"),
        ("two \\\\u0000 and \0", "two \\\\u0000 and \ufffd"),
        ({"plain": "é"}, {"plain": "é"}),
        ("half \ud83d of a pair", "half \ufffd of a pair"),
        (["\ude00", "\ud83d"], ["\ufffd", "\ufffd"]),
        ("\ud83d\ud83d\ude00\ude00", "\ufffd\U0001f600\ufffd"),
        ("whole \U0001f600", "whole \U0001f600"),
        ("a path C:\\ud83d", "a path C:\\ud83d"),
        ("a slash \\\ud83d", "a slash \\\ufffd"),
    ],
)
async def test_what_jsonb_cannot_hold_is_replaced_and_text_that_spells_it_is_kept(
    database: asyncpg.Connection, value: object, kept: object
) -> None:
    for ascii_only in (True, False):
        encoded = storable(json.dumps(value, ensure_ascii=ascii_only))
        stored = await database.fetchval("SELECT $1::jsonb::text", encoded)
        assert json.loads(stored) == json.loads(encoded) == kept


class _Counted:
    """The pattern, counting how often it reads a text."""

    def __init__(self) -> None:
        self.reads = 0

    def sub(self, *arguments: Any) -> str:
        self.reads += 1
        return _PATTERN.sub(*arguments)


_PATTERN = jsonb._UNSTORABLE


@pytest.mark.parametrize(
    ("value", "reads"),
    [
        ("plain", 0),
        ("\u4e2d\u6587 \u00e9 \u0e01 \x01", 0),
        ("a path C:\\users", 0),
        ("whole \U0001f600", 1),
        ("a path C:\\u0000", 1),
        ("one\0two", 1),
        ("half \ud83d", 1),
    ],
)
def test_only_text_that_may_hold_something_unstorable_is_read_by_the_pattern(
    monkeypatch: pytest.MonkeyPatch, value: str, reads: int
) -> None:
    encoded = json.dumps(value)
    counted = _Counted()
    monkeypatch.setattr(jsonb, "_UNSTORABLE", counted)

    for spelled in (encoded, encoded.replace("\\ud83d", "\\uD83D")):
        counted.reads = 0
        kept = storable(spelled)
        assert counted.reads == reads
        # What the pattern would have made of it, had it read it.
        assert kept == _PATTERN.sub(_replaced, spelled)


def _replaced(found: re.Match[str]) -> str:
    return found[0] if found[1] else "\\ufffd"
