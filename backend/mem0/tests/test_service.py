import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from starlette.types import Message, Scope

from memory_server.app import Service
from memory_server.engine import parts
from memory_server.store import Store
from tests.conftest import KEY, Relay, until

ANA, BEN = "a" * 32, "b" * 32
BOT, OTHER_BOT = "1" * 32, "2" * 32
CHAT, OTHER_CHAT = "c" * 32, "d" * 32
MONDAY = datetime(2026, 6, 1, 9, tzinfo=UTC)


async def call(
    service: Service, method: str, path: str, body: object = None, key: str | None = KEY
) -> tuple[int, Any]:
    """One request through the app itself, without its loops."""
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    scope: Scope = {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [] if key is None else [(b"authorization", b"Bearer " + key.encode())],
    }
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    await service.app()(scope, receive, send)
    answer = b"".join(message.get("body", b"") for message in sent[1:])
    return sent[0]["status"], json.loads(answer) if answer.startswith(b"{") else answer


async def tell(
    service: Service,
    *said: str,
    user: str = ANA,
    bot: str = BOT,
    chat: str = CHAT,
    at: datetime = MONDAY,
) -> None:
    messages = [{"role": "user", "content": text, "at": at.isoformat()} for text in said]
    body = {"user_id": user, "agent_id": bot, "run_id": chat, "messages": messages}
    assert (await call(service, "POST", "/v1/turns", body))[0] == 202


async def read_all(service: Service) -> None:
    while await service.step():
        pass


async def recall(
    service: Service,
    query: str = "",
    *,
    user: str = ANA,
    bots: tuple[str, ...] = (BOT,),
    chats: tuple[str, ...] = (CHAT,),
    limit: int = 10,
) -> list[str]:
    status, answer = await call(
        service,
        "POST",
        "/v1/recall",
        {"user_id": user, "agent_ids": bots, "run_ids": chats, "query": query, "limit": limit},
    )
    assert status == 200
    return [fact["text"] for fact in answer["facts"]]


async def everything(store: Store) -> str:
    """Every value of every table, as text."""
    tables = await store.pool.fetch(
        "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1"
    )
    assert [row[0] for row in tables] == ["facts", "turns"]
    rows = [await store.pool.fetch(f"SELECT t::text FROM {row[0]} t") for row in tables]  # noqa: S608 - names from the catalog.
    return "\n".join(row[0] for table in rows for row in table)


async def test_what_was_said_is_recalled_with_its_day(service: Service) -> None:
    await tell(service, "Ana likes green tea.")
    await tell(service, "Ana moved to Lyon.", at=MONDAY + timedelta(days=3))
    await read_all(service)
    status, answer = await call(
        service,
        "POST",
        "/v1/recall",
        {"user_id": ANA, "agent_ids": [BOT], "run_ids": [CHAT], "query": "green tea", "limit": 5},
    )
    assert status == 200
    assert answer["facts"] == [
        {"text": "Ana moved to Lyon.", "learned_at": "2026-06-04T09:00:00+00:00"},
        {"text": "Ana likes green tea.", "learned_at": "2026-06-01T09:00:00+00:00"},
    ]


async def test_the_words_go_when_their_facts_are_kept(service: Service, store: Store) -> None:
    await tell(service, "Ana likes green tea.")
    assert "green tea" in await everything(store)
    await read_all(service)
    assert await store.pool.fetchval("SELECT count(*) FROM turns WHERE messages IS NOT NULL") == 0


async def test_a_turn_sent_twice_is_stored_once(service: Service, relay: Relay) -> None:
    await tell(service, "Ana likes green tea.")
    await tell(service, "Ana likes green tea.")
    await read_all(service)
    await tell(service, "Ana likes green tea.")
    await read_all(service)
    assert len(relay.prompts) == 1
    assert await recall(service) == ["Ana likes green tea."]


async def test_the_question_finds_an_old_fact_among_newer_ones(service: Service) -> None:
    await tell(service, "Ana likes green tea.")
    for day in range(1, 12):
        await tell(service, f"Entry number{day} noted.", at=MONDAY + timedelta(days=day))
    await read_all(service)
    assert "Ana likes green tea." not in await recall(service, limit=4)
    assert (await recall(service, "Which green tea?", limit=4))[-1] == "Ana likes green tea."


