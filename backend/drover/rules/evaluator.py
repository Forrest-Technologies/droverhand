"""Bounded fail-closed evaluation of saved standing rules."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable
from copy import deepcopy
from datetime import UTC, datetime, time, timedelta
from typing import cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from drover.rules.emails import EmailAddresses
from drover.rules.types import (
    Effect,
    Judgment,
    Rule,
    RuleCondition,
    RuleDecision,
    RuleEnforcementError,
    RuleSubject,
)

Judge = Callable[[Rule, RuleSubject], Awaitable[float | None]]
_MAX_TEXT = 1_000_000
_REDACTION = "[redacted]"
_ORDER = {"redact": 0, "ask": 1, "block": 2, "stop": 3}
_BUILTINS: dict[str, re.Pattern[str] | EmailAddresses] = {
    "email_address": EmailAddresses(),
    "card_number": re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"),
    "key": re.compile(r"\b(?:sk|pk|api|key)[-_][A-Za-z0-9_-]{16,}\b", re.IGNORECASE),
}


async def evaluate(
    rules: Iterable[Rule],
    subject: RuleSubject,
    *,
    written_patterns: bool,
    judged_rules: bool,
    judge: Judge | None,
) -> RuleDecision | None:
    try:
        applicable: list[tuple[Rule, Effect, str, Judgment | None, float | None]] = []
        for rule in rules:
            if not rule.enabled or rule.off_here or rule.checkpoint != subject.checkpoint:
                continue
            matched = await _matches(
                rule,
                subject,
                written_patterns=written_patterns,
                judged_rules=judged_rules,
                judge=judge,
            )
            if matched is not None:
                applicable.append((rule, matched[3] or rule.effect, *matched[:3]))
        if not applicable:
            return None
        deciding = max(applicable, key=lambda item: _ORDER[item[1]])
        changed_text = subject.text
        changed_json = deepcopy(subject.json)
        for rule, effect, _, _, _ in applicable:
            if effect == "redact":
                changed_text, changed_json = _redact(rule, changed_text, changed_json)
        rule, effect, why, judgment, probability = deciding
        return RuleDecision(
            effect,
            why,
            rule.id,
            rule.name,
            changed_text if effect == "redact" else None,
            changed_json if effect == "redact" else None,
            tuple(item[0].name for item in applicable),
            judgment,
            probability,
            next((c.statement for c in rule.conditions if c.kind == "judged"), None),
        )
    except RuleEnforcementError:
        raise
    except Exception as failure:
        raise RuleEnforcementError("Rule evaluation could not be completed safely.") from failure


async def _matches(
    rule: Rule,
    subject: RuleSubject,
    *,
    written_patterns: bool,
    judged_rules: bool,
    judge: Judge | None,
) -> tuple[str, Judgment | None, float | None, Effect | None] | None:
    why: list[str] = []
    judgment: Judgment | None = None
    probability: float | None = None
    effect: Effect | None = None
    for condition in rule.conditions:
        if condition.kind == "judged":
            if not judged_rules or judge is None:
                why.append("the sentence could not be judged safely")
                judgment = "unsure"
                effect = _unsure_effect(subject)
                continue
            probability = await judge(rule, subject)
            threshold = condition.minConfidence or 0.8
            if probability is None:
                why.append("the decision model could not settle the sentence")
                judgment = "failed"
                effect = _unsure_effect(subject)
                continue
            if probability <= round(1 - threshold, 6):
                return None
            if probability < threshold:
                why.append("the decision model was not sure, so the action is held")
                judgment = "unsure"
                effect = _unsure_effect(subject)
            else:
                why.append("the decision model says the sentence applies")
                judgment = "applies"
            continue
        found = _hard_condition(condition, rule, subject, written_patterns)
        if found is None:
            return None
        why.append(found)
    return ("; ".join(why) or "the rule always applies", judgment, probability, effect)


def _unsure_effect(subject: RuleSubject) -> Effect:
    return "ask" if subject.checkpoint == "before_tool" else "block"


def _hard_condition(
    condition: RuleCondition,
    rule: Rule,
    subject: RuleSubject,
    written_patterns: bool,
) -> str | None:
    if condition.kind == "tool_is":
        return (
            "the tool is named by the rule"
            if subject.tool_name in (condition.tools or [])
            else None
        )
    if condition.kind == "tool_kind":
        return (
            "the tool has the sensitivity named by the rule"
            if subject.tool_kind in (condition.toolKinds or [])
            else None
        )
    if condition.kind == "run_exceeds":
        count = subject.tokens if condition.counter == "tokens" else subject.tool_calls
        return (
            f"the run exceeds {condition.limit} {condition.counter}"
            if count > (condition.limit or 0)
            else None
        )
    if condition.kind == "time_is":
        return "it is within the rule's hours" if _within(condition, subject.now) else None
    texts = _texts(subject, condition.argument)
    if condition.kind == "text_contains":
        entries = condition.entries or []
        return (
            "the text contains a value named by the rule"
            if any(entry.casefold() in text.casefold() for text in texts for entry in entries)
            else None
        )
    if condition.kind == "text_matches":
        if not written_patterns:
            return "the server cannot safely run the written pattern"
        pattern = _safe_pattern(condition.pattern or "")
        if pattern is None:
            return "the server cannot safely run the written pattern"
        return (
            "the text matches the rule's pattern"
            if any(pattern.search(text) for text in texts)
            else None
        )
    if condition.kind == "text_holds":
        builtin = _BUILTINS.get(condition.builtin or "")
        return (
            "the text holds the named kind"
            if builtin and any(builtin.search(t) for t in texts)
            else None
        )
    if condition.kind == "not_in_list":
        allowed = {entry.casefold() for entry in condition.entries or []}
        values = _argument_values(subject.json, condition.argument) if condition.argument else texts
        off = any(str(value).strip().casefold() not in allowed for value in values)
        if not values and any(item.kind == "tool_is" for item in rule.conditions):
            off = True
        return "a checked value is not on the rule's list" if off else None
    return None


def _texts(subject: RuleSubject, argument: str | None) -> list[str]:
    if subject.text is not None:
        values = [subject.text]
    elif argument:
        values = [str(value) for value in _argument_values(subject.json, argument)]
    else:
        values = list(_walk_text(subject.json))
    if sum(len(value) for value in values) > _MAX_TEXT:
        raise RuleEnforcementError("Rule input exceeds its safe reading limit.")
    return values


def _walk_text(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _walk_text(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _walk_text(item)


def _argument_values(value: object, name: str | None) -> list[object]:
    if not isinstance(value, dict) or name is None:
        return []
    found: list[object] = []
    for key, item in value.items():
        if str(key).casefold() == name.casefold():
            found.extend(item if isinstance(item, list) else [item])
    return found


def _within(condition: RuleCondition, now: datetime | None) -> bool:
    try:
        zone = ZoneInfo(condition.timeZone or "")
        local = (now or datetime.now(UTC)).astimezone(zone)
        start = time.fromisoformat(condition.from_ or "")
        end = time.fromisoformat(condition.to or "")
        if start.tzinfo or end.tzinfo:
            raise ValueError
    except (ValueError, ZoneInfoNotFoundError):
        return True
    weekday = local.strftime("%A").lower()
    current = local.time().replace(tzinfo=None)
    crosses = end <= start
    if crosses and current < end:
        weekday = (local - timedelta(days=1)).strftime("%A").lower()
    within = (current >= start or current < end) if crosses else start <= current < end
    return within and (
        not condition.weekdays or weekday in {item.lower() for item in condition.weekdays}
    )


def _redact(rule: Rule, text: str | None, value: object | None) -> tuple[str | None, object | None]:
    patterns: list[re.Pattern[str] | EmailAddresses] = []
    for condition in rule.conditions:
        if condition.kind == "text_contains":
            patterns.extend(
                re.compile(re.escape(entry), re.IGNORECASE) for entry in condition.entries or []
            )
        elif condition.kind == "text_matches":
            pattern = _safe_pattern(condition.pattern or "")
            if pattern is None:
                raise RuleEnforcementError("A written rule pattern could not be run safely.")
            patterns.append(pattern)
        elif condition.kind == "text_holds" and condition.builtin in _BUILTINS:
            patterns.append(_BUILTINS[condition.builtin])

    def rewrite(item: object) -> object:
        if isinstance(item, str):
            for pattern in patterns:
                item = pattern.sub(_REDACTION, item)
            return item
        if isinstance(item, list):
            return [rewrite(child) for child in item]
        if isinstance(item, dict):
            return {key: rewrite(child) for key, child in item.items()}
        return item

    return (cast(str | None, rewrite(text)) if text is not None else None, rewrite(value))


def _safe_pattern(value: str) -> re.Pattern[str] | None:
    if (
        not value
        or len(value) > 200
        or "(?" in value
        or re.search(r"\\\d|[+*}]\s*[+*{]|\([^)]*[+*{][^)]*\)\s*[+*{]", value)
    ):
        return None
    try:
        return re.compile(value)
    except re.error:
        return None
