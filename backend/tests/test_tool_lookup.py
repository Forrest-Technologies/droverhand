"""Which tools a run lists, how tools_find and tools_use reach the rest, and the result reader.

Ported from ToolLookupTests.cs, ToolArgumentSchemaTests.cs and the reader in ToolResultReader.cs.
"""

import json
from collections.abc import Mapping
from typing import Any

import pytest

from drover.agents import ToolDefinition, ToolOutcome
from drover.agents.arguments import problem
from drover.agents.governance import JsonValue
from drover.agents.lookup import (
    FIND_NAME,
    USE_NAME,
    ToolLookup,
    preferred,
    read_result,
    split,
)


def _definitions(*tools: tuple[str, bool]) -> list[ToolDefinition]:
    return [
        ToolDefinition(f"id-{name}", name, "", {"type": "object"}, defined_by_server=server)
        for name, server in tools
    ]


def _function(
    name: str, description: str, schema: Mapping[str, object] | None = None, *, asks: bool = False
) -> ToolDefinition:
    return ToolDefinition(
        f"id-{name}",
        name,
        description,
        schema or {"type": "object"},
        requires_approval=asks,
        defined_by_server=True,
    )


def _lookup() -> ToolLookup:
    return ToolLookup(
        [
            _function(
                "crm__update",
                "Changes a deal's stage. Can also send mail to the owner.",
                {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "stage": {"type": "string", "enum": ["open", "won"]},
                    },
                    "required": ["id"],
                    "additionalProperties": False,
                },
            ),
            _function("mail__send", "Sends an email.", asks=True),
            _function(
                "crm__update_deal",
                "Moves a deal.",
                {
                    "type": "object",
                    "properties": {
                        "pipeline": {"type": "string", "description": "The sales pipeline."},
                        "stage": {"type": "string"},
                    },
                },
            ),
            _function("files__read", "Reads a file."),
        ],
        ["thread_show"],
        10,
    )


def _use(name: str, arguments: str) -> dict[str, object]:
    return {"name": name, "arguments": json.loads(arguments)}


def _result(outcome: ToolOutcome) -> Any:
    return outcome.result


# ---------------------------------------------------------------------------- listing


def test_a_run_within_the_limit_lists_every_tool() -> None:
    tools = _definitions(("thread_show", False), ("crm__find", True))
    found = split(tools, 30)
    assert list(found.direct) == tools
    assert not found.lookup


def test_past_the_limit_every_built_in_stays_listed_and_server_tools_fill_the_rest() -> None:
    tools = _definitions(
        ("a_builtin", False),
        ("b_builtin", False),
        ("crm__find", True),
        ("crm__update", True),
        ("mail__send", True),
    )
    found = split(tools, 3)
    assert [t.name for t in found.direct] == ["a_builtin", "b_builtin", "crm__find"]
    assert [t.name for t in found.lookup] == ["crm__update", "mail__send"]


def test_built_ins_past_the_limit_are_all_listed_and_every_server_tool_is_looked_up() -> None:
    tools = _definitions(("a_builtin", False), ("b_builtin", False), ("crm__find", True))
    found = split(tools, 1)
    assert [t.name for t in found.direct] == ["a_builtin", "b_builtin"]
    assert [t.name for t in found.lookup] == ["crm__find"]


def test_likely_tools_stay_listed_even_when_built_ins_fill_the_limit() -> None:
    tools = _definitions(
        ("a_builtin", False),
        ("b_builtin", False),
        ("crm__find", True),
        ("crm__update", True),
        ("mail__send", True),
    )
    found = split(tools, 1, likely=2)
    assert [t.name for t in found.direct] == ["a_builtin", "b_builtin", "crm__find", "crm__update"]
    assert [t.name for t in found.lookup] == ["mail__send"]


def test_preferred_tools_are_listed_first_and_the_list_keeps_the_run_order() -> None:
    tools = _definitions(
        ("a_builtin", False),
        ("crm__find", True),
        ("crm__update", True),
        ("mail__send", True),
        ("notes__add", True),
    )
    mail, notes = tools[3].tool_id, tools[4].tool_id
    found = split(tools, 3, likely=2, preferred=[notes, tools[0].tool_id, mail, notes])
    assert [t.name for t in found.direct] == ["a_builtin", "mail__send", "notes__add"]
    assert [t.name for t in found.lookup] == ["crm__find", "crm__update"]


