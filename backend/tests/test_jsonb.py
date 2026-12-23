"""JSON is made storable by replacing NUL characters and nothing that only spells one."""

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
    ],
)
async def test_nul_characters_are_replaced_and_text_that_spells_one_is_kept(
    database: asyncpg.Connection, value: object, kept: object
) -> None:
    for ascii_only in (True, False):
        encoded = storable(json.dumps(value, ensure_ascii=ascii_only))
        stored = await database.fetchval("SELECT $1::jsonb::text", encoded)
        assert json.loads(stored) == json.loads(encoded) == kept
