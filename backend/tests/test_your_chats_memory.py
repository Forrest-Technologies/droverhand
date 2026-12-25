"""Private chat notes through the worker, the API and the database guard."""

import json
import secrets
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from aiohttp import web
from cryptography.fernet import Fernet
from test_memory_notes import _on, _said
from test_run_shaping_postgres import _chunks, _events, _World, _world
from test_web_search import Scripted, _found

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.websearch.tool import configured
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime

type Call = tuple[str, dict[str, Any]]
SAVE: Call = ("memory_save", {"text": "I prefer tea."})
SEARCH: Call = ("web_search", {"query": "tea"})


async def _turn(w: _World, thread: str, *turns: list[Call]) -> UUID:
    planned = iter(turns)

    def answer(body: dict[str, Any]) -> web.Response:
        if not (calls := next(planned, [])):
            return _chunks({"role": "assistant", "content": "All right."}, "stop")
        offered = {tool["function"]["name"] for tool in body["tools"]}
        assert all(name in offered for name, _ in calls), offered
        return _chunks(
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "index": i,
                        "id": str(uuid4()),
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                    for i, (name, args) in enumerate(calls)
                ],
            },
            "tool_calls",
        )

    w.reply[0] = answer
    run = await w.run(thread, "Remember my preference.")
    state = await w.status(run)
    assert state["status"] in {"waiting", "completed"}, dict(state)
    return run


async def _finish(w: _World, run: UUID) -> None:
    assert await Runner(w.pool, Runtime(w.pool, w.vault).execute).run_one()
    assert (await w.status(run))["status"] == "completed"


async def _calls(w: _World, run: UUID) -> list[str]:
    return [
        str(r["id"])
        for r in await w.database.fetch(
            "SELECT id FROM tool_calls WHERE run_id=$1 AND tool_name LIKE 'memory%' ORDER BY id",
            run,
        )
    ]


async def _chat(w: _World) -> str:
    return str((await w.client.post(w.prefix + "/chats")).json()["id"])


async def test_chat_notes_reach_bots_and_undo_checks_revisions(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
) -> None:
    async with _world(database, app_pool, context=None) as w:
        path = w.prefix + "/me/memory"
        thread = await _chat(w)

        async def read() -> dict[str, Any]:
            return dict((await w.client.get(path)).json())

        async def undo(call: str, status: int = 204) -> None:
            r = await w.client.post(f"{path}/chat-notes/{call}/undo")
            assert r.status_code == status, r.text
            if status == 409:
                assert "This note has changed since." in r.text

        run = await _turn(w, thread, [SAVE])
        assert (await w.status(run))["status"] == "completed"
        note = (await read())["notes"][0]
        assert note["origin"]["threadId"] == thread and note["origin"]["messageId"]
        assert note["writtenBy"] == "bot" and not note["tainted"]
        first = (await _calls(w, run))[0]
        assert (await _events(database, run, "tool.completed"))[0]["aboutYou"]["text"] == note[
            "text"
        ]
        history = (await w.client.get(f"{w.prefix}/threads/{thread}/messages/page")).json()[
            "messages"
        ]
        [kept] = [p for m in history for p in m["parts"] if p["kind"] == "tool_result"]
        assert kept["toolCallId"] == first
        assert json.loads(kept["result"])["aboutYou"] == {"action": "save", "text": note["text"]}
        model = await database.fetchval("SELECT model_connection_id FROM bots LIMIT 1")
        second = (
            await w.client.post(
                w.prefix + "/bots",
                json={
                    "name": "Second",
                    "instructions": "Be brief.",
                    "modelConnectionId": str(model),
                    "model": "local-test",
                },
            )
        ).json()["id"]
        for bot in (w.bot, second):
            await _on(database, UUID(bot))
            main = (await w.client.put(f"{w.prefix}/bots/{bot}/main-thread")).json()["id"]
            await _turn(w, main)
            assert any(
                "I prefer tea." in text and "own chats" in text for _, text in _said(w.called[-1])
            )
        change: Call = ("memory_change", {"note_id": note["id"], "text": "I prefer coffee."})
        changed = (await _calls(w, await _turn(w, thread, [change])))[0]
        assert (await read())["notes"][0]["text"] == "I prefer coffee."
        await undo(first, 409)
        await undo(changed)
        assert (await read())["notes"][0]["text"] == note["text"]
        forgotten = (
            await _calls(w, await _turn(w, thread, [("memory_forget", {"note_id": note["id"]})]))
        )[0]
        assert not (await read())["notes"]
        await undo(forgotten)
        await undo(forgotten, 409)
        history = (await w.client.get(f"{w.prefix}/threads/{thread}/messages/page")).json()[
            "messages"
        ]
        [undone] = [
            p
            for m in history
            for p in m["parts"]
            if p["kind"] == "tool_result" and p["toolCallId"] == forgotten
        ]
        assert json.loads(undone["result"])["aboutYou"]["undone"] is True
        restored = (await read())["notes"][0]
        assert restored["origin"] == note["origin"]
        edit = await w.client.put(
            path + "/notes/" + note["id"],
            json={"text": "I drink water.", "expectedUpdatedAt": restored["changedAt"]},
        )
        assert edit.json()["writtenBy"] == "person" and edit.json()["origin"] is None
        saved = (await _calls(w, await _turn(w, thread, [SAVE])))[0]
        await undo(saved)
        assert len((await read())["notes"]) == 1
        await _turn(w, thread, [SAVE])
        assert (await w.client.delete(w.prefix + "/threads/" + thread)).status_code == 204
        after = (await read())["notes"]
        assert len(after) == 2 and all(not n["origin"] for n in after)


