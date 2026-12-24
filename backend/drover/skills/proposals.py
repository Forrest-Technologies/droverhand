"""A bot proposes a skill, or new text for one it proposed. A person approves the exact words."""

import json
from collections.abc import Mapping
from uuid import UUID

import asyncpg
from pydantic import ValidationError

from drover.data import TenantWork
from drover.http import Problem
from drover.policy import Policy
from drover.skills import service
from drover.skills.service import DbConnection, SkillBody

PROPOSE = "skill.propose"
CHANGE = "skill.propose_change"
NAMES = frozenset({PROPOSE, CHANGE})
CANNOT_SAVE = "An owner or admin of this space can save this."
_NOT_TEXT = "Give the name, the description and the steps as text."
_NOT_YOURS = "You can change only a skill that you proposed and that is still in the library."
_NOTHING_NEW = "These are the words the skill already has."
_TOO_LONG = "This skill is too long to propose. Shorten its steps."
# What a held call's row holds of its arguments, as the tool gate checks it.
_MAX_ARGUMENTS = 65_536


async def allowed(db: DbConnection, space: UUID, policy: Policy) -> bool:
    """Whether bots may propose skills here now: this server and this space both let them."""
    return policy.enabled("AllowBotsProposingSkills") and bool(
        await db.fetchval(
            "SELECT settings->$2='true'::jsonb FROM spaces WHERE id=$1", space, service.MAY_PROPOSE
        )
    )


async def own_skill(db: DbConnection, bot: UUID, name: object) -> asyncpg.Record | None:
    """The skill of this name that this bot proposed. A person's or an imported one is not."""
    if not isinstance(name, str):
        return None
    return await db.fetchrow(
        "SELECT * FROM skills WHERE name=$1 AND source='bot' AND proposed_by_bot_id=$2",
        name.strip().removeprefix("@"),
        bot,
    )


async def refusal(
    work: TenantWork,
    policy: Policy,
    space: UUID,
    user: UUID,
    bot: UUID,
    tool: str,
    arguments: Mapping[str, object],
) -> str | None:
    """Why no person is asked about this proposal, in words for the bot, or None to ask."""
    db = work.connection
    if len(json.dumps(dict(arguments))) > _MAX_ARGUMENTS:
        return _TOO_LONG
    facts = await db.fetchrow(
        """SELECT (SELECT role FROM memberships WHERE space_id=$1 AND user_id=$2) role,
                  (SELECT settings::text FROM spaces WHERE id=$1) settings,
                  (SELECT name FROM bots WHERE id=$3) bot""",
        space,
        user,
        bot,
    )
    if facts is None or facts["role"] not in {"owner", "admin"}:
        return CANNOT_SAVE
    try:
        body = SkillBody.model_validate(arguments, strict=True)
    except ValidationError:
        return _NOT_TEXT
    before = None
    if tool == CHANGE:
        before = await own_skill(db, bot, arguments.get("skill"))
        if before is None:
            return _NOT_YOURS
    try:
        document, _ = await service.check(db, facts["settings"], body, policy, before)
        if before is None:
            await service.check_room(db, bot, facts["bot"], facts["settings"], policy)
    except Problem as problem:
        return problem.title
    return _NOTHING_NEW if before is not None and document == before["document"] else None
