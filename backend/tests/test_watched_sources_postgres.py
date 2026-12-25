"""A person's calendar and mail are looked at with their own sign-in, by themselves, until they stop it
(#2094)."""

from __future__ import annotations

import copy
import json
import sys
from collections.abc import AsyncIterator, Mapping
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from aiohttp import web
from test_one_lead_postgres import _bot, _served
from test_schedules_postgres import _add_person, _seed

from drover.accounts.credentials import Identity
from drover.awareness import sources
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.mcp import oauth
from drover.mcp.service import McpConnections
from drover.mcp.source import tool_sessions
from drover.policy import Policy
from drover.schedules.contracts import UpdateInitiativeRequest
from drover.schedules.dispatch import InitiativeDispatcher
from drover.schedules.service import Access, Initiative
from drover.threads.service import Threads
from drover.vault import Vault

CONFORMANCE = str(Path(__file__).parent / "conformance")
if CONFORMANCE not in sys.path:
    sys.path.insert(0, CONFORMANCE)

from tool_server import (
    ServerGeneration,
    ToolServer,
    ToolServerSignIn,
    ToolServerSpec,
)

FIXTURES = Path(__file__).parent / "fixtures" / "adapters" / "watched-sources"
POLICY = Policy.resolve(overrides={"AllowPrivateAddresses": "true"})
_ACCOUNT: ContextVar[str] = ContextVar("account")


class Accounts(ToolServer):
    """A stand-in that keeps a calendar and a mailbox for each sign-in and notes who was read."""

    def __init__(self, spec: ToolServerSpec) -> None:
        super().__init__(spec)
        self.answers: dict[tuple[str, str], dict[str, Any]] = {}
        self.read: list[tuple[str, str]] = []
        self.failing = False

    async def _serve(self, request: web.Request) -> web.StreamResponse:
        _ACCOUNT.set(request.headers.get("X-Account", ""))
        return await super()._serve(request)

    async def _call(self, name: object, arguments: dict[str, Any]) -> dict[str, object]:
        account = _ACCOUNT.get()
        self.read.append((account, str(name)))
        if self.failing:
            return {"result": {"content": [{"type": "text", "text": "No."}], "isError": True}}
        answer = self.answers[account, str(name)]
        return {
            "result": {
                "content": [{"type": "text", "text": json.dumps(answer)}],
                "structuredContent": answer,
            }
        }


def _mail(newest: datetime) -> dict[str, Any]:
    """The sample mailbox, its newest thread at this time."""
    answer: dict[str, Any] = json.loads((FIXTURES / "mail_answer.json").read_text())["answer"]
    for number, thread in enumerate(answer["threads"]):
        thread["messages"][0]["date"] = f"{newest - timedelta(hours=number):%Y-%m-%dT%H:%M:%SZ}"
    return answer


def _calendar(today: datetime) -> dict[str, Any]:
    """The sample calendar, moved so that its first day is tomorrow."""
    text = (FIXTURES / "calendar_answer.json").read_text()
    for day in range(28, 32):
        text = text.replace(f"2026-12-{day}", f"{today + timedelta(days=day - 27):%Y-%m-%d}")
    text = text.replace("2027-01-01", f"{today + timedelta(days=5):%Y-%m-%d}")
    text = text.replace("2027-01-02", f"{today + timedelta(days=6):%Y-%m-%d}")
    answer: dict[str, Any] = json.loads(text)["answer"]
    return answer