def test_a_limit_of_zero_lists_every_tool() -> None:
    tools = _definitions(("a_builtin", False), ("crm__find", True), ("crm__update", True))
    assert not split(tools, 0).lookup


def test_recent_tools_then_the_persons_words_pick_the_likely_tools() -> None:
    tools = [
        ToolDefinition("b", "a_builtin", "", {}),
        _function("crm__update", "Changes a deal."),
        _function("mail__send", "Sends an email."),
        _function("files__read", "Reads a file."),
    ]
    chosen = preferred(tools, 2, 8, ["id-files__read", "b", "gone"], "send an email to Ann")
    assert chosen[0] == "id-files__read"
    assert chosen[1] == "id-mail__send"
    assert preferred(tools, 10, 8, ["id-files__read"], "mail") == []


# -------------------------------------------------------------------------------- use


def test_a_valid_tools_use_call_becomes_the_real_call() -> None:
    real = _lookup().resolve(_use("crm__update", '{"id":"42","stage":"won"}'))
    assert real == ("crm__update", {"id": "42", "stage": "won"})


def test_arguments_sent_as_a_json_string_are_read_as_the_object() -> None:
    real = _lookup().resolve({"name": "crm__update", "arguments": '{"id":"42"}'})
    assert real == ("crm__update", {"id": "42"})


@pytest.mark.parametrize(
    ("name", "arguments", "reason"),
    [
        ("crm__nothing", '{"id":"1"}', "No tool is named crm__nothing."),
        ("thread_show", "{}", "Call thread_show directly."),
        ("crm__update", "{}", "crm__update: arguments needs id."),
        (
            "crm__update",
            '{"id":"1","owner":"x"}',
            "crm__update: arguments has no owner. It takes id, stage.",
        ),
        ("crm__update", '{"id":1}', "crm__update: arguments.id must be a string, not a number."),
        (
            "crm__update",
            '{"id":"1","stage":"lost"}',
            'crm__update: arguments.stage must be one of "open", "won".',
        ),
    ],
)
def test_a_call_that_cannot_be_made_stays_a_tools_use_call_that_says_why(
    name: str, arguments: str, reason: str
) -> None:
    lookup = _lookup()
    call = _use(name, arguments)
    assert lookup.resolve(call) is None
    outcome = lookup.use(call)
    assert outcome.is_error
    assert _result(outcome)["error"].startswith(reason)


def test_a_tool_can_be_used_by_the_short_name_its_group_lists() -> None:
    real = _lookup().resolve(_use("update_deal", '{"stage":"won"}'))
    assert real is not None
    assert real[0] == "crm__update_deal"


def test_a_short_name_two_groups_share_asks_for_the_full_name() -> None:
    lookup = ToolLookup(
        [_function("crm__search", "Finds deals."), _function("mail__search", "Finds mail.")],
        [],
        10,
    )
    call = _use("search", "{}")
    assert lookup.resolve(call) is None
    assert _result(lookup.use(call))["error"] == (
        "More than one tool is named search: crm__search, mail__search. Pass the full name."
    )


def test_a_refused_call_to_a_real_tool_carries_its_schema() -> None:
    refusal = _result(_lookup().use(_use("crm__update", "{}")))
    assert refusal["name"] == "crm__update"
    assert refusal["input_schema"]["required"][0] == "id"


def test_an_unknown_name_is_answered_with_the_closest_names() -> None:
    refusal = _result(_lookup().use(_use("crm__move_deal", "{}")))
    assert "The closest are crm__update_deal" in refusal["error"]
    assert "input_schema" not in refusal


def test_a_stored_call_goes_back_to_the_model_as_its_tools_use_call() -> None:
    lookup = _lookup()
    real = lookup.resolve(_use("crm__update", '{"id":"42"}'))
    assert real is not None
    shown = ToolLookup.disguise(*real)
    assert lookup.resolve(shown) == real


