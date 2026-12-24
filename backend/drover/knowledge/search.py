"""Find pages of the bases a caller may read: by their words, and by meaning in a space that has
an index for it (drover/meaning)."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

import asyncpg

from drover.data import TenantWork
from drover.threads.search import text_query

MAX_QUERY = 1000
_EVERYONE = UUID(int=0)
_EXCERPT = 400
_MOST_RELATED = 5
# What one list adds to a page's place when two lists are joined (reciprocal rank fusion).
_RANK_BASE = 60

# A bot asks in a few words of its own: any of them may match, and a page with more of them comes
# first. A person's words must all match, as in the search over messages.
_ANY_WORD = """nullif(replace((plainto_tsquery('english',$3)||plainto_tsquery('simple',$3))::text,
                ' & ',' | '),'')::tsquery"""


def _words(query: str) -> str:
    """The rows of the named bases are read one by one: row-level security keeps PostgreSQL from
    using a full-text index here, and a space's pages are few beside its messages."""
    return rf"""
WITH asked AS (SELECT {query} AS query),
found AS MATERIALIZED (
  SELECT p.id,ts_rank(p.document,a.query) AS rank
    FROM asked a JOIN knowledge_pages p ON p.document @@ a.query
   WHERE p.space_id=$1 AND p.base_id=ANY($2::uuid[])
   ORDER BY rank DESC,p.updated_at DESC,p.id LIMIT $4)
SELECT p.id,p.base_id,p.path,p.title,p.tainted,
       ts_headline('english',translate(p.text,E'\u0001\u0002',''),a.query,
         'StartSel='||E'\u0001'||', StopSel='||E'\u0002'||', MaxFragments=1, MaxWords=40, MinWords=20')
         AS excerpt
  FROM found f JOIN knowledge_pages p ON p.space_id=$1 AND p.id=f.id CROSS JOIN asked a
 ORDER BY f.rank DESC,p.updated_at DESC,p.id"""  # noqa: S608 - only this module's own text goes in.


_PARSED = """
SELECT websearch_to_tsquery('english',$1)::text AS english,
       websearch_to_tsquery('simple',$1)::text AS simple,
       numnode(plainto_tsquery('english',$2))=0 AS last_is_common"""

_MEANING = """
WITH nearest AS MATERIALIZED (
  SELECT v.page_id,v.text_start,v.text_length,
         v.embedding::public.vector OPERATOR(public.<=>) $5::real[]::public.vector AS distance
    FROM memory_vectors v JOIN knowledge_pages p ON p.space_id=v.space_id AND p.id=v.page_id
   WHERE v.space_id=$1 AND v.audience_user_id=$3 AND p.base_id=ANY($2::uuid[])
     AND v.model=$4 AND v.dimensions=cardinality($5::real[])
   ORDER BY distance LIMIT $6)
SELECT p.id,p.base_id,p.path,p.title,p.tainted,
       substr(p.title||E'\\n\\n'||p.text,n.text_start+1,n.text_length) AS excerpt
  FROM nearest n JOIN knowledge_pages p ON p.space_id=$1 AND p.id=n.page_id
 ORDER BY n.distance"""

# Pages that name the title, or whose own title is named in the text.
_RELATED = """
WITH asked AS MATERIALIZED (
  SELECT phraseto_tsquery('english',$4) AS title,message_search_document($5) AS document)
SELECT p.path,p.title
  FROM asked a JOIN knowledge_pages p
    ON p.document @@ a.title OR a.document @@ phraseto_tsquery('english',p.title)
 WHERE p.space_id=$1 AND p.base_id=$2 AND p.path<>ALL($3::text[])
 ORDER BY ts_rank(p.document,a.title)+ts_rank(a.document,phraseto_tsquery('english',p.title)) DESC,
       p.path
 LIMIT $6"""


@dataclass(frozen=True, slots=True)
class Hit:
    page: UUID
    base: UUID
    path: str
    title: str
    tainted: bool
    excerpt: str

    @classmethod
    def of(cls, row: asyncpg.Record) -> "Hit":
        return cls(
            row["id"],
            row["base_id"],
            row["path"],
            row["title"],
            row["tainted"],
            row["excerpt"].strip(),
        )


async def by_words(
    work: TenantWork, space: UUID, bases: Sequence[UUID], query: str, most: int
) -> list[Hit]:
    """The pages for a bot's question."""
    await work.connection.execute("SET LOCAL statement_timeout='5s'")
    rows = await work.connection.fetch(_words(_ANY_WORD), space, list(bases), query, most)
    return [Hit.of(row) for row in rows]


async def as_typed(work: TenantWork, space: UUID, base: UUID, words: str, most: int) -> list[Hit]:
    """The pages for what a person typed, whose last word may not be whole yet. The matching words
    of each excerpt are between U+0001 and U+0002."""
    last = re.search(r"\w+\Z", words)
    await work.connection.execute("SET LOCAL statement_timeout='5s'")
    parsed = await work.connection.fetchrow(_PARSED, words, last[0] if last else "")
    if parsed is None or not parsed["simple"]:
        return []
    query = text_query(words, parsed["english"], parsed["simple"], parsed["last_is_common"])
    rows = await work.connection.fetch(_words("$3::tsquery"), space, [base], query, most)
    return [Hit.of(row) for row in rows]


async def by_meaning(
    work: TenantWork,
    space: UUID,
    bases: Sequence[UUID],
    model: str,
    vector: Sequence[float],
    most: int,
) -> list[Hit]:
    """The pages with the nearest passage, or none when looking takes too long."""
    try:
        async with work.connection.transaction():
            await work.connection.execute("SET LOCAL statement_timeout='5s'")
            rows = await work.connection.fetch(
                _MEANING, space, list(bases), _EVERYONE, model, vector, most * 4
            )
    except asyncpg.QueryCanceledError:
        return []
    found: dict[UUID, Hit] = {}
    for row in rows:
        found.setdefault(row["id"], Hit.of(row))
    return list(found.values())[:most]


def together(words: Sequence[Hit], meaning: Sequence[Hit], most: int) -> list[Hit]:
    """One list out of two: a page that both found comes before a page only one of them found."""
    scores: dict[UUID, float] = {}
    hits: dict[UUID, Hit] = {}
    for found in (words, meaning):
        for place, hit in enumerate(found):
            hits[hit.page] = hit
            scores[hit.page] = scores.get(hit.page, 0) + 1 / (_RANK_BASE + place)
    return [hits[page] for page in sorted(scores, key=lambda page: -scores[page])[:most]]


def plain(excerpt: str) -> str:
    return re.sub("[\x01\x02]", "", excerpt)[:_EXCERPT]


async def related(
    work: TenantWork, space: UUID, base: UUID, but: Sequence[str], title: str, text: str
) -> list[tuple[str, str]]:
    """The path and title of pages about the same thing, without the ones at the paths ``but``."""
    rows = await work.connection.fetch(_RELATED, space, base, list(but), title, text, _MOST_RELATED)
    return [(row["path"], row["title"]) for row in rows]
