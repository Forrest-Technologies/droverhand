"""Read knowledge bases for a person. Row-level security keeps to the space, and to the messages
and files the person may see."""

import json
from uuid import UUID

import asyncpg

from drover.data import TenantWork
from drover.http import Problem
from drover.knowledge import search
from drover.knowledge.contracts import (
    BaseBot,
    GraphLink,
    KnowledgeBase,
    KnowledgeBases,
    KnowledgeGraph,
    KnowledgePage,
    LinkedFrom,
    PageChange,
    PageChangeDetail,
    PageFound,
    PageHistory,
    PageLink,
    PageListed,
    PageSource,
    PageVersion,
    SearchMatch,
)
from drover.knowledge.pages import limits
from drover.policy import UNLIMITED, Policy
from drover.threads.search import unmark

_CHANGES = 50
_FOUND = 50

_BASES = """
SELECT k.*,
       (SELECT coalesce(json_agg(json_build_object('botId',s.bot_id,'canWrite',s.can_write)
               ORDER BY b.name,b.id),'[]')
          FROM knowledge_base_bots s JOIN bots b ON b.space_id=s.space_id AND b.id=s.bot_id
         WHERE s.space_id=k.space_id AND s.base_id=k.id AND b.status<>'removed')::text AS bots,
       held.pages,held.unchecked
  FROM knowledge_bases k
  CROSS JOIN LATERAL (
    SELECT count(*) AS pages,count(*) FILTER (WHERE p.tainted) AS unchecked
      FROM knowledge_pages p WHERE p.space_id=k.space_id AND p.base_id=k.id) held
 WHERE k.space_id=$1 AND ($2::uuid IS NULL OR k.id=$2)
 ORDER BY k.name NULLS LAST,k.created_at,k.id"""

_PAGE = """
SELECT p.id,p.base_id,p.path,p.title,p.text,p.tainted,p.created_at,p.updated_at,
       m.id AS message_id,m.thread_id,f.id AS file_id,f.name AS file_name
  FROM knowledge_pages p
  LEFT JOIN messages m ON m.id=p.source_message_id AND m.deleted_at IS NULL
  LEFT JOIN files f ON f.id=p.source_file_id
 WHERE p.space_id=$1 AND p.base_id=$2 AND p.id=$3"""

_LINKS = """
SELECT l.target,o.id,o.title
  FROM knowledge_links l
  LEFT JOIN knowledge_pages o ON o.space_id=l.space_id AND o.base_id=$2 AND o.path=l.target
 WHERE l.space_id=$1 AND l.page_id=$3 ORDER BY l.target"""

_LINKED_FROM = """
SELECT p.id,p.path,p.title
  FROM knowledge_links l JOIN knowledge_pages p ON p.space_id=l.space_id AND p.id=l.page_id
 WHERE l.space_id=$1 AND p.base_id=$2 AND l.target=$3 AND p.id<>$4 ORDER BY p.path"""

# The policy of threads leaves out a conversation this person may not see. Runs have no such policy.
_HISTORY = """
SELECT c.*,t.id AS thread_id
  FROM knowledge_changes c LEFT JOIN runs r ON r.id=c.run_id LEFT JOIN threads t ON t.id=r.thread_id
 WHERE c.space_id=$1 AND c.base_id=$2 AND ($3::uuid IS NULL OR c.page_id=$3)
   AND ($4::bigint IS NULL OR c.number<$4)
 ORDER BY c.number DESC LIMIT $5"""

_CHANGE = """
SELECT c.*,t.id AS thread_id,
       (SELECT later.replaced FROM knowledge_changes later
         WHERE later.space_id=c.space_id AND later.page_id=c.page_id AND later.number>c.number
         ORDER BY later.number LIMIT 1) AS after,
       EXISTS (SELECT 1 FROM knowledge_changes later
         WHERE later.space_id=c.space_id AND later.page_id=c.page_id
           AND later.number>c.number) AS changed_since
  FROM knowledge_changes c LEFT JOIN runs r ON r.id=c.run_id LEFT JOIN threads t ON t.id=r.thread_id
 WHERE c.space_id=$1 AND c.base_id=$2 AND c.id=$3"""


async def all_bases(work: TenantWork, space: UUID, policy: Policy) -> KnowledgeBases:
    rows = await work.connection.fetch(_BASES, space, None)
    most_characters, most_pages = limits(policy)
    return KnowledgeBases(
        bases=[_base(row) for row in rows],
        pages=sum(row["pages"] for row in rows),
        maxPages=None if most_pages == UNLIMITED else most_pages,
        maxPageCharacters=None if most_characters == UNLIMITED else most_characters,
    )


async def one_base(work: TenantWork, space: UUID, base: UUID) -> KnowledgeBase:
    row = await work.connection.fetchrow(_BASES, space, base)
    if row is None:
        raise Problem(404)
    return _base(row)


async def exists(work: TenantWork, space: UUID, base: UUID) -> None:
    if not await work.connection.fetchval(
        "SELECT true FROM knowledge_bases WHERE space_id=$1 AND id=$2", space, base
    ):
        raise Problem(404)


