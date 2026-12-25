"""The skills of one space, and which bots have them."""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

import asyncpg
from pydantic import BaseModel, StrictBool, StringConstraints

from drover import audit
from drover.data import TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import UNLIMITED, Policy
from drover.skills.contents import digests, let_go
from drover.skills.document import SkillProblem, content_hash, read, write

type DbConnection = asyncpg.Connection[Any] | asyncpg.pool.PoolConnectionProxy[Any]
type Trimmed = Annotated[str, StringConstraints(strip_whitespace=True)]

# The space setting that lets bots propose skills, beside the rule AllowBotsProposingSkills.
MAY_PROPOSE = "bots_may_propose_skills"
# The tools that read and run an imported skill, each with a grant of its own.
LOAD_IMPORTED = "skill.load_imported"
READ_FILE = "skill.read_file"
RUN_SCRIPT = "skill.run_script"


class SkillBody(BaseModel):
    name: Trimmed
    description: str
    steps: str


class SkillOrigin(BaseModel):
    """Where a skill came from: a person, a bot's proposal, or an import. The person is the one
    who approved it. A name is null once its bot or person cannot be read here. ``cameFrom`` is
    an import's address without its https://, or the name of the file or extension it was in."""

    source: str
    bot: str | None
    person: str | None
    at: datetime | None
    cameFrom: str | None
    url: str | None
    commit: str | None


class SkillFile(BaseModel):
    path: str
    size: int


class SkillSummary(BaseModel):
    """``missingKeys``: the keys it needs that no sandbox secret gives to every bot it is on for."""

    id: UUID
    name: str
    description: str
    botCount: int
    trusted: bool
    origin: SkillOrigin
    missingKeys: list[str]


class SkillLibrary(BaseModel):
    """The space's skills. A limit is null when this server sets none. Bots propose skills only
    when both this space and this server let them."""

    skills: list[SkillSummary]
    maxCharacters: int | None
    maxSkills: int | None
    botsMayPropose: bool
    botsMayProposeAllowed: bool


class SkillDetail(BaseModel):
    id: UUID
    name: str
    description: str
    steps: str
    document: str
    botIds: list[UUID]
    updatedAt: datetime
    trusted: bool
    origin: SkillOrigin
    files: list[SkillFile]
    missingKeys: list[str]


class BotSkill(BaseModel):
    """``missingKeys`` keep the skill from this bot until it has them as sandbox secrets.
    ``missingTools`` are the tools the bot needs to read or run it and has no grant for."""

    id: UUID
    name: str
    description: str
    trusted: bool
    missingKeys: list[str]
    missingTools: list[str]


class BotSkillProposals(BaseModel):
    enabled: StrictBool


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


# The names an origin shows, for a query that reads skills as s.
_ORIGIN = """(SELECT name FROM bots WHERE id=s.proposed_by_bot_id) proposer,
             (SELECT display_name FROM user_profiles WHERE user_id=s.approved_by_user_id) approver"""


# The keys a skill (s) needs that a bot has no sandbox secret for. A secret of a project does not
# count: the bot has it only in that project.
def missing_keys(bot: str) -> str:
    """The SQL array of the keys that this bot, an SQL expression, still lacks for skill s."""
    return f"""ARRAY(SELECT key FROM unnest(s.needs) key WHERE NOT EXISTS(
        SELECT FROM sandbox_secrets x WHERE x.name=key AND (x.scope='space' OR (x.scope='bots'
          AND EXISTS(SELECT FROM sandbox_secret_bots o
                     WHERE o.sandbox_secret_id=x.id AND o.bot_id={bot})))))"""  # noqa: S608 - fixed expressions.


# The same for the library: what any bot with the skill on lacks, or a bot switched on next would.
_MISSING_KEYS = f"""ARRAY(SELECT DISTINCT key FROM unnest({missing_keys("NULL::uuid")}) key
    WHERE NOT EXISTS(SELECT FROM bot_skills e WHERE e.skill_id=s.id) OR EXISTS(
      SELECT FROM bot_skills e JOIN bots b ON b.id=e.bot_id AND b.status<>'removed'
      WHERE e.skill_id=s.id AND key=ANY({missing_keys("b.id")})) ORDER BY key)"""  # noqa: S608 - fixed expressions.


def _origin(row: asyncpg.Record) -> SkillOrigin:
    return SkillOrigin(
        source=row["source"],
        bot=row["proposer"],
        person=row["approver"],
        at=row["approved_at"],
        cameFrom=row["origin"],
        url=row["origin_url"],
        commit=row["origin_commit"],
    )