class World:
    def __init__(
        self,
        database: asyncpg.Connection[Any],
        pool: DatabasePool,
        server: Accounts,
        access: Access,
        bot: UUID,
    ) -> None:
        self.database, self.pool, self.server = database, pool, server
        self.access, self.bot = access, bot
        self.vault = Vault([b"w" * 32])

    async def connect(self, tool: str = "search_threads", *, scope: str = "per_user") -> UUID:
        """A connection to the stand-in with one read tool the lead may use. Returns the tool."""
        connection, found = uuid4(), uuid4()
        await self.database.execute(
            """INSERT INTO tool_connections
               (id,space_id,name,slug,url,transport,auth_kind,credential_scope,trust,status,protocol_mode)
               VALUES($1,$2,$3,$3,$4,'streamable_http','header',$5,'untrusted','ready','session_only')""",
            connection,
            self.access.space_id,
            f"sample-{connection.hex[:8]}",
            self.server.url,
            scope,
        )
        await self.database.execute(
            """INSERT INTO tools(id,space_id,source_kind,tool_connection_id,name,description,input_schema,
               definition_hash,sensitivity,state,first_seen_at,last_seen_at)
               VALUES($1,$2,'mcp',$3,$4,'Reads.','{}','one','read','available',now(),now())""",
            found,
            self.access.space_id,
            connection,
            tool,
        )
        await self.grant(self.bot, found)
        return found

    async def grant(self, bot: UUID, tool: UUID) -> None:
        await self.database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state)
               VALUES($1,$2,$3,'allow','current')""",
            self.access.space_id,
            bot,
            tool,
        )

    async def sign_in(self, tool: UUID, user: UUID, account: str) -> None:
        secret = uuid4()
        value = json.dumps({"name": "X-Account", "value": account})
        await self.database.execute(
            """INSERT INTO secrets(id,space_id,audience_user_id,kind,ciphertext,created_by_user_id)
               VALUES($1,$2,$3,'tool_header',$4,$5)""",
            secret,
            self.access.space_id,
            user,
            self.vault.seal(self.access.space_id, secret, user, "tool_header", value),
            self.access.user_id,
        )
        await self.database.execute(
            """INSERT INTO tool_connection_credentials
               (id,space_id,audience_user_id,tool_connection_id,secret_id,status)
               SELECT $1,$2,$3,tool_connection_id,$4,'active' FROM tools WHERE id=$5""",
            uuid4(),
            self.access.space_id,
            user,
            secret,
            tool,
        )

    async def lead(self, user: UUID, bot: UUID) -> None:
        await self.database.execute(
            """INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,level,quiet_hours,
                 zone_known,introduced_at,events_seen_at)
               VALUES($1,$2,$3,'act','{"start":"00:00","end":"00:00","time_zone":"UTC"}',true,now(),now())""",
            self.access.space_id,
            bot,
            user,
        )

    async def check(self) -> int:
        """The next check of everyone, long enough after the last pass."""
        await self.database.execute("UPDATE runs SET status='completed' WHERE trigger='initiative'")
        await self.database.execute(
            """UPDATE person_initiative SET next_check_at=now()-interval '1 minute',
               last_pass_at=last_pass_at-interval '2 hours'"""
        )
        return await InitiativeDispatcher(self.pool, POLICY, vault=self.vault).run_due()

    async def happened(self) -> list[tuple[str, str]]:
        rows = await self.database.fetch(
            "SELECT kind,reference FROM awareness_events ORDER BY created_at,id"
        )
        return [(row["kind"], row["reference"]) for row in rows]

    async def said(self) -> list[tuple[str, str]]:
        rows = await self.database.fetch(
            "SELECT ref,text FROM initiative_outreach ORDER BY created_at"
        )
        return [(row["ref"], row["text"]) for row in rows]

    def reply(self, account: str, number: int) -> None:
        """One new message in one thread of this account's mailbox."""
        answer = copy.deepcopy(self.server.answers[account, "search_threads"])
        thread = answer["threads"][number]
        thread["messages"][0] |= {
            "id": uuid4().hex,
            "date": f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}",
        }
        self.server.answers[account, "search_threads"] = answer


def _known(monkeypatch: pytest.MonkeyPatch) -> None:
    """The descriptions as they are, for a server on this machine."""
    local = tuple(reader.model_copy(update={"host": "127.0.0.1"}) for reader in sources.readers())
    monkeypatch.setattr(sources, "readers", lambda: local)


