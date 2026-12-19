"""What a run is told before the conversation, through the real runtime.

Ported from VoiceCallWorkTests.cs (the run's instructions carry the bot's own instructions and,
when the bot may show a card, ConversationCards.RunGuidance; RunExecutor.cs:1468-1472).
"""

from typing import Any

import asyncpg
from test_run_shaping_postgres import _world

from drover.data import DatabasePool
from drover.voice.call_work import CARD_RUN_GUIDANCE


def _system(body: dict[str, Any]) -> list[str]:
    return [m["content"] for m in body["messages"] if m["role"] == "system"]


async def test_a_run_that_may_show_a_card_is_told_how_after_the_bot_instructions(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        # A new bot holds the conversation.show grant.
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "Pick one")

        assert (await world.status(run))["status"] == "completed"
        body = world.called[0]
        assert "conversation_show" in [t["function"]["name"] for t in body.get("tools") or []]
        system = _system(body)
        assert any("Be clear." in text for text in system), "the bot's own instructions"
        assert CARD_RUN_GUIDANCE in system
        # The guidance follows the leading system messages and precedes the conversation.
        roles = [m["role"] for m in body["messages"]]
        guidance = next(
            i for i, m in enumerate(body["messages"]) if m["content"] == CARD_RUN_GUIDANCE
        )
        assert all(role == "system" for role in roles[: guidance + 1])


async def test_a_run_without_the_card_tool_gets_no_card_guidance(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        await database.execute(
            """DELETE FROM tool_grants g USING tools t
               WHERE g.tool_id=t.id AND g.bot_id=$1::uuid AND t.name='conversation.show'""",
            world.bot,
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{world.bot}/main-thread")).json()[
            "id"
        ]
        run = await world.run(thread, "Hello")

        assert (await world.status(run))["status"] == "completed"
        system = _system(world.called[0])
        assert any("Be clear." in text for text in system), "the bot's own instructions"
        assert CARD_RUN_GUIDANCE not in system
