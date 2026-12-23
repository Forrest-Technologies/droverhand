"""The skills a run's bot has: what the model is told of them, and what loading one reads."""

import json
from html import escape

from drover.agents.lookup import LoadSkill
from drover.data import DatabasePool
from drover.skills.document import is_name
from drover.worker.ledger import Claim

_GUIDANCE = (
    "You have these skills. When the work matches one, or your instructions name one with @, load "
    "it with skill_load before you follow it. When the person's message names one with @ and its "
    "steps follow, you have it already."
)


def skill_words(listed: str | None) -> str:
    """The name and description of each skill, never its steps. Empty when the bot has none."""
    if listed is None:
        return ""
    lines = [
        f'<skill name="{skill["name"]}">{escape(skill["description"], quote=False)}</skill>'
        for skill in json.loads(listed)
    ]
    return "\n".join([_GUIDANCE, "<skills>", *lines, "</skills>"])


def skill_loader(pool: DatabasePool, claim: Claim) -> LoadSkill:
    """skill_load's store: the file as it is now, only while the skill is on for the run's bot."""

    async def load(name: str) -> str | None:
        if not is_name(name):
            return None
        async with claim.begin(pool) as work:
            document: str | None = await work.connection.fetchval(
                """SELECT s.document FROM skills s JOIN bot_skills e ON e.skill_id=s.id
                   WHERE s.name=$1 AND e.bot_id=$2""",
                name,
                claim.bot,
            )
        return document

    return load