@pytest.mark.parametrize("level", ["never", "writes", "risky"])
async def test_search_after_preparation_and_later_turns_ask_until_allowed(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    level: str,
) -> None:
    configured.cache_clear()
    request.addfinalizer(configured.cache_clear)
    search = Scripted(_found)
    monkeypatch.setattr("drover.websearch.tool.load", lambda: search)
    async with _world(database, app_pool, context=None) as w:
        await database.execute(
            "UPDATE spaces SET settings=settings||jsonb_build_object('approval_level',$1::text)",
            level,
        )
        path = w.prefix + "/me/memory"
        thread = await _chat(w)

        async def decide(call: str, approve: bool, always: bool = False, status: int = 200) -> None:
            reply = await w.client.post(
                f"{w.prefix}/tool-calls/{call}/decision",
                json={"approved": approve, "always": always},
            )
            assert reply.status_code == status, reply.text

        run = await _turn(w, thread, [SEARCH], [SAVE])
        assert (await w.status(run))["status"] == "waiting"
        assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", run)
        asks = await _events(database, run, "tool.approval_requested")
        assert asks[0]["aboutYou"] == {"text": "I prefer tea."}
        call = (await _calls(w, run))[0]
        await decide(call, False, True, 409)
        await decide(call, False)
        await _finish(w, run)
        assert not await database.fetchval("SELECT count(*) FROM memories")
        reply = await database.fetchval(
            "SELECT id FROM messages WHERE run_id=$1 AND role='assistant' ORDER BY position DESC LIMIT 1",
            run,
        )
        copied = await w.client.post(f"{w.prefix}/threads/{thread}/messages/{reply}/fork")
        assert copied.status_code == 201
        forked = await _turn(w, copied.json()["id"], [SAVE])
        assert (await w.status(forked))["status"] == "waiting"
        await decide((await _calls(w, forked))[0], False)
        await _finish(w, forked)
        run = await _turn(w, thread, [SAVE])
        assert (await w.status(run))["status"] == "waiting"
        await decide((await _calls(w, run))[0], True)
        await _finish(w, run)
        note = (await w.client.get(path)).json()["notes"][0]
        assert note["tainted"]
        for name in ["memory_change", "memory_forget"]:
            args = {"note_id": note["id"]}
            if name == "memory_change":
                args["text"] = "I prefer coffee."
            run = await _turn(w, thread, [(name, args)])
            ask = (await _events(database, run, "tool.approval_requested"))[0]
            assert ask["aboutYou"]["before"] == note["text"]
            await decide((await _calls(w, run))[0], False)
            await _finish(w, run)
        run = await _turn(
            w, thread, [("memory_save", {"text": "One."}), ("memory_save", {"text": "Two."})]
        )
        calls = await _calls(w, run)
        assert len(calls) == 2
        await decide(calls[0], True, True)
        assert len(await _events(database, run, "tool.approved")) == 2
        await _finish(w, run)
        assert (await w.client.get(path)).json()["savesChatNotesWithoutAsking"]
        for here, steps in [(thread, []), (await _chat(w), [[SEARCH]])]:
            run = await _turn(w, here, *steps, [("memory_save", {"text": here})])
            assert (await w.status(run))["status"] == "completed"
            assert not await _events(database, run, "tool.approval_requested")
            assert (await _events(database, run, "tool.completed"))[-1]["aboutYou"][
                "action"
            ] == "save"
        assert (
            await w.client.put(path + "/chat-notes", json={"savesChatNotesWithoutAsking": False})
        ).status_code == 204
        run = await _turn(w, thread, [SAVE])
        assert (await w.status(run))["status"] == "waiting"


