"""Which knowledge bases there are, and which of them a bot may read and write."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from drover.data import TenantWork
from drover.ids import uuid7


@dataclass(frozen=True, slots=True)
class Base:
    id: UUID
    # What a bot calls it: the name of a shared base, or of the bot whose own it is.
    name: str
    own: bool
    writable: bool


_OF_BOT = """
SELECT k.id,coalesce(k.name,o.name) AS name,k.bot_id IS NOT DISTINCT FROM $2::uuid AS own,s.can_write
  FROM knowledge_base_bots s
  JOIN knowledge_bases k ON k.space_id=s.space_id AND k.id=s.base_id
  LEFT JOIN bots o ON o.space_id=k.space_id AND o.id=k.bot_id
 WHERE s.space_id=$1 AND s.bot_id=$2
 ORDER BY own DESC,name,k.id"""


async def of_bot(work: TenantWork, space: UUID, bot: UUID) -> list[Base]:
    """The bases the bot may read, its own one first."""
    rows = await work.connection.fetch(_OF_BOT, space, bot)
    return [Base(row["id"], row["name"], row["own"], row["can_write"]) for row in rows]


async def own(work: TenantWork, space: UUID, bot: UUID) -> UUID:
    """The bot's own base, made when it is first needed."""
    db = work.connection
    found: UUID | None = await db.fetchval(
        """INSERT INTO knowledge_bases(space_id,id,bot_id) VALUES($1,$2,$3)
           ON CONFLICT (space_id,bot_id) WHERE bot_id IS NOT NULL DO NOTHING RETURNING id""",
        space,
        uuid7(),
        bot,
    )
    if found is None:
        kept: UUID = await db.fetchval(
            "SELECT id FROM knowledge_bases WHERE space_id=$1 AND bot_id=$2", space, bot
        )
        return kept
    await db.execute(
        "INSERT INTO knowledge_base_bots(space_id,base_id,bot_id,can_write) VALUES($1,$2,$3,true)",
        space,
        found,
        bot,
    )
    return found


async def share(
    work: TenantWork, space: UUID, base: UUID, bots: Sequence[tuple[UUID, bool]]
) -> None:
    """Let exactly these bots read the base, each with or without the right to write. The bot whose
    own base it is always may."""
    db = work.connection
    await db.execute(
        """DELETE FROM knowledge_base_bots s USING knowledge_bases k
            WHERE s.space_id=$1 AND s.base_id=$2 AND k.space_id=$1 AND k.id=$2
              AND s.bot_id<>ALL($3::uuid[]) AND k.bot_id IS DISTINCT FROM s.bot_id""",
        space,
        base,
        [bot for bot, _ in bots],
    )
    await db.execute(
        """INSERT INTO knowledge_base_bots(space_id,base_id,bot_id,can_write)
           SELECT $1,$2,asked.bot_id,asked.can_write
             FROM unnest($3::uuid[],$4::boolean[]) AS asked(bot_id,can_write)
             JOIN knowledge_bases k ON k.space_id=$1 AND k.id=$2
              AND k.bot_id IS DISTINCT FROM asked.bot_id
           ON CONFLICT (space_id,bot_id,base_id) DO UPDATE SET can_write=excluded.can_write""",
        space,
        base,
        [bot for bot, _ in bots],
        [can_write for _, can_write in bots],
    )
