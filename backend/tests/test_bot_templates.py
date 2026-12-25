"""Starter templates list four jobs and keep inbox helper off a URL field."""

from drover.bots.templates import listing, preview


def test_listing_returns_the_four_starters() -> None:
    found = listing()
    assert [item.id for item in found] == [
        "morning-brief",
        "inbox-helper",
        "research",
        "coding",
    ]
    assert all(item.name and item.purpose for item in found)


def test_each_starter_has_instructions_a_skill_and_a_paused_routine() -> None:
    for item in listing():
        body = preview(item.id)
        assert body.instructions
        assert body.skill.name and body.skill.description and body.skill.steps
        assert body.routine.cron and body.routine.prompt
        assert body.routine.enabled is False
        lowered = body.instructions.lower()
        assert "url" not in lowered or "do not" in lowered or "rather than" in lowered


def test_inbox_helper_asks_for_a_connection_rather_than_a_url() -> None:
    body = preview("inbox-helper")
    instructions = body.instructions.lower()
    assert "connect" in instructions
    assert "url" in instructions
    assert body.routine.enabled is False
