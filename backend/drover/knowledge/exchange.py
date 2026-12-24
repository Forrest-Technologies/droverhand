"""Take a knowledge base out as a plain folder of Markdown files, and bring one in.

Bringing one in has two steps. A review reads the files and keeps nothing. A confirmation reads
them again, and keeps the pages only when they are still what the person reviewed. What comes in is
untrusted: a file's path and size are checked before it is read, and each page stays marked until a
person changes or approves it.
"""

import asyncio
import hashlib
import json
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from typing import IO, Literal
from uuid import UUID

from pydantic import BaseModel, ValidationError

from drover.accounts.preferences import units
from drover.data import TenantWork
from drover.http import Problem
from drover.knowledge import markdown
from drover.knowledge.pages import Author, editing, limits, plain
from drover.policy import UNLIMITED, Policy
from drover.skills.document import SkillProblem
from drover.skills.folders import _readable, _safe, _without_top, _zip, text_of

_SHOWN = 2000
_PACKED_AT_ONCE = 50


class ImportedFile(BaseModel):
    path: str
    text: str


class ImportedFolder(BaseModel):
    """A folder as a client sends it that cannot pack one."""

    files: list[ImportedFile]


class ReviewedPage(BaseModel):
    """One page as it would be kept. ``text`` is its start, and ``cut`` says there is more."""

    path: str
    title: str
    text: str
    cut: bool
    change: Literal["new", "replaces", "same"]
    problem: str | None


class ImportReview(BaseModel):
    """What an import would do. ``reviewed`` goes back with the confirmation."""

    reviewed: str
    pages: list[ReviewedPage]
    otherFiles: int
    problem: str | None


class Imported(BaseModel):
    created: int
    replaced: int
    leftOut: int
    changeId: UUID | None


@dataclass(frozen=True, slots=True)
class _Found:
    path: str
    title: str
    text: str
    problem: str | None


@dataclass(frozen=True, slots=True)
class Package:
    """The pages the files of a folder become, and how many other files are beside them."""

    pages: list[_Found]
    others: int


def read(content: bytes, most: int, policy: Policy) -> Package:
    """The pages in a zip archive, or in the JSON a client sends for a folder."""
    try:
        texts, others = _folder(content) if content.startswith(b"{") else _archive(content, most)
    except SkillProblem as problem:
        raise Problem(400, str(problem)) from problem
    return Package(_pages(texts, limits(policy)[0]), others)


def _folder(content: bytes) -> tuple[dict[str, str], int]:
    try:
        given = ImportedFolder.model_validate_json(content).files
    except ValidationError:
        raise Problem(400, "This folder cannot be read.") from None
    texts = {_safe(file.path): file.text for file in given if _is_page(file.path)}
    return texts, len(given) - len(texts)


def _archive(content: bytes, most: int) -> tuple[dict[str, str], int]:
    if not content.startswith(b"PK"):
        raise Problem(400, "Choose a .zip archive or a folder of Markdown files.")
    texts = {}
    others = 0
    left = most
    with _readable():
        entries, _ = _zip(content)
        for entry in _without_top(entries):
            if entry.problem or not _is_page(entry.path):
                others += 1
                continue
            with entry.open() as file:
                read = file.read(left + 1)
            left -= len(read)
            if left < 0:
                raise Problem(413, "This archive is larger once unpacked than this server takes.")
            text = text_of(read)
            if text is None:
                others += 1
            else:
                texts[entry.path] = text
    return texts, others


def _is_page(path: str) -> bool:
    name = path.rpartition("/")[2]
    return name.lower().endswith(".md") and not name.startswith(".")


