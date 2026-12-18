"""Validate card content and reconstruct replies exclusively from stored options."""

import json
import math
import re
import unicodedata
from datetime import date
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StrictInt

from drover.data import TenantWork
from drover.http import Problem
from drover.policy import Policy
from drover.redaction import redact


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    toolCallId: UUID
    choices: list[StrictInt] | None = None
    text: str | None = None
    values: dict[str, str] | None = None
    otherFields: list[str] | None = None


_STATES = {
    "to_do": "To do",
    "doing": "Doing",
    "done": "Done",
    "failed": "Failed",
    "ok": "OK",
    "attention": "Needs attention",
    "unknown": "Not known",
}


def check(condition: object) -> None:
    if not condition:
        raise ValueError("Invalid card field.")


def plain(text: str, multiline: bool) -> bool:
    return not any(
        unicodedata.category(c) in {"Cc", "Cs"} and not (multiline and c in "\r\n") for c in text
    )


def label(value: object, maximum: int, *, empty: bool = False, multiline: bool = False) -> str:
    if not isinstance(value, str):
        raise TypeError
    check(
        (empty or value.strip())
        and len(value.encode("utf-16-le")) <= maximum * 2
        and plain(value, multiline)
    )
    check(not any(unicodedata.category(c) == "Cf" and c != "\u200d" for c in value))
    return redact(value)


def limit(policy: Policy, name: str) -> int:
    text = policy.values[name]
    return 2147483647 if text == "No limit" else int(text)


def card(data: dict[str, Any], policy: Policy) -> dict[str, Any]:
    kind = data["kind"]
    check(kind in ("choices", "replies", "form", "checklist", "table", "board"))
    title = label(data["title"], 200)
    text = (
        label(data["text"], 500, empty=True, multiline=True)
        if data.get("text") is not None
        else None
    )
    lines = [title]
    if text:
        lines.append(text)
    result: dict[str, Any] = {"title": title, "text": text, "kind": kind}

    def items(raw: object, name: str, minimum: int = 1) -> list[Any]:
        if not isinstance(raw, list) or not minimum <= len(raw) <= limit(policy, "MaxCard" + name):
            raise ValueError
        return raw

    def options(raw: object, replies: bool = False) -> list[str]:
        values = [
            label(v, 40 if replies else 120)
            for v in items(raw, "Replies" if replies else "Choices", 2)
        ]
        check(len({v.casefold() for v in values}) == len(values))
        return values

    def state(raw: object, *, board: bool) -> str:
        if not isinstance(raw, str) or raw not in (
            {"ok", "attention", "failed", "unknown"}
            if board
            else {"to_do", "doing", "done", "failed"}
        ):
            raise ValueError
        return raw

    if kind in ("choices", "replies"):
        values = options(data[kind], kind == "replies")
        result[kind] = values
        if kind == "choices":
            multiple = data.get("multiple")
            check(multiple is None or isinstance(multiple, bool))
            result["multiple"] = bool(multiple)
            values = [*values, "Something else"]
        lines.extend(f"{i}. {v}" for i, v in enumerate(values, 1))
    elif kind == "form":
        fields = []
        seen: set[str] = set()
        for f in items(data["fields"], "FormFields"):
            key = f["name"]
            check(re.fullmatch("[a-z][a-z0-9_]{0,31}", key) and key not in seen)
            seen.add(key)
            name = label(f["label"], 60)
            check(
                not any(word in name.casefold() for word in ("password", "token", "secret", "key"))
            )
            field = f["type"]
            check(field in ("text", "date", "choice", "number"))
            required = f.get("required")
            check(required is None or isinstance(required, bool))
            lower, upper = (f.get("min"), f.get("max")) if field == "number" else (None, None)
            check(
                all(
                    v is None or type(v) in (int, float) and math.isfinite(v)
                    for v in (lower, upper)
                )
            )
            check(lower is None or upper is None or lower <= upper)
            fields.append(
                {
                    "name": key,
                    "label": name,
                    "type": field,
                    "required": required,
                    "min": lower,
                    "max": upper,
                    "options": options(f["options"]) if field == "choice" else None,
                }
            )
            lines.append(name)
        result["fields"] = fields
    elif kind == "table":
        columns = [label(v, 60) for v in items(data["columns"], "TableColumns")]
        rows = []
        lines.append(" | ".join(columns))
        for cells in items(data["rows"], "TableRows"):
            check(isinstance(cells, list) and len(cells) == len(columns))
            row = [label(v, 200, empty=True) for v in cells]
            rows.append(row)
            lines.append(" | ".join(row))
        result.update(columns=columns, rows=rows)
    else:
        board = kind == "board"
        if board:
            figures = []
            for figure in items(data["figures"], "BoardFigures"):
                value = label(figure["value"], 16)
                name = label(figure["label"], 40)
                status = (
                    state(figure["state"], board=True) if figure.get("state") is not None else None
                )
                figures.append({"value": value, "label": name, "state": status})
                lines.append(f"{value} {name}")
            result["figures"] = figures
        states = []
        for item in (
            items(data.get("states") or [], "BoardStates", 0)
            if board
            else items(data["items"], "ChecklistItems")
        ):
            name = label(item["label"], 40 if board else 120)
            status = state(item["state"], board=board)
            states.append({"label": name, "state": status})
            lines.append(f"{name} ({_STATES[status]})")
        result["states" if board else "items"] = states
        if board:
            entries = []
            for entry in items(data.get("rows") or [], "BoardRows", 0):
                name = label(entry["label"], 80)
                optional = (
                    label(entry["value"], 40, empty=True)
                    if entry.get("value") is not None
                    else None
                )
                link = entry.get("link")
                if link is not None:
                    link = label(link, 2000)
                    parsed = urlsplit(link)
                    check(
                        parsed.scheme == "https"
                        and parsed.hostname
                        and parsed.netloc.isascii()
                        and not any(ch in parsed.netloc for ch in "@% ")
                        and "\\" not in link
                        and parsed.port != 0
                    )
                entries.append({"label": name, "value": optional, "link": link})
                lines.append(f"{name}: {optional or ''}")
            result["rows"] = entries
    result["fallback"] = "\n".join(lines)
    check(len(json.dumps(result, separators=(",", ":")).encode()) <= limit(policy, "MaxCardBytes"))
    return result


