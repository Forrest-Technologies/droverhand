"""Make the vectors of new and changed messages, notes and knowledge pages, in the background.

Triggers write a waiting row beside each of them in a space that has an index
(20261223150000_MemoryVectors.sql, 20261223190000_Knowledge.sql). A pass reads the waiting text in one short scope, closes it,
asks the space's model for the vectors, and stores them in another.
"""

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from operator import itemgetter
from uuid import UUID, uuid4

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.meaning.index import EXTENSION
from drover.meaning.limits import indexed_messages
from drover.meaning.passages import MAX_CHARACTERS, passages
from drover.models.embeddings import EmbeddingBatch, EmbeddingService
from drover.policy import UNLIMITED, Policy
from drover.providers import ProviderError
from drover.providers.failures import ProviderFailure
from drover.threads.search_backfill import NEWEST

_LOG = logging.getLogger(__name__)
_EVERYONE = UUID(int=0)
_SPACES = 10
# How long one space may keep a pass busy before the others get their turn.
_SECONDS = 120.0
_FILL = 1000
_SHOWN = "m.position IS NOT NULL AND m.shelved_at IS NULL"
_PROBE = "Is this model able to make embeddings?"


@dataclass(frozen=True, slots=True)
class _Index:
    space: UUID
    connection: UUID
    model: str
    filled: bool
    keep: int
    """The most messages the space keeps indexed."""


@dataclass(frozen=True, slots=True)
class _Waiting:
    id: UUID
    audience: UUID
    bot: UUID | None
    text: str
    cuts: tuple[tuple[int, int], ...]

    @property
    def texts(self) -> list[str]:
        return [self.text[start : start + length] for start, length in self.cuts]