async def test_recall_stays_inside_the_person_the_bots_and_the_conversations(
    service: Service, relay: Relay
) -> None:
    await tell(service, "Ana likes green tea.")
    await tell(service, "Ana drinks tea with Otto.", bot=OTHER_BOT, chat=OTHER_CHAT)
    await tell(service, "Ben likes green tea.", user=BEN)
    await read_all(service)
    for query in ("", "green tea"):
        assert await recall(service, query) == ["Ana likes green tea."]
        assert await recall(service, query, chats=()) == []
        assert await recall(service, query, chats=(OTHER_CHAT,)) == []
        assert await recall(service, query, user=BEN) == ["Ben likes green tea."]
        assert set(
            await recall(service, query, bots=(BOT, OTHER_BOT), chats=(CHAT, OTHER_CHAT))
        ) == {"Ana likes green tea.", "Ana drinks tea with Otto."}
    # Extraction shows the model only what the same conversation taught.
    assert not any("Otto" in prompt for prompt in relay.prompts if "green tea" in prompt)


async def test_forgetting_leaves_nothing(service: Service, store: Store) -> None:
    await tell(service, "Ana likes green tea with Otto.")
    await tell(service, "Ana moved to Lyon.", chat=OTHER_CHAT)
    await tell(service, "Ben likes coffee.", user=BEN)
    await read_all(service)
    await tell(service, "Ana still waits with Otto.")
    assert (await call(service, "POST", "/v1/forget", {"user_id": ANA, "run_id": CHAT}))[0] == 204
    left = await everything(store)
    assert "Otto" not in left and "green tea" not in left and CHAT not in left.split(BEN)[0]
    assert await recall(service, chats=(CHAT, OTHER_CHAT)) == ["Ana moved to Lyon."]
    assert (await call(service, "POST", "/v1/forget", {"user_id": ANA, "run_id": None}))[0] == 204
    assert ANA not in await everything(store)
    assert await recall(service, user=BEN) == ["Ben likes coffee."]
    await read_all(service)
    assert ANA not in await everything(store)


async def test_a_forget_while_the_facts_are_taken_out_wins(
    service: Service, store: Store, relay: Relay
) -> None:
    await tell(service, "Ana likes green tea.")
    relay.gate.clear()
    working = asyncio.create_task(service.step())
    await until(relay.reached)
    assert (await call(service, "POST", "/v1/forget", {"user_id": ANA, "run_id": CHAT}))[0] == 204
    relay.gate.set()
    assert await working
    assert await everything(store) == ""


async def test_words_wait_for_models_and_are_read_later(service: Service, relay: Relay) -> None:
    relay.embed_status = relay.chat_status = 503
    await tell(service, "Ana likes green tea.")
    assert await service.step()
    # The models are left alone for a while.
    assert not await service.step()
    assert (await call(service, "GET", "/v1/status"))[1] == {"models": False}
    assert await recall(service, "tea") == []
    relay.embed_status = relay.chat_status = 200
    service._away_until = 0
    await service.store.pool.execute("UPDATE turns SET due_at=now()")
    await read_all(service)
    assert (await call(service, "GET", "/v1/status"))[1] == {"models": True}
    assert await recall(service, "tea") == ["Ana likes green tea."]


