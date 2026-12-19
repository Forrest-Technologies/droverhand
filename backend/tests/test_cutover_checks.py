"""Existing rows that fail a cutover rehearsal are counted, reported and left as they are."""

from __future__ import annotations

from typing import Any

import asyncpg
import pytest
from test_crew_postgres import _seed

from cutover.checks import RehearsalBlockedError, blocking_rows, require_none
from cutover.vault import Legacy, convert
from drover.vault import Vault


async def test_a_direct_grant_a_bot_issued_fails_the_rehearsal(
    database: asyncpg.Connection[Any],
) -> None:
    seed = await _seed(database)
    # What the seed holds is an admin's ordinary grant: nothing blocks.
    assert await blocking_rows(database) == []
    await require_none(database)
    # An admin's direct grant and a bot's narrowing grant are both as they should be.
    await database.execute(
        "UPDATE tool_grants SET is_direct=true,granted_by_user_id=$1 WHERE bot_id=$2",
        seed.owner,
        seed.caller,
    )
    await database.execute(
        """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,granted_by_bot_id)
           VALUES($1,$2,$3,'allow','current',$4)""",
        seed.space,
        seed.sibling,
        seed.tool,
        seed.caller,
    )
    assert await blocking_rows(database) == []
    # A direct grant a bot issued is the row the new server must not carry over.
    await database.execute("UPDATE tool_grants SET is_direct=true WHERE bot_id=$1", seed.sibling)
    found = await blocking_rows(database)
    assert len(found) == 1 and found[0].startswith("1 tool grants issued by a bot")
    with pytest.raises(RehearsalBlockedError, match="1 tool grants issued by a bot"):
        await require_none(database)
    # The rehearsal pass stops on it before it rewraps anything, and changes no row.
    await database.execute(
        "CREATE TEMP TABLE secrets(id uuid PRIMARY KEY,space_id uuid,"
        "audience_user_id uuid,kind text,ciphertext bytea)"
    )

    class Unused(Legacy):
        def __init__(self) -> None:
            pass

    with pytest.raises(RehearsalBlockedError):
        await convert(database, Unused(), Vault([b"k" * 32]), reverse=False, apply=True)
    assert (
        await database.fetchval(
            "SELECT count(*) FROM tool_grants WHERE is_direct AND granted_by_bot_id IS NOT NULL"
        )
        == 1
    )
    # Going back to the earlier server is not held up by it.
    assert await convert(database, Unused(), Vault([b"k" * 32]), reverse=True, apply=False) == 0
    # The message carries a count and names no space, bot or tool.
    text = found[0]
    assert not any(str(value) in text for value in (seed.space, seed.caller, seed.tool))