class MeaningIndexer:
    def __init__(
        self,
        pool: DatabasePool,
        policy: Policy,
        embeddings: EmbeddingService,
        *,
        batch: int | None = None,
    ) -> None:
        self.pool = pool
        self.policy = policy
        self.embeddings = embeddings
        self.batch = batch or embeddings.options.batch_size

    async def sweep(self) -> None:
        """Bring every due space up to date. One statement when there is nothing to do."""
        async with self.pool.acquire() as connection:
            due = await connection.fetch(
                f"""SELECT space_id,user_id FROM sys.claim_memory_indexing(
                      CASE WHEN {EXTENSION} THEN $1::integer ELSE 0 END)""",  # noqa: S608 - fixed text.
                _SPACES,
            )
        for space, rows in groupby(due, itemgetter("space_id")):
            try:
                await self.index(space, [row["user_id"] for row in rows])
            except Exception as error:  # noqa: BLE001 - one space must not hold up the others.
                _LOG.warning(
                    "Indexing space %s for search by meaning stopped (%s); it goes on later",
                    space,
                    type(error).__name__,
                )

    async def index(self, space: UUID, users: Sequence[UUID]) -> None:
        index = await self._read(space, users[0])
        if index is None:
            return
        if not index.filled:
            await self._fill(index, users)
        until = time.monotonic() + _SECONDS
        try:
            for user in users:
                while time.monotonic() < until and (waiting := await self._waiting(index, user)):
                    await self._embed(index, user, waiting)
        except ProviderError as failure:
            await self._settle(index, users[0], failure)
            return
        await self._settle(index, users[0], None)

    def _scope(self, space: UUID, user: UUID) -> TenantScope:
        return TenantScope(self.pool.raw_pool, TenantContext(space, user))

    async def _read(self, space: UUID, user: UUID) -> _Index | None:
        async with self._scope(space, user).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT i.model_connection_id,i.model,i.filled_at IS NOT NULL AS filled,s.settings
                     FROM memory_indexes i JOIN spaces s ON s.id=i.space_id WHERE i.space_id=$1""",
                space,
            )
            if row is None:
                return None
            keep = indexed_messages(self.policy, row["settings"])
            if row["filled"]:
                await self._trim(work, keep)
                await work.commit()
        return _Index(space, row["model_connection_id"], row["model"], row["filled"], keep)

    async def _fill(self, index: _Index, users: Sequence[UUID]) -> None:
        """Queue what was written before the space had this index, newest first."""
        for number, user in enumerate(users):
            # What everyone sees is read once, with the first member.
            audiences = [user] if number else [_EVERYONE, user]
            for which in (_SHOWN, f"NOT ({_SHOWN})"):
                before: tuple[datetime, UUID] | None = NEWEST
                read = 0
                while before and read < index.keep:
                    async with self._scope(index.space, user).begin() as work:
                        if not await _current(work, index):
                            return
                        last = await work.connection.fetchrow(
                            _queue(which), index.space, audiences, *before, _FILL
                        )
                        await work.commit()
                    read += _FILL
                    before = (last["created_at"], last["id"]) if last else None
            async with self._scope(index.space, user).begin() as work:
                if not await _current(work, index):
                    return
                await work.connection.execute(
                    """INSERT INTO memory_vectors
                         (space_id,id,audience_user_id,bot_id,memory_id,said_at)
                       SELECT n.space_id,gen_random_uuid(),n.audience_user_id,n.bot_id,n.id,
                              n.updated_at
                         FROM memories n WHERE n.space_id=$1 AND n.audience_user_id=ANY($2)
                       ON CONFLICT DO NOTHING""",
                    index.space,
                    audiences,
                )
                await work.commit()
        async with self._scope(index.space, users[0]).begin() as work:
            if not await _current(work, index):
                return
            await work.connection.execute(
                """INSERT INTO memory_vectors(space_id,id,audience_user_id,bot_id,page_id,said_at)
                   SELECT p.space_id,gen_random_uuid(),$2,k.bot_id,p.id,p.updated_at
                     FROM knowledge_pages p
                     JOIN knowledge_bases k ON k.space_id=p.space_id AND k.id=p.base_id
                    WHERE p.space_id=$1
                   ON CONFLICT DO NOTHING""",
                index.space,
                _EVERYONE,
            )
            await self._trim(work, index.keep)
            await work.connection.execute(
                "UPDATE memory_indexes SET filled_at=now() WHERE space_id=$1", index.space
            )
            await work.commit()

    @staticmethod
    async def _trim(work: TenantWork, keep: int) -> None:
        if keep < UNLIMITED:
            await work.connection.execute("SELECT sys.trim_memory_vectors($1)", keep)

    async def _waiting(self, index: _Index, user: UUID) -> list[_Waiting]:
        """The newest waiting text of one bot and one audience, as much as one request holds."""
        while rows := await self._read_text(index, user):
            taken: list[_Waiting] = []
            room = self.batch
            for row in rows:
                if not row.cuts or (taken and len(row.cuts) > room):
                    continue
                taken.append(row)
                room -= len(row.cuts)
            if taken:
                return taken
        return []

    async def _read_text(self, index: _Index, user: UUID) -> list[_Waiting]:
        async with self._scope(index.space, user).begin() as work:
            rows = await work.connection.fetch(
                """WITH first AS (
                     SELECT audience_user_id,bot_id FROM memory_vectors
                      WHERE space_id=$1 AND audience_user_id=ANY($2) AND model IS NULL
                      ORDER BY said_at DESC,id LIMIT 1)
                   SELECT v.id,v.audience_user_id,v.bot_id,left(CASE
                            WHEN v.message_id IS NOT NULL THEN message_search_text(m.parts)
                            WHEN v.memory_id IS NOT NULL THEN n.text
                            ELSE p.title||E'\\n\\n'||p.text END,$3) AS text
                     FROM first f
                     JOIN memory_vectors v ON v.space_id=$1 AND v.model IS NULL
                       AND v.audience_user_id=f.audience_user_id
                       AND v.bot_id IS NOT DISTINCT FROM f.bot_id
                     LEFT JOIN messages m ON m.id=v.message_id AND m.deleted_at IS NULL
                       AND NOT m.withheld
                     LEFT JOIN memories n ON n.id=v.memory_id
                     LEFT JOIN knowledge_pages p ON p.space_id=v.space_id AND p.id=v.page_id
                    ORDER BY v.said_at DESC,v.id LIMIT $4""",
                index.space,
                [_EVERYONE, user],
                MAX_CHARACTERS,
                self.batch,
            )
            found = [_read_waiting(row) for row in rows]
            blank = [row.id for row in found if not row.cuts]
            if blank:
                await _set_aside(work, index, blank)
                await work.commit()
        return found

    async def _embed(self, index: _Index, user: UUID, waiting: Sequence[_Waiting]) -> None:
        try:
            batch = await self._vectors(index, user, waiting)
        except ProviderFailure as failure:
            if failure.kind != "rejected":
                raise
            # Either the model makes no vectors at all, or it takes one of these texts badly.
            batch = await self.embeddings.embed(
                index.space, user, index.connection, index.model, [_PROBE]
            )
            async with self._scope(index.space, user).begin() as work:
                await _record(work, index, user, waiting[0], batch)
                await work.commit()
        else:
            await self._store(index, user, waiting, batch)
            return
        for row in waiting:
            try:
                batch = await self._vectors(index, user, [row])
            except ProviderFailure as failure:
                if failure.kind != "rejected":
                    raise
                async with self._scope(index.space, user).begin() as work:
                    await _set_aside(work, index, [row.id])
                    await work.commit()
            else:
                await self._store(index, user, [row], batch)

    async def _vectors(
        self, index: _Index, user: UUID, waiting: Sequence[_Waiting]
    ) -> EmbeddingBatch:
        texts = [text for row in waiting for text in row.texts]
        return await self.embeddings.embed(index.space, user, index.connection, index.model, texts)

    async def _store(
        self, index: _Index, user: UUID, waiting: Sequence[_Waiting], batch: EmbeddingBatch
    ) -> None:
        async with self._scope(index.space, user).begin() as work:
            db = work.connection
            await _record(work, index, user, waiting[0], batch)
            if await _current(work, index):
                # A text that changed while the model read it has a new row, and is read again.
                still = {
                    row["id"]
                    for row in await db.fetch(
                        """SELECT id FROM memory_vectors
                            WHERE space_id=$1 AND id=ANY($2::uuid[]) AND model IS NULL
                            ORDER BY id FOR UPDATE""",
                        index.space,
                        [row.id for row in waiting],
                    )
                }
                cuts = [
                    (row.id, number, *cut) for row in waiting for number, cut in enumerate(row.cuts)
                ]
                made = [
                    (index.space, row, passage, start, length, index.model, len(vector), vector)
                    for (row, passage, start, length), vector in zip(
                        cuts, batch.vectors, strict=True
                    )
                    if row in still
                ]
                await db.executemany(_FIRST_PASSAGE, [row for row in made if row[2] == 0])
                await db.executemany(_NEXT_PASSAGE, [row for row in made if row[2] > 0])
                await db.execute(
                    """UPDATE memory_indexes SET due_at=now()+interval '10 minutes'
                        WHERE space_id=$1""",
                    index.space,
                )
            await work.commit()

    async def _settle(self, index: _Index, user: UUID, failure: ProviderError | None) -> None:
        problem = getattr(failure, "kind", "rejected") if failure else None
        async with self._scope(index.space, user).begin() as work:
            await work.connection.execute(
                """UPDATE memory_indexes SET problem=$4::text,
                     failures=CASE WHEN $4::text IS NULL THEN 0 ELSE failures+1 END,
                     due_at=now()+CASE WHEN $4::text IS NULL THEN interval '0'
                       ELSE least(interval '1 hour',interval '1 minute'*2^least(failures,10)) END
                    WHERE space_id=$1 AND model_connection_id=$2 AND model=$3""",
                index.space,
                index.connection,
                index.model,
                problem,
            )
            await work.commit()


_FIRST_PASSAGE = """
UPDATE memory_vectors SET passage=$3,text_start=$4,text_length=$5,model=$6,dimensions=$7,embedding=$8
 WHERE space_id=$1 AND id=$2"""

_NEXT_PASSAGE = """
INSERT INTO memory_vectors(space_id,id,audience_user_id,bot_id,message_id,memory_id,page_id,said_at,
       passage,text_start,text_length,model,dimensions,embedding)