async def library(work: TenantWork, space: UUID, policy: Policy) -> SkillLibrary:
    rows = await work.connection.fetch(
        f"""SELECT s.id,s.name,s.description,s.trust,s.source,s.approved_at,s.origin,s.origin_url,
                  s.origin_commit,{_ORIGIN},{_MISSING_KEYS} missing_keys,
                  (SELECT count(*)::int FROM bot_skills e JOIN bots b ON b.id=e.bot_id
                   WHERE e.skill_id=s.id AND b.status<>'removed') bots
           FROM skills s ORDER BY s.name"""  # noqa: S608 - fixed column expressions.
    )
    settings = await work.connection.fetchval(
        "SELECT settings::text FROM spaces WHERE id=$1", space
    )
    characters, _, skills = _limits(policy, settings)
    return SkillLibrary(
        skills=[
            SkillSummary(
                id=r["id"],
                name=r["name"],
                description=r["description"],
                botCount=r["bots"],
                trusted=r["trust"] == "trusted",
                origin=_origin(r),
                missingKeys=r["missing_keys"],
            )
            for r in rows
        ],
        maxCharacters=_shown(characters),
        maxSkills=_shown(skills),
        botsMayPropose=json.loads(settings or "{}").get(MAY_PROPOSE) is True,
        botsMayProposeAllowed=policy.enabled("AllowBotsProposingSkills"),
    )


async def let_bots_propose(
    work: TenantWork, space: UUID, user: UUID, policy: Policy, *, on: bool
) -> None:
    if on and not policy.enabled("AllowBotsProposingSkills"):
        raise Problem(400, "This server does not let bots propose skills.")
    before = await work.connection.fetchval(
        """UPDATE spaces s SET settings=s.settings||jsonb_build_object($2::text,$3::boolean)
           FROM (SELECT id,settings FROM spaces WHERE id=$1 FOR UPDATE) old WHERE s.id=old.id
           RETURNING old.settings->$2='true'::jsonb""",
        space,
        MAY_PROPOSE,
        on,
    )
    await audit.record(
        work.connection,
        space,
        user,
        "space.bot_skill_proposals_changed",
        "space",
        space,
        {"enabled": before is True},
        {"enabled": on},
    )


async def detail(work: TenantWork, skill: UUID) -> SkillDetail:
    row = await work.connection.fetchrow(
        f"""SELECT s.*,{_ORIGIN},{_MISSING_KEYS} missing_keys,ARRAY(SELECT b.id FROM bot_skills e JOIN bots b ON b.id=e.bot_id
                  WHERE e.skill_id=s.id AND b.status<>'removed' ORDER BY b.name,b.id) bots
           FROM skills s WHERE s.id=$1""",  # noqa: S608 - fixed column expressions.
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
        trusted=row["trust"] == "trusted",
        origin=_origin(row),
        files=[
            SkillFile(path=file["path"], size=file["size"])
            for file in json.loads(row["content_files"])
        ],
        missingKeys=row["missing_keys"],
    )


def _document(body: SkillBody, previous: str | None = None) -> tuple[str, str]:
    try:
        document = write(body.name, body.description, body.steps, previous)
        return document, read(document).description
    except SkillProblem as problem:
        raise Problem(400, str(problem)) from problem


async def check_limits(
    db: DbConnection, settings: str | None, policy: Policy, document: str, new: int
) -> None:
    """Refuses a document that is too long, and ``new`` more skills than the space has room for."""
    characters, _, skills = _limits(policy, settings)
    if new:
        count = await db.fetchval("SELECT count(*) FROM skills")
        if count + new > skills:
            raise Problem(
                400,
                f"This space allows at most {_count(skills)}, and already has {count:,}. "
                "Remove a skill to make room for another.",
            )
    if len(document) > characters:
        raise Problem(
            400,
            f"A skill can have up to {characters:,} characters. This one has {len(document):,}.",
        )


async def _proposer(db: DbConnection, bot: UUID) -> dict[str, object]:
    name = await db.fetchval("SELECT name FROM bots WHERE id=$1", bot)
    return {"proposed_by_bot_id": str(bot), "proposed_by_bot_name": name}


async def check(
    db: DbConnection,
    settings: str | None,
    body: SkillBody,
    policy: Policy,
    before: asyncpg.Record | None,
) -> tuple[str, str]:
    """The SKILL.md these values make and its description, or a Problem with the sentence that
    says why they cannot be saved."""
    document, description = _document(body, before["document"] if before else None)
    await check_limits(db, settings, policy, document, 0 if before else 1)
    if await db.fetchval(
        "SELECT true FROM skills WHERE name=$1 AND id IS DISTINCT FROM $2",
        body.name,
        before["id"] if before else None,
    ):
        raise Problem(409, f"Another skill is already named {body.name}.")
    return document, description