async def test_waiting_for_models_is_logged_once(
    service: Service, relay: Relay, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    relay.embed_status = relay.chat_status = 503
    await tell(service, "Ana likes green tea.")
    for _ in range(3):
        service._away_until = 0
        await service.store.pool.execute("UPDATE turns SET due_at=now()")
        assert await service.step()
    assert caplog.text.count("Memory waits for its models (status 503)") == 1


async def test_recall_without_models_gives_the_newest(service: Service, relay: Relay) -> None:
    await tell(service, "Ana likes green tea.")
    await read_all(service)
    relay.embed_status = 502
    assert await recall(service, "tea") == ["Ana likes green tea."]


@pytest.mark.parametrize("answer", ["", "no json", "[]", '{"facts": []}', '{"memory": ["text"]}'])
async def test_an_unreadable_answer_is_tried_again_and_not_taken_for_nothing(
    service: Service, store: Store, relay: Relay, answer: str
) -> None:
    relay.answer = answer
    await tell(service, "Ana likes green tea.")
    assert await service.step()
    row = await store.pool.fetchrow("SELECT messages IS NOT NULL AS kept,attempts FROM turns")
    assert (row["kept"], row["attempts"]) == (True, 1)
    relay.answer = None
    await store.pool.execute("UPDATE turns SET due_at=now()")
    await read_all(service)
    assert await recall(service) == ["Ana likes green tea."]


async def test_a_turn_that_never_works_stops_holding_the_conversation_and_ends(
    service: Service, store: Store, relay: Relay
) -> None:
    relay.answer = "no json"
    await tell(service, "Ana likes green tea.")
    for _ in range(3):
        await store.pool.execute("UPDATE turns SET due_at=now()")
        assert await service.step()
    relay.answer = None
    await tell(service, "Ana moved to Lyon.")
    assert await service.step()
    assert await recall(service) == ["Ana moved to Lyon."]
    relay.answer = "no json"
    for _ in range(6):
        await store.pool.execute("UPDATE turns SET due_at=now()")
        assert await service.step()
    assert "green tea" not in await everything(store)


async def test_turns_of_one_conversation_are_read_in_order(service: Service, store: Store) -> None:
    await tell(service, "First.")
    await tell(service, "Second.")
    await tell(service, "Elsewhere.", chat=OTHER_CHAT)
    first, elsewhere = await store.take(), await store.take()
    assert first is not None and first.messages[0]["content"] == "First."
    assert elsewhere is not None and elsewhere.messages[0]["content"] == "Elsewhere."
    assert await store.take() is None


async def test_a_new_embedding_model_makes_the_vectors_again(
    service: Service, store: Store, relay: Relay
) -> None:
    await tell(service, "Ana likes green tea.")
    await tell(service, "Ana moved to Lyon.", at=MONDAY + timedelta(days=1))
    await read_all(service)
    await service.keep()
    relay.model, relay.size = "model-two", 768
    # Until then the newest facts are given, and vectors of two sizes are never compared.
    assert await recall(service, "tea", limit=1) == ["Ana moved to Lyon."]
    await service.keep()
    assert await store.pool.fetchval("SELECT array_agg(DISTINCT model) FROM facts") == ["model-two"]
    assert await recall(service, "green tea", limit=1) == ["Ana likes green tea."]
    asked = len(relay.embedded)
    await service.keep()
    assert len(relay.embedded) == asked


async def test_words_are_not_kept_for_ever(service: Service, store: Store) -> None:
    await tell(service, "Ana likes green tea.")
    await store.pool.execute("UPDATE turns SET received_at=now()-interval '8 days'")
    await service.keep()
    assert await everything(store) == ""


async def test_the_model_is_told_the_day_the_words_were_said(
    service: Service, relay: Relay
) -> None:
    await tell(service, "I saw Otto yesterday.")
    await read_all(service)
    assert "The new messages were said on 2026-06-01." in relay.prompts[0]


async def test_nobody_gets_in_without_the_key(service: Service) -> None:
    body = {"user_id": ANA, "run_id": None}
    for key in (None, "", "x" * 32, KEY + "x"):
        assert (await call(service, "POST", "/v1/forget", body, key))[0] == 401
        assert (await call(service, "GET", "/v1/status", None, key))[0] == 401
    assert (await call(service, "GET", "/health", None, None))[0] == 200


@pytest.mark.parametrize(
    "path",
    ["/", "/docs", "/openapi.json", "/configure", "/reset", "/memories", "/auth/register"],
)
async def test_mem0s_own_routes_do_not_exist(service: Service, path: str) -> None:
    for method in ("GET", "POST", "DELETE"):
        assert (await call(service, method, path))[0] == 404


@pytest.mark.parametrize(
    "change",
    [
        {"user_id": "ana@example.com"},
        {"user_id": ANA + "\n"},
        {"run_id": None},
        {"messages": []},
        {"messages": [{"role": "system", "content": "x", "at": MONDAY.isoformat()}]},
        {"messages": [{"role": "user", "content": "x", "at": "2026-06-01T09:00:00"}]},
        {"extra": 1},
    ],
)
async def test_a_request_it_does_not_know_is_refused(
    service: Service, store: Store, change: dict[str, object]
) -> None:
    messages = [{"role": "user", "content": "Ana", "at": MONDAY.isoformat()}]
    body = {"user_id": ANA, "agent_id": BOT, "run_id": CHAT, "messages": messages} | change
    assert await call(service, "POST", "/v1/turns", body) == (400, b"")
    assert await everything(store) == ""


async def test_a_body_that_is_too_large_is_refused(service: Service) -> None:
    assert (await call(service, "POST", "/v1/turns", b" " * (8 * 1024 * 1024 + 1)))[0] == 413


async def test_the_log_holds_nothing_that_was_said(
    service: Service, relay: Relay, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    relay.answer = "Ana likes green tea, and this is no JSON"
    await tell(service, "Ana likes green tea.")
    await read_all(service)
    relay.answer = None
    await service.store.pool.execute("UPDATE turns SET due_at=now()")
    await read_all(service)
    await recall(service, "green tea")
    assert "A turn was not read" in caplog.text
    assert "tea" not in caplog.text and KEY not in caplog.text


def test_long_messages_are_read_in_parts() -> None:
    long = {"role": "user", "content": "x" * 130_000, "at": ""}
    short = {"role": "assistant", "content": "y", "at": ""}
    groups = parts([long, short])
    assert [sum(len(piece["content"]) for piece in group) for group in groups] == [
        60_000,
        60_000,
        10_001,
    ]