# ------------------------------------------------------------------------------- find


def test_find_puts_a_tool_named_for_the_task_first_and_says_which_ask() -> None:
    found = _result(_lookup().find({"query": "send mail"}))
    assert [t["name"] for t in found] == ["mail__send", "crm__update"]
    assert found[0]["asks"] is True
    assert found[0]["input_schema"]["type"] == "object"


def test_find_returns_no_more_than_the_limit_and_refuses_an_empty_query() -> None:
    lookup = ToolLookup(
        [_function(f"crm__record_{i:02}", "Reads a record.") for i in range(1, 21)], [], 3
    )
    assert len(_result(lookup.find({"query": "record", "limit": 9}))) == 3
    assert lookup.find({"query": " "}).is_error
    assert lookup.find_description.startswith(
        "You have 20 more tools that are not listed here, in these groups: crm (20: record_01"
    )


def test_only_the_two_best_matches_carry_their_schema() -> None:
    lookup = ToolLookup(
        [_function(f"crm__record_{i:02}", "Reads a record.") for i in range(1, 7)], [], 10
    )
    found = _result(lookup.find({"query": "record", "limit": 5}))
    assert [t["input_schema"] is not None for t in found] == [True, True, False, False, False]


def test_find_names_each_group_with_its_count_and_a_few_of_its_tools() -> None:
    description = _lookup().find_description
    assert "crm (2: update, update_deal)" in description
    assert "files (1: read)" in description
    assert "mail (1: send)" in description


def test_a_group_alone_lists_every_tool_in_it_without_schemas() -> None:
    listing = _result(_lookup().find({"group": "CRM"}))
    assert listing["count"] == 2
    assert [t["name"] for t in listing["tools"]] == ["crm__update", "crm__update_deal"]
    assert all("input_schema" not in t for t in listing["tools"])


def test_an_unknown_group_is_refused_with_the_groups_there_are() -> None:
    outcome = _lookup().find({"group": "billing"})
    assert outcome.is_error
    assert _result(outcome)["error"] == (
        "There is no group billing. The groups are: crm, files, mail."
    )


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("updates the deals stage", "crm__update_deal"),
        ("update_deal", "crm__update_deal"),
        ("crm__update", "crm__update"),
        ("reading files", "files__read"),
        ("pipeline", "crm__update_deal"),
    ],
)
def test_search_ranks_by_name_group_description_and_arguments(query: str, first: str) -> None:
    assert _result(_lookup().find({"query": query}))[0]["name"] == first


def test_a_query_with_a_group_searches_only_that_group() -> None:
    found = _result(_lookup().find({"query": "send mail", "group": "crm"}))
    assert {t["group"] for t in found} == {"crm"}


def test_the_meta_tool_names_are_the_reference_names() -> None:
    assert (FIND_NAME, USE_NAME) == ("tools_find", "tools_use")


# ----------------------------------------------------------------------------- schema

_SCHEMA: Mapping[str, object] = json.loads("""
{
  "type": "object",
  "$defs": { "tag": { "type": "string", "minLength": 2, "maxLength": 5 } },
  "properties": {
    "title": { "type": "string", "pattern": "^[A-Z]" },
    "count": { "type": "integer", "minimum": 1, "maximum": 10 },
    "ratio": { "type": "number", "exclusiveMaximum": 1 },
    "kind": { "enum": ["task", "bug"] },
    "tags": { "type": "array", "items": { "$ref": "#/$defs/tag" }, "maxItems": 3, "uniqueItems": true },
    "owner": { "type": ["string", "null"] },
    "due": { "type": "string", "format": "date" },
    "target": { "anyOf": [ { "type": "integer" }, { "type": "string", "minLength": 3 } ] },
    "nested": { "type": "object", "properties": { "on": { "type": "boolean" } }, "required": ["on"], "additionalProperties": false }
  },
  "required": ["title"],
  "additionalProperties": false
}
""")