async def save(
    work: TenantWork,
    space: UUID,
    user: UUID,
    body: SkillBody,
    policy: Policy,
    skill: UUID | None,
    *,
    bot: UUID | None = None,
) -> SkillDetail:
    """Saves the values as this person left them. With ``bot``, they are that bot's proposal: the
    skill is untrusted from then on, whoever wrote it before."""
    db = work.connection
    # The space's row is held, so two people adding at once cannot pass the limit together.
    settings = await db.fetchval("SELECT settings::text FROM spaces WHERE id=$1 FOR UPDATE", space)
    before = None
    if skill is not None:
        before = await db.fetchrow("SELECT * FROM skills WHERE id=$1 FOR UPDATE", skill)
        if before is None:
            raise Problem(404)
    document, description = await check(db, settings, body, policy, before)
    others = digests(before["content_files"]) if before else {}
    values = (body.name, description, document, content_hash(document, others))
    try:
        if skill is None:
            after = await db.fetchrow(
                """INSERT INTO skills(id,space_id,name,description,document,content_hash,source,trust,
                       proposed_by_bot_id,approved_by_user_id,approved_at)
                   SELECT $1,$2,$3,$4,$5,$6,CASE WHEN p.bot IS NULL THEN 'person' ELSE 'bot' END,
                       CASE WHEN p.bot IS NULL THEN 'trusted' ELSE 'untrusted' END,p.bot,
                       CASE WHEN p.bot IS NOT NULL THEN $8::uuid END,
                       CASE WHEN p.bot IS NOT NULL THEN now() END
                   FROM (SELECT $7::uuid AS bot) p RETURNING *""",
                uuid7(),
                space,
                *values,
                bot,
                user,
            )
        else:
            after = await db.fetchrow(
                """UPDATE skills SET name=$2,description=$3,document=$4,content_hash=$5,
                   trust=CASE WHEN $6 THEN 'untrusted' ELSE trust END,
                   approved_by_user_id=CASE WHEN $6 AND source='bot' THEN $7
                       ELSE approved_by_user_id END,
                   approved_at=CASE WHEN $6 AND source='bot' THEN now() ELSE approved_at END,
                   updated_at=now() WHERE id=$1 RETURNING *""",
                skill,
                *values,
                bot is not None,
                user,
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
        about=await _proposer(db, bot) if bot else None,
    )
    return await detail(work, after["id"])


async def restore(
    work: TenantWork, space: UUID, user: UUID, now: asyncpg.Record, document: str, trust: str
) -> None:
    """Puts a skill the caller has locked back to the words and the trust it had before."""
    was = read(document)
    try:
        after = await work.connection.fetchrow(
            """UPDATE skills SET name=$2,description=$3,document=$4,content_hash=$5,trust=$6,
               approved_by_user_id=CASE WHEN source='bot' THEN $7 ELSE approved_by_user_id END,
               approved_at=CASE WHEN source='bot' THEN now() ELSE approved_at END,
               updated_at=now() WHERE id=$1 RETURNING *""",
            now["id"],
            was.name,
            was.description,
            document,
            content_hash(document, digests(now["content_files"])),
            trust,
            user,
        )
    except asyncpg.UniqueViolationError as error:
        raise Problem(409, f"Another skill is already named {was.name}.") from error
    if after is None:
        raise RuntimeError("The restored skill could not be read")
    await audit.record(
        work.connection,
        space,
        user,
        "skill.updated",
        "skill",
        now["id"],
        _facts(now),
        _facts(after),
        about={"undone": True},
    )


async def remove(work: TenantWork, space: UUID, user: UUID, skill: UUID) -> None:
    row = await work.connection.fetchrow("DELETE FROM skills WHERE id=$1 RETURNING *", skill)
    if row is None:
        raise Problem(404)
    await let_go(work, space, row["content_file_id"])
    await audit.record(
        work.connection, space, user, "skill.removed", "skill", skill, _facts(row), None
    )


@dataclass(frozen=True, slots=True)
class Imported:
    """One reviewed skill from outside the space, with its other files stored already."""

    name: str
    description: str
    document: str
    content_hash: str
    needs: list[str]
    files: list[dict[str, object]]
    content_file: UUID | None


@dataclass(frozen=True, slots=True)
class Origin:
    came_from: str
    url: str | None = None
    commit: str | None = None


