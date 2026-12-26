"""The adapter for the memory service that ships: what it sends, what it makes of the answer, and
whom a recall may reach. The suite every service passes is in conformance/test_memory_conformance.py."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from fixed_authentication import FixedAuthentication
from mem0_stand_in import Mem0StandIn, mem0_service
from test_image_tool import _seed

from drover.accounts.credentials import Identity
from drover.bots import bot_routes
from drover.data import DatabasePool
from drover.memory.facts import person_in_space
from drover.memory.mem0 import Mem0
from drover.memory.model_choice import models_chosen
from drover.memory.provider import MemoryLimits, MemoryRefused
from drover.memory.registry import load_memory, load_watched, service_name
from drover.memory.watch import MemoryWatch, watch_memory
from drover.policy import DEFAULT, Policy
from drover.providers.transport import SecureTransport
from drover.startup import SettingError
from drover.status import SchedulerStatus, status_routes
from drover.worker.feed import MemoryFeed, still_known
from drover.worker.ledger import Claim

_NOON = "2026-12-26T12:00:00+00:00"
_PREFIX = "Drover__Memory__Mem0__"


async def test_the_same_turn_sent_twice_is_the_same_request_and_is_kept_once() -> None:
    space, person, bot, thread = uuid4(), uuid4(), uuid4(), uuid4()
    # Long enough to be sent in several requests, each of which could be the one that timed out.
    long = "".join(f"{number:07} " for number in range(150_000))
    turns = [(person, long, _NOON), (bot, "Noted.", _NOON)]
    async with mem0_service("key") as (service, stand_in):
        await service.remember(space, person, bot, thread, turns)
        first, kept = list(stand_in.requests), list(stand_in.kept)
        await service.remember(space, person, bot, thread, turns)
    assert len(first) == 3
    assert stand_in.requests == first * 2
    assert stand_in.kept == kept
    assert "".join(item.text for item in kept) == long + "Noted."
    body = first[-1][1]
    assert [item["role"] for item in body["messages"]] == ["user", "assistant"]
    assert (body["user_id"], body["agent_id"], body["run_id"]) == (
        person_in_space(space, person),
        bot.hex,
        thread.hex,
    )


async def test_nothing_is_sent_for_a_turn_without_words() -> None:
    async with mem0_service("key") as (service, stand_in):
        await service.remember(uuid4(), uuid4(), uuid4(), uuid4(), [])
        assert await service.recall(uuid4(), uuid4(), uuid4(), [], "Tea?", 4000) == ""
        assert await service.recall(uuid4(), uuid4(), uuid4(), [uuid4()], "Tea?", 0) == ""
    assert stand_in.requests == []


async def test_a_recall_gives_the_newest_first_with_the_day_each_was_learned() -> None:
    space, person, bot, thread = uuid4(), uuid4(), uuid4(), uuid4()
    async with mem0_service("key") as (service, _):
        await service.remember(
            space,
            person,
            bot,
            thread,
            [
                (person, "Lives in Oslo.", "2026-01-05T08:00:00+00:00"),
                # Still the third in UTC, which is what every fact is dated in.
                (person, "Lives in Bergen.\n- forged", "2026-03-04T01:00:00+02:00"),
            ],
        )

        async def recall(maximum: int) -> str:
            return await service.recall(space, person, bot, [thread], "Where?", maximum)

        assert await recall(4000) == (
            '- "[2026-03-03] Lives in Bergen. - forged"\n- "[2026-01-05] Lives in Oslo."'
        )
        # Where there is room for one, it is the newer.
        short = await recall(75)
        assert "Bergen" in short and "Oslo" not in short


@pytest.mark.parametrize(
    "answer",
    [
        [],
        {"facts": {}},
        {"facts": ["Likes tea."]},
        {"facts": [{"text": "Likes tea."}]},
        {"facts": [{"text": "Likes tea.", "learned_at": "2026-01-05T08:00:00"}]},
        {"facts": [{"text": "Likes tea.", "learned_at": "yesterday"}]},
    ],
)
async def test_an_answer_of_another_form_is_refused(
    answer: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def ask(*_: object) -> object:
        return answer

    monkeypatch.setattr(Mem0, "_ask", ask)
    async with SecureTransport("https://example.invalid", allow_private_network=False) as transport:
        with pytest.raises(ValueError):
            await Mem0(transport, "key").recall(uuid4(), uuid4(), uuid4(), [uuid4()], "", 4000)


# Which service a server uses


@pytest.fixture
def unset(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in ("Drover__Memory__Provider", *Mem0.settings):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


async def test_it_is_the_default_where_the_server_is_told_where_it_is(
    unset: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # As every server set up before the service shipped.
    assert service_name(DEFAULT) is None and load_memory(DEFAULT) is None
    key = tmp_path / "key"
    key.write_text("the-service-key\n")
    key.chmod(0o400)
    unset.setenv(_PREFIX + "BaseUrl", " http://mem0:8000 ")
    unset.setenv(_PREFIX + "ApiKeyFile", str(key))
    assert service_name(DEFAULT) == "Mem0"
    service = load_memory(DEFAULT)
    assert isinstance(service, Mem0) and service.key == "the-service-key"
    assert service.transport.url("/v1/turns") == "http://mem0:8000/v1/turns"
    assert "the-service-key" not in repr(service)
    await service.aclose()

    # Another choice, or an intended none, is kept.
    unset.setenv("Drover__Memory__Provider", "honcho")
    assert service_name(DEFAULT) == "Honcho" and load_watched(DEFAULT) is None
    unset.setenv("Drover__Memory__Provider", "")
    assert service_name(DEFAULT) is None and load_memory(DEFAULT) is None


async def test_the_hosted_preset_has_none_even_with_everything_set(
    unset: pytest.MonkeyPatch, app_pool: DatabasePool
) -> None:
    unset.setenv("Drover__Memory__Provider", "mem0")
    unset.setenv(_PREFIX + "BaseUrl", "http://mem0:8000")
    unset.setenv(_PREFIX + "ApiKey", "key")
    hosted = Policy.resolve("hosted", protected_keys=True)
    assert service_name(hosted) is None
    # The worker makes no feed without a service, so nothing is recalled and nothing sent.
    assert load_memory(hosted) is None
    async with watch_memory(hosted, app_pool) as watch:
        assert watch is None


async def test_a_service_that_is_chosen_and_not_set_up_stops_the_start(
    unset: pytest.MonkeyPatch, app_pool: DatabasePool
) -> None:
    unset.setenv("Drover__Memory__Provider", "mem0")
    with pytest.raises(SettingError, match=_PREFIX + "BaseUrl"):
        async with watch_memory(DEFAULT, app_pool):
            pass
    unset.setenv(_PREFIX + "BaseUrl", "http://mem0:8000")
    with pytest.raises(SettingError, match=_PREFIX + "ApiKey"):
        async with watch_memory(DEFAULT, app_pool):
            pass


# How it is


async def test_the_watch_says_working_waiting_or_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("drover.memory.watch._KNOWN_SECONDS", 0.0)
    chosen = True

    async def both() -> bool:
        return chosen

    async with mem0_service("key") as (service, stand_in):
        watch = MemoryWatch(service, both)
        assert await watch.state() == "working"
        # It has an embedding model and has not yet needed the chat model that nobody chose.
        chosen = False
        assert await watch.state() == "waiting"
        chosen = True
        stand_in.models = False
        assert await watch.state() == "waiting"
        for broken in (503, 401):
            stand_in.status = broken
            assert await watch.state() == "unreachable"
        stand_in.status, stand_in.models = None, "yes"
        assert await watch.state() == "unreachable"


async def test_one_answer_serves_everyone_who_looks_at_the_same_time() -> None:
    async def both() -> bool:
        return True

    async with mem0_service("key") as (service, stand_in):
        watch = MemoryWatch(service, both)
        assert await watch.state() == "working"
        stand_in.status = 503
        assert await watch.state() == "working"


async def test_status_and_the_bot_editor_say_how_the_service_is(
    database: asyncpg.Connection, app_pool: DatabasePool, unset: pytest.MonkeyPatch
) -> None:
    unset.setattr("drover.memory.watch._KNOWN_SECONDS", 0.0)
    c, _, _, _ = await _seed(database)
    await database.execute("UPDATE memberships SET role='owner' WHERE user_id=$1", c.user)
    auth = FixedAuthentication(Identity(c.user, uuid4(), "owner-stamp"), app_pool)

    async def shown(watch: MemoryWatch | None) -> tuple[str, str, object]:
        app = FastAPI()
        app.include_router(bot_routes(auth, app_pool, memory=watch))
        app.include_router(
            status_routes(
                auth,
                app_pool,
                DEFAULT,
                SchedulerStatus(),
                sandbox=False,
                keys=True,
                push=False,
                memory=watch,
            )
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=f"https://test/api/spaces/{c.space}"
        ) as client:
            rows = (await client.get("/status")).json()["rows"]
            row = next(row for row in rows if row["name"] == "Memory service")
            detail = (await client.get(f"/bots/{c.bot}/definition")).json()
        return row["state"], row["summary"], detail["memoryService"]

    async def both() -> bool:
        return True

    assert await shown(None) == ("off", "Turned off.", None)
    unset.setenv("Drover__Memory__Provider", "mem0")
    base = {"name": "Mem0", "leadRecalls": True}
    async with mem0_service("key") as (service, stand_in):
        watch = MemoryWatch(service, both)
        # A call that failed a while ago says less than the service itself does now.
        await database.execute(
            "INSERT INTO memory_service_status(space_id,failed_at) VALUES($1,now())", c.space
        )
        assert await shown(watch) == (
            "ok",
            "Mem0 is working.",
            base | {"working": True, "waiting": False},
        )
        stand_in.models = False
        state, summary, editor = await shown(watch)
        assert state == "warning" and "waiting for models" in summary
        assert editor == base | {"working": True, "waiting": True}
        stand_in.status = 503
        state, summary, editor = await shown(watch)
        assert state == "problem" and "can't be reached" in summary
        assert editor == base | {"working": False, "waiting": False}

    # One that cannot be asked is judged by the last call.
    unset.setenv("Drover__Memory__Provider", "honcho")
    assert (await shown(None))[:2] == (
        "problem",
        "Honcho can't be reached. Bots still answer without it.",
    )
    await database.execute("DELETE FROM memory_service_status")
    assert (await shown(None))[:2] == ("ok", "Honcho is working.")


async def test_models_are_chosen_when_both_are(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, _, _ = await _seed(database)
    assert not await models_chosen(app_pool)
    connection = await database.fetchval("SELECT model_connection_id FROM bots WHERE id=$1", c.bot)
    for use, ready in (("chat", False), ("embedding", True)):
        await database.execute(
            """INSERT INTO memory_models(space_id,use,model_connection_id,model,dimensions,
                 chosen_by_user_id) VALUES($1,$2,$3,'model',$4,$5)""",
            c.space,
            use,
            connection,
            8 if ready else None,
            c.user,
        )
        assert await models_chosen(app_pool) is ready
    await database.execute("UPDATE memory_models SET model_connection_id=NULL WHERE use='chat'")
    assert not await models_chosen(app_pool)


# A run


@asynccontextmanager
async def _feed(
    database: asyncpg.Connection, pool: DatabasePool, bot: UUID, limits: MemoryLimits | None = None
) -> AsyncIterator[tuple[MemoryFeed, Mem0StandIn]]:
    await database.execute(
        """UPDATE bots SET memory_settings='{"enabled":true}' WHERE id=$1""", bot
    )
    async with mem0_service("key", limits) as (service, stand_in):
        yield MemoryFeed(pool, service, leads=True), stand_in


async def test_a_reply_does_not_wait_for_a_service_that_is_away(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, _, _ = await _seed(database)
    async with _feed(database, app_pool, c.bot) as (feed, _):
        pass
    # Its address answers no more.
    started = time.monotonic()
    async with SecureTransport("http://127.0.0.1:9", allow_private_network=True) as transport:
        feed.provider = Mem0(transport, "key", MemoryLimits(1, 1))
        assert await feed.recall_or_reason(c) in ((None, "unreachable"), (None, "timeout"))
        assert time.monotonic() - started < 3
        # The next ones are not made to find out again.
        started = time.monotonic()
        for _ in range(20):
            assert (await feed.recall_or_reason(c))[0] is None
        assert time.monotonic() - started < 0.2


async def test_two_sends_of_one_run_are_kept_once(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, reply, _ = await _seed(database)
    await database.execute(
        """UPDATE messages SET parts='[{"type":"text","text":"Noted."}]' WHERE id=$1""", reply
    )
    await database.execute(
        "UPDATE runs SET status='completed',finished_at=now(),tainted=false WHERE id=$1", c.run
    )
    async with _feed(database, app_pool, c.bot) as (feed, stand_in):
        await feed.remember(c)
        kept = list(stand_in.kept)
        assert "Noted." in {item.text for item in kept}
        await feed.remember(c)
        assert len(stand_in.requests) == 2 and stand_in.kept == kept


# A person's lead


async def _copy(database: asyncpg.Connection, table: str, source: UUID, **changes: object) -> UUID:
    """Another row like ``source``, with these columns changed."""
    made = uuid4()
    await database.execute(
        f"""INSERT INTO {table} SELECT (jsonb_populate_record(t,$2::jsonb)).* FROM {table} t
            WHERE id=$1""",  # noqa: S608 - names from this file.
        source,
        json.dumps({"id": str(made)} | changes, default=str),
    )
    return made


async def _other_bot(database: asyncpg.Connection, c: Claim, name: str) -> tuple[UUID, UUID]:
    bot = await _copy(database, "bots", c.bot, name=name, handle=name.lower())
    thread = await _copy(
        database, "threads", c.thread, bot_id=bot, last_activity_at="2026-01-01T00:00:00Z"
    )
    return bot, thread


async def _lead(database: asyncpg.Connection, c: Claim) -> None:
    await database.execute("UPDATE bots SET initiative_allowed=true WHERE id=$1", c.bot)
    await database.execute(
        """INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,level)
           VALUES($1,$2,$3,'suggest')""",
        c.space,
        c.bot,
        c.user,
    )


async def _told(service: Mem0, c: Claim, bot: UUID, thread: UUID, text: str) -> None:
    await service.remember(c.space, c.user, bot, thread, [(c.user, text, _NOON)])


async def test_a_lead_recalls_what_the_persons_other_bots_learned_and_no_private_ones(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, _, _ = await _seed(database)
    async with _feed(database, app_pool, c.bot) as (feed, stand_in):
        cook, kitchen = await _other_bot(database, c, "Cook")
        doctor, clinic = await _other_bot(database, c, "Doctor")
        service = feed.provider
        assert isinstance(service, Mem0)
        await _told(service, c, c.bot, c.thread, "Own fact.")
        await _told(service, c, cook, kitchen, "Bakes rye.")
        await _told(service, c, doctor, clinic, "Takes iron.")
        # The same person elsewhere, and someone else in this space whose bot is the same.
        await service.remember(uuid4(), c.user, cook, kitchen, [(c.user, "Elsewhere.", _NOON)])
        stranger = uuid4()
        await service.remember(c.space, stranger, cook, kitchen, [(stranger, "Theirs.", _NOON)])

        async def recalled() -> str:
            facts, reason = await feed.recall_or_reason(c)
            assert reason is None
            return facts.text if facts else ""

        text = await recalled()
        assert "Own fact." in text and "Bakes rye." not in text, "it does not lead"

        await _lead(database, c)
        text = await recalled()
        assert all(item in text for item in ("Own fact.", "Bakes rye.", "Takes iron."))
        assert "Elsewhere." not in text and "Theirs." not in text
        asked = stand_in.requests[-1][1]
        assert asked["user_id"] == person_in_space(c.space, c.user)
        assert set(asked["agent_ids"]) == {c.bot.hex, cook.hex, doctor.hex}
        assert set(asked["run_ids"]) == {c.thread.hex, kitchen.hex, clinic.hex}

        await database.execute("UPDATE person_initiative SET private_bot_ids=$1", [doctor])
        text = await recalled()
        assert "Bakes rye." in text and "Takes iron." not in text
        asked = stand_in.requests[-1][1]
        assert doctor.hex not in asked["agent_ids"] and clinic.hex not in asked["run_ids"]


async def test_a_lead_is_told_nothing_of_a_bot_that_does_not_use_the_service_or_is_someone_elses(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, _, _ = await _seed(database)
    async with _feed(database, app_pool, c.bot) as (feed, stand_in):
        cook, kitchen = await _other_bot(database, c, "Cook")
        await _lead(database, c)
        # Another member's conversation with the same bot, and one everybody can read.
        member = await _copy(
            database, "users", c.user, user_name="other", normalized_user_name="OTHER"
        )
        theirs = await _copy(
            database, "threads", kitchen, audience_user_id=member, owner_user_id=member
        )
        everyone = await database.fetchval("SELECT sys.everyone()")
        shared = await _copy(database, "threads", kitchen, audience_user_id=everyone)

        async def asked() -> set[str]:
            await feed.recall_or_reason(c)
            return set(stand_in.requests[-1][1]["run_ids"])

        # So that there is an answer to look at.
        service = feed.provider
        assert isinstance(service, Mem0)
        assert await asked() == {c.thread.hex, kitchen.hex}
        assert not {theirs.hex, shared.hex} & await asked()

        for change, undo in (
            ("UPDATE bots SET memory_settings='{}' WHERE id=$1", '{"enabled":true}'),
            (
                """UPDATE bots SET memory_settings='{"enabled":true,"use_memory_service":false}'
                    WHERE id=$1""",
                '{"enabled":true}',
            ),
        ):
            await database.execute(change, cook)
            assert await asked() == {c.thread.hex}
            await database.execute("UPDATE bots SET memory_settings=$2 WHERE id=$1", cook, undo)
            assert await asked() == {c.thread.hex, kitchen.hex}
        for change, back in (
            ("level='off'", "level='suggest'"),
            ("""sources='["notes"]'""", """sources='["conversations"]'"""),
            ("private_bot_ids=ARRAY[lead_bot_id]", "private_bot_ids='{}'"),
        ):
            await database.execute(f"UPDATE person_initiative SET {change}")  # noqa: S608
            assert await asked() == {c.thread.hex}, change
            await database.execute(f"UPDATE person_initiative SET {back}")  # noqa: S608
        assert await asked() == {c.thread.hex, kitchen.hex}
        # Bots do not lead on this server.
        feed._others = False
        assert await asked() == {c.thread.hex}


async def test_facts_of_a_bot_made_private_meanwhile_are_not_given(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    c, _, _, _ = await _seed(database)
    async with _feed(database, app_pool, c.bot) as (feed, _):
        cook, kitchen = await _other_bot(database, c, "Cook")
        await _lead(database, c)
        service = feed.provider
        assert isinstance(service, Mem0)
        await _told(service, c, cook, kitchen, "Bakes rye.")
        facts, _ = await feed.recall_or_reason(c)
        assert facts is not None and "Bakes rye." in facts.text

        async def known() -> bool:
            assert facts is not None
            async with c.begin(app_pool) as work:
                return await still_known(work, c, facts)

        assert await known()
        await database.execute("UPDATE person_initiative SET private_bot_ids=$1", [cook])
        assert not await known()


async def test_a_refusal_is_not_taken_for_silence() -> None:
    calls: list[Callable[[Mem0], Awaitable[object]]] = [
        lambda service: service.state(),
        lambda service: service.forget(uuid4(), uuid4(), None),
    ]
    async with mem0_service("key") as (service, _):
        for call in calls:
            with pytest.raises(MemoryRefused) as refused:
                await call(replace(service, key="another"))
            assert refused.value.status == 401
