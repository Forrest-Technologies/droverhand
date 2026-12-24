"""@skill-name in a message: resolved by the server, kept with the message, read in that turn."""

import json
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from aiohttp import web
from skill_samples import add_bot
from test_run_shaping_postgres import _chunks, _World, _world
from test_skill_runs_postgres import STEPS, _skill, _thread

from drover.data import DatabasePool
from drover.threads.parts import MAX_REFERENCES, rewritten, written_text
from drover.worker.execute import Runner
from drover.worker.mentions import _task_parts
from drover.worker.runtime import Runtime
from drover.worker.summaries import SummaryMessage, _lines

REFUSAL = "This bot does not have that skill."


def _reference(text: str, name: str, skill: str, kind: str = "skill") -> dict[str, Any]:
    at = text.index("@" + name)
    return {
        "kind": kind,
        "id": skill,
        "start": len(text[:at].encode("utf-16-le")) // 2,
        "length": len(name) + 1,
    }


async def _send(
    world: _World, thread: str, text: str, references: list[dict[str, Any]]
) -> httpx.Response:
    return await world.client.post(
        f"{world.prefix}/threads/{thread}/messages", json={"text": text, "references": references}
    )


async def _work(world: _World) -> None:
    assert await Runner(world.pool, Runtime(world.pool, world.vault).execute).run_one()


def _said(body: dict[str, Any]) -> str:
    content = body["messages"][-1]["content"]
    return content if isinstance(content, str) else "".join(p.get("text", "") for p in content)