async def test_upgrade_keeps_personal_notes_and_refuses_an_ordinary_writer(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
) -> None:
    async with _world(database, app_pool) as w:
        path = w.prefix + "/me/memory"
        # Recreate the previous schema on this disposable database.
        await database.execute("""ALTER TABLE memberships DROP COLUMN saves_chat_notes_without_asking;
            ALTER TABLE tool_calls DROP COLUMN chat_note;
            ALTER TABLE threads DROP COLUMN inherited_chat_taint;
            ALTER TABLE memories DROP CONSTRAINT ck_memories_shared_written_by_person;
            ALTER TABLE memories ADD CONSTRAINT ck_memories_shared_written_by_person
                CHECK (bot_id IS NOT NULL OR written_by_user_id IS NOT NULL);
            DELETE FROM sys.python_migrations WHERE migration_id='20261225160000_ChatNotes'""")
        for text in ("I like fruit.", "I grow apples."):
            assert (await w.client.post(path + "/notes", json={"text": text})).status_code == 201
        before = await database.fetch("SELECT * FROM memories ORDER BY id")
        await database.execute(
            (
                Path(__file__).parents[1] / "drover/schema/python/20261225160000_ChatNotes.sql"
            ).read_text()
        )
        assert await database.fetch("SELECT * FROM memories ORDER BY id") == before
        assert not (await w.client.get(path)).json()["savesChatNotesWithoutAsking"]
        await _chat(w)
        with pytest.raises(
            asyncpg.CheckViolationError, match="ck_memories_shared_written_by_person"
        ):
            await database.execute(
                "UPDATE memories SET written_by_user_id=NULL,written_by_bot_id=$1", UUID(w.bot)
            )


async def test_limits_and_a_change_after_approval_was_asked(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
) -> None:
    async with _world(database, app_pool, context=None) as w:
        path = w.prefix + "/me/memory"
        thread = await _chat(w)
        for i in range(8):
            r = await w.client.post(path + "/notes", json={"text": str(i) * 1000})
            assert r.status_code == 201
        run = await _turn(w, thread, [SAVE])
        result = await database.fetchval("SELECT result FROM tool_calls WHERE run_id=$1", run)
        assert "Merge related notes" in json.loads(result)["error"]
        assert await database.fetchval("SELECT count(*) FROM memories") == 8
        await database.execute("UPDATE runs SET tainted=true WHERE id=$1", run)
        old = (await w.client.get(path)).json()["notes"][0]
        run = await _turn(
            w, thread, [("memory_change", {"note_id": old["id"], "text": "A shorter note."})]
        )
        assert (await _events(database, run, "tool.approval_requested"))[0]["aboutYou"][
            "before"
        ] == old["text"]
        newer = await w.client.put(
            path + "/notes/" + old["id"],
            json={"text": "Keep this.", "expectedUpdatedAt": old["changedAt"]},
        )
        assert newer.status_code == 200
        call = (await _calls(w, run))[0]
        assert (
            await w.client.post(f"{w.prefix}/tool-calls/{call}/decision", json={"approved": True})
        ).status_code == 200
        await _finish(w, run)
        assert (
            await database.fetchval("SELECT text FROM memories WHERE id=$1", UUID(old["id"]))
            == "Keep this."
        )


