"""Import a skill in two steps. A review reads the source and keeps nothing. A confirmation reads
it again and keeps it only when it is still what the person reviewed."""

import asyncio
import hashlib
import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

import asyncpg
from pydantic import BaseModel, Field

from drover.bots.transfer import show_hidden
from drover.data import TenantScope, TenantWork
from drover.files.storage import SavedFile
from drover.http import Problem
from drover.policy import Policy
from drover.skills import service
from drover.skills.contents import SkillContents, digests, listed
from drover.skills.document import (
    FILE_NAME,
    SkillDocument,
    SkillExtras,
    SkillProblem,
    archive,
    content_hash,
    extras,
    read,
)
from drover.skills.folders import NOT_A_SKILL, ImportLimits, Packed, SkillFolder, text_of
from drover.skills.service import Imported, Origin, SkillDetail
from drover.spaces import lock_membership

_MOST_AT_ONCE = 50


class SkillSource(BaseModel):
    """A link, or one skill of an installed extension. ``folders`` picks among several skills."""

    link: str | None = None
    extensionId: UUID | None = None
    part: int = Field(0, ge=0)
    folders: list[str] = Field(default_factory=list, max_length=_MOST_AT_ONCE)


class SkillImport(SkillSource):
    """The same source, with the ``reviewed`` value of the review the person confirms."""

    reviewed: str


class FoundSkill(BaseModel):
    """One of several skills in a source. ``problem`` says why it cannot be imported."""

    folder: str
    name: str | None
    description: str | None
    problem: str | None


class ReviewedFile(BaseModel):
    """``text`` is null for a file that is not text."""

    path: str
    size: int
    text: str | None


class SkillChange(BaseModel):
    path: str
    change: Literal["added", "changed", "removed"]


class ReplacedSkill(BaseModel):
    """The skill with this name now. No ``changes`` means that the import holds the same files."""

    id: UUID
    trusted: bool
    source: str
    document: str
    changes: list[SkillChange]


class ReviewedSkill(BaseModel):
    """Everything in one skill. A character that cannot be seen is written as its code."""

    folder: str
    name: str
    description: str
    document: str
    files: list[ReviewedFile]
    hiddenCharacters: int
    contentHash: str
    license: str | None
    compatibility: str | None
    asksFor: list[str]
    needs: list[str]
    replaces: ReplacedSkill | None


class SkillReview(BaseModel):
    """``found`` lists a source's skills when there are several and none was picked. ``reviewed``
    goes back with the confirmation, and holds only while everything shown here does."""

    cameFrom: str
    commit: str | None
    found: list[FoundSkill]
    skills: list[ReviewedSkill]
    reviewed: str


class ImportedSkills(BaseModel):
    """What was kept, or a new review when the source or the library changed after the last one."""

    skills: list[SkillDetail]
    review: SkillReview | None


@dataclass(frozen=True, slots=True)
class _Skill:
    folder: SkillFolder
    read: SkillDocument
    extras: SkillExtras
    files: list[dict[str, object]]
    hash: str


@dataclass(frozen=True, slots=True)
class Package:
    """A source as it was read, before anyone reviewed it."""

    origin: Origin
    found: list[FoundSkill]
    skills: list[_Skill]


def _visible(text: str) -> tuple[str, int]:
    odd = {ord(c): shown for c in set(text) if (shown := show_hidden(c)[0]) != c}
    return text.translate(odd), sum(ord(c) in odd for c in text)


def _read(document: str) -> SkillDocument:
    try:
        return read(document)
    except SkillProblem as problem:
        if problem.field is None:
            raise
        raise SkillProblem(
            f"The {problem.field} in this SKILL.md cannot be used. {problem}"
        ) from problem


def _offer(packed: Packed, folder: str) -> FoundSkill:
    try:
        skill = _read(packed.document(folder))
    except SkillProblem as problem:
        return FoundSkill(folder=folder, name=None, description=None, problem=str(problem))
    return FoundSkill(
        folder=folder,
        name=skill.name,
        description=_visible(skill.description)[0],
        problem=None,
    )


def _skill(folder: SkillFolder) -> _Skill:
    skill = _read(folder.document)
    files = listed(folder.others)
    hashes = digests(json.dumps(files))
    return _Skill(folder, skill, extras(skill), files, content_hash(folder.document, hashes))


def unpack(
    content: bytes,
    origin: Origin,
    limits: ImportLimits,
    *,
    below: str = "",
    chosen: Collection[str] = (),
) -> Package:
    """Reads a source's skills: the chosen ones, or the only one. Of several it only lists them."""
    packed = Packed(content, limits)
    folders = packed.folders(below)
    if not folders or not set(chosen) <= set(folders):
        raise SkillProblem(NOT_A_SKILL)
    origin = Origin(origin.came_from, origin.url, packed.commit or origin.commit)
    if not chosen and len(folders) > 1:
        return Package(origin, [_offer(packed, folder) for folder in folders], [])
    skills = [_skill(packed.folder(folder)) for folder in dict.fromkeys(chosen or folders)]
    names = [skill.read.name for skill in skills]
    if twice := next((name for name in names if names.count(name) > 1), None):
        raise SkillProblem(f"Two of these skills are named {twice}. Import one of them.")
    return Package(origin, [], skills)


