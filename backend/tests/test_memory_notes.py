"""The notes a bot keeps: what it is told of them, and the tools it keeps them with."""

import json
import secrets
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
from aiohttp import web
from aiohttp.test_utils import TestServer
from test_image_tool import _seed
from test_run_shaping_postgres import _chunks, _events, _World, _world

from drover.agents import ToolCallRequest
from drover.data import DatabasePool
from drover.memory.given import Note
from drover.memory.honcho import Honcho
from drover.policy import DEFAULT
from drover.providers.transport import SecureTransport
from drover.worker.execute import Runner
from drover.worker.feed import MemoryFeed
from drover.worker.ledger import Claim
from drover.worker.notes import handles, notes
from drover.worker.recall import Recalled, notes_text, recall
from drover.worker.runtime import Runtime


def _settings(**more: Any) -> str:
    return json.dumps({"enabled": True, **more})


async def _on(database: asyncpg.Connection, bot: UUID, **more: Any) -> None:
    await database.execute(
        "UPDATE bots SET memory_settings=$2::jsonb WHERE id=$1", bot, _settings(**more)
    )


async def _call(
    pool: DatabasePool, c: Claim, source: UUID, name: str, *hidden: str, **arguments: Any
) -> dict[str, Any]:
    request = ToolCallRequest(str(c.run), "call", str(uuid4()), name, arguments, True)
    async with c.begin(pool) as work:
        outcome = await notes(work, c, DEFAULT, request, source, hidden)
        await work.commit()
    assert isinstance(outcome.result, dict)
    assert outcome.is_error == ("error" in outcome.result)
    return outcome.result


def test_a_note_is_named_by_the_end_of_its_id_unless_two_share_it() -> None:
    one = UUID("01900000-0000-7000-8000-0000aaaaaaaa")
    two = UUID("01900000-0000-7000-8000-1111aaaaaaaa")
    three = UUID("01900000-0000-7000-8000-0000bbbbbbbb")
    assert handles([one, three]) == {one: "aaaaaaaa", three: "bbbbbbbb"}
    assert handles([one, two, three]) == {one: str(one), two: str(two), three: "bbbbbbbb"}


def test_a_run_is_given_the_newest_notes_that_fit_in_the_order_they_were_kept() -> None:
    ids = [UUID(int=n) for n in range(1, 4)]
    kept = (
        Note(ids[0], "Likes tea.", 3.0),
        Note(ids[1], "Lives in Lyon.", 1.0),
        Note(ids[2], 'Says "hi"', 2.0),
    )
    whole = notes_text(kept, 1000, True)
    assert whole is not None
    assert whole.startswith("[Notes you kept about this person]\n")
    assert whole.endswith(
        '- [00000001] "Likes tea."\n- [00000002] "Lives in Lyon."\n- [00000003] "Says \\"hi\\""'
    )
    part = notes_text(kept, 20, True)
    assert part is not None
    assert "Likes tea." in part and "Says" in part and "Lyon" not in part
    assert part.endswith(
        "1 note is not shown, because the notes are longer than a run is given. "
        "memory_list shows every note."
    )
    assert "memory_list" not in (notes_text(kept, 20, False) or "")
    assert notes_text((), 1000, True) is None