SELECT space_id,gen_random_uuid(),audience_user_id,bot_id,message_id,memory_id,page_id,said_at,
       $3,$4,$5,$6,$7,$8::real[]
  FROM memory_vectors WHERE space_id=$1 AND id=$2"""


def _queue(which: str) -> str:
    return f"""
WITH page AS MATERIALIZED (
  SELECT m.space_id,m.id,m.created_at,m.audience_user_id,m.thread_id,m.parts
    FROM messages m
   WHERE m.space_id=$1 AND m.audience_user_id=ANY($2) AND m.role IN ('user','assistant')
     AND {which} AND m.deleted_at IS NULL AND NOT m.withheld
     AND (m.created_at,m.id)<($3,$4)
   ORDER BY m.created_at DESC,m.id DESC LIMIT $5),
queued AS (
  INSERT INTO memory_vectors(space_id,id,audience_user_id,bot_id,message_id,said_at)
  SELECT p.space_id,gen_random_uuid(),p.audience_user_id,t.bot_id,p.id,p.created_at
    FROM page p JOIN threads t ON t.id=p.thread_id AND t.origin IN ('chat','schedule')
   WHERE message_search_text(p.parts) IS NOT NULL
  ON CONFLICT DO NOTHING)
SELECT created_at,id FROM page ORDER BY created_at,id LIMIT 1"""  # noqa: S608 - fixed text.


def _read_waiting(row: asyncpg.Record) -> _Waiting:
    text = row["text"] or ""
    return _Waiting(row["id"], row["audience_user_id"], row["bot_id"], text, tuple(passages(text)))


async def _current(work: TenantWork, index: _Index) -> bool:
    """Whether the space still indexes with this model. It does until the scope closes."""
    return bool(
        await work.connection.fetchval(
            """SELECT true FROM memory_indexes
                WHERE space_id=$1 AND model_connection_id=$2 AND model=$3 FOR KEY SHARE""",
            index.space,
            index.connection,
            index.model,
        )
    )


async def _set_aside(work: TenantWork, index: _Index, ids: Sequence[UUID]) -> None:
    """Text with nothing to embed, or that the model refused, waits no more and is never found."""
    await work.connection.execute(
        """UPDATE memory_vectors SET model=$3
            WHERE space_id=$1 AND id=ANY($2::uuid[]) AND model IS NULL""",
        index.space,
        list(ids),
        index.model,
    )


async def _record(
    work: TenantWork, index: _Index, user: UUID, about: _Waiting, batch: EmbeddingBatch
) -> None:
    """Spend outside a run: no run, the bot whose text it was, and the person if it is private. A
    note for every bot, and a page of a base no bot owns, counts to the space's first bot."""
    await work.connection.execute(
        """INSERT INTO usage_records(id,space_id,bot_id,model_connection_id,model,input_tokens,
               output_tokens,cached_tokens,cost,currency,principal_user_id)
           SELECT $1,$2,b.id,(SELECT id FROM model_connections WHERE id=$4),$5,$6,0,0,$7,$8,$9
             FROM bots b WHERE b.space_id=$2 AND (($3::uuid IS NULL AND NOT b.is_chat_host) OR b.id=$3)
            ORDER BY b.status<>'active',b.depth,b.id LIMIT 1""",
        uuid4(),
        index.space,
        about.bot,
        index.connection,
        index.model,
        batch.input_tokens or 0,
        batch.cost,
        batch.currency,
        None if about.audience == _EVERYONE else user,
    )