def _changes(skill: _Skill, now: asyncpg.Record) -> list[SkillChange]:
    old = digests(now["content_files"]) | {FILE_NAME: content_hash(now["document"])}
    new = digests(json.dumps(skill.files)) | {FILE_NAME: content_hash(skill.folder.document)}
    return [
        SkillChange(
            path=path,
            change="added" if path not in old else "removed" if path not in new else "changed",
        )
        for path in sorted(old.keys() | new.keys())
        if old.get(path) != new.get(path)
    ]


def _shown(skill: _Skill, now: asyncpg.Record | None) -> ReviewedSkill:
    document, hidden = _visible(skill.folder.document)
    files = []
    for path, content in skill.folder.others.items():
        text = text_of(content)
        shown, odd = _visible(text) if text is not None else (None, 0)
        hidden += odd
        files.append(ReviewedFile(path=path, size=len(content), text=shown))
    return ReviewedSkill(
        folder=skill.folder.path,
        name=skill.read.name,
        description=_visible(skill.read.description)[0],
        document=document,
        files=files,
        hiddenCharacters=hidden,
        contentHash=skill.hash,
        license=skill.extras.license and _visible(skill.extras.license)[0],
        compatibility=skill.extras.compatibility and _visible(skill.extras.compatibility)[0],
        asksFor=[_visible(tool)[0] for tool in skill.extras.asks_for],
        needs=skill.extras.needs,
        replaces=ReplacedSkill(
            id=now["id"],
            trusted=now["trust"] == "trusted",
            source=now["source"],
            document=_visible(now["document"])[0],
            changes=_changes(skill, now),
        )
        if now
        else None,
    )


def _token(package: Package, library: Mapping[str, asyncpg.Record]) -> str:
    """One value for the exact skills shown and the exact skills they would replace."""
    facts = []
    for skill in package.skills:
        now = library.get(skill.read.name)
        replaced = [str(now["id"]), now["content_hash"], now["trust"]] if now else None
        facts.append([skill.folder.path, skill.read.name, skill.hash, replaced])
    return hashlib.sha256(json.dumps(facts).encode()).hexdigest()


async def _library(
    work: TenantWork, space: UUID, policy: Policy, package: Package
) -> dict[str, asyncpg.Record]:
    """The skills these would replace, once the space has room for the rest."""
    db = work.connection
    names = [skill.read.name for skill in package.skills]
    rows = await db.fetch(
        """SELECT id,name,document,content_hash,content_files,trust,source
           FROM skills WHERE name=ANY($1::text[])""",
        names,
    )
    settings = await db.fetchval("SELECT settings::text FROM spaces WHERE id=$1", space)
    for skill in package.skills:
        await service.check_limits(
            db, settings, policy, skill.folder.document, len(names) - len(rows)
        )
    return {row["name"]: row for row in rows}


def _review(package: Package, library: Mapping[str, asyncpg.Record]) -> SkillReview:
    return SkillReview(
        cameFrom=package.origin.came_from,
        commit=package.origin.commit,
        found=package.found,
        skills=[_shown(skill, library.get(skill.read.name)) for skill in package.skills],
        reviewed=_token(package, library),
    )


async def review(scope: TenantScope, space: UUID, policy: Policy, package: Package) -> SkillReview:
    async with scope.begin() as work:
        library = await _library(work, space, policy, package)
    return await asyncio.to_thread(_review, package, library)


def _packed(skill: _Skill) -> bytes:
    return archive(skill.read.name, skill.folder.document, datetime.now(UTC), skill.folder.others)


async def _keep(
    work: TenantWork,
    space: UUID,
    user: UUID,
    contents: SkillContents,
    origin: Origin,
    skill: _Skill,
    written: Mapping[str, tuple[UUID, SavedFile]],
) -> SkillDetail:
    name = skill.read.name
    file = None
    if name in written:
        file, saved = written[name]
        await contents.keep(work, file, saved, name)
    return await service.keep_imported(
        work,
        space,
        user,
        Imported(
            name,
            skill.read.description,
            skill.folder.document,
            skill.hash,
            skill.extras.needs,
            skill.files,
            file,
        ),
        origin,
    )


async def keep(
    scope: TenantScope,
    space: UUID,
    user: UUID,
    policy: Policy,
    contents: SkillContents,
    package: Package,
    reviewed: str,
) -> ImportedSkills:
    """Keeps every skill of the package, or none and says what is different now."""
    if not package.skills:
        raise Problem(400, "Choose the skills to import.")
    async with scope.begin() as work:
        library = await _library(work, space, policy, package)
    if _token(package, library) != reviewed:
        return ImportedSkills(skills=[], review=await asyncio.to_thread(_review, package, library))
    written: dict[str, tuple[UUID, SavedFile]] = {}
    kept = False
    try:
        for skill in package.skills:
            if skill.files:
                written[skill.read.name] = await contents.write(
                    await asyncio.to_thread(_packed, skill)
                )
        async with scope.begin() as work:
            if await lock_membership(work, space, user) not in {"owner", "admin"}:
                raise Problem(403)
            # Held, so two imports or an import and an edit cannot pass a limit together.
            await work.connection.fetchval("SELECT id FROM spaces WHERE id=$1 FOR UPDATE", space)
            library = await _library(work, space, policy, package)
            if _token(package, library) == reviewed:
                skills = [
                    await _keep(work, space, user, contents, package.origin, skill, written)
                    for skill in package.skills
                ]
                await work.commit()
                kept = True
                return ImportedSkills(skills=skills, review=None)
    finally:
        if not kept:
            await contents.discard([file for file, _ in written.values()])
    return ImportedSkills(skills=[], review=await asyncio.to_thread(_review, package, library))