async def test_always_is_scoped_to_the_person_space_and_note_writes_and_obeys_rules(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
) -> None:
    async with _world(database, app_pool, context=None) as w:
        member = await Accounts(app_pool)._create(
            f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), first=False, terms=None
        )
        await database.execute(
            "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
            uuid4(),
            w.space,
            member.user_id,
        )
        other_space = uuid4()
        await database.execute(
            "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Second space',$2)",
            other_space,
            other_space.hex,
        )
        await database.execute(
            """INSERT INTO memberships(id,space_id,user_id,role)
               SELECT $1,$2,user_id,'owner' FROM memberships WHERE space_id=$3 AND role='owner'""",
            uuid4(),
            other_space,
            w.space,
        )
        tickets = Tickets([Fernet.generate_key()])
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(app_pool, tickets, vault=w.vault)),
            base_url="https://localhost",
            headers={"authorization": "Bearer " + tickets.issue("access", member)},
        ) as other:
            thread = await _chat(w)
            path = w.prefix + "/me/memory"
            await database.execute(
                """INSERT INTO bot_rules(id,space_id,name,enabled,position,checkpoint,effect,conditions)
               VALUES($1,$2,'Ask before saving',true,0,'before_tool','ask',
               '[{"kind":"tool_is","tools":["memory.save","time.now"]}]')""",
                uuid4(),
                w.space,
            )
            run = await _turn(w, thread, [SAVE])
            call = (await _calls(w, run))[0]
            url = f"{w.prefix}/tool-calls/{call}/decision"
            body = {"approved": True, "always": True}
            assert (await other.post(url, json=body)).status_code == 409
            assert not await database.fetchval(
                "SELECT bool_or(saves_chat_notes_without_asking) FROM memberships"
            )
            assert (await w.client.post(url, json=body)).status_code == 200
            await _finish(w, run)
            elsewhere = (await w.client.get(f"/api/spaces/{other_space}/me/memory")).json()
            assert not elsewhere["savesChatNotesWithoutAsking"] and not elsewhere["notes"]
            await _on(database, UUID(w.bot))
            main = (await other.put(f"{w.prefix}/bots/{w.bot}/main-thread")).json()["id"]
            await _turn(replace(w, client=other), main)
            assert not any(SAVE[1]["text"] in text for _, text in _said(w.called[-1]))
            assert not (await other.get(path)).json()["notes"]
            assert not (await other.get(path)).json()["savesChatNotesWithoutAsking"]
            assert (await other.post(f"{path}/chat-notes/{call}/undo")).status_code == 404
            assert (
                await database.fetchval(
                    "SELECT count(*) FROM memberships WHERE saves_chat_notes_without_asking"
                )
                == 1
            )
            run = await _turn(w, thread, [("time_now", {})])
            clock = await database.fetchval("SELECT id FROM tool_calls WHERE run_id=$1", run)
            url = f"{w.prefix}/tool-calls/{clock}/decision"
            assert (await w.client.post(url, json=body)).status_code == 409
            assert (await w.client.post(url, json={"approved": False})).status_code == 200
            await _finish(w, run)
            run = await _turn(w, thread, [SAVE])
            assert (await w.status(run))["status"] == "waiting"
            await database.execute("UPDATE bot_rules SET effect='block'")
            fresh = await _turn(w, await _chat(w), [("memory_save", {"text": "Blocked."})])
            assert (await w.status(fresh))["status"] == "completed"
            assert not await database.fetchval("SELECT true FROM memories WHERE text='Blocked.'")


