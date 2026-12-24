"""What a run reaches without a grant: ``tools_find``, ``tools_use``, ``tool_result_read`` and
``skill_load``.

Port of ListedTools.cs, ToolIndex.cs, ToolLookup.cs and ToolResultReader.cs. Past the run's
direct limit, the tool servers' tools that do not fit are left out of what the model is sent.
``tools_find`` searches them, and a ``tools_use`` call becomes the call to the real tool where
the model's answer arrives, so the gate, the approval, the ledger row and every event see the
real tool. The lookup reaches only tools this run was granted, so it widens nothing.
``skill_load`` returns the text of a skill a person switched on for this bot, and calls nothing.
"""

import json
import math
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import cast

from drover.agents.arguments import problem as argument_problem
from drover.agents.governance import JsonValue, ToolDefinition, ToolOutcome
from drover.skills.document import is_name

FIND_NAME = "tools_find"
USE_NAME = "tools_use"
READ_RESULT_NAME = "tool_result_read"
SKILL_LOAD_NAME = "skill_load"
LOOKUP_NAMES = frozenset({FIND_NAME, USE_NAME, READ_RESULT_NAME, SKILL_LOAD_NAME})
# What a tool event says about a call the model made through tools_use.
VIA = "tools.use"

_SUGGESTIONS = 3
_MAX_QUERY = 200
_MAX_DESCRIPTION = 400
_DEFAULT_FIND = 5
# Only the best matches carry their schema: one schema can be thousands of characters.
_SCHEMA_HITS = 2
_MAX_GROUP_LISTING = 200
_MAX_GROUP_DESCRIPTION = 160
_MAX_FIND_DESCRIPTION = 2_000

FIND_SCHEMA: Mapping[str, object] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "minLength": 1,
            "maxLength": 200,
            "description": "What you need to do, in a few words, or a tool's name.",
        },
        "group": {
            "type": "string",
            "description": "One of the groups named above. Alone, it lists every tool in the group; with a query, it searches only that group.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 10,
            "description": "How many tools a search returns. Default 5.",
        },
    },
}
USE_SCHEMA: Mapping[str, object] = {
    "type": "object",
    "properties": {
        "name": {
            "type": "string",
            "description": "A tool's name, as tools_find returns it or as its group lists it.",
        },
        "arguments": {
            "type": "object",
            "description": "The tool's arguments, as its input_schema says.",
        },
    },
    "required": ["name", "arguments"],
}
USE_DESCRIPTION = (
    "Runs a tool that is not listed here. Pass its name, as tools_find returns it or as its group "
    "lists it, and its arguments as its input_schema says. When you already know the arguments, "
    "call it without searching first: a wrong argument returns the tool's input_schema."
)
READ_SCHEMA: Mapping[str, object] = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "description": "The id the shortened result names."},
        "offset": {
            "type": "integer",
            "minimum": 0,
            "description": "Where to start reading, in characters. Default 0.",
        },
        "length": {
            "type": "integer",
            "minimum": 1,
            "maximum": 12000,
            "description": "How many characters to read. Default 12000.",
        },
        "find": {
            "type": "string",
            "minLength": 1,
            "maxLength": 200,
            "description": "Instead of a slice: the lines that contain this text, case ignored, with their line numbers.",
        },
    },
    "required": ["id"],
    "additionalProperties": False,
}
READ_DESCRIPTION = (
    "Reads more of a long result one of your tools returned in this conversation turn, when you "
    "were shown only its opening and end. Pass the id the result names, and an offset to read "
    "from, or find to get the lines that contain a word."
)
SKILL_SCHEMA: Mapping[str, object] = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "The skill's name, from your list of skills."}
    },
    "required": ["name"],
    "additionalProperties": False,
}
SKILL_DESCRIPTION = (
    "Reads the steps of one of your skills. Load a skill when the work matches what it is for, "
    "and before you follow it."
)
READ_MAX_LENGTH = 12_000
READ_MAX_MATCHES = 40
_READ_MAX_LINE = 300


def refusal(message: str) -> ToolOutcome:
    return ToolOutcome({"error": message}, is_error=True)


# ---------------------------------------------------------------------------------- listing


@dataclass(frozen=True, slots=True)
class ToolSplit:
    direct: Sequence[ToolDefinition]
    lookup: Sequence[ToolDefinition]


