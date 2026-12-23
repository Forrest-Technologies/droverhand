from __future__ import annotations

from uuid import uuid4

import pytest

from drover.policy import DEFAULT, Policy
from drover.rules import Rule, RuleBody, RuleCondition, RuleSubject
from drover.rules.evaluator import evaluate
from drover.rules.store import RuleProblem, validate
from drover.rules.suggestions import split_sentences


def _rule(*, effect: str = "block", conditions: tuple[RuleCondition, ...]) -> Rule:
    return Rule(
        id=uuid4(),
        space_id=uuid4(),
        bot_id=uuid4(),
        bot_name="Guard",
        inherited=False,
        name="Guard action",
        enabled=True,
        position=0,
        checkpoint="before_tool",
        effect=effect,  # type: ignore[arg-type]
        conditions=conditions,
    )


async def test_exact_rule_and_redaction_are_deterministic() -> None:
    rule = _rule(
        effect="redact",
        conditions=(RuleCondition(kind="text_holds", builtin="email_address"),),
    )
    found = await evaluate(
        [rule],
        RuleSubject("before_tool", "mail.send", "write", {"to": "person@example.test"}),
        written_patterns=False,
        judged_rules=True,
        judge=None,
    )
    assert found is not None
    assert found.effect == "redact"
    assert found.redacted_json == {"to": "[redacted]"}


async def test_unavailable_or_uncertain_judgment_fails_closed() -> None:
    rule = _rule(
        effect="stop",
        conditions=(
            RuleCondition(kind="tool_kind", toolKinds=["write"]),
            RuleCondition(kind="judged", statement="Ask before publishing."),
        ),
    )
    subject = RuleSubject("before_tool", "publish", "write", {})
    missing = await evaluate([rule], subject, written_patterns=False, judged_rules=True, judge=None)

    async def uncertain(statement: Rule, checked: RuleSubject) -> float:
        del statement, checked
        return 0.5

    unsure = await evaluate(
        [rule], subject, written_patterns=False, judged_rules=True, judge=uncertain
    )
    assert missing is not None and missing.effect == "ask" and missing.judgment == "unsure"
    assert unsure is not None and unsure.effect == "ask" and unsure.judgment == "unsure"


def test_validation_rejects_unsafe_and_unscoped_rules() -> None:
    pattern_policy = Policy.resolve(overrides={"AllowWrittenRulePatterns": "true"})
    with pytest.raises(RuleProblem, match="bounded pattern"):
        validate(
            RuleBody(
                name="Unsafe",
                enabled=True,
                checkpoint="before_tool",
                effect="block",
                conditions=[RuleCondition(kind="text_matches", pattern="(a+)+")],
            ),
            pattern_policy,
        )
    with pytest.raises(RuleProblem, match="name the tools"):
        validate(
            RuleBody(
                name="Recipient",
                enabled=True,
                checkpoint="before_tool",
                effect="block",
                conditions=[
                    RuleCondition(kind="not_in_list", argument="to", entries=["safe.test"])
                ],
            ),
            DEFAULT,
        )


def test_suggestion_sentences_are_bounded_deduplicated_and_strip_list_markers() -> None:
    sentences = split_sentences(
        "1. Always ask first.\n- Never publish secrets.\nAlways ask first.\n" + "x" * 201
    )
    assert sentences == ["Always ask first.", "Never publish secrets."]
    assert len(split_sentences("\n".join(f"{index}. Rule {index}" for index in range(30)))) == 20


async def test_identical_statements_cannot_share_a_judgment() -> None:
    from drover.rules.runtime import RuleSet

    conditions = (RuleCondition(kind="judged", statement="Check the recipient."),)
    first = _rule(effect="ask", conditions=conditions)
    second = _rule(effect="stop", conditions=conditions)
    outcome = await RuleSet((first, second), DEFAULT).check(
        RuleSubject("before_tool", "publish", "write", {}), {first.id: 0.01, second.id: 0.99}
    )
    assert outcome is not None and outcome.effect == "stop"


async def test_a_time_with_an_offset_is_refused_and_a_saved_one_still_guards() -> None:
    hours = RuleCondition.model_validate(
        {"kind": "time_is", "from": "22:00Z", "to": "06:00", "timeZone": "UTC"}
    )
    with pytest.raises(RuleProblem, match="HH:mm"):
        validate(
            RuleBody(
                name="Quiet hours",
                enabled=True,
                checkpoint="before_tool",
                effect="block",
                conditions=[hours],
            ),
            DEFAULT,
        )
    found = await evaluate(
        [_rule(conditions=(hours,))],
        RuleSubject("before_tool", "publish", "write", {}),
        written_patterns=False,
        judged_rules=True,
        judge=None,
    )
    assert found is not None and found.effect == "block"