def words(stored: dict[str, Any], answer: Answer) -> str:
    kind = stored["kind"]
    if kind in ("choices", "replies"):
        check(answer.values is None and answer.otherFields is None)
        choices = answer.choices or []
        options = stored[kind]
        check(
            len(choices) == len(set(choices))
            and all(0 <= index < len(options) for index in choices)
        )
        selected = [options[i] for i in choices]
        if answer.text is not None:
            check(kind == "choices" and answer.text.strip() and plain(answer.text, True))
            selected.append(answer.text)
        check(
            selected
            and (len(selected) == 1 or kind == "choices" and stored.get("multiple") is True)
        )
        return ", ".join(selected)
    check(kind == "form" and answer.text is None and answer.choices is None)
    fields = {f["name"]: f for f in stored["fields"]}
    values = answer.values or {}
    other = answer.otherFields or []
    check(
        values.keys() <= fields.keys()
        and len(set(other)) == len(other)
        and all(k in values and fields[k]["type"] == "choice" for k in other)
    )
    lines = []
    for key, f in fields.items():
        value = values.get(key, "")
        check(plain(value, False) and (not f.get("required") or value.strip()))
        if key in values:
            if f["type"] == "choice":
                check(value.strip() if key in other else value in f["options"])
            elif f["type"] == "number":
                check(value.isascii() and "_" not in value)
                number = float(value)
                check(
                    math.isfinite(number)
                    and (f.get("min") is None or number >= f["min"])
                    and (f.get("max") is None or number <= f["max"])
                )
            elif f["type"] == "date":
                check(date.fromisoformat(value).isoformat() == value)
            else:
                check(f["type"] == "text")
        lines.append(f"{f['label']}: {value}")
    return "\n".join(lines)


async def answer_text(work: TenantWork, thread: UUID, user: UUID, answer: Answer) -> str:
    # Caller holds the thread lock until the new message and answer part are stored.
    row = await work.connection.fetchrow(
        """SELECT c.*,r.principal_user_id,p.display_name FROM tool_calls c
        JOIN tools q ON q.id=c.tool_id AND q.source_kind='builtin' JOIN runs r ON r.id=c.run_id LEFT JOIN user_profiles p ON p.user_id=r.principal_user_id
        WHERE c.id=$1 AND c.thread_id=$2 AND c.tool_name IN ('conversation.show','conversation_show')""",
        answer.toolCallId,
        thread,
    )
    if not row:
        raise Problem(400, "This card does not belong to this conversation.")
    if row["principal_user_id"] != user:
        raise Problem(
            403,
            f"Only {row['display_name'] or 'the person this card was sent to'} can answer this.",
        )
    if (
        row["status"] != "completed"
        or row["is_error"]
        or not row["result"]
        or not await work.connection.fetchval(
            """SELECT true FROM messages source
        WHERE source.thread_id=$1 AND source.role='assistant' AND source.run_id=$2 AND source.position IS NOT NULL
        AND source.shelved_at IS NULL AND source.parts @> jsonb_build_array(jsonb_build_object('type','tool_call','tool_call_id',$3::uuid))
        AND NOT EXISTS (SELECT FROM messages m WHERE m.thread_id=$1 AND m.role='user' AND
        (m.parts @> jsonb_build_array(jsonb_build_object('type','answer','tool_call_id',$3::uuid))
        OR (m.shelved_at IS NULL AND (m.position>source.position OR (m.position IS NULL AND m.created_at>=source.created_at))
          AND (NOT EXISTS (SELECT FROM jsonb_array_elements(m.parts) x WHERE x->>'type'='answer')
          OR EXISTS (SELECT FROM jsonb_array_elements(m.parts) x WHERE x->>'type' NOT IN ('text','answer')
            OR (x->>'type'='answer' AND NOT EXISTS(SELECT FROM tool_calls a WHERE a.id::text=x->>'tool_call_id' AND a.run_id=$2)))))))""",
            thread,
            row["run_id"],
            answer.toolCallId,
        )
    ):
        raise Problem(409, "This card has already been answered, or the conversation has moved on.")
    try:
        return words(json.loads(row["result"]), answer)
    except (KeyError, ValueError, TypeError, OverflowError):
        raise Problem(400, "Only answer the fields shown on this card.") from None