def split(
    tools: Sequence[ToolDefinition],
    limit: int,
    likely: int = 0,
    preferred: Sequence[str] = (),
) -> ToolSplit:
    """Which tools the model is shown by name (ListedTools.Split).

    Built-in tools always are. Past ``limit`` the tool servers' tools fill what is left of it, at
    least ``likely`` of them: first those in ``preferred`` (tool ids), then the rest in list order.
    Both lists keep the run's own order, so what the model is sent does not depend on the ranking.
    """
    if limit <= 0 or len(tools) <= limit:
        return ToolSplit(tools, ())
    builtins = sum(1 for tool in tools if not tool.defined_by_server)
    room = max(limit - builtins, max(0, likely))
    server = [tool for tool in tools if tool.defined_by_server]
    rank: dict[str, int] = {}
    for tool_id in preferred:
        rank.setdefault(tool_id, len(rank))
    ordered = sorted(
        enumerate(server), key=lambda pair: rank.get(pair[1].tool_id, len(rank) + pair[0])
    )
    chosen = {id(tool) for _, tool in ordered[:room]}
    return ToolSplit(
        [tool for tool in tools if not tool.defined_by_server or id(tool) in chosen],
        [tool for tool in server if id(tool) not in chosen],
    )


# ------------------------------------------------------------------------------------ index

_FILLER = frozenset(
    [
        "the",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "by",
        "is",
        "it",
        "this",
        "that",
        "be",
        "as",
        "at",
        "from",
        "my",
        "me",
        "a",
    ]
)
_NAME_WEIGHT = 3.0
_GROUP_WEIGHT = 2.0
_DESCRIPTION_WEIGHT = 1.0
_ARGUMENT_WEIGHT = 0.5
_K1 = 1.2
_B = 0.75
_STEM = 5
_SAMPLE = 6


def _stem(word: str) -> str | None:
    if len(word) < 2 or word in _FILLER:
        return None
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return word[:_STEM]


def terms(text: str) -> list[str]:
    """Crude stems: camelCase and separators split words, case and plural "s" are ignored, and a
    longer word is cut to its first five letters, so "updates", "updated" and "update" match."""
    found: list[str] = []
    word: list[str] = []
    previous = ""
    for character in text + " ":
        starts = character.isupper() and previous.islower()
        if not character.isalnum() or starts:
            if (stem := _stem("".join(word))) is not None:
                found.append(stem)
            word.clear()
        if character.isalnum():
            word.append(character.lower())
        previous = character
    return found


def short_name(name: str) -> str:
    """A tool's name without its connection's prefix, as the model reads it in a group's sample."""
    separator = name.find("__")
    return name[separator + 2 :] if separator > 0 else name


def group_of(tool: ToolDefinition) -> str:
    if tool.group:
        return tool.group
    separator = tool.name.find("__")
    return tool.name[:separator] if separator > 0 else "other"


def _argument_text(schema: Mapping[str, object]) -> str:
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return ""
    return " ".join(
        f"{name} {value['description']}"
        if isinstance(value, Mapping) and isinstance(value.get("description"), str)
        else str(name)
        for name, value in properties.items()
    )


@dataclass(frozen=True, slots=True)
class ToolGroup:
    name: str
    count: int
    sample: Sequence[str]


@dataclass(slots=True)
class _Entry:
    tool: ToolDefinition
    group: str
    terms: dict[str, float] = field(default_factory=dict)
    length: float = 0.0


def tool_groups(tools: Iterable[ToolDefinition]) -> list[ToolGroup]:
    """The groups tools_find names, with a count and the first few names of each."""
    grouped: dict[str, list[ToolDefinition]] = {}
    for tool in tools:
        grouped.setdefault(group_of(tool), []).append(tool)
    return [
        ToolGroup(name, len(items), [short_name(t.name) for t in items[:_SAMPLE]])
        for name, items in sorted(grouped.items())
    ]


