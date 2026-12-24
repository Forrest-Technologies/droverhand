"""Search by meaning: what is indexed, who finds it, and what a bot is given of it.

Without the vector extension these run on a stand-in for it. What only the extension itself can
show is in test_vector_extension_postgres.py."""

import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

import asyncpg
import pytest
from embedding_space import (
    EVERYONE,
    Embeddings,
    add_bot,
    add_connection,
    add_member,
    add_message,
    add_model,
    add_note,
    add_person,
    add_run,
    add_space,
    add_thread,
    embedding_server,
    stand_in_for_the_extension,
)
from test_run_shaping_postgres import _chunks, _events, _world

from drover.agents import ToolOutcome
from drover.data import DatabasePool, TenantContext, TenantScope, tenant_scope_is_open
from drover.meaning.index import IndexState, keep_index, read_state
from drover.meaning.indexer import MeaningIndexer
from drover.meaning.limits import SearchLimits
from drover.meaning.passages import MAX_PASSAGES, PASSAGE_CHARACTERS, passages
from drover.meaning.search import NOTE, prepare, run
from drover.models.embeddings import EmbeddingOptions, EmbeddingService
from drover.policy import DEFAULT, Policy
from drover.providers import ProviderConfig
from drover.providers.embeddings import EmbeddingRequest, EmbeddingResult, embed_compatible
from drover.providers.failures import NO_RETRIES, Retries
from drover.worker.ledger import Claim
from drover.worker.tools import Governor

INVOICES = ("invoice", "bill", "logo at the top")
HOLIDAY = ("holiday", "beach")


async def _embed_outside_a_scope(
    config: ProviderConfig, request: EmbeddingRequest, retries: Retries
) -> EmbeddingResult:
    assert not tenant_scope_is_open()
    return await embed_compatible(config, request, retries)


@dataclass
class Space:
    """A space whose admin marked a model that makes embeddings."""

    database: asyncpg.Connection
    pool: DatabasePool
    served: Embeddings
    owner: UUID
    id: UUID
    connection: UUID
    bot: UUID
    policy: Policy = field(default_factory=lambda: DEFAULT)

    @property
    def service(self) -> EmbeddingService:
        return EmbeddingService(
            self.pool,
            None,
            self.policy,
            EmbeddingOptions(batch_size=4),
            {"openai_compatible": _embed_outside_a_scope},
            NO_RETRIES,
        )

    async def choose(self, model: str) -> None:
        """What the model settings do when an admin marks this one model as making embeddings."""
        await self.database.execute(
            """UPDATE model_catalog SET operator_capabilities=
                 CASE WHEN model=$2 THEN '{"embeddings":true}'::jsonb END WHERE space_id=$1""",
            self.id,
            model,
        )
        async with self.scope().begin() as work:
            await keep_index(work, self.id)
            await work.commit()

    def scope(self) -> TenantScope:
        return TenantScope(self.pool.raw_pool, TenantContext(self.id, self.owner))

    async def index(self) -> None:
        await self.database.execute("UPDATE memory_indexes SET due_at=now()")
        await MeaningIndexer(self.pool, self.policy, self.service).sweep()

    async def state(self) -> IndexState:
        async with self.scope().begin() as work:
            return await read_state(work, self.id, self.policy)

    async def ask(self, claim: Claim, query: str) -> ToolOutcome:
        async with claim.begin(self.pool) as work:
            search = await prepare(work, claim, self.policy, {"query": query})
        if isinstance(search, ToolOutcome):
            return search
        outcome, tainted = await run(self.pool, self.service, claim, search)
        assert not tainted
        return outcome

    async def found(self, claim: Claim, query: str) -> list[str]:
        outcome = await self.ask(claim, query)
        assert not outcome.is_error, outcome
        return [str(row["text"]) for row in _rows(outcome)]


def _rows(outcome: ToolOutcome) -> list[Mapping[str, Any]]:
    result = outcome.result
    assert isinstance(result, dict)
    assert result["note"] == NOTE
    return cast("list[Mapping[str, Any]]", result["results"])