async def test_old_chat_acquires_fixed_grants_and_withheld_result_does_not_save(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
) -> None:
    async with _world(database, app_pool, context=None) as w:
        thread = await _chat(w)
        await database.execute(
            """DELETE FROM tool_grants g USING tools t
             WHERE g.bot_id=$1 AND t.id=g.tool_id AND t.name LIKE 'memory.%'""",
            w.space,
        )
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,name,enabled,position,checkpoint,effect,conditions)
               VALUES($1,$2,'Withhold the note',true,0,'after_tool','block',
               '[{"kind":"tool_is","tools":["memory.save"]}]')""",
            uuid4(),
            w.space,
        )
        run = await _turn(w, thread, [SAVE])
        assert (await _events(database, run, "rule.fired"))[0]["checkpoint"] == "after_tool"
        assert (await _events(database, run, "tool.completed"))[0]["isError"]
        assert not await database.fetchval("SELECT true FROM memories")
        assert not await database.fetchval("SELECT chat_note FROM tool_calls WHERE run_id=$1", run)
        for hidden in ("tea", "save"):
            await database.execute(
                "UPDATE bot_rules SET effect='redact',conditions=$1::jsonb",
                json.dumps([{"kind": "text_contains", "entries": [hidden]}]),
            )
            run = await _turn(w, thread, [SAVE])
            assert (await _events(database, run, "tool.completed"))[0]["isError"]
            assert not await database.fetchval("SELECT true FROM memories")
        await database.execute("UPDATE bot_rules SET enabled=false")
        await _turn(w, thread, [SAVE])
        assert await database.fetchval("SELECT text FROM memories") == SAVE[1]["text"]


@pytest.mark.parametrize("read", [SEARCH, ("conversation_read", {"include_tool_results": True})])
async def test_notes_wait_for_outside_reads_in_the_same_response(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    read: tuple[str, dict[str, Any]],
) -> None:
    configured.cache_clear()
    request.addfinalizer(configured.cache_clear)
    search = Scripted(_found)
    monkeypatch.setattr("drover.websearch.tool.load", lambda: search)
    async with _world(database, app_pool, context=None) as w:
        thread = await _chat(w)
        run = await _turn(w, thread, [read, SAVE, ("memory_save", {"text": "I prefer coffee."})])
        assert (await w.status(run))["status"] == "waiting"
        assert not await database.fetchval("SELECT true FROM memories")
        asks = await _events(database, run, "tool.approval_requested")
        assert len(asks) == 2
        url = f"{w.prefix}/tool-calls/{asks[0]['toolCallId']}/decision"
        assert (
            await w.client.post(url, json={"approved": True, "always": True})
        ).status_code == 200
        await _finish(w, run)
        assert await database.fetchval("SELECT count(*) FROM memories WHERE tainted") == 2
        assert len(search.requests) == int(read == SEARCH)


async def test_new_space_rule_still_requires_a_decision_on_a_sibling_note(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
) -> None:
    async with _world(database, app_pool, context=None) as w:
        thread = await _chat(w)
        read: Call = ("conversation_read", {"include_tool_results": True})
        run = await _turn(w, thread, [read], [SAVE, ("memory_save", {"text": "Coffee."})])
        asks = await _events(database, run, "tool.approval_requested")
        assert len(asks) == 2
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,name,enabled,position,checkpoint,effect,conditions)
               VALUES($1,$2,'Ask before coffee',true,0,'before_tool','ask',
               '[{"kind":"text_contains","entries":["Coffee"]}]')""",
            uuid4(),
            w.space,
        )
        for ask in sorted(asks, key=lambda a: a["aboutYou"]["text"] == "Coffee."):
            url = f"{w.prefix}/tool-calls/{ask['toolCallId']}/decision"
            tea = ask["aboutYou"]["text"] == SAVE[1]["text"]
            assert (
                await w.client.post(url, json={"approved": tea, "always": tea})
            ).status_code == 200
        await _finish(w, run)
        assert await database.fetchval("SELECT count(*) FROM memories") == 1
        assert await database.fetchval("SELECT text FROM memories") == SAVE[1]["text"]