class ToolIndex:
    """BM25 over a tool's name, group, description and argument names, with no model call."""

    def __init__(self, tools: Iterable[ToolDefinition]) -> None:
        self._entries = [self._entry(tool) for tool in tools]
        self._frequency: dict[str, int] = {}
        for entry in self._entries:
            for term in entry.terms:
                self._frequency[term] = self._frequency.get(term, 0) + 1
        self._average = (
            max(1.0, sum(e.length for e in self._entries) / len(self._entries))
            if self._entries
            else 1.0
        )
        self.groups = tool_groups(e.tool for e in self._entries)

    @staticmethod
    def _entry(tool: ToolDefinition) -> _Entry:
        group = group_of(tool)
        entry = _Entry(tool, group)
        for words, weight in (
            (terms(tool.name), _NAME_WEIGHT),
            (terms(group), _GROUP_WEIGHT),
            (terms(tool.description), _DESCRIPTION_WEIGHT),
            (terms(_argument_text(tool.input_schema)), _ARGUMENT_WEIGHT),
        ):
            for word in words:
                entry.terms[word] = entry.terms.get(word, 0.0) + weight
        entry.length = sum(entry.terms.values())
        return entry

    def find_group(self, name: str) -> str | None:
        wanted = name.strip().lower()
        return next((g.name for g in self.groups if g.name.lower() == wanted), None)

    def in_group(self, group: str) -> list[ToolDefinition]:
        return sorted(
            (e.tool for e in self._entries if e.group == group), key=lambda tool: tool.name
        )

    def search(self, query: str, group: str | None, count: int) -> list[ToolDefinition]:
        """Best matches first. A query that is a tool's whole name puts that tool first."""
        words = list(dict.fromkeys(terms(query)))
        exact = query.strip().lower()
        scored = [
            (self._score(entry, words) + (1000 if self._named(entry, exact) else 0), entry)
            for entry in self._entries
            if group is None or entry.group == group
        ]
        matches = sorted(
            ((score, entry) for score, entry in scored if score > 0),
            key=lambda pair: (-pair[0], pair[1].tool.name),
        )
        return [entry.tool for _, entry in matches[:count]]

    def _score(self, entry: _Entry, words: Sequence[str]) -> float:
        score = 0.0
        for word in words:
            frequency = entry.terms.get(word)
            if frequency is None:
                continue
            df = self._frequency.get(word, 0)
            idf = math.log(1 + (len(self._entries) - df + 0.5) / (df + 0.5))
            score += (
                idf
                * frequency
                * (_K1 + 1)
                / (frequency + _K1 * (1 - _B + _B * entry.length / self._average))
            )
        return score

    @staticmethod
    def _named(entry: _Entry, name: str) -> bool:
        return entry.tool.name.lower() == name or short_name(entry.tool.name).lower() == name


# ----------------------------------------------------------------------------------- lookup


def _schema(tool: ToolDefinition) -> JsonValue:
    return cast("JsonValue", dict(tool.input_schema))


