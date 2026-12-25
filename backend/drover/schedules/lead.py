"""Which one of a person's bots thinks ahead for them in a space.

The role is ``person_initiative.lead_bot_id``. Everything here runs in the person's own tenant scope,
on the caller's connection, with their row locked: the caller owns the transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

import asyncpg

type Connection = asyncpg.Connection[Any] | asyncpg.pool.PoolConnectionProxy[Any]

type Left = Literal["removed", "paused", "not_allowed"]


@dataclass(frozen=True, slots=True)
class Handover:
    """The role went from one bot to another without the person asking for it."""

    before: str
    left: Left


async def why_not(db: Connection, bot: UUID) -> tuple[str, Left] | None:
    """The bot's name and why it cannot lead now, or None when it can."""
    row = await db.fetchrow("SELECT name,status,initiative_allowed FROM bots WHERE id=$1", bot)
    if row is None or row["status"] == "removed":
        return (row["name"] if row else "", "removed")
    if row["status"] != "active":
        return row["name"], "paused"
    return None if row["initiative_allowed"] else (row["name"], "not_allowed")


async def is_private(db: Connection, user: UUID, bot: UUID) -> bool:
    """Whether the person keeps this bot's conversations from their other bots."""
    return bool(
        await db.fetchval(
            "SELECT $2=ANY(private_bot_ids) FROM person_initiative WHERE audience_user_id=$1",
            user,
            bot,
        )
    )


async def give(db: Connection, user: UUID, bot: UUID) -> None:
    """Makes ``bot`` the lead. What the last lead still held to say is said by the new one."""
    await db.execute(
        "UPDATE person_initiative SET lead_bot_id=$2 WHERE audience_user_id=$1", user, bot
    )
    await db.execute(
        "UPDATE initiative_outreach SET bot_id=$2 WHERE audience_user_id=$1 AND state='held'",
        user,
        bot,
    )


async def hand_over(db: Connection, user: UUID, bot: UUID) -> tuple[UUID | None, Handover | None]:
    """The bot that leads now. When ``bot`` no longer can, the role moves to the allowed bot this
    person wrote to most recently, leaving out those whose conversations they keep private. A paused lead with nobody to take over keeps the role for when
    it is back; a removed one leaves the role free, and the next bot the person writes to takes it."""
    reason = await why_not(db, bot)
    if reason is None:
        return bot, None
    following: UUID | None = await db.fetchval(
        """SELECT t.bot_id FROM threads t JOIN bots b ON b.id=t.bot_id
           WHERE t.owner_user_id=$1 AND t.audience_user_id=$1 AND t.origin='chat'
             AND b.status='active' AND b.initiative_allowed
             AND NOT EXISTS(SELECT FROM person_initiative i
               WHERE i.audience_user_id=$1 AND b.id=ANY(i.private_bot_ids))
             AND EXISTS(SELECT FROM messages m
               WHERE m.space_id=t.space_id AND m.thread_id=t.id AND m.role='user')
           ORDER BY t.last_activity_at DESC,t.id LIMIT 1""",
        user,
    )
    if following is not None:
        await give(db, user, following)
        return following, Handover(*reason)
    if reason[1] == "removed":
        await db.execute(
            "UPDATE person_initiative SET lead_bot_id=NULL WHERE audience_user_id=$1", user
        )
        return None, None
    return bot, None
