"""The skills of one space, and which bots have them."""

import json
from datetime import datetime
from typing import Annotated
from uuid import UUID

import asyncpg
from pydantic import BaseModel, StringConstraints

from drover import audit
from drover.data import TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.limits import UNLIMITED
from drover.policy import Policy
from drover.skills.document import SkillProblem, content_hash, read, write

type Trimmed = Annotated[str, StringConstraints(strip_whitespace=True)]


class SkillBody(BaseModel):
    name: Trimmed
    description: str
    steps: str


class SkillSummary(BaseModel):
    id: UUID
    name: str
    description: str
    botCount: int


class SkillLibrary(BaseModel):
    """The space's skills. A limit is null when this server sets none."""

    skills: list[SkillSummary]
    maxCharacters: int | None
    maxSkills: int | None


class SkillDetail(BaseModel):
    id: UUID
    name: str
    description: str
    steps: str
    document: str
    botIds: list[UUID]
    updatedAt: datetime


class BotSkill(BaseModel):
    id: UUID
    name: str
    description: str


class BotSkills(BaseModel):
    skills: list[BotSkill]
    maxSkills: int | None


def _limits(policy: Policy, settings: str | None) -> tuple[int, int, int]:
    """Characters, skills for each bot, skills in the space. A space may only lower a limit."""
    chosen = json.loads(settings or "{}")

    def limit(rule: str, setting: str) -> int:
        own = chosen.get(setting)
        server = policy.limit(rule)
        return min(own, server) if type(own) is int and own > 0 else server

    return (
        limit("MaxSkillCharacters", "max_skill_characters"),
        limit("MaxSkillsPerBot", "max_skills_per_bot"),
        limit("MaxSkillsPerSpace", "max_skills_per_space"),
    )


def _shown(limit: int) -> int | None:
    return None if limit == UNLIMITED else limit


def _count(skills: int) -> str:
    return f"{skills:,} skill{'' if skills == 1 else 's'}"


def _facts(row: asyncpg.Record) -> dict[str, object]:
    return {name: row[name] for name in ("name", "description", "content_hash")}


async def library(work: TenantWork, space: UUID, policy: Policy) -> SkillLibrary:
    rows = await work.connection.fetch(
        """SELECT s.id,s.name,s.description,count(b.id)::int bots FROM skills s
           LEFT JOIN bot_skills e ON e.skill_id=s.id
           LEFT JOIN bots b ON b.id=e.bot_id AND b.status<>'removed'
           GROUP BY s.id ORDER BY s.name"""
    )
    characters, _, skills = _limits(
        policy,
        await work.connection.fetchval("SELECT settings::text FROM spaces WHERE id=$1", space),
    )
    return SkillLibrary(
        skills=[
            SkillSummary(
                id=r["id"], name=r["name"], description=r["description"], botCount=r["bots"]
            )
            for r in rows
        ],
        maxCharacters=_shown(characters),
        maxSkills=_shown(skills),
    )


async def detail(work: TenantWork, skill: UUID) -> SkillDetail:
    row = await work.connection.fetchrow(
        """SELECT s.*,ARRAY(SELECT b.id FROM bot_skills e JOIN bots b ON b.id=e.bot_id
                  WHERE e.skill_id=s.id AND b.status<>'removed' ORDER BY b.name,b.id) bots
           FROM skills s WHERE s.id=$1""",
        skill,
    )
    if row is None:
        raise Problem(404)
    return SkillDetail(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        steps=read(row["document"]).steps,
        document=row["document"],
        botIds=row["bots"],
        updatedAt=row["updated_at"],
    )


def _document(body: SkillBody, limit: int, previous: str | None = None) -> tuple[str, str]:
    try:
        document = write(body.name, body.description, body.steps, previous)
        description = read(document).description
    except SkillProblem as problem:
        raise Problem(400, str(problem)) from problem
    if len(document) > limit:
        raise Problem(
            400, f"A skill can have up to {limit:,} characters. This one has {len(document):,}."
        )
    return document, description