def _cut(text: str, length: int) -> str:
    return text if len(text) <= length else text[: length - 1] + "…"


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _object(value: object) -> Mapping[str, JsonValue] | None:
    """The arguments as an object. Some models send them as a JSON string, read the same way."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    return value if isinstance(value, Mapping) else None


def _read(arguments: object) -> tuple[str | None, Mapping[str, JsonValue] | None]:
    found = _object(arguments)
    if found is None:
        return None, None
    return _text(found.get("name")), _object(found.get("arguments"))


class ToolLookup:
    """The run's unlisted tools, and the two tools that reach them."""

    def __init__(
        self, tools: Sequence[ToolDefinition], listed: Iterable[str], find_limit: int
    ) -> None:
        self._tools = {tool.name: tool for tool in tools}
        self._listed = set(listed)
        self._find_limit = max(1, find_limit)
        self._groups = tool_groups(self._tools.values())
        self.find_description = self._describe()

    @cached_property
    def _index(self) -> ToolIndex:
        # Built on the first search: most runs never call tools_find, and stemming every
        # description costs about 2 ms for 40 tools.
        return ToolIndex(self._tools.values())

    def holds(self, name: str | None) -> bool:
        """Whether a tool of this name is reached through the lookup rather than listed."""
        return name is not None and name in self._tools

    def resolve(self, arguments: object) -> tuple[str, dict[str, JsonValue]] | None:
        """The real tool's name and arguments behind a valid tools_use call, or None."""
        given, values = _read(arguments)
        name = self._canonical(given)
        if name is None or self._problem(given, values) is not None or values is None:
            return None
        return name, dict(values)

    @staticmethod
    def disguise(name: str, arguments: object) -> dict[str, object]:
        """A stored call to an unlisted tool, as the tools_use call the model made."""
        return {"name": name, "arguments": _object(arguments) or {}}

    def _canonical(self, given: str | None) -> str | None:
        if given is None or not given.strip():
            return None
        name = given.strip()
        if name in self._tools:
            return name
        matches = self._short_matches(name)
        return matches[0] if len(matches) == 1 else None

    def _short_matches(self, name: str) -> list[str]:
        wanted = name.lower()
        return sorted(
            full
            for full in self._tools
            if short_name(full).lower() == wanted or full.lower() == wanted
        )

    def _problem(self, given: str | None, arguments: Mapping[str, JsonValue] | None) -> str | None:
        if given is None or not given.strip():
            return "Pass the name of a tool from tools_find or from a group."
        trimmed = given.strip()
        if trimmed in self._listed:
            return f"Call {trimmed} directly."
        name = self._canonical(given)
        if name is None:
            ambiguous = self._short_matches(trimmed)
            if len(ambiguous) > 1:
                return f"More than one tool is named {trimmed}: {', '.join(ambiguous)}. Pass the full name."
            return f"No tool is named {trimmed}.{self._suggest(given)} Search with tools_find, then use a name it returns."
        if arguments is None:
            return f"Pass the arguments for {name} as an object, as its input_schema says."
        found = argument_problem(self._tools[name].input_schema, arguments)
        return f"{name}: {found}" if found is not None else None

    def _suggest(self, given: str) -> str:
        close = self._index.search(given.replace("__", " "), None, _SUGGESTIONS)
        return f" The closest are {', '.join(t.name for t in close)}." if close else ""

    def use(self, arguments: object) -> ToolOutcome:
        """Runs only when a tools_use call could not become the real call, and says why."""
        given, values = _read(arguments)
        reason = self._problem(given, values) or "The call could not be made. Try it again."
        name = self._canonical(given)
        if name is None:
            return refusal(reason)
        return ToolOutcome(
            {
                "error": reason,
                "name": name,
                "input_schema": _schema(self._tools[name]),
            },
            is_error=True,
        )

    def find(self, arguments: Mapping[str, object]) -> ToolOutcome:
        query = (_text(arguments.get("query")) or "").strip()
        group_name = (_text(arguments.get("group")) or "").strip()
        if not query and not group_name:
            return refusal("Pass a query, a group, or both.")
        if len(query) > _MAX_QUERY:
            return refusal(f"Pass a query of 1 to {_MAX_QUERY} characters.")
        group = None
        if group_name and (group := self._index.find_group(group_name)) is None:
            names = ", ".join(g.name for g in self._groups)
            return refusal(f"There is no group {group_name}. The groups are: {names}.")
        if not query:
            assert group is not None  # noqa: S101 - a group was given and found above.
            return ToolOutcome(self._browse(group))
        limit = arguments.get("limit")
        count = (
            min(max(int(limit), 1), self._find_limit)
            if isinstance(limit, (int, float)) and not isinstance(limit, bool)
            else min(_DEFAULT_FIND, self._find_limit)
        )
        return ToolOutcome(self._find(query, group, count))

    def _find(self, query: str, group: str | None, count: int) -> JsonValue:
        return [
            {
                "name": tool.name,
                "group": group_of(tool),
                "description": _cut(tool.description, _MAX_DESCRIPTION),
                "input_schema": _schema(tool) if rank < _SCHEMA_HITS else None,
                "asks": tool.requires_approval,
            }
            for rank, tool in enumerate(self._index.search(query, group, count))
        ]

    def _browse(self, group: str) -> JsonValue:
        every = self._index.in_group(group)
        return {
            "group": group,
            "count": len(every),
            "tools": [
                {
                    "name": tool.name,
                    "description": _cut(tool.description, _MAX_GROUP_DESCRIPTION),
                    "asks": tool.requires_approval,
                }
                for tool in every[:_MAX_GROUP_LISTING]
            ],
            "next": "Search with a tool's name as the query to get its input_schema, then call it with tools_use.",
        }

    def _describe(self) -> str:
        groups = "; ".join(
            f"{g.name} ({g.count}: {', '.join(g.sample)}{', ...' if g.count > len(g.sample) else ''})"
            for g in self._groups
        )
        return _cut(
            f"You have {len(self._tools)} more tools that are not listed here, in these groups: {groups}. "
            "Search them by what you need to do, or pass a group to see all of its tools. A search returns "
            "the input_schema of its best two matches; search by a tool's name to get that tool's. Call a "
            "tool with tools_use, by a name a search returned or a group lists.",
            _MAX_FIND_DESCRIPTION,
        )


