"""The one place that changes a knowledge base. Every change keeps what it replaced, and parses
the links out of the text it writes, so the history, the links and the pages always agree."""

import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Literal, Self
from uuid import UUID

import asyncpg

from drover.accounts.preferences import units
from drover.data import TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.knowledge import markdown
from drover.memory.service import flatten, quoted
from drover.policy import UNLIMITED, Policy

type Kind = Literal[
    "created", "changed", "relinked", "merged", "removed", "approved", "imported", "undone"
]

# The most characters of page titles one base gives a run, and the most pages it lists by title.
OUTLINE_CHARACTERS = 2000
_OUTLINE_PAGES = 150
_OUTLINE_FOLDERS = 40
_PAGE_LOCK = 0x4B4E4F57


@dataclass(frozen=True, slots=True)
class Author:
    """Who makes a change: a person, or a bot in a run. ``tainted`` says the run read text from
    outside."""

    user: UUID | None = None
    bot: UUID | None = None
    run: UUID | None = None
    tainted: bool = False


@dataclass(frozen=True, slots=True)
class Page:
    id: UUID
    path: str
    title: str
    text: str
    tainted: bool = False
    source_message: UUID | None = None
    source_file: UUID | None = None

    @classmethod
    def of(cls, row: asyncpg.Record) -> Self:
        return cls(
            row["id"],
            row["path"],
            row["title"],
            row["text"],
            row["tainted"],
            row["source_message_id"],
            row["source_file_id"],
        )

    def stored(self) -> str:
        return json.dumps(asdict(self), default=str)

    @classmethod
    def restored(cls, stored: str) -> Self:
        kept = json.loads(stored)
        for name in ("id", "source_message", "source_file"):
            kept[name] = UUID(kept[name]) if kept[name] else None
        return cls(**kept)


def limits(policy: Policy) -> tuple[int, int]:
    """The most characters of one page, and the most pages of a space."""
    return policy.limit("MaxKnowledgePageCharacters"), policy.limit("MaxKnowledgePagesPerSpace")


@asynccontextmanager
async def editing(
    work: TenantWork, space: UUID, base: UUID, author: Author, policy: Policy
) -> AsyncIterator["Editor"]:
    """One operation on the pages of a base. The base stays locked until the transaction ends, so
    its pages change one operation after the other."""
    if not await work.connection.fetchval(
        "SELECT true FROM knowledge_bases WHERE space_id=$1 AND id=$2 FOR NO KEY UPDATE",
        space,
        base,
    ):
        raise Problem(404)
    async with work.connection.transaction():
        editor = Editor(work, space, base, author, policy)
        yield editor
        await editor.write_outline()