def _pages(texts: Mapping[str, str], most_characters: int) -> list[_Found]:
    """Each file as the page it becomes, in the order of the paths."""
    paths = {file: markdown.page_path(file) for file in texts}
    known = set(paths.values())
    names = {path.rpartition("/")[2]: path for path in sorted(known, reverse=True)}
    named = names | {path: path for path in known}
    found = []
    taken: set[str] = set()
    for file, path in sorted(paths.items(), key=lambda item: (item[1], item[0])):
        name = file.rpartition("/")[2][:-3]
        title, text = markdown.title_and_text(plain(texts[file]), name)
        text = plain(markdown.with_named_links(markdown.unpacked(text, file, known), named))
        problem = None
        if not path or len(path) > markdown.MAX_PATH:
            problem = "The name of this file cannot be the path of a page."
        elif path in taken:
            problem = "Another file of this import becomes the same page."
        elif units(text) > most_characters:
            problem = f"A page may hold at most {most_characters:,} characters."
        taken.add(path)
        found.append(_Found(path, title or path, text, problem))
    return found


async def review(
    work: TenantWork, space: UUID, base: UUID, policy: Policy, package: Package
) -> ImportReview:
    held = {
        row["path"]: (row["title"], row["text"])
        for row in await work.connection.fetch(
            "SELECT path,title,text FROM knowledge_pages WHERE space_id=$1 AND base_id=$2",
            space,
            base,
        )
    }
    pages = []
    whole = hashlib.sha256()
    for page in package.pages:
        now = held.get(page.path)
        change: Literal["new", "replaces", "same"] = "replaces"
        if now is None:
            change = "new"
        elif now == (page.title, page.text):
            change = "same"
        whole.update(json.dumps([page.path, page.title, page.text, change]).encode())
        pages.append(
            ReviewedPage(
                path=page.path,
                title=page.title,
                text=page.text[:_SHOWN],
                cut=len(page.text) > _SHOWN,
                change=change,
                problem=page.problem,
            )
        )
    new = sum(page.change == "new" and page.problem is None for page in pages)
    return ImportReview(
        reviewed=whole.hexdigest(),
        pages=pages,
        otherFiles=package.others,
        problem=await _no_room(work, space, new, limits(policy)[1])
        if pages
        else "There is no Markdown file in this import.",
    )


async def _no_room(work: TenantWork, space: UUID, new: int, most_pages: int) -> str | None:
    if most_pages == UNLIMITED or not new:
        return None
    held = await work.connection.fetchval(
        "SELECT count(*) FROM knowledge_pages WHERE space_id=$1", space
    )
    if held + new <= most_pages:
        return None
    pages = "1 new page" if new == 1 else f"{new:,} new pages"
    return f"This import has {pages}. This space has {held:,} and may have {most_pages:,}."


async def keep(
    work: TenantWork,
    space: UUID,
    base: UUID,
    user: UUID,
    policy: Policy,
    package: Package,
    reviewed: str,
    *,
    replace: bool,
) -> Imported:
    """Keep what the person reviewed, as one operation that one Undo takes back."""
    async with editing(work, space, base, Author(user=user, tainted=True), policy) as editor:
        now = await review(work, space, base, policy, package)
        if now.reviewed != reviewed:
            raise Problem(409, "This import is not what you reviewed. Review it again.")
        if now.problem:
            raise Problem(409, now.problem)
        counts = {"new": 0, "replaces": 0}
        for shown, page in zip(now.pages, package.pages, strict=True):
            if shown.problem or shown.change == "same":
                continue
            if shown.change == "replaces" and not replace:
                continue
            old = await editor.at(page.path) if shown.change == "replaces" else None
            await editor.write(old, page.path, page.title, page.text, kind="imported")
            counts[shown.change] += 1
    return Imported(
        created=counts["new"],
        replaced=counts["replaces"],
        leftOut=len(package.pages) - sum(counts.values()),
        changeId=editor.change,
    )


async def pack(work: TenantWork, space: UUID, base: UUID, archive: IO[bytes]) -> None:
    """Write the base as a zip of Markdown files whose links work in a plain folder."""
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as packed:
        async for row in work.connection.cursor(
            """SELECT path,title,text,updated_at FROM knowledge_pages
                WHERE space_id=$1 AND base_id=$2 ORDER BY path""",
            space,
            base,
            prefetch=_PACKED_AT_ONCE,
        ):
            info = zipfile.ZipInfo(f"{row['path']}.md", row["updated_at"].timetuple()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            text = markdown.file_of(row["title"], markdown.packed(row["text"], row["path"]))
            await asyncio.to_thread(packed.writestr, info, text)