async def test_reference_gives_the_steps_in_that_turn(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        skill = await _skill(world, "export-report")
        document = (await world.client.get(f"{world.prefix}/skills/{skill}")).json()["document"]
        thread = await _thread(world)
        text = "👩‍👩‍👧 Please run @export-report now"

        sent = await _send(world, thread, text, [_reference(text, "export-report", skill)])
        assert sent.status_code == 202, sent.text
        await _work(world)

        [body] = world.called
        said = _said(body)
        assert said.index("Please run ") < said.index("@export-report") < said.index(" now")
        assert said.index(" now") < said.index("The person asked you to use the skill")
        assert document in said
        assert STEPS not in "".join(m["content"] for m in body["messages"] if m["role"] == "system")
        run = UUID(sent.headers["location"].rsplit("/", 1)[1])
        assert (await world.status(run))["status"] == "completed"
        assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", run) is False
        # What the person sees again is the name they chose, never the steps.
        listed = await world.client.get(f"{world.prefix}/threads/{thread}/messages")
        for reply in (sent.text, listed.text):
            assert STEPS not in reply and "quarterly" not in reply
        parts = listed.json()[0]["parts"]
        assert [p["kind"] for p in parts] == ["text", "skill_reference", "text"]
        assert parts[1]["skillReference"] == {"skillId": skill, "name": "export-report"}
        exported = await world.client.get(f"{world.prefix}/threads/{thread}/export?format=json")
        assert exported.json()["messages"][0]["text"] == text


async def test_reference_keeps_the_text_from_send_time(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        skill = await _skill(world, "export-report")
        thread = await _thread(world)
        text = "@export-report"
        assert (
            await _send(world, thread, text, [_reference(text, "export-report", skill)])
        ).status_code == 202
        changed = {"name": "new-name", "description": "Changed.", "steps": "Changed steps."}
        path = f"{world.prefix}/skills/{skill}"
        assert (await world.client.put(path, json=changed)).status_code == 200
        await _work(world)
        assert STEPS in _said(world.called[-1])
        assert "Changed steps." not in json.dumps(world.called[-1])

        # Removing the skill leaves what was said as it was said.
        assert (await world.client.delete(path)).status_code == 204
        listed = (await world.client.get(f"{world.prefix}/threads/{thread}/messages")).json()
        assert listed[0]["parts"][0]["skillReference"]["name"] == "export-report"


async def test_skill_not_on_and_other_space_get_the_same_refusal(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        not_on = await _skill(world, "not-on", on=False)
        user = await database.fetchval("SELECT id FROM users")
        # On for another bot of the space, and on for a bot of another space.
        other = await add_bot(database, world.space, user, "Other")
        others = await _skill(world, "others", on=False)
        elsewhere, theirs = uuid4(), uuid4()
        await database.execute(
            "INSERT INTO spaces(id,kind,name,slug,settings) VALUES($1,'shared','B',$2,'{}')",
            elsewhere,
            elsewhere.hex,
        )
        await database.execute(
            """INSERT INTO skills(id,space_id,name,description,document,content_hash,source,trust)
               SELECT $1,$2,'theirs',description,document,content_hash,source,trust
               FROM skills WHERE name='others'""",
            theirs,
            elsewhere,
        )
        their_bot = await add_bot(database, elsewhere, user, "Theirs")
        await database.executemany(
            "INSERT INTO bot_skills(space_id,bot_id,skill_id) VALUES($1,$2,$3)",
            [(world.space, other, UUID(others)), (elsewhere, their_bot, theirs)],
        )
        thread = await _thread(world)
        for skill in (not_on, others, str(theirs), str(uuid4()), world.bot):
            reply = await _send(world, thread, "@x", [_reference("@x", "x", skill)])
            assert (reply.status_code, reply.json()["title"]) == (400, REFUSAL)
        unknown = await _send(world, thread, "@x", [_reference("@x", "x", not_on, "tool")])
        assert unknown.json()["title"] == "A reference is a bot, a conversation or a skill."
        assert await database.fetchval("SELECT count(*) FROM messages") == 0


async def test_typed_name_without_a_reference_stays_text(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        await _skill(world, "export-report")
        thread = await _thread(world)
        assert (await _send(world, thread, "Run @export-report", [])).status_code == 202
        await _work(world)
        assert _said(world.called[-1]) == "Run @export-report"
        assert "skill_load" in {t["function"]["name"] for t in world.called[-1]["tools"]}


async def test_a_skill_named_twice_is_kept_once(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        first, second = await _skill(world, "one"), await _skill(world, "two", steps="Second.")
        thread = await _thread(world)
        text = "@one then @two then @one"
        again = _reference(text, "one", first) | {"start": text.rindex("@one")}
        references = [_reference(text, "one", first), _reference(text, "two", second), again]
        assert (await _send(world, thread, text, references)).status_code == 202
        await _work(world)
        said = _said(world.called[-1])
        assert said.startswith(text)
        assert said.count(STEPS) == 1 and said.count("Second.") == 1


async def test_a_skill_named_in_a_message_that_steers_is_read_in_the_same_run(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        skill = await _skill(world, "export-report")
        thread = await _thread(world)
        text = "Now use @export-report"

        async def answer(body: dict[str, Any]) -> web.Response:
            if len(world.called) == 1:
                sent = await _send(world, thread, text, [_reference(text, "export-report", skill)])
                assert sent.status_code == 202, sent.text
                call = {
                    "index": 0,
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "skill_load", "arguments": '{"name":"none"}'},
                }
                return _chunks({"role": "assistant", "tool_calls": [call]}, "tool_calls")
            return _chunks({"role": "assistant", "content": "Done"}, "stop")

        world.reply[0] = answer
        await world.run(thread, "Start")
        assert len(world.called) == 2
        assert STEPS in _said(world.called[1])


async def test_a_message_sent_again_keeps_the_skill_only_where_its_name_stands(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool) as world:
        skill = await _skill(world, "export-report")
        await _skill(world, "other-skill")
        thread = await _thread(world)
        text = "Run @export-report now"
        sent = await _send(world, thread, text, [_reference(text, "export-report", skill)])
        await _work(world)
        message = sent.json()["message"]["id"]
        path = f"{world.prefix}/threads/{thread}/messages/{message}/edit"

        again = await world.client.post(path, json={"text": "Use @export-report, not @other-skill"})
        assert again.status_code == 202, again.text
        kinds = [(p["kind"], p["text"]) for p in again.json()["message"]["parts"]]
        assert kinds == [
            ("text", "Use "),
            ("skill_reference", None),
            ("text", ", not @other-skill"),
        ]
        await _work(world)
        assert STEPS in _said(world.called[-1])


def test_rewriting_moves_drops_and_never_adds_a_skill() -> None:
    quote = {"type": "quote", "message_id": "q"}
    first = {"type": "skill_reference", "skill_id": "1", "name": "a", "document": "steps"}
    again = {"type": "skill_reference", "skill_id": "1", "name": "a"}
    file = {"type": "file", "file_id": "f"}
    parts = [quote, {"type": "text", "text": "Do "}, first, {"type": "text", "text": " or "}, again]
    assert written_text([*parts, file]) == "Do @a or @a"

    def named(text: str) -> list[dict[str, Any]]:
        return rewritten([*parts, file], text)

    assert named("@a then @b") == [quote, first, {"type": "text", "text": " then @b"}, file]
    assert named("@a-b @ab x@a") == [quote, {"type": "text", "text": "@a-b @ab x@a"}, file]
    assert named("@a @a @a")[1:-1] == [
        first,
        {"type": "text", "text": " "},
        again,
        {"type": "text", "text": " @a"},
    ]
    assert named("  ") == [quote, file]


def test_another_bot_and_a_summary_see_only_the_name() -> None:
    parts = [
        {"type": "text", "text": "Ask "},
        {"type": "bot_mention", "bot_id": str(uuid4()), "bot_name": "Scout"},
        {"type": "text", "text": " to run "},
        {
            "type": "skill_reference",
            "skill_id": str(uuid4()),
            "name": "export-report",
            "document": STEPS,
        },
    ]
    task = _task_parts(parts, ())
    assert "".join(p["text"] for p in task) == "Ask @Scout to run @export-report"
    assert {p["type"] for p in task} == {"text"}
    message = SummaryMessage(uuid4(), 1, "user", tuple(parts), False, None, None)
    lines = "\n".join(_lines(message))
    assert "@export-report" in lines and STEPS not in lines


@pytest.mark.parametrize(("count", "status"), [(MAX_REFERENCES, 202), (MAX_REFERENCES + 1, 400)])
async def test_a_message_names_a_bounded_number_of_references(
    database: asyncpg.Connection, app_pool: DatabasePool, count: int, status: int
) -> None:
    async with _world(database, app_pool) as world:
        skill = await _skill(world, "export-report")
        thread = await _thread(world)
        named = "@export-report "
        references = [
            _reference(named, "export-report", skill) | {"start": number * len(named)}
            for number in range(count)
        ]

        sent = await _send(world, thread, named * count, references)

        assert sent.status_code == status, sent.text