@pytest.fixture
async def world(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[World]:
    _known(monkeypatch)
    access, bot = await _seed(database)
    await database.execute(
        "INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance) VALUES($1,$2,$2,0)",
        access.space_id,
        bot,
    )
    async with Accounts(ToolServerSpec(ServerGeneration.SESSION_BASED)) as server:
        now = datetime.now(UTC)
        for account in ("first", "second"):
            server.answers[account, "search_threads"] = _mail(now - timedelta(minutes=5))
            server.answers[account, "list_events"] = _calendar(now)
        found = World(database, app_pool, server, access, bot)
        await found.lead(access.user_id, bot)
        try:
            yield found
        finally:
            await tool_sessions().aclose()


async def test_a_reply_in_a_watched_mailbox_reaches_the_next_pass(world: World) -> None:
    tool = await world.connect()
    await world.sign_in(tool, world.access.user_id, "first")
    assert await world.check() == 0
    assert await world.happened() == [], "the first read raises nothing"
    assert await world.check() == 0
    world.reply("first", 17)
    assert await world.check() == 1
    assert await world.happened() == [("mail_changed", "mail:thread-17")]
    event = await world.database.fetchrow("SELECT * FROM awareness_events")
    assert event is not None
    assert event["tainted"] and event["run_id"] is not None and event["summary"] == "Feed order 17"
    kept = await world.database.fetchval("SELECT seen::text FROM watched_sources")
    assert "Feed order 17" in kept and "SECRET BODY" not in kept
    assert await world.check() == 0


async def test_a_moved_meeting_is_one_event_and_a_failed_read_none(world: World) -> None:
    tool = await world.connect("list_events")
    await world.sign_in(tool, world.access.user_id, "first")
    await world.check()
    answer = copy.deepcopy(world.server.answers["first", "list_events"])
    world.server.failing = True
    assert await world.check() == 0
    world.server.failing = False
    assert await world.check() == 0
    answer["events"][1]["start"]["dateTime"] = answer["events"][3]["start"]["dateTime"]
    world.server.answers["first", "list_events"] = answer
    assert await world.check() == 1
    assert await world.happened() == [("calendar_changed", "calendar:vet")]


async def test_only_an_allowed_reviewed_read_with_a_sign_in_of_ones_own_is_read(
    world: World,
) -> None:
    tool = await world.connect()
    await world.sign_in(tool, world.access.user_id, "first")
    shared = await world.connect(scope="space")
    await world.sign_in(shared, UUID(int=0), "second")
    refusals = (
        ("tool_grants", "effect='deny'", "effect='allow'"),
        ("tool_grants", "effect='ask'", "effect='allow'"),
        ("tool_grants", "review_state='needs_review'", "review_state='current'"),
        ("tools", "reviewed_definition='{}'", "reviewed_definition=NULL"),
        ("tools", "sensitivity='write'", "sensitivity='read'"),
        ("tools", "name='send_message'", "name='search_threads'"),
        ("person_initiative", """sources='["notes"]'""", """sources='["tool_reads"]'"""),
    )
    for table, change, undo in refusals:
        await world.database.execute(f"UPDATE {table} SET {change}")  # noqa: S608 - fixed text
        await world.check()
        assert world.server.read == [], change
        await world.database.execute(f"UPDATE {table} SET {undo}")  # noqa: S608 - fixed text
    await world.check()
    assert world.server.read == [("first", "search_threads")]


async def test_a_mailbox_is_read_for_the_person_who_signed_in_and_for_nobody_else(
    world: World,
) -> None:
    other = await _add_person(world.database, world.access.space_id, "member")
    await world.lead(other.user_id, world.bot)
    tool = await world.connect()
    await world.sign_in(tool, world.access.user_id, "first")
    await world.check()
    assert world.server.read == [("first", "search_threads")]
    await world.sign_in(tool, other.user_id, "second")
    await world.check()
    world.reply("first", 3)
    await world.check()
    rows = await world.database.fetch("SELECT audience_user_id,reference FROM awareness_events")
    assert [(row["audience_user_id"], row["reference"]) for row in rows] == [
        (world.access.user_id, "mail:thread-03")
    ]
    async with TenantScope(
        world.pool.raw_pool, TenantContext(world.access.space_id, other.user_id)
    ).begin() as work:
        seen = await work.connection.fetch("SELECT audience_user_id FROM watched_sources")
        assert [row["audience_user_id"] for row in seen] == [other.user_id]


async def test_the_person_is_told_once_what_is_looked_at(world: World) -> None:
    for name in ("search_threads", "list_events"):
        tool = await world.connect(name)
        await world.sign_in(tool, world.access.user_id, "first")
    await world.check()
    await world.check()
    [(ref, text)] = await world.said()
    assert ref == "watching:calendar,mail"
    assert text == (
        "I'm now checking your calendar and mail for changes. "
        "In your calendar I look at today and the next 7 days. "
        "In your mail I look at threads from the last 7 days, sent and received. "
        "I only keep the titles and times."
    )
    threads = Threads(world.pool, world.access.space_id, world.access.user_id)
    main = await world.database.fetchval("SELECT id FROM threads WHERE is_main")
    [message] = await threads.messages(main)
    card = message["outreach"]
    assert isinstance(card, dict)
    assert card["watching"] == [{"kind": "calendar", "on": True}, {"kind": "mail", "on": True}]
    assert not await world.database.fetchval(
        "SELECT EXISTS(SELECT FROM initiative_outreach WHERE push_at IS NOT NULL)"
    )


async def test_stopping_lasts_through_a_reconnect_and_a_new_lead(world: World) -> None:
    other = await _add_person(world.database, world.access.space_id, "member")
    await world.lead(other.user_id, world.bot)
    tool = await world.connect()
    await world.sign_in(tool, world.access.user_id, "first")
    await world.sign_in(tool, other.user_id, "second")
    space = f"/api/spaces/{world.access.space_id}/me/initiative"
    app = _served(world.pool, Identity(world.access.user_id, uuid4(), "stamp"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://owner.test"
    ) as mine:
        early = await mine.put(f"{space}/watched/mail", json={"on": False})
        assert early.status_code == 404, "nothing is looked at yet"
        await world.check()
        world.reply("first", 1)
        await world.database.execute("UPDATE person_initiative SET last_pass_at=now()")
        await InitiativeDispatcher(world.pool, POLICY, vault=world.vault).run_due()
        stopped = await mine.put(f"{space}/watched/mail", json={"on": False})
        assert stopped.json()["watched"] == [{"kind": "mail", "on": False}]
        assert await world.happened() == []
        world.server.read.clear()
        await world.check()
        assert world.server.read == [("second", "search_threads")], "only the other person's"

        # Signed out and connected again, as another connection with another tool.
        await world.database.execute("UPDATE tool_connections SET status='disabled'")
        again = await world.connect()
        await world.sign_in(again, world.access.user_id, "first")
        second = await _bot(world.database, world.access.space_id, "Second")
        await world.database.execute(
            """INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance)
               VALUES($1,$2,$2,0) ON CONFLICT DO NOTHING""",
            world.access.space_id,
            second,
        )
        await world.grant(second, again)
        moved = await mine.put(f"{space}/lead", json={"botId": str(second)})
        assert moved.json()["watched"] == [{"kind": "mail", "on": False}]
        world.server.read.clear()
        await world.check()
        assert world.server.read == []

        world.reply("first", 2)
        resumed = await mine.put(f"{space}/watched/mail", json={"on": True})
        assert resumed.json()["watched"] == [{"kind": "mail", "on": True}]
        assert await world.check() == 0, "it starts from now"
        world.reply("first", 4)
        await world.check()
    assert await world.happened() == [("mail_changed", "mail:thread-04")]
    assert [ref for ref, _ in await world.said()].count("watching:mail") == 2, "one a person"


async def test_what_a_check_read_before_a_stop_is_dropped(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = await world.connect()
    await world.sign_in(tool, world.access.user_id, "first")
    await world.check()
    world.reply("first", 5)
    read = InitiativeDispatcher._read_feed

    async def stopped_meanwhile(self: InitiativeDispatcher, feed: Any) -> Any:
        answer = await read(self, feed)
        await world.database.execute("UPDATE watched_sources SET stopped_at=now(),seen='{}'")
        return answer

    monkeypatch.setattr(InitiativeDispatcher, "_read_feed", stopped_meanwhile)
    assert await world.check() == 0
    assert await world.happened() == []
    assert await world.database.fetchval("SELECT seen::text FROM watched_sources") == "{}"


async def test_with_initiative_off_what_was_read_is_forgotten(world: World) -> None:
    tool = await world.connect()
    await world.sign_in(tool, world.access.user_id, "first")
    await world.check()
    settings = Initiative(world.pool, POLICY)
    found = (await settings.get_person(world.access, "UTC")).model_dump(
        include=set(UpdateInitiativeRequest.model_fields)
    )
    off = UpdateInitiativeRequest.model_validate(found | {"level": "off"})
    await settings.set_person(world.access, off)
    assert await world.database.fetchval("SELECT seen::text FROM watched_sources") == "{}"
    world.reply("first", 6)
    await settings.set_person(world.access, off.model_copy(update={"level": "act"}))
    assert await world.check() == 0
    assert await world.happened() == []


async def test_a_connection_that_is_gone_takes_what_was_read_with_it(world: World) -> None:
    tool = await world.connect()
    await world.sign_in(tool, world.access.user_id, "first")
    await world.check()
    await world.database.execute("UPDATE tool_connections SET status='disabled'")
    await world.check()
    assert await world.database.fetchval("SELECT count(*) FROM watched_sources") == 0


async def test_a_sign_in_that_ran_out_is_renewed_by_the_read(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A check may be the only use of a mailbox for days, so it cannot count on a chat to renew it."""
    spec = ToolServerSpec(
        ServerGeneration.SESSION_BASED, sign_in=ToolServerSignIn(token_lifetime=3600)
    )
    async with Accounts(spec) as server:
        redirect = "https://drover.example.test/oauth/mcp/callback"
        metadata = await oauth.discover_oauth(server.origin, allow_private_network=True)
        client = await oauth.register_client(
            metadata, redirect_uri=redirect, allow_private_network=True
        )
        attempt = oauth.begin_oauth(metadata, client_id=client.client_id, redirect_uri=redirect)
        tokens = await oauth.exchange_code(
            metadata,
            client_id=client.client_id,
            client_secret=None,
            redirect_uri=redirect,
            code=server.approve(attempt.authorization_url).code,
            verifier=attempt.verifier,
            allow_private_network=True,
        )
        server.answers["", "search_threads"] = _mail(datetime.now(UTC))
        tool = await world.connect()
        connection = await world.database.fetchval(
            "UPDATE tool_connections SET auth_kind='oauth',url=$1,oauth=$2::jsonb RETURNING id",
            server.url,
            json.dumps({"issuer": server.origin, "clientId": client.client_id}),
        )
        assert tool is not None
        person = world.access.user_id
        assert await McpConnections(world.pool, world.vault, POLICY).store_oauth_tokens(
            world.access.space_id, person, connection, person, dict(tokens)
        )
        server.expire_access_tokens()
        await world.check()
        assert (server.refreshes, server.read) == (1, [("", "search_threads")])
        server.withdraw_consent()
        await world.check()
        assert (
            await world.database.fetchval("SELECT status FROM tool_connection_credentials")
            == "needs_reconnect"
        )
        kept: Mapping[str, object] = json.loads(
            await world.database.fetchval("SELECT seen::text FROM watched_sources")
        )
        assert kept, "signed in again, it goes on from here"
