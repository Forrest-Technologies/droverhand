"""Existing rows a rehearsal clone must not hold. Any that are found fail the rehearsal report.

These are rows the earlier server could store and the new one would read differently. They
are reported, never changed here: what to do with each is the operator's decision.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

import asyncpg

from drover.config import Database

# A direct grant stops the walk up the bot tree, so only a space admin may issue one. A row
# that is direct and was issued by a bot keeps its tool whatever an admin later narrows or
# removes above it.
_DIRECT_FROM_A_BOT = (
    "tool grants issued by a bot are marked direct (tool_grants.is_direct with "
    "granted_by_bot_id set). Clear is_direct on them, or remove them, on the source"
)
_CHECKS = (
    (
        _DIRECT_FROM_A_BOT,
        "SELECT count(*) FROM tool_grants WHERE is_direct AND granted_by_bot_id IS NOT NULL",
    ),
)


class RehearsalBlockedError(ValueError):
    """The clone holds rows the cutover must not carry over. The message names only counts."""


async def blocking_rows(db: asyncpg.Connection[asyncpg.Record]) -> list[str]:
    """One sentence for each kind of row found. The caller's account must see every row."""
    found = []
    async with db.transaction():
        await db.execute("SET LOCAL row_security=off")
        for what, query in _CHECKS:
            count = await db.fetchval(query)
            if count:
                found.append(f"{count} {what}.")
    return found


async def require_none(db: asyncpg.Connection[asyncpg.Record]) -> None:
    found = await blocking_rows(db)
    if found:
        raise RehearsalBlockedError(" ".join(found))


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clone-name", required=True)
    args = parser.parse_args()
    config = Database.load("postgres")
    if config.name != args.clone_name or not config.name.startswith("drover_rehearsal_"):
        raise ValueError("Expected a named rehearsal clone")
    db = await asyncpg.connect(config.dsn())
    try:
        if await db.fetchval("SELECT current_database()") != args.clone_name:
            raise ValueError("Unexpected database")
        await require_none(db)
        print("No blocking rows")
    finally:
        await db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except RehearsalBlockedError as blocked:
        sys.exit(f"Rehearsal blocked: {blocked}")
    except (KeyError, RuntimeError, ValueError, OSError, asyncpg.PostgresError) as failure:
        sys.exit(f"Rehearsal check failed ({type(failure).__name__})")