@pytest.mark.parametrize(
    "arguments",
    [
        '{"title":"Ship"}',
        '{"title":"Ship","count":3,"ratio":0.5,"kind":"bug","tags":["ab","cde"],"owner":null,"due":"not-a-date","target":7}',
        '{"title":"Ship","target":"abc","nested":{"on":true}}',
        '{"title":"Ship","count":2.0}',
        '{"title":"Ship","ratio":null}',
    ],
)
def test_arguments_that_fit_pass(arguments: str) -> None:
    assert problem(_SCHEMA, json.loads(arguments)) is None


@pytest.mark.parametrize(
    ("arguments", "found"),
    [
        ("{}", "arguments needs title."),
        ('{"title":"ship"}', "arguments.title must match the pattern ^[A-Z]."),
        ('{"title":"Ship","count":2.5}', "arguments.count must be an integer, not a number."),
        ('{"title":"Ship","count":11}', "arguments.count must be at most 10."),
        ('{"title":"Ship","ratio":1}', "arguments.ratio must be less than 1."),
        ('{"title":"Ship","kind":"epic"}', 'arguments.kind must be one of "task", "bug".'),
        ('{"title":"Ship","tags":["a"]}', "arguments.tags[0] needs at least 2 characters."),
        (
            '{"title":"Ship","tags":["ab","ab"]}',
            "arguments.tags has the same item twice, at 0 and 1.",
        ),
        ('{"title":"Ship","tags":["ab","cd","ef","gh"]}', "arguments.tags takes at most 3 items."),
        ('{"title":"Ship","target":"ab"}', "arguments.target must be an integer, not a string."),
        ('{"title":"Ship","nested":{}}', "arguments.nested needs on."),
        (
            '{"title":"Ship","nested":{"on":"yes"}}',
            "arguments.nested.on must be a boolean, not a string.",
        ),
        (
            '{"title":"Ship","colour":"red"}',
            "arguments has no colour. It takes title, count, ratio, kind, tags, owner, due, target, nested.",
        ),
    ],
)
def test_the_first_problem_is_named_with_where_it_is(arguments: str, found: str) -> None:
    assert problem(_SCHEMA, json.loads(arguments)) == found


def test_a_pattern_that_cannot_be_read_is_left_to_the_tool_server() -> None:
    schema = {"type": "object", "properties": {"name": {"type": "string", "pattern": "(?<"}}}
    assert problem(schema, {"name": "x"}) is None


def test_a_schema_that_is_not_an_object_takes_anything() -> None:
    assert problem(True, {"a": 1}) is None


# ----------------------------------------------------------------------------- reader


def _stored(results: Mapping[str, JsonValue]) -> Any:
    async def load(call: str) -> tuple[bool, JsonValue]:
        return (call in results, results.get(call))

    return load


async def test_the_reader_reads_a_slice_by_offset_and_says_where_the_next_starts() -> None:
    text = "a" * 20_000 + "z" * 5
    outcome = await read_result({"id": "c1", "offset": 12_000}, _stored({"c1": text}))
    body = _result(outcome)
    assert body["length"] == 20_005
    assert body["offset"] == 12_000
    assert len(body["text"]) == 8_005
    assert body["next_offset"] is None
    first = _result(await read_result({"id": "c1"}, _stored({"c1": text})))
    assert len(first["text"]) == 12_000
    assert first["next_offset"] == 12_000


async def test_the_reader_finds_lines_case_ignored_with_their_numbers() -> None:
    stored = _stored({"c1": {"rows": "x"}, "c2": "one\nTwo ERROR here\nthree\n" + "error " * 80})
    body = _result(await read_result({"id": "c2", "find": "error"}, stored))
    assert body["found"] == 2
    assert body["matches"][0] == {"line": 2, "text": "Two ERROR here"}
    assert body["matches"][1]["text"].endswith("…")
    assert len(body["matches"][1]["text"]) == 300
    whole = _result(await read_result({"id": "c1"}, stored))
    assert whole["text"] == '{"rows":"x"}'


async def test_the_reader_refuses_a_call_this_run_did_not_store() -> None:
    outcome = await read_result({"id": "other"}, _stored({}))
    assert outcome.is_error
    assert "cannot be read here: call its tool again" in _result(outcome)["error"]
    assert (await read_result({}, _stored({}))).is_error