@asynccontextmanager
async def _space(
    database: asyncpg.Connection, pool: DatabasePool, settings: dict[str, object] | None = None
) -> AsyncIterator[Space]:
    await stand_in_for_the_extension(database)
    async with embedding_server(INVOICES, HOLIDAY) as served:
        owner = await add_person(database)
        space = await add_space(database, owner, settings)
        connection = await add_connection(database, space, served.url)
        await add_model(
            database,
            space,
            connection,
            "first",
            pricing={"input_per_million": 1, "currency": "USD"},
        )
        await add_model(database, space, connection, "second")
        bot = await add_bot(database, space, connection, owner)
        await database.execute(
            "UPDATE bots SET memory_settings='{\"enabled\":true}' WHERE id=$1", bot
        )
        world = Space(database, pool, served, owner, space, connection, bot)
        await world.choose("first")
        yield world


def test_a_long_text_is_cut_at_the_ends_of_paragraphs_and_words() -> None:
    assert passages("  \n ") == []
    assert passages("Short.") == [(0, 6)]
    first, second = "a" * 1000, "b" * 1000
    assert passages(f"{first}\n\n{second}") == [(0, 1002), (1002, 1000)]
    words = "word " * 1000
    cuts = passages(words)
    assert "".join(words[start : start + length] for start, length in cuts) == words
    assert all(length <= PASSAGE_CHARACTERS for _, length in cuts)
    assert all(words[start : start + 5] == "word " for start, _ in cuts)
    assert len(passages("x" * PASSAGE_CHARACTERS * (MAX_PASSAGES + 5))) == MAX_PASSAGES