async def test_a_bot_keeps_changes_and_forgets_notes_by_their_short_ids(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, source, _ = await _seed(database)
    await _on(database, c.bot)
    saved = await _call(app_pool, c, source, "memory_save", text="Likes tea.")
    assert set(saved) == {"note_id", "characters_used", "characters_allowed"}
    assert len(saved["note_id"]) == 8 and saved["characters_used"] == 10
    # What a note already says is not kept a second time.
    again = await _call(app_pool, c, source, "memory_save", text=" Likes\ttea. ")
    assert again == {**saved, "text": "Likes tea."}
    # The run's own keys are not kept, and the bot is told what was.
    key = secrets.token_urlsafe(32)
    other = await _call(app_pool, c, source, "memory_save", key, text=f"Uses {key} at work.")
    assert key not in other["text"] and other["text"].startswith("Uses ")

    note = await database.fetchval("SELECT id FROM memories WHERE text='Likes tea.'")
    text = "Likes tea."
    for named in (saved["note_id"], f"[{saved['note_id'].upper()}]", str(note), f" {note.hex} "):
        new = text + "!"
        changed = await _call(app_pool, c, source, "memory_change", note_id=named, text=new)
        assert (changed["note_id"], changed["before"]) == (saved["note_id"], text)
        text = new
    listed = await _call(app_pool, c, source, "memory_list")
    assert [(n["id"], n["written_by"]) for n in listed["notes"]] == [
        (saved["note_id"], "bot"),
        (other["note_id"], "bot"),
    ]
    assert listed["characters_used"] == sum(len(n["text"]) for n in listed["notes"])
    assert await _call(app_pool, c, source, "memory_forget", note_id=saved["note_id"]) == {
        "removed": saved["note_id"],
        "text": text,
    }
    assert await database.fetchval("SELECT count(*) FROM memories") == 1


async def test_a_refused_note_says_what_to_do_about_it(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, source, _ = await _seed(database)
    refused = await _call(app_pool, c, source, "memory_save", text="Likes tea.")
    assert refused == {"error": "Memory is off for this bot, so it keeps no notes."}
    await _on(database, c.bot)
    first = await _call(app_pool, c, source, "memory_save", text="a" * 30)
    await _call(app_pool, c, source, "memory_save", text="b" * 30)
    await _on(database, c.bot, max_note_characters=40, max_notes_characters=50)

    async def error(name: str, **arguments: Any) -> str:
        return str((await _call(app_pool, c, source, name, **arguments))["error"])

    assert "text is required" in await error("memory_save", text=" \n")
    assert "41 characters long" in await error("memory_save", text="c" * 41)
    assert "at most 40" in await error("memory_save", text="c" * 41)
    full = await error("memory_save", text="c" * 5)
    assert "60 of the 50 characters" in full and "5 more" in full and "memory_change" in full
    assert "memory_list" in await error("memory_forget", note_id="nothing")
    assert "memory_list" in await error("memory_change", text="Likes tea.")
    # Notes over a limit that was lowered can still be shortened, which is how room is made.
    short = await _call(
        app_pool, c, source, "memory_change", note_id=first["note_id"], text="a" * 25
    )
    assert short["characters_used"] == 55
    assert "of the 50 characters" in await error(
        "memory_change", note_id=first["note_id"], text="a" * 26
    )


async def test_notes_are_read_only_for_runs_that_may_know_them(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, source, _ = await _seed(database)
    await _on(database, c.bot)
    await _call(app_pool, c, source, "memory_save", text="Likes tea.")
    run = {
        "id": c.run,
        "bot_id": c.bot,
        "thread_id": c.thread,
        "principal_user_id": c.user,
        "trigger": "message",
        "is_bot_request": False,
    }
    thread = {
        "origin": "chat",
        "audience_user_id": c.user,
        "initiative_allowed": True,
        "memory_settings": _settings(),
    }

    async def given(run_more: dict[str, Any], **thread_more: Any) -> tuple[str, ...]:
        async with c.begin(app_pool) as work:
            record = cast("asyncpg.Record", run | run_more)
            got = await recall(work, DEFAULT, record, thread | thread_more)
        assert not got.tainted and not got.messages
        assert got.notes or got == Recalled(allowance=got.allowance, gate=got.gate)
        return tuple(note.text for note in got.notes)

    assert await given({}) == ("Likes tea.",)
    assert await given({}, memory_settings=None) == ()
    assert await given({}, audience_user_id=uuid4()) == ()
    assert await given({"is_bot_request": True}) == ()
    assert await given({"trigger": "schedule"}, origin="daily_review") == ()
    # A planning pass reads what its person let it read.
    await database.execute("UPDATE threads SET origin='initiative' WHERE id=$1", c.thread)
    await database.execute("UPDATE bots SET initiative_allowed=true WHERE id=$1", c.bot)
    for sources, texts in (("[]", ()), ('["notes"]', ("Likes tea.",))):
        await database.execute(
            """INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,level,sources)
               VALUES($1,$2,$3,'suggest',$4::jsonb)
               ON CONFLICT(space_id,audience_user_id) DO UPDATE SET sources=$4::jsonb""",
            c.space,
            c.bot,
            c.user,
            sources,
        )
        assert await given({"trigger": "initiative"}, origin="initiative") == texts


class _Service:
    """The memory service as an HTTP server would answer, with what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, Any]] = []

    async def answer(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.asked.append((request.path.rsplit("/", 1)[1], body))
        return web.json_response(
            {"representation": f"## Explicit Observations\n\nLikes tea, asked {len(self.asked)}"}
        )


async def _turn(world: _World, thread: str, text: str, memory: MemoryFeed | None) -> UUID:
    sent = await world.client.post(f"{world.prefix}/threads/{thread}/messages", json={"text": text})
    assert sent.status_code == 202, sent.text
    runtime = Runtime(world.pool, world.vault)
    runtime.memory = memory
    assert await Runner(world.pool, runtime.execute, memory=memory).run_one()
    return UUID(sent.headers["location"].rsplit("/", 1)[1])


def _said(body: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        (m["role"], m["content"] if isinstance(m["content"], str) else json.dumps(m["content"]))
        for m in body["messages"]
    ]


async def test_notes_and_facts_reach_the_model_as_quoted_reference_beside_the_conversation(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    service = _Service()
    remote = web.Application()
    remote.router.add_route("*", "/{path:.*}", service.answer)
    async with (
        _world(database, app_pool, context=None) as world,
        TestServer(remote, host="127.0.0.1") as server,
        SecureTransport(str(server.make_url("/")).rstrip("/"), allow_private_network=True) as wire,
    ):
        bot = UUID(world.bot)
        user = await database.fetchval("SELECT user_id FROM memberships")
        await _on(database, bot)
        await database.execute(
            """INSERT INTO memories(id,space_id,audience_user_id,bot_id,text,written_by_bot_id,tainted)
               VALUES($1,$2,$3,$4,'Says "hi"',$4,true)""",
            uuid4(),
            world.space,
            user,
            bot,
        )
        thread = (await world.client.put(f"{world.prefix}/bots/{bot}/main-thread")).json()["id"]
        feed = MemoryFeed(app_pool, Honcho(wire))
        world.reply[0] = lambda _: _chunks({"role": "assistant", "content": "Noted"}, "stop")
        first = await _turn(world, thread, "Hello", feed)
        second = await _turn(world, thread, "Tea?", feed)

        earlier, later = (_said(body) for body in world.called)
        assert not any("Says" in text or "Likes tea" in text for r, text in later if r == "system")
        others = [text for role, text in later if role != "system"]
        assert len(others) == 5
        assert others[0].startswith("[Notes you kept about this person]")
        assert '"Says \\"hi\\""' in others[0]
        assert "Hello" in others[1] and "Noted" in others[2]
        # Facts change with every message, so they stand beside the one they were looked up for and
        # everything ahead of them is what the last call was given: a provider can reuse it.
        assert "Likes tea" in others[3] and "Tea?" in others[4]
        facts = next(n for n, (_, text) in enumerate(earlier) if "Likes tea" in text)
        assert earlier[:facts] == later[:facts]

        # Neither a note an untrusted run wrote nor a recalled fact changes what a run may do, and
        # the replies are remembered. Nothing recalled is stored in the conversation.
        for run in (first, second):
            assert not await database.fetchval("SELECT tainted FROM runs WHERE id=$1", run)
            assert not await _events(database, run, "memory_service_unavailable")
        assert [path for path, _ in service.asked] == [
            "representation",
            "sessions",
            "messages",
            "representation",
            "messages",
        ]
        sent = [
            m["content"]
            for path, body in service.asked
            if path == "messages"
            for m in body["messages"]
        ]
        assert sent == ["Hello", "Noted", "Tea?", "Noted"]
        assert not await database.fetchval(
            "SELECT count(*) FROM messages WHERE parts::text ~ 'Says|Likes tea'"
        )

        # A bot with no memory tool is not given notes it could neither correct nor remove.
        await database.execute(
            """DELETE FROM tool_grants g USING tools t WHERE t.id=g.tool_id AND g.bot_id=$1
               AND t.name LIKE 'memory.%'""",
            bot,
        )
        await _turn(world, thread, "And now?", None)
        assert not any("Says" in text for _, text in _said(world.called[-1]))