@pytest.mark.parametrize("rule", ["conversation.read", "web.search", "memory.save", "always"])
@pytest.mark.parametrize("reverse", [True, False])
async def test_rules_and_opt_in_preserve_outside_read_order(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    rule: str,
    reverse: bool,
) -> None:
    configured.cache_clear()
    request.addfinalizer(configured.cache_clear)
    search = Scripted(_found)
    monkeypatch.setattr("drover.websearch.tool.load", lambda: search)
    async with _world(database, app_pool, context=None) as w:
        thread = await _chat(w)
        if rule == "always":
            assert (
                await w.client.put(
                    w.prefix + "/me/memory/chat-notes", json={"savesChatNotesWithoutAsking": True}
                )
            ).status_code == 204
        else:
            await database.execute(
                """INSERT INTO bot_rules(id,space_id,name,enabled,position,checkpoint,effect,conditions)
               VALUES($1,$2,'Ask',true,0,'before_tool','ask',$3)""",
                uuid4(),
                w.space,
                json.dumps([{"kind": "tool_is", "tools": [rule]}]),
            )
        read: Call = (
            ("conversation_read", {"include_tool_results": True})
            if rule == "conversation.read"
            else SEARCH
        )
        run = await _turn(w, thread, [SAVE, read] if reverse else [read, SAVE])
        expected = (
            [] if rule == "always" else [rule] if rule == "memory.save" else [rule, "memory.save"]
        )
        for i, name in enumerate(expected):
            asks = await _events(database, run, "tool.approval_requested")
            assert len(asks) == i + 1 and not await database.fetchval("SELECT true FROM memories")
            call = asks[i]["toolCallId"]
            assert await database.fetchval(
                "SELECT tool_name FROM tool_calls WHERE id=$1", UUID(call)
            ) == name.replace(".", "_")
            response = await w.client.post(
                f"{w.prefix}/tool-calls/{call}/decision", json={"approved": True}
            )
            assert response.status_code == 200, response.text
            assert await Runner(w.pool, Runtime(w.pool, w.vault).execute).run_one()
        assert (await w.status(run))["status"] == "completed", await w.status(run)
        assert await database.fetchval("SELECT tainted FROM memories")
        assert len(search.requests) == int(read == SEARCH)


async def test_failed_reply_keeps_the_undo_receipt(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _world(database, app_pool, context=None) as w:
        thread = await _chat(w)
        first = _chunks(
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": str(uuid4()),
                        "type": "function",
                        "function": {"name": SAVE[0], "arguments": json.dumps(SAVE[1])},
                    }
                ],
            },
            "tool_calls",
        )
        replies = iter([first, web.Response(status=400)])
        w.reply[0] = lambda _: next(replies)
        run = await w.run(thread, "Remember my preference.")
        assert (await w.status(run))["status"] == "failed"
        [call] = await _calls(w, run)
        for undone in (False, True):
            history = (await w.client.get(f"{w.prefix}/threads/{thread}/messages/page")).json()[
                "messages"
            ]
            [kept] = [
                p
                for m in history
                for p in m["parts"]
                if p["kind"] == "tool_call" and p["toolCallId"] == call
            ]
            assert json.loads(kept["result"])["aboutYou"] == {
                "action": "save",
                "text": SAVE[1]["text"],
                "undone": undone,
            }
            if not undone:
                assert (
                    await w.client.post(f"{w.prefix}/me/memory/chat-notes/{call}/undo")
                ).status_code == 204
        assert not await database.fetchval("SELECT true FROM memories")


async def test_declining_an_outside_read_keeps_the_chat_clean(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
) -> None:
    async with _world(database, app_pool, context=None) as w:
        thread = await _chat(w)
        await database.execute(
            """INSERT INTO bot_rules(id,space_id,name,enabled,position,checkpoint,effect,conditions)
               VALUES($1,$2,'Ask',true,0,'before_tool','ask',
                      '[{"kind":"tool_is","tools":["conversation.read"]}]')""",
            uuid4(),
            w.space,
        )
        run = await _turn(w, thread, [SAVE, ("conversation_read", {"include_tool_results": True})])
        [ask] = await _events(database, run, "tool.approval_requested")
        assert (
            await w.client.post(
                f"{w.prefix}/tool-calls/{ask['toolCallId']}/decision", json={"approved": False}
            )
        ).status_code == 200
        await _finish(w, run)
        assert await database.fetchval("SELECT tainted FROM memories") is False