def preferred(
    tools: Sequence[ToolDefinition],
    limit: int,
    likely: int,
    recent: Sequence[str],
    query: str | None,
) -> list[str]:
    """The tool servers' tools most likely needed: recently used, then best matching the query."""
    if limit <= 0 or len(tools) <= limit or likely <= 0:
        return []
    server = {tool.name: tool for tool in tools if tool.defined_by_server}
    ids = {tool.tool_id for tool in server.values()}
    found = [tool_id for tool_id in recent if tool_id in ids]
    if query and query.strip():
        index = ToolIndex(server.values())
        found.extend(tool.tool_id for tool in index.search(query, None, likely))
    return found


# ----------------------------------------------------------------------------------- reader

type LoadResult = Callable[[str], Awaitable[tuple[bool, JsonValue]]]


def result_text(value: object) -> str:
    """A stored or given result as the model reads it: text without quotes, anything else as JSON."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _integer(value: object) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


async def read_result(arguments: Mapping[str, object], load: LoadResult) -> ToolOutcome:
    """tool_result_read: a slice by offset, or the lines that contain a word, of a result this
    run's own tools returned. ``load`` reads the call's stored row, for this run only."""
    call = _text(arguments.get("id"))
    if call is None or not call.strip():
        return refusal("Pass the id the shortened result names.")
    stored, value = await load(call)
    if not stored:
        return refusal(
            f'No result with id "{call}" is stored for this turn. A result from an earlier turn '
            "cannot be read here: call its tool again."
        )
    text = result_text(value)
    find = _text(arguments.get("find"))
    if find:
        lines = text.split("\n")
        wanted = find.lower()
        matches = [(n + 1, line) for n, line in enumerate(lines) if wanted in line.lower()]
        return ToolOutcome(
            {
                "id": call,
                "lines": len(lines),
                "found": len(matches),
                "matches": [
                    {"line": number, "text": _cut(line, _READ_MAX_LINE)}
                    for number, line in matches[:READ_MAX_MATCHES]
                ],
            }
        )
    start = _integer(arguments.get("offset"))
    offset = min(max(start, 0), len(text)) if start is not None else 0
    asked = _integer(arguments.get("length"))
    length = min(max(asked, 1), READ_MAX_LENGTH) if asked is not None else READ_MAX_LENGTH
    end = min(len(text), offset + length)
    return ToolOutcome(
        {
            "id": call,
            "length": len(text),
            "offset": offset,
            "text": text[offset:end],
            "next_offset": end if end < len(text) else None,
        }
    )


# ----------------------------------------------------------------------------------- skills

# The whole SKILL.md of a skill that is on for the run's bot now, or None.
type LoadSkill = Callable[[str], Awaitable[ToolOutcome | None]]


def lookup_title(name: str, arguments: object) -> str:
    """How a person sees a call that is in no catalog. A skill is named; the rest go by name."""
    if name != SKILL_LOAD_NAME:
        return name
    asked = _text(arguments.get("name")) if isinstance(arguments, Mapping) else None
    skill = (asked or "").strip().removeprefix("@")
    return f'Read the skill "{skill}"' if is_name(skill) else "Read a skill"


async def load_skill(arguments: Mapping[str, object], load: LoadSkill) -> ToolOutcome:
    """skill_load: a skill as it is stored, in quotes when no person here wrote it. A name that does
    not exist and one that is not on for this bot get the same answer, so the answer tells nothing
    about the space's other skills."""
    name = (_text(arguments.get("name")) or "").strip().removeprefix("@")
    found = await load(name)
    if found is None:
        return refusal("You have no skill with that name. Use a name from your list of skills.")
    return found
