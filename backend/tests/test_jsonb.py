"""JSON is made storable by replacing NUL characters and halves of surrogate pairs, and nothing
that only spells one."""

from __future__ import annotations

import json

import asyncpg
import pytest

from drover.data import storable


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
