"""Conversation files found by name in search, under the same audience as the files."""

from uuid import UUID

import asyncpg
import pytest
from search_world import World

from drover.data import DatabasePool
from drover.ids import uuid7


@pytest.fixture
async def world(database: asyncpg.Connection, app_pool: DatabasePool) -> World:
    return await World.create(database, app_pool)


async def _share(
    world: World,
    thread: UUID,
    message: UUID,
    name: str,
    *,
    bot: UUID | None = None,
    user: UUID | None = None,
    series: UUID | None = None,
    version: int = 1,
    audience: UUID | None = None,
) -> UUID:
    file = uuid7()
    home = await world.database.fetchrow(
        "SELECT space_id, audience_user_id FROM threads WHERE id=$1", thread
    )
    assert home is not None
    await world.database.execute(
        """INSERT INTO files(id,space_id,audience_user_id,storage_key,name,content_type,size,sha256,
           created_by_user_id,created_by_bot_id,thread_id,message_id,series_id,version,created_at)
           VALUES($1,$2,$3,$4,$5,'text/plain',12,$6,$7,$8,$9,$10,$11,$12,now())""",
        file,
        home["space_id"],
        audience or home["audience_user_id"],
        file.hex,
        name,
        "0" * 64,
        user,
        bot if user is None else None,
        thread,
        message,
        series or file,
        version,
    )
    return file


async def test_finds_conversation_files_by_name_and_treats_wildcards_as_text(world: World) -> None:
    thread = await world.add_thread()
    message = await world.say(thread, "Here")
    kept = await _share(world, thread, message, "Report 100%.txt", bot=world.bot)
    await _share(world, thread, message, "report 1000.txt", bot=world.bot)
    under = await _share(world, thread, message, "my_notes.md", bot=world.bot)
    page = await world.find("100%")
    assert [hit["fileId"] for hit in page["conversationFiles"]] == [kept]
    assert page["conversationFileTotal"] == 1
    assert [hit["fileId"] for hit in (await world.find("my_"))["conversationFiles"]] == [under]


async def test_lists_the_newest_version_of_a_series_once(world: World) -> None:
    thread = await world.add_thread()
    first_message = await world.say(thread, "First")
    second_message = await world.say(thread, "Second")
    first = await _share(world, thread, first_message, "plan.md", bot=world.bot)
    newest = await _share(
        world, thread, second_message, "plan.md", bot=world.bot, series=first, version=2
    )
    page = await world.find("plan.md")
    assert [hit["fileId"] for hit in page["conversationFiles"]] == [newest]
    assert page["conversationFiles"][0]["messageId"] == second_message
    assert page["conversationFileTotal"] == 1


async def test_hides_another_members_private_file_and_another_space(world: World) -> None:
    other = await world.add_person(world.space)
    hidden_thread = await world.add_thread(owner=other)
    hidden_message = await world.say(hidden_thread, "Secret")
    await _share(
        world, hidden_thread, hidden_message, "secret-plan.txt", bot=world.bot, audience=other
    )
    mine = await world.find("secret-plan")
    assert mine["conversationFiles"] == []
    space = await world.add_space(uuid7())
    stranger = await world.add_person(space)
    bot = await world.add_bot("Other", space=space)
    thread = await world.add_thread(space=space, bot=bot, owner=stranger)
    message = await world.say(thread, "Secret")
    await _share(world, thread, message, "secret-plan.txt", bot=bot, audience=stranger)
    assert (await world.find("secret-plan"))["conversationFiles"] == []
    there = await world.find("secret-plan", person=stranger, space=space)
    assert there["conversationFileTotal"] == 1


async def test_chat_filters_narrow_conversation_files(world: World) -> None:
    thread = await world.add_thread()
    message = await world.say(thread, "Here")
    kept = await _share(world, thread, message, "lantern.txt", bot=world.bot)
    page = await world.find("lantern", mineOnly=True)
    assert [hit["fileId"] for hit in page["conversationFiles"]] == [kept]
    other = await world.add_bot("Desk")
    assert (await world.find("lantern", botIds=[str(other)]))["conversationFiles"] == []
    from_person: dict[str, object] = {"from": "Person"}
    assert (await world.find("lantern", **from_person))["conversationFiles"] == []  # type: ignore[arg-type]  # Search reads this filter as from.
    sent = await _share(world, thread, message, "lantern-from-you.txt", user=world.person)
    found = await world.find("lantern-from-you", **from_person)  # type: ignore[arg-type]  # Search reads this filter as from.
    assert [hit["fileId"] for hit in found["conversationFiles"]] == [sent]


async def test_more_returns_later_conversation_files(world: World) -> None:
    thread = await world.add_thread()
    message = await world.say(thread, "Here")
    ids = [
        await _share(world, thread, message, f"plan-{place:02d}.txt", bot=world.bot)
        for place in range(12)
    ]
    first = await world.find("plan-")
    assert first["conversationFileTotal"] == 12
    assert len(first["conversationFiles"]) == 10
    later = await world.find("plan-", more="conversation-files", skip=10)
    assert later["hits"] == []
    assert [hit["fileId"] for hit in later["conversationFiles"]] == ids[10:]
