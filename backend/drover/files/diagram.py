"""Fail-closed native parsing for a bounded Mermaid flowchart subset."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

_MAX_TEXT_BYTES = 16 * 1024
_MAX_NODES = 32
_MAX_EDGES = 64
_MAX_LABEL = 120
_LANGUAGES = frozenset({"mermaid", "flowchart", "diagram"})
_HEADERS = frozenset({"flowchart", "graph"})
_UNSUPPORTED = frozenset(
    {
        "sequencediagram",
        "classdiagram",
        "statediagram",
        "statediagram-v2",
        "erdiagram",
        "gantt",
        "pie",
        "journey",
        "gitgraph",
        "mindmap",
        "timeline",
        "quadrantchart",
        "xychart-beta",
        "sankey-beta",
        "block-beta",
        "c4context",
    }
)
_DIRECTIONS = frozenset({"TD", "TB", "BT", "LR", "RL"})
_FORBIDDEN_PREFIXES = (
    "click ",
    "click\t",
    "href ",
    "call ",
    "style ",
    "classdef ",
    "class ",
    "linkstyle ",
    "subgraph ",
    "end",
)
_FORBIDDEN_TOKENS = (
    "http://",
    "https://",
    "javascript:",
    "data:",
    "vbscript:",
    "file:",
    "<script",
    "<img",
    "<svg",
    "<iframe",
    "<a ",
    "url(",
    "href=",
)
_ARROWS = ("-.->", "==>", "-->", "---", "->")
_SHAPES = (("((", "))"), ("[[", "]]"), ("[", "]"), ("(", ")"), ("{", "}"))


class _Refusal(ValueError):
    def __init__(self, reason: str) -> None:
        self.reason = reason


@dataclass(slots=True)
class _Graph:
    direction: str
    labels: dict[str, str]
    order: list[str]
    edges: list[dict[str, object]]


def diagram(text: str) -> dict[str, object] | None:
    """Return a native-preview diagram/refusal partial, or None for ordinary markdown."""
    try:
        encoded = text.encode("utf-8", "strict")
        units = len(text.encode("utf-16-le", "strict")) // 2
    except UnicodeEncodeError:
        return {"refusal": "malformed"}
    if units > _MAX_TEXT_BYTES or len(encoded) > _MAX_TEXT_BYTES:
        return {"refusal": "tooLarge"}
    if any(ord(character) < 32 and character not in {"\r", "\n", "\t"} for character in text):
        return {"refusal": "unsupported"}

    text = text.removeprefix("\ufeff")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    trimmed = normalized.strip()
    fence = _unwrap_fence(trimmed)
    if fence is not None:
        language, body = fence
        if language.casefold() not in _LANGUAGES:
            return None
        candidate = body.strip()
    else:
        if not _is_diagram_text(trimmed):
            refusal = _invalid_diagram_fence(normalized)
            return {"refusal": refusal} if refusal is not None else None
        candidate = trimmed

    try:
        parsed = _parse(candidate)
    except _Refusal as refusal:
        return {"refusal": refusal.reason}
    return {
        "diagram": {
            "direction": parsed.direction,
            "nodes": [
                {"id": identifier, "label": parsed.labels[identifier]}
                for identifier in parsed.order
            ],
            "edges": parsed.edges,
        }
    }


def _parse(text: str) -> _Graph:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("%%{"):
            raise _Refusal("malformed")
        if line.startswith("%%"):
            continue
        lines.append(line)
    if not lines:
        raise _Refusal("malformed")
    direction = _header(lines[0])
    graph = _Graph(direction, {}, [], [])
    for line in lines[1:]:
        for statement in _split_statements(line):
            _statement(statement, graph)
    if not graph.order:
        raise _Refusal("malformed")
    return graph


def _header(line: str) -> str:
    parts = line.rstrip(";").strip().split()
    if not parts:
        raise _Refusal("malformed")
    header = parts[0].casefold()
    if header in _UNSUPPORTED or header not in _HEADERS:
        raise _Refusal("unsupported")
    if len(parts) > 2:
        raise _Refusal("malformed")
    if len(parts) == 1:
        return "TD"
    direction = parts[1].upper()
    if direction not in _DIRECTIONS:
        raise _Refusal("malformed")
    return "TD" if direction == "TB" else direction


def _statement(statement: str, graph: _Graph) -> None:
    clean = statement.strip()
    if not clean:
        return
    folded = clean.casefold()
    if any(folded.startswith(prefix) or folded == prefix.strip() for prefix in _FORBIDDEN_PREFIXES):
        raise _Refusal("malformed")
    if _forbidden(clean):
        raise _Refusal("malformed")
    edge = _edge(clean)
    if edge is None:
        _node(clean, graph)
        return
    left, right, label = edge
    source = _node(left, graph)
    target = _node(right, graph)
    graph.edges.append({"from": source, "to": target, "label": label})
    if len(graph.edges) > _MAX_EDGES:
        raise _Refusal("tooComplex")


def _edge(statement: str) -> tuple[str, str, str | None] | None:
    for arrow in _ARROWS:
        index = _outside(statement, arrow)
        if index <= 0:
            continue
        left = statement[:index].strip()
        remainder = statement[index + len(arrow) :].strip()
        label = None
        if remainder.startswith("|"):
            end = remainder.find("|", 1)
            if end < 0:
                raise _Refusal("malformed")
            label = _label(remainder[1:end])
            remainder = remainder[end + 1 :].strip()
        if not remainder:
            raise _Refusal("malformed")
        return left, remainder, label
    label_start = _outside(statement, "-- ")
    if label_start > 0:
        after = statement[label_start + 3 :]
        inline = _outside(after, "-->")
        if inline > 0:
            label = _label(after[:inline])
            right = after[inline + 3 :].strip()
            if not right:
                raise _Refusal("malformed")
            return statement[:label_start].strip(), right, label
    return None


def _node(token: str, graph: _Graph) -> str:
    clean = token.strip()
    length = 0
    while length < len(clean) and _identifier(clean[length]):
        length += 1
    if length == 0:
        raise _Refusal("malformed")
    identifier = clean[:length]
    if _units(identifier) > _MAX_LABEL:
        raise _Refusal("tooComplex")
    rest = clean[length:].strip()
    label = None
    if rest:
        label = _shape(rest)
        if label is None:
            raise _Refusal("malformed")
        label = _label(label)
        if not label or not label.strip():
            raise _Refusal("malformed")
    if identifier not in graph.labels:
        if len(graph.labels) >= _MAX_NODES:
            raise _Refusal("tooComplex")
        graph.order.append(identifier)
        graph.labels[identifier] = label or identifier
    elif label is not None:
        graph.labels[identifier] = label
    return identifier


def _shape(value: str) -> str | None:
    for opening, closing in _SHAPES:
        if (
            value.startswith(opening)
            and value.endswith(closing)
            and len(value) > len(opening) + len(closing)
        ):
            inner = value[len(opening) : -len(closing)].strip()
            if len(inner) >= 2 and inner.startswith('"') and inner.endswith('"'):
                inner = inner[1:-1].strip()
            return inner
    return None


def _label(value: str) -> str | None:
    clean = value.strip()
    if len(clean) >= 2 and clean.startswith('"') and clean.endswith('"'):
        clean = clean[1:-1].strip()
    if _units(clean) > _MAX_LABEL:
        raise _Refusal("tooComplex")
    if "<" in clean or ">" in clean or _forbidden(clean):
        raise _Refusal("malformed")
    return clean or None


def _outside(text: str, target: str) -> int:
    depth = 0
    quoted = False
    for index in range(len(text) - len(target) + 1):
        current = text[index]
        if current == '"':
            quoted = not quoted
        elif not quoted:
            if current in "[({":
                depth += 1
            elif current in "])}":
                depth = max(0, depth - 1)
            elif depth == 0 and text.startswith(target, index):
                return index
    return -1


def _split_statements(line: str) -> list[str]:
    statements: list[str] = []
    depth = 0
    quoted = False
    start = 0
    for index, current in enumerate(line):
        if current == '"':
            quoted = not quoted
        elif not quoted:
            if current in "[({":
                depth += 1
            elif current in "])}":
                depth = max(0, depth - 1)
            elif depth == 0 and current == ";":
                statements.append(line[start:index])
                start = index + 1
    if start < len(line):
        statements.append(line[start:])
    return statements


def _unwrap_fence(text: str) -> tuple[str, str] | None:
    lines = text.split("\n")
    if len(lines) < 2:
        return None
    opening = _fence(lines[0].strip())
    if opening is None:
        return None
    fence, language = opening
    if lines[-1].strip() != fence:
        return None
    if any(line.strip().startswith(fence) for line in lines[1:-1]):
        return None
    return language, "\n".join(lines[1:-1])


def _invalid_diagram_fence(markdown: str) -> str | None:
    lines = markdown.split("\n")
    index = 0
    while index < len(lines):
        opening = _fence(lines[index].strip())
        if opening is None:
            index += 1
            continue
        fence, language = opening
        index += 1
        body: list[str] = []
        closed = False
        while index < len(lines):
            if lines[index].strip().startswith(fence):
                closed = True
                index += 1
                break
            body.append(lines[index])
            index += 1
        if language.casefold() not in _LANGUAGES:
            continue
        if not closed:
            return "malformed"
        try:
            _parse("\n".join(body))
        except _Refusal as refusal:
            return refusal.reason
    return None


def _fence(line: str) -> tuple[str, str] | None:
    if not line.startswith("```"):
        return None
    ticks = 0
    while ticks < len(line) and line[ticks] == "`":
        ticks += 1
    language = line[ticks:].strip()
    if "`" in language:
        return None
    return line[:ticks], language


def _is_diagram_text(text: str) -> bool:
    fence = _unwrap_fence(text)
    if fence is not None:
        return fence[0].casefold() in _LANGUAGES
    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("%%{"):
            return True
        if line.startswith("%%"):
            continue
        header = line.rstrip(";").split(maxsplit=1)[0].casefold()
        return header in _HEADERS or header in _UNSUPPORTED
    return False


def _identifier(character: str) -> bool:
    return (
        unicodedata.category(character) in {"Lu", "Ll", "Lt", "Lm", "Lo", "Nd"}
        or character in "_-."
    )


def _forbidden(text: str) -> bool:
    folded = text.casefold()
    return any(token in folded for token in _FORBIDDEN_TOKENS)


def _units(text: str) -> int:
    return len(text.encode("utf-16-le", "strict")) // 2