async def test_returns_top_relevant_notes_and_past_messages_within_bounds_and_never_crosses_audience(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _space(database, app_pool) as space:
        ana, ben = space.owner, await add_person(database)
        await add_member(database, space.id, ben)
        march = await add_thread(database, space.id, space.bot, ana, title="Layout")
        said = await add_message(database, march, "We put the logo at the top, in green.")
        await add_message(database, march, "Book the beach house for June.", role="assistant")
        await add_message(
            database,
            await add_thread(database, space.id, space.bot, ben),
            "Ben never pays a bill on time.",
        )
        await add_message(
            database,
            await add_thread(database, space.id, space.bot, ben, shared=True, title="Team"),
            "Everyone: the bill goes out on Friday.",
        )
        other_bot = await add_bot(database, space.id, space.connection, ana)
        await add_message(
            database,
            await add_thread(database, space.id, other_bot, ana),
            "Another bot was told about a bill.",
        )
        elsewhere = await add_space(database, ana)
        there = await add_connection(database, elsewhere, space.served.url)
        await add_message(
            database,
            await add_thread(
                database, elsewhere, await add_bot(database, elsewhere, there, ana), ana
            ),
            "Another space holds a bill too.",
        )
        await add_note(database, space.id, ana, space.bot, "Wants every bill as a PDF.")
        await add_note(database, space.id, ben, space.bot, "Ben splits each bill.")
        await add_note(database, space.id, ana, None, "Pays each bill by card.")
        await space.index()

        today = await add_thread(database, space.id, space.bot, ana)
        claim = await add_run(database, today, ana)
        outcome = await space.ask(claim, "What did we decide about the invoice?")
        rows = _rows(outcome)
        # No row shares a word that carries the meaning with the question.
        assert {row["text"] for row in rows[:4]} == {
            "We put the logo at the top, in green.",
            "Everyone: the bill goes out on Friday.",
            "Wants every bill as a PDF.",
            "Pays each bill by card.",
        }
        assert [row["text"] for row in rows[4:]] == ["Book the beach house for June."]
        by_text = {row["text"]: row for row in rows}
        found = by_text["We put the logo at the top, in green."]
        assert (found["conversation"], found["thread_id"], found["message_id"]) == (
            "Layout",
            str(march),
            str(said),
        )
        assert (found["from"], found["said_by"]) == ("conversation", "person")
        assert datetime.fromisoformat(found["at"]).tzinfo is not None
        assert set(by_text["Pays each bill by card."]) == {"text", "at", "from"}

        # Ben has his own rows and what everyone sees. A note for every bot is found by each one.
        theirs = await add_run(database, await add_thread(database, space.id, space.bot, ben), ben)
        assert set(await space.found(theirs, "the invoice")) == {
            "Ben never pays a bill on time.",
            "Everyone: the bill goes out on Friday.",
            "Ben splits each bill.",
        }
        second = await add_run(database, await add_thread(database, space.id, other_bot, ana), ana)
        await database.execute(
            "UPDATE bots SET memory_settings='{\"enabled\":true}' WHERE id=$1", other_bot
        )
        assert set(await space.found(second, "the invoice")) == {
            "Another bot was told about a bill.",
            "Pays each bill by card.",
        }
        # What was said in private stays out of a conversation others can read.
        shared = await add_thread(database, space.id, space.bot, ana, shared=True)
        assert await space.found(await add_run(database, shared, ana), "the invoice") == [
            "Everyone: the bill goes out on Friday."
        ]

        # The space lowers the number of passages and the bot lowers their length.
        await database.execute(
            "UPDATE spaces SET settings='{\"max_memory_search_results\":3}' WHERE id=$1", space.id
        )
        assert len(await space.found(claim, "the invoice")) == 3
        await database.execute(
            """UPDATE bots SET memory_settings='{"enabled":true,"max_search_characters":30}'
                WHERE id=$1""",
            space.bot,
        )
        short = await space.found(claim, "the invoice")
        assert sum(map(len, short)) == 30
        # A bot that keeps no notes is given none.
        await database.execute("UPDATE bots SET memory_settings='{}' WHERE id=$1", space.bot)
        assert "Wants every bill as a PDF." not in await space.found(claim, "the invoice")

        # The question itself is no answer: this run began with it.
        asked = await add_message(database, today, "What did we decide about the invoice?")
        await database.execute(
            "UPDATE runs SET trigger_message_id=$2 WHERE id=$1", claim.run, asked
        )
        await space.index()
        assert "What did we decide about the invoice?" not in await space.found(claim, "invoice")


async def test_a_removed_message_is_no_longer_found(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _space(database, app_pool) as space:
        thread = await add_thread(database, space.id, space.bot, space.owner)
        kept = await add_message(database, thread, "The bill is due in May.")
        gone = await add_message(database, thread, "The bill was 40 euros.")
        withheld = await add_message(database, thread, "The bill had a secret.")
        long = await add_message(database, thread, "bill " * 900)
        note = await add_note(database, space.id, space.owner, space.bot, "Files each bill.")
        await space.index()
        assert await database.fetchval(
            "SELECT count(*) FROM memory_vectors WHERE message_id=$1", long
        ) == len(passages("bill " * 900))
        claim = await add_run(
            database, await add_thread(database, space.id, space.bot, space.owner), space.owner
        )
        assert len(await space.found(claim, "invoice")) == 5

        async with space.scope().begin() as work:
            await work.connection.execute(
                """UPDATE messages SET deleted_at=now(),shelved_at=now(),parts='[]'
                    WHERE id=$1""",
                gone,
            )
            await work.connection.execute("UPDATE messages SET withheld=true WHERE id=$1", withheld)
            await work.connection.execute("DELETE FROM memories WHERE id=$1", note)
            # A changed message is found by its new words only, once they are read.
            await work.connection.execute(
                """UPDATE messages SET parts='[{"type":"text","text":"Off to the beach."}]'
                    WHERE id=$1""",
                long,
            )
            await work.commit()
        assert await space.found(claim, "invoice") == ["The bill is due in May."]
        left = await database.fetch("SELECT DISTINCT message_id FROM memory_vectors")
        assert {row["message_id"] for row in left} == {kept, long}
        await space.index()
        assert await space.found(claim, "holiday") == [
            "Off to the beach.",
            "The bill is due in May.",
        ]
        await database.execute("DELETE FROM messages WHERE thread_id=$1", thread)
        assert await database.fetchval("SELECT count(*) FROM memory_vectors") == 0


async def test_no_tenant_scope_is_open_during_an_embedding_call(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _space(database, app_pool) as space:
        thread = await add_thread(database, space.id, space.bot, space.owner)
        texts = [f"Bill number {number}." for number in range(9)]
        for text in texts:
            await add_message(database, thread, text)
        # The embedder these tests use refuses a call made inside a scope.
        await space.index()
        assert sorted(space.served.texts) == texts
        assert [len(cast("list[str]", request["input"])) for request in space.served.requests] == [
            4,
            4,
            1,
        ]
        claim = await add_run(database, thread, space.owner)
        assert len(await space.found(claim, "invoice")) == 9
        # With nothing waiting, a pass asks for no space's text and calls no model.
        calls = len(space.served.requests)
        assert (await space.state()).sentence == "Search index: up to date."
        await space.index()
        assert len(space.served.requests) == calls


async def test_a_changed_embedding_model_reindexes(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _space(database, app_pool, {"max_indexed_messages": 3}) as space:
        thread = await add_thread(database, space.id, space.bot, space.owner)
        await add_message(database, thread, "The first bill.")
        await space.index()
        claim = await add_run(database, thread, space.owner)
        assert await space.found(claim, "invoice") == ["The first bill."]

        await space.choose("second")
        assert (await space.state()).sentence == "Search index: older messages are being added."
        assert await space.found(claim, "invoice") == []
        for number in range(4):
            await add_message(database, thread, f"Bill {number}.")
        await space.index()
        assert {request["model"] for request in space.served.requests[-2:]} == {"second"}
        # The space keeps its three newest messages indexed, so the oldest are not read again.
        assert set(await space.found(claim, "invoice")) == {"Bill 1.", "Bill 2.", "Bill 3."}
        await add_message(database, thread, "Bill 4.")
        assert (await space.state()).sentence == "Search index: 1 message waiting."
        await space.index()
        assert set(await space.found(claim, "invoice")) == {"Bill 2.", "Bill 3.", "Bill 4."}
        assert await database.fetchval("SELECT count(*) FROM messages") == 6

        await space.choose("none of them")
        assert (await space.state()).sentence == (
            "Search by meaning is off: no model connection offers embeddings."
        )
        assert await database.fetchval("SELECT count(*) FROM memory_vectors") == 0


async def test_a_model_that_fails_is_asked_again_later_and_a_bad_text_holds_up_no_other(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _space(database, app_pool) as space:
        ben = await add_person(database)
        await add_member(database, space.id, ben)
        thread = await add_thread(database, space.id, space.bot, space.owner)
        for text in ("One bill.", "A bill the model refuses.", "Two bills."):
            await add_message(database, thread, text)
        await add_note(database, space.id, space.owner, None, "Pays a bill at once.")
        await add_message(
            database,
            await add_thread(database, space.id, space.bot, ben, shared=True),
            "A bill for everyone.",
        )
        space.served.refuse = 503
        await space.index()
        index = await database.fetchrow(
            "SELECT failures,problem,due_at>now()+interval '30 seconds' AS later FROM memory_indexes"
        )
        assert index is not None and tuple(index) == (1, "unreachable", True)
        assert (await space.state()).sentence == (
            "Search index: 5 messages waiting. The model made no embeddings when last asked."
        )
        assert await database.fetchval("SELECT count(*) FROM usage_records") == 0

        space.served.refuse, space.served.refuse_text = None, "refuses"
        await space.index()
        assert (await space.state()).sentence == "Search index: up to date."
        claim = await add_run(database, thread, space.owner)
        assert set(await space.found(claim, "invoice")) == {
            "One bill.",
            "Two bills.",
            "Pays a bill at once.",
            "A bill for everyone.",
        }
        # The spend of indexing has no run. It counts to the bot, and to a person when private.
        spent = await database.fetch(
            """SELECT principal_user_id,bot_id,sum(input_tokens) AS tokens,sum(cost) AS cost
                 FROM usage_records WHERE run_id IS NULL AND root_run_id IS NULL
                GROUP BY 1,2 ORDER BY 1 NULLS FIRST"""
        )
        assert [(row["principal_user_id"], row["bot_id"]) for row in spent] == [
            (None, space.bot),
            (space.owner, space.bot),
        ]
        # Each text costs 10 tokens at 1 dollar a million: here one shared message.
        assert (spent[0]["tokens"], float(spent[0]["cost"])) == (10, 0.00001)
        assert EVERYONE not in {row["principal_user_id"] for row in spent}


async def test_a_run_searches_and_the_card_shows_what_was_found(
    database: asyncpg.Connection, app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A computer without time zone data cannot read a period, which is not what this is about.
    monkeypatch.setattr("drover.runs.usage.since", lambda *_: datetime.now(UTC) - timedelta(days=1))

    def answer(body: dict[str, Any]) -> Any:
        offered = {tool["function"]["name"] for tool in body.get("tools") or []}
        if "memory_search" in offered and body["messages"][-1]["role"] != "tool":
            call = {
                "index": 0,
                "id": "call-1",
                "type": "function",
                "function": {"name": "memory_search", "arguments": '{"query":"the invoice"}'},
            }
            return _chunks({"role": "assistant", "tool_calls": [call]}, "tool_calls")
        return _chunks({"role": "assistant", "content": "Done"}, "stop")

    async with (
        embedding_server(INVOICES, HOLIDAY) as served,
        _world(database, app_pool) as world,
    ):
        world.reply[0] = answer
        client, prefix = world.client, world.prefix

        async def state() -> dict[str, Any]:
            shown = await client.get(prefix + "/memory-search")
            assert shown.status_code == 200
            rows = (await client.get(prefix + "/status")).json()["rows"]
            row = next(row for row in rows if row["name"] == "Search by meaning")
            assert row["summary"] == shown.json()["sentence"]
            return {**shown.json(), "row": row}

        def offered() -> bool:
            return "memory_search" in {
                tool["function"]["name"] for tool in world.called[-1]["tools"]
            }

        if not await database.fetchval("SELECT to_regtype('public.vector') IS NOT NULL"):
            missing = await state()
            assert missing["sentence"] == (
                "Search by meaning is off: this database does not have the vector extension."
            )
            assert missing["row"]["guide"] == "search-by-meaning"
        await stand_in_for_the_extension(database)
        assert (await state())["state"] == "no_model"

        old = (await client.post(f"{prefix}/bots/{world.bot}/threads", json={})).json()["id"]
        run_id = await world.run(old, "We put the logo at the top.\nIn green.")
        assert (await world.status(run_id))["status"] == "completed" and not offered()

        connection = await add_connection(database, world.space, served.url)
        settings = f"{prefix}/model-connections/{connection}/model-settings"
        marked = await client.put(
            settings, json={"model": "embedder", "capabilities": {"embeddings": True}}
        )
        assert marked.status_code == 200, marked.text
        assert marked.json()["capabilities"]["embeddings"] is True
        assert (await state())["state"] == "filling"
        indexer = MeaningIndexer(
            app_pool, DEFAULT, EmbeddingService(app_pool, world.vault, DEFAULT, retries=NO_RETRIES)
        )
        await indexer.sweep()
        shown = await state()
        assert (shown["sentence"], shown["row"]["state"]) == ("Search index: up to date.", "ok")
        assert (shown["connectionId"], shown["model"]) == (str(connection), "embedder")

        # The space's totals hold the spend of indexing. The list of runs has nothing to add it to.
        period = {"period": "7d", "zone": "UTC"}
        (spent,) = (await client.get(f"{prefix}/usage", params=period)).json()["crew"]
        in_runs = await database.fetchval(
            "SELECT sum(input_tokens) FROM usage_records WHERE run_id IS NOT NULL"
        )
        indexing = await database.fetchval(
            "SELECT sum(input_tokens) FROM usage_records WHERE run_id IS NULL"
        )
        assert indexing > 0 and spent["own"]["inputTokens"] == in_runs + indexing
        listed = await client.get(f"{prefix}/usage/bots/{world.bot}/runs", params=period)
        assert sum(row["usage"]["inputTokens"] for row in listed.json()["runs"]) == in_runs
        assert listed.json()["unopened"] is None

        new = (await client.post(f"{prefix}/bots/{world.bot}/threads", json={})).json()["id"]
        run_id = await world.run(new, "What did we decide?")
        assert (await world.status(run_id))["status"] == "completed" and offered()
        told = json.loads(world.called[-1]["messages"][-1]["content"])
        assert told["note"] == NOTE and told["query"] == "the invoice"
        assert told["results"][0]["text"] == "We put the logo at the top.\nIn green."
        assert told["results"][0]["thread_id"] == old
        (completed,) = await _events(database, run_id, "tool.completed")
        card = json.loads(completed["preview"])
        assert card["query"] == "the invoice"
        assert card["results"][0]["text"] == "We put the logo at the top."
        assert card["results"][0]["message_id"] == told["results"][0]["message_id"]
        assert not await database.fetchval("SELECT tainted FROM runs WHERE id=$1", run_id)
        # The question's tokens are the run's own. The model here has no price.
        assert await database.fetchval(
            """SELECT count(*) FROM usage_records
                WHERE run_id=$1 AND model='embedder' AND input_tokens=10 AND cost IS NULL""",
            run_id,
        )

        person = await database.fetchval("SELECT id FROM users")
        held = await add_run(database, UUID(new), person)
        off = Policy.resolve(overrides={"AllowMemorySearch": "false"})
        for policy in (DEFAULT, off):
            async with held.begin(app_pool) as work:
                grants = await Governor(app_pool, held, policy).grants(work)
            assert ("memory_search" in grants) is (policy is DEFAULT)
        await database.execute("DELETE FROM runs WHERE id=$1", held.run)

        # Words that came from outside taint the run that finds them.
        await database.execute(
            "UPDATE messages SET tainted=true WHERE id=$1::uuid", card["results"][0]["message_id"]
        )
        run_id = await world.run(new, "And again?")
        assert await database.fetchval("SELECT tainted FROM runs WHERE id=$1", run_id)

        # The model that made the vectors goes with its connection, and so do they.
        assert (await client.delete(f"{prefix}/model-connections/{connection}")).status_code == 204
        assert (await state())["state"] == "no_model"
        assert await database.fetchval("SELECT count(*) FROM memory_vectors") == 0


async def test_a_server_with_the_rule_off_says_so_and_refuses_a_search(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _space(database, app_pool) as space:
        space.policy = Policy.resolve(overrides={"AllowMemorySearch": "false"})
        thread = await add_thread(database, space.id, space.bot, space.owner)
        await add_message(database, thread, "One bill.")
        assert (await space.state()).sentence == "Search by meaning is turned off on this server."
        refused = await space.ask(await add_run(database, thread, space.owner), "invoice")
        assert refused == ToolOutcome({"error": "Search by meaning is off in this space."}, True)


@pytest.mark.parametrize(
    ("setting", "expected"),
    [({}, (10, 20000)), ({"max_memory_search_results": 500}, (10, 20000))],
)
def test_a_space_lowers_a_limit_and_never_raises_it(
    setting: dict[str, object], expected: tuple[int, int]
) -> None:
    limits = SearchLimits.resolve(DEFAULT, json.dumps(setting), '{"max_search_results":0}')
    assert (limits.results, limits.characters) == expected