async def keep_imported(
    work: TenantWork, space: UUID, user: UUID, new: Imported, origin: Origin
) -> SkillDetail:
    """Keeps a reviewed skill, in place of the one with its name. The caller holds the space's row
    and has checked the limits. Bots that had the old one on keep the new one on."""
    db = work.connection
    before = await db.fetchrow("SELECT * FROM skills WHERE name=$1 FOR UPDATE", new.name)
    after = await db.fetchrow(
        """INSERT INTO skills(id,space_id,name,description,document,content_hash,source,trust,
               content_file_id,content_files,needs,origin,origin_url,origin_commit,
               approved_by_user_id,approved_at)
           VALUES($1,$2,$3,$4,$5,$6,'import','untrusted',$7,$8,$9,$10,$11,$12,$13,now())
           ON CONFLICT (id) DO UPDATE SET description=EXCLUDED.description,
               document=EXCLUDED.document,content_hash=EXCLUDED.content_hash,source='import',
               trust='untrusted',content_file_id=EXCLUDED.content_file_id,
               content_files=EXCLUDED.content_files,needs=EXCLUDED.needs,origin=EXCLUDED.origin,
               origin_url=EXCLUDED.origin_url,origin_commit=EXCLUDED.origin_commit,
               proposed_by_bot_id=NULL,approved_by_user_id=EXCLUDED.approved_by_user_id,
               approved_at=now(),updated_at=now()
           RETURNING *""",
        before["id"] if before else uuid7(),
        space,
        new.name,
        new.description,
        new.document,
        new.content_hash,
        new.content_file,
        json.dumps(new.files),
        new.needs,
        origin.came_from,
        origin.url,
        origin.commit,
        user,
    )
    if after is None:
        raise RuntimeError("The imported skill could not be read")
    if before is not None:
        await let_go(work, space, before["content_file_id"])
    changed = before is None or _facts(before) != _facts(after)
    await audit.record(
        db,
        space,
        user,
        "skill.imported",
        "skill",
        after["id"],
        _facts(before) if before and changed else None,
        _facts(after) if changed else None,
        about={
            "source": origin.came_from,
            "commit": origin.commit,
            "content_hash": after["content_hash"],
        },
    )
    return await detail(work, after["id"])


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
        f"""SELECT s.id,s.name,s.description,s.trust,s.source,s.content_files,
                  {missing_keys("e.bot_id")} missing_keys
           FROM bot_skills e JOIN skills s ON s.id=e.skill_id
           WHERE e.bot_id=$1 ORDER BY s.name""",  # noqa: S608 - fixed expressions.
        bot,
    )
    granted = set[str]()
    if any(row["source"] == "import" for row in rows):
        granted = {
            row["name"]
            for row in await db.fetch(
                """SELECT t.name FROM tools t JOIN effective_grants($1) g ON g.tool_id=t.id
                   WHERE t.source_kind='builtin' AND t.name=ANY($2::text[]) AND g.effect<>'deny'""",
                bot,
                [LOAD_IMPORTED, READ_FILE, RUN_SCRIPT],
            )
        }
    _, per_bot, _ = _limits(policy, settings)
    return BotSkills(
        skills=[
            BotSkill(
                id=row["id"],
                name=row["name"],
                description=row["description"],
                trusted=row["trust"] == "trusted",
                missingKeys=row["missing_keys"],
                missingTools=[tool for tool in _tools_of(row) if tool not in granted],
            )
            for row in rows
        ],
        maxSkills=_shown(per_bot),
    )


def _tools_of(row: asyncpg.Record) -> list[str]:
    """The tools a bot needs for what is in this skill. Only an imported one needs any."""
    if row["source"] != "import":
        return []
    paths = digests(row["content_files"])
    return [
        LOAD_IMPORTED,
        *([READ_FILE] if paths else []),
        *([RUN_SCRIPT] if any(path.startswith("scripts/") for path in paths) else []),
    ]


async def check_room(
    db: DbConnection, bot: UUID, name: str, settings: str | None, policy: Policy
) -> None:
    """Refuses one more skill for a bot that has as many as it may."""
    # Its own statement: one that waited for the bot's row would still count the old snapshot.
    count = await db.fetchval("SELECT count(*) FROM bot_skills WHERE bot_id=$1", bot)
    _, limit, _ = _limits(policy, settings)
    if count >= limit:
        raise Problem(
            400,
            f"A bot in this space can have at most {_count(limit)}, and {name} "
            f"already has {count:,}. Switch one off first.",
        )


async def switch(
    work: TenantWork, space: UUID, user: UUID, bot: UUID, skill: UUID, policy: Policy, *, on: bool
) -> None:
    db = work.connection
    # The bot's row is held, so two switches at once cannot pass the limit together.
    row = await db.fetchrow(
        """SELECT b.name,(SELECT settings::text FROM spaces WHERE id=$2) settings,
                  s.name skill,EXISTS(SELECT FROM bot_skills WHERE bot_id=b.id AND skill_id=s.id) has
           FROM bots b JOIN skills s ON s.id=$3
           WHERE b.id=$1 AND NOT b.is_chat_host AND b.status<>'removed' FOR UPDATE OF b""",
        bot,
        space,
        skill,
    )
    if row is None:
        raise Problem(404)
    if on:
        if not row["has"]:
            await check_room(db, bot, row["name"], row["settings"], policy)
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