async def pages(work: TenantWork, space: UUID, base: UUID) -> list[PageListed]:
    await exists(work, space, base)
    rows = await work.connection.fetch(
        """SELECT id,path,title,tainted,updated_at FROM knowledge_pages
            WHERE space_id=$1 AND base_id=$2 ORDER BY path""",
        space,
        base,
    )
    return [
        PageListed(
            id=row["id"],
            path=row["path"],
            title=row["title"],
            tainted=row["tainted"],
            updatedAt=row["updated_at"],
        )
        for row in rows
    ]


async def page(work: TenantWork, space: UUID, base: UUID, page: UUID) -> KnowledgePage:
    db = work.connection
    row = await db.fetchrow(_PAGE, space, base, page)
    if row is None:
        raise Problem(404)
    links = await db.fetch(_LINKS, space, base, page)
    linked_from = await db.fetch(_LINKED_FROM, space, base, row["path"], page)
    return KnowledgePage(
        id=row["id"],
        baseId=row["base_id"],
        path=row["path"],
        title=row["title"],
        text=row["text"],
        tainted=row["tainted"],
        source=PageSource(
            threadId=row["thread_id"],
            messageId=row["message_id"],
            fileId=row["file_id"],
            fileName=row["file_name"],
        )
        if row["message_id"] or row["file_id"]
        else None,
        links=[PageLink(path=r["target"], id=r["id"], title=r["title"]) for r in links],
        linkedFrom=[LinkedFrom(id=r["id"], path=r["path"], title=r["title"]) for r in linked_from],
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
    )


async def history(
    work: TenantWork, space: UUID, base: UUID, page: UUID | None, before: int | None
) -> PageHistory:
    await exists(work, space, base)
    rows = await work.connection.fetch(_HISTORY, space, base, page, before, _CHANGES + 1)
    shown = rows[:_CHANGES]
    return PageHistory(
        changes=[_change(row) for row in shown],
        older=shown[-1]["number"] if len(rows) > _CHANGES else None,
    )


async def change(work: TenantWork, space: UUID, base: UUID, change: UUID) -> PageChangeDetail:
    db = work.connection
    row = await db.fetchrow(_CHANGE, space, base, change)
    if row is None:
        raise Problem(404)
    after = _version(row["after"])
    if not row["changed_since"]:
        now = await db.fetchrow(
            "SELECT path,title,text,tainted FROM knowledge_pages WHERE space_id=$1 AND id=$2",
            space,
            row["page_id"],
        )
        after = PageVersion(**dict(now)) if now else None
    return PageChangeDetail(change=_change(row), before=_version(row["replaced"]), after=after)


async def find(work: TenantWork, space: UUID, base: UUID, words: str) -> list[PageFound]:
    await exists(work, space, base)
    words = words.strip()
    if not words:
        return []
    if len(words) > search.MAX_QUERY:
        raise Problem(400, "Search for fewer words.")
    try:
        hits = await search.as_typed(work, space, base, words, _FOUND)
    except asyncpg.QueryCanceledError:
        raise Problem(503, "The search took too long. Try again with more words.") from None
    except (asyncpg.ProgramLimitExceededError, asyncpg.PostgresSyntaxError):
        # PostgreSQL repeats the query in what it says, so nothing of it goes on.
        raise Problem(400, "Search for fewer words.") from None
    found = []
    for hit in hits:
        snippet, matches = unmark(hit.excerpt)
        found.append(
            PageFound(
                id=hit.page,
                path=hit.path,
                title=hit.title,
                tainted=hit.tainted,
                snippet=snippet,
                matches=[SearchMatch(**match) for match in matches],
            )
        )
    return found


async def graph(work: TenantWork, space: UUID, base: UUID) -> KnowledgeGraph:
    listed = await pages(work, space, base)
    rows = await work.connection.fetch(
        """SELECT l.page_id,l.target,o.id AS found
             FROM knowledge_links l
             JOIN knowledge_pages p ON p.space_id=l.space_id AND p.id=l.page_id
             LEFT JOIN knowledge_pages o
               ON o.space_id=l.space_id AND o.base_id=p.base_id AND o.path=l.target
            WHERE l.space_id=$1 AND p.base_id=$2 ORDER BY p.path,l.target""",
        space,
        base,
    )
    return KnowledgeGraph(
        pages=listed,
        links=[GraphLink(from_=r["page_id"], to=r["found"], path=r["target"]) for r in rows],
    )


def _base(row: asyncpg.Record) -> KnowledgeBase:
    return KnowledgeBase(
        id=row["id"],
        name=row["name"],
        botId=row["bot_id"],
        bots=[BaseBot(**bot) for bot in json.loads(row["bots"])],
        pages=row["pages"],
        unchecked=row["unchecked"],
        updatedAt=row["updated_at"],
    )


def _change(row: asyncpg.Record) -> PageChange:
    return PageChange(
        id=row["id"],
        number=row["number"],
        pageId=row["page_id"],
        operationId=row["operation_id"],
        kind=row["kind"],
        path=row["path"],
        title=row["title"],
        userId=row["user_id"],
        botId=row["bot_id"],
        threadId=row["thread_id"],
        at=row["created_at"],
    )


def _version(stored: str | None) -> PageVersion | None:
    if stored is None:
        return None
    kept = json.loads(stored)
    return PageVersion(**{name: kept[name] for name in PageVersion.model_fields})