async def save(
    work: TenantWork, space: UUID, user: UUID, body: SkillBody, policy: Policy, skill: UUID | None
) -> SkillDetail:
    db = work.connection
    # The space's row is held, so two people adding at once cannot pass the limit together.
    settings = await db.fetchval("SELECT settings::text FROM spaces WHERE id=$1 FOR UPDATE", space)
    characters, _, skills = _limits(policy, settings)
    before = None
    if skill is None:
        count = await db.fetchval("SELECT count(*) FROM skills")
        if count >= skills:
            raise Problem(
                400,
                f"This space allows at most {_count(skills)}, and already has {count:,}. "
                "Remove a skill to make room for another.",
            )
    else:
        before = await db.fetchrow("SELECT * FROM skills WHERE id=$1 FOR UPDATE", skill)
        if before is None:
            raise Problem(404)
    document, description = _document(body, characters, before["document"] if before else None)
    values = (body.name, description, document, content_hash(document))
    try:
        if skill is None:
            after = await db.fetchrow(
                """INSERT INTO skills(id,space_id,name,description,document,content_hash,source,trust)
                   VALUES($1,$2,$3,$4,$5,$6,'person','trusted') RETURNING *""",
                uuid7(),
                space,
                *values,
            )
        else:
            after = await db.fetchrow(
                """UPDATE skills SET name=$2,description=$3,document=$4,content_hash=$5,
                   updated_at=now() WHERE id=$1 RETURNING *""",
                skill,
                *values,
            )
    except asyncpg.UniqueViolationError as error:
        raise Problem(409, f"Another skill is already named {body.name}.") from error
    if after is None:
        raise RuntimeError("The saved skill could not be read")
    await audit.record(
        db,
        space,
        user,
        "skill.updated" if before else "skill.created",
        "skill",
        after["id"],
        _facts(before) if before else None,
        _facts(after),
    )
    return await detail(work, after["id"])


async def remove(work: TenantWork, space: UUID, user: UUID, skill: UUID) -> None:
    row = await work.connection.fetchrow("DELETE FROM skills WHERE id=$1 RETURNING *", skill)
    if row is None:
        raise Problem(404)
    await audit.record(
        work.connection, space, user, "skill.removed", "skill", skill, _facts(row), None
    )


async def for_bot(work: TenantWork, space: UUID, bot: UUID, policy: Policy) -> BotSkills:
    db = work.connection
    settings = await db.fetchval(
        """SELECT s.settings::text FROM spaces s JOIN bots b ON b.space_id=s.id
           WHERE s.id=$1 AND b.id=$2 AND b.status<>'removed'""",
        space,
        bot,
    )
    if settings is None:
        raise Problem(404)
    rows = await db.fetch(
        """SELECT s.id,s.name,s.description FROM bot_skills e JOIN skills s ON s.id=e.skill_id
           WHERE e.bot_id=$1 ORDER BY s.name""",
        bot,
    )
    _, per_bot, _ = _limits(policy, settings)
    return BotSkills(skills=[BotSkill(**dict(r)) for r in rows], maxSkills=_shown(per_bot))


async def switch(
    work: TenantWork, space: UUID, user: UUID, bot: UUID, skill: UUID, policy: Policy, *, on: bool
) -> None:
    db = work.connection
    # The bot's row is held, so two switches at once cannot pass the limit together.
    row = await db.fetchrow(
        """SELECT b.name,(SELECT settings::text FROM spaces WHERE id=$2) settings,
                  s.name skill,EXISTS(SELECT FROM bot_skills WHERE bot_id=b.id AND skill_id=s.id) has
           FROM bots b JOIN skills s ON s.id=$3
           WHERE b.id=$1 AND b.status<>'removed' FOR UPDATE OF b""",
        bot,
        space,
        skill,
    )
    if row is None:
        raise Problem(404)
    if on:
        # Counted in its own statement: one that waited for the row still sees the old snapshot.
        count = await db.fetchval("SELECT count(*) FROM bot_skills WHERE bot_id=$1", bot)
        _, limit, _ = _limits(policy, row["settings"])
        if count >= limit and not row["has"]:
            raise Problem(
                400,
                f"A bot in this space can have at most {_count(limit)}, and {row['name']} "
                f"already has {count:,}. Switch one off first.",
            )
        changed = await db.fetchval(
            """INSERT INTO bot_skills(space_id,bot_id,skill_id) VALUES($1,$2,$3)
               ON CONFLICT DO NOTHING RETURNING true""",
            space,
            bot,
            skill,
        )
    else:
        changed = await db.fetchval(
            "DELETE FROM bot_skills WHERE bot_id=$1 AND skill_id=$2 RETURNING true", bot, skill
        )
    if changed:
        await audit.record(
            db,
            space,
            user,
            "skill.enabled" if on else "skill.disabled",
            "bot",
            bot,
            about={"skill_id": str(skill), "skill_name": row["skill"]},
        )