class Editor:
    def __init__(
        self, work: TenantWork, space: UUID, base: UUID, author: Author, policy: Policy
    ) -> None:
        self._db = work.connection
        self.space = space
        self.base = base
        self._author = author
        self._most_characters, self._most_pages = limits(policy)
        self._operation = uuid7()
        # The change that undoes the whole operation.
        self.change: UUID | None = None

    async def at(self, path: str) -> Page | None:
        row = await self._db.fetchrow(
            "SELECT * FROM knowledge_pages WHERE space_id=$1 AND base_id=$2 AND path=$3",
            self.space,
            self.base,
            path,
        )
        return Page.of(row) if row else None

    async def page(self, page: UUID, expected: datetime | None = None) -> Page:
        """The page with this id, as the person who changes it last saw it."""
        row = await self._row(page)
        if row is None:
            raise Problem(404)
        if expected is not None and row["updated_at"] != expected:
            raise Problem(409, "This page has changed since you opened it.")
        return Page.of(row)

    async def write(
        self,
        old: Page | None,
        path: str,
        title: str,
        text: str,
        *,
        kind: Kind | None = None,
        source_message: UUID | None = None,
        source_file: UUID | None = None,
        instead_of: Sequence[Page] = (),
    ) -> Page:
        """Make a page, or give ``old`` a new path, title and text. A person's own words are
        trusted; a bot's are as trusted as its run and every page they come from.

        The pages of ``instead_of`` are merged into this one: they go, and links to them point
        here."""
        path, title = markdown.page_path(path), flatten(title)
        text = markdown.rooted(plain(text), path)
        self._check(path, title, text, old)
        for gone in (*([old] if old else []), *instead_of):
            text = markdown.moved(text, gone.path, path)
        marked = any(page.tainted for page in (old, *instead_of) if page)
        page = Page(
            old.id if old else uuid7(),
            path,
            title,
            text,
            self._author.tainted or (self._author.bot is not None and marked),
            source_message or (old.source_message if old else None),
            source_file or (old.source_file if old else None),
        )
        if page != old:
            await self._put(kind or ("changed" if old else "created"), page, old, page)
        for gone in instead_of:
            await self._put("merged", gone, gone, None)
            await self._point(gone.path, page.path)
        return page

    async def remove(self, page: Page) -> None:
        await self._put("removed", page, page, None)

    async def approve(self, page: Page) -> Page:
        """A person read the page and says it may be trusted."""
        if not page.tainted:
            return page
        approved = replace(page, tainted=False)
        await self._put("approved", page, page, approved)
        return approved

    async def undo(self, change: UUID) -> Page | None:
        """Put the page back exactly as it was before this change, and so the other pages the same
        operation changed, except those that something else changed since."""
        rows = await self._db.fetch(
            """SELECT c.id,c.page_id,c.replaced,EXISTS (
                      SELECT 1 FROM knowledge_changes later
                       WHERE later.space_id=c.space_id AND later.page_id=c.page_id
                         AND later.number>c.number
                         AND later.operation_id<>c.operation_id) AS changed_since
                 FROM knowledge_changes asked
                 JOIN knowledge_changes c ON c.space_id=asked.space_id
                  AND c.base_id=asked.base_id AND c.operation_id=asked.operation_id
                WHERE asked.space_id=$1 AND asked.base_id=$2 AND asked.id=$3
                ORDER BY c.number DESC""",
            self.space,
            self.base,
            change,
        )
        asked = next((row["page_id"] for row in rows if row["id"] == change), None)
        if asked is None:
            raise Problem(404)
        for row in rows:
            if row["page_id"] == asked or not row["changed_since"]:
                await self._restore(row["page_id"], row["replaced"])
        if self.change is None:
            raise Problem(409, "There is nothing to undo. The page is already as it was before.")
        return await self._find(asked)

    async def _restore(self, page: UUID, stored: str | None) -> None:
        now = await self._find(page)
        before = Page.restored(stored) if stored else None
        shown = before or now
        if shown is None or now == before:
            return
        if before:
            holder = await self.at(before.path)
            if holder and holder.id != page:
                raise Problem(
                    409, "Another page is at the old path now. Move that page first, then undo."
                )
            if now is None:
                await self._check_room()
        await self._put("undone", shown, now, before)

    async def write_outline(self) -> None:
        if self.change is not None:
            await self._db.execute(
                """UPDATE knowledge_bases SET outline=$3,updated_at=clock_timestamp()
                    WHERE space_id=$1 AND id=$2""",
                self.space,
                self.base,
                await self._outline(),
            )

    async def _find(self, page: UUID) -> Page | None:
        row = await self._row(page)
        return Page.of(row) if row else None

    async def _row(self, page: UUID) -> asyncpg.Record | None:
        return await self._db.fetchrow(
            "SELECT * FROM knowledge_pages WHERE space_id=$1 AND base_id=$2 AND id=$3",
            self.space,
            self.base,
            page,
        )

    def _check(self, path: str, title: str, text: str, old: Page | None) -> None:
        if not path:
            raise Problem(400, "Give the page a path, such as concepts/network.")
        if len(path) > markdown.MAX_PATH:
            raise Problem(400, f"Keep the path to {markdown.MAX_PATH} characters.")
        if not title:
            raise Problem(400, "Give the page a title.")
        if units(title) > markdown.MAX_TITLE:
            raise Problem(400, f"Keep the title to {markdown.MAX_TITLE} characters.")
        length = units(text)
        # A page that gets shorter is always taken: it is how one over a lowered limit gets under.
        if length > self._most_characters and (old is None or length > units(old.text)):
            raise Problem(
                400,
                f"A page may hold at most {self._most_characters:,} characters, and this one has "
                f"{length:,}. Split it into pages that link to each other.",
            )

    async def _check_room(self) -> None:
        if self._most_pages == UNLIMITED:
            return
        # Two bases of a space may gain a page at once, so the space's count has a lock of its own.
        await self._db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1::uuid::text,$2))",
            self.space,
            _PAGE_LOCK,
        )
        held = await self._db.fetchval(
            "SELECT count(*) FROM knowledge_pages WHERE space_id=$1", self.space
        )
        if held >= self._most_pages:
            raise Problem(
                409,
                f"This space has {held:,} knowledge pages, and it may have {self._most_pages:,}. "
                "Merge or remove a page first.",
            )

    async def _put(self, kind: Kind, page: Page, old: Page | None, new: Page | None) -> None:
        """``old`` becomes ``new``. ``page`` is whichever there is, for the history to name."""
        if new is None:
            await self._db.execute(
                "DELETE FROM knowledge_pages WHERE space_id=$1 AND id=$2", self.space, page.id
            )
        else:
            if old is None or old.path != new.path:
                await self._check_free(new)
            if old is None and kind != "undone":
                await self._check_room()
            await self._db.execute(
                _INSERT if old is None else _UPDATE,
                self.space,
                self.base,
                new.id,
                new.path,
                new.title,
                new.text,
                new.tainted,
                new.source_message,
                new.source_file,
            )
            await self._write_links(new)
        change = uuid7()
        self.change = self.change or change
        await self._db.execute(
            _RECORD,
            self.space,
            change,
            self.base,
            page.id,
            self._operation,
            kind,
            page.path,
            page.title,
            old.stored() if old else None,
            self._author.user,
            self._author.bot,
            self._author.run,
        )
        if old and new and old.path != new.path:
            await self._point(old.path, new.path)

    async def _check_free(self, page: Page) -> None:
        if await self.at(page.path):
            raise Problem(409, "There is already a page at this path.")

    async def _write_links(self, page: Page) -> None:
        await self._db.execute(
            """WITH gone AS (
                 DELETE FROM knowledge_links
                  WHERE space_id=$1 AND page_id=$2 AND target<>ALL($3::text[]))
               INSERT INTO knowledge_links(space_id,page_id,target)
               SELECT $1,$2,unnest($3::text[]) ON CONFLICT DO NOTHING""",
            self.space,
            page.id,
            [path for path in markdown.links(page.text) if 0 < len(path) <= markdown.MAX_PATH],
        )

    async def _point(self, old: str, new: str) -> None:
        """Give the pages that link to ``old`` a link to ``new`` in its place."""
        rows = await self._db.fetch(
            """SELECT p.* FROM knowledge_links l
                 JOIN knowledge_pages p ON p.space_id=l.space_id AND p.id=l.page_id
                WHERE l.space_id=$1 AND l.target=$3 AND p.base_id=$2 ORDER BY p.path""",
            self.space,
            self.base,
            old,
        )
        for row in rows:
            page = Page.of(row)
            changed = replace(page, text=markdown.moved(page.text, old, new))
            await self._put("relinked", changed, page, changed)

    async def _outline(self) -> str:
        """The pages of the base as a run is told of them: each path and title, or only the titles
        in their folders, or only the folders, whichever is the first that is short enough."""
        rows = await self._db.fetch(
            """SELECT path,title FROM knowledge_pages WHERE space_id=$1 AND base_id=$2
                ORDER BY path LIMIT $3""",
            self.space,
            self.base,
            _OUTLINE_PAGES + 1,
        )
        if len(rows) <= _OUTLINE_PAGES:
            lines = [f"- {row['path']} {quoted(row['title'])}" for row in rows]
            if _fits(lines):
                return "\n".join(lines)
            folders: dict[str, list[str]] = {}
            for row in rows:
                folders.setdefault(row["path"].rpartition("/")[0], []).append(quoted(row["title"]))
            lines = [f"- {folder or '.'}/: {', '.join(held)}" for folder, held in folders.items()]
            if _fits(lines):
                return "\n".join(lines)
        counts = await self._db.fetch(
            """SELECT CASE WHEN path LIKE '%/%' THEN regexp_replace(path,'/[^/]*$','') ELSE '.' END
                        AS folder,count(*) AS pages
                 FROM knowledge_pages WHERE space_id=$1 AND base_id=$2
                GROUP BY 1 ORDER BY 2 DESC,1 LIMIT $3""",
            self.space,
            self.base,
            _OUTLINE_FOLDERS,
        )
        lines = [f"- {row['folder']}/: {row['pages']} pages" for row in counts]
        while not _fits(lines):
            lines.pop()
        return "\n".join(lines)


def plain(text: str) -> str:
    """Text the database can hold, with one kind of line end and no blank lines around it."""
    kept = text.encode("utf-8", "replace").decode().replace("\0", "")
    return kept.replace("\r\n", "\n").rstrip().lstrip("\n")


def _fits(lines: Sequence[str]) -> bool:
    return sum(len(line) + 1 for line in lines) <= OUTLINE_CHARACTERS


_INSERT = """
INSERT INTO knowledge_pages(space_id,base_id,id,path,title,text,tainted,source_message_id,
       source_file_id)
VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)"""

_UPDATE = """
UPDATE knowledge_pages SET path=$4,title=$5,text=$6,tainted=$7,source_message_id=$8,
       source_file_id=$9,updated_at=clock_timestamp()
 WHERE space_id=$1 AND base_id=$2 AND id=$3"""

_RECORD = """
INSERT INTO knowledge_changes(space_id,id,base_id,number,page_id,operation_id,kind,path,title,
       replaced,user_id,bot_id,run_id)
SELECT $1,$2,$3,coalesce(max(number),0)+1,$4,$5,$6,$7,$8,$9::jsonb,$10,$11,$12
  FROM knowledge_changes WHERE space_id=$1 AND base_id=$3"""
