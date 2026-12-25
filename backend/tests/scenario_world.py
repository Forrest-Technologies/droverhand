"""A person, their lead, their mailbox and a scripted model, for the scenarios of thinking ahead.

Everything runs as it does on a server: the change checks read a stand-in mail server over HTTP, a
planning pass is an ordinary run, and the model is a stand-in that answers with the scripted steps.
A scenario checks what was raised, what stayed quiet and how many model calls were made. Time passes
by moving everything that is stored into the past, so no part of the server needs another clock.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Self
from uuid import UUID, uuid4

import asyncpg
import pytest
from aiohttp import web
from test_run_shaping_postgres import _chunks, _World, _world
from test_watched_sources_postgres import POLICY, Accounts, _known
from test_watched_sources_postgres import World as Sources
from tool_server import ServerGeneration, ToolServerSpec

from drover.data import DatabasePool
from drover.mcp.source import tool_sessions
from drover.schedules.dispatch import InitiativeDispatcher
from drover.schedules.service import Access
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime

ACCOUNT = "person"
_MOVED = (
    "awareness_events",
    "awareness_items",
    "awareness_log",
    "initiative_outreach",
    "messages",
    "person_initiative",
    "person_plans",
    "runs",
    "threads",
    "watched_sources",
)
type Arguments = dict[str, Any] | Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True, slots=True)
class Use:
    """The model calls this tool, its arguments fixed or made from what the model was sent."""

    tool: str
    arguments: Arguments = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Say:
    """The model ends its turn with this."""

    text: str


def raises(kind: str, text: str, ref: str) -> Say:
    """A planning pass that ends with one thing to tell the person."""
    return Say(
        json.dumps({"candidates": [{"kind": kind, "text": text, "when": "now", "ref": ref}]})
    )


NOTHING = Say('{"candidates":[]}')


def given(body: dict[str, Any]) -> str:
    """All the text one model call was sent."""
    return "\n".join(str(message.get("content") or "") for message in body["messages"])


@dataclass
class Scenario:
    world: _World
    sources: Sources
    access: Access
    sent: list[dict[str, Any]]

    @property
    def database(self) -> asyncpg.Connection[Any]:
        return self.world.database

    @property
    def lead(self) -> UUID:
        return UUID(self.world.bot)

    @property
    def model_calls(self) -> int:
        return len(self.world.called)

    # --- what happens ---------------------------------------------------------------------------

    def mail(self, thread: str, subject: str, *, by_person: bool = False) -> None:
        """A message arrives in this mail thread now, or the person sends one."""
        mailbox = self.sources.server.answers[ACCOUNT, "search_threads"]
        message = {
            "id": uuid4().hex,
            "threadId": thread,
            "subject": subject,
            "date": f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}",
            "labelIds": ["SENT"] if by_person else ["INBOX", "UNREAD"],
        }
        known = next((t for t in mailbox["threads"] if t["id"] == thread), None)
        if known is None:
            mailbox["threads"].insert(0, {"id": thread, "messages": [message]})
        else:
            known["messages"].append(message)

    async def chat(self, text: str, *steps: Use | Say, bot: UUID | None = None) -> UUID:
        """The person writes to a bot, whose model takes these steps. Returns their message."""
        opened = await self.world.client.put(
            f"{self.world.prefix}/bots/{bot or self.lead}/main-thread"
        )
        with self._scripted(*steps):
            run = await self.world.run(opened.json()["id"], text)
        ended = await self.world.status(run)
        assert ended["status"] == "completed", ended
        found: UUID = await self.database.fetchval(
            "SELECT trigger_message_id FROM runs WHERE id=$1", run
        )
        return found

    async def another_bot(self, name: str) -> UUID:
        made = await self.world.client.post(
            f"{self.world.prefix}/bots",
            json={"name": name, "instructions": "Be clear."}
            | dict(
                zip(
                    ("modelConnectionId", "model"),
                    await self._model(),
                    strict=True,
                )
            ),
        )
        assert made.status_code == 201, made.text
        return UUID(made.json()["id"])

    async def _model(self) -> tuple[str, str]:
        row = await self.database.fetchrow(
            "SELECT model_connection_id::text,model FROM bots WHERE id=$1", self.lead
        )
        assert row is not None
        return row[0], row[1]

    async def later(self, span: timedelta) -> None:
        """This much time passes in which nothing happens."""
        for table in _MOVED:
            columns = [
                row["column_name"]
                for row in await self.database.fetch(
                    """SELECT column_name FROM information_schema.columns
                       WHERE table_schema='public' AND table_name=$1
                       AND data_type='timestamp with time zone'""",
                    table,
                )
            ]
            changes = ",".join(f"{column}={column}-$1::interval" for column in columns)
            await self.database.execute(f"UPDATE {table} SET {changes}", span)  # noqa: S608 - names from this module and the catalog
        for table, key, column in (
            ("awareness_items", "id", "evidence"),
            ("watched_sources", "kind", "seen"),
        ):
            for row in await self.database.fetch(f"SELECT {key},{column}::text FROM {table}"):  # noqa: S608 - fixed names
                await self.database.execute(
                    f"UPDATE {table} SET {column}=$2::jsonb WHERE {key}=$1",  # noqa: S608 - fixed names
                    row[0],
                    json.dumps(_moved(json.loads(row[1]), span)),
                )
        for thread in self.sources.server.answers[ACCOUNT, "search_threads"]["threads"]:
            for message in thread["messages"]:
                message["date"] = _moved(message["date"], span)

    async def until_due(self) -> None:
        """Time passes until the open matter is just overdue."""
        due = await self.database.fetchval(
            "SELECT max(due_at) FROM awareness_items WHERE state='open'"
        )
        await self.later(due - datetime.now(UTC) + timedelta(minutes=1))

    async def check(self, *steps: Use | Say) -> bool:
        """The next change check, and the planning pass it starts, whose model takes these steps.
        False when no pass started."""
        await self.database.execute(
            """UPDATE person_initiative SET next_check_at=now()-interval '1 minute',
               last_pass_at=last_pass_at-interval '2 hours'"""
        )
        started = await InitiativeDispatcher(
            self.world.pool, POLICY, vault=self.world.vault
        ).run_due()
        if not started:
            assert not steps, "no pass started, so no step was taken"
            return False
        assert steps, "a pass started that the scenario did not expect"
        with self._scripted(*steps):
            assert await Runner(
                self.world.pool, Runtime(self.world.pool, self.world.vault, POLICY).execute
            ).run_one()
        ended = await self.database.fetchrow(
            """SELECT status,error FROM runs WHERE trigger='initiative' ORDER BY started_at DESC NULLS FIRST,id DESC
               LIMIT 1"""
        )
        assert ended is not None and ended["status"] in ("completed", "waiting"), ended
        return True

    # --- what came of it ------------------------------------------------------------------------

    async def told(self) -> list[str]:
        """What the person was told that they did not ask for, oldest first."""
        rows = await self.database.fetch(
            """SELECT m.parts::text FROM messages m JOIN initiative_outreach o ON o.message_id=m.id
               WHERE o.ref IS DISTINCT FROM 'introduction' AND o.ref NOT LIKE 'watching:%'
               ORDER BY m.created_at,m.id"""
        )
        return ["".join(part["text"] for part in json.loads(row["parts"])) for row in rows]

    async def items(self) -> list[asyncpg.Record]:
        return await self.database.fetch("SELECT * FROM awareness_items ORDER BY created_at,id")

    async def item(self) -> asyncpg.Record:
        [found] = await self.items()
        return found

    async def reasons(self) -> list[str]:
        rows = await self.database.fetch("SELECT reason FROM awareness_log ORDER BY created_at,id")
        return [row["reason"] for row in rows]

    # --- the scripted model ---------------------------------------------------------------------

    def _scripted(self, *steps: Use | Say) -> _Script:
        return _Script(self.world, steps, self.sent)


@dataclass
class _Script:
    """Answers each model call with the next step, and fails when a step was never reached."""

    world: _World
    steps: Sequence[Use | Say]
    sent: list[dict[str, Any]]
    taken: int = 0

    def __enter__(self) -> Self:
        self.world.reply[0] = self._answer
        return self

    def __exit__(self, kind: object, *_: object) -> None:
        if kind is None:
            assert self.taken == len(self.steps), f"the model took {self.taken} steps"

    def _answer(self, body: dict[str, Any]) -> web.Response:
        self.sent.append(body)
        step = self.steps[self.taken]
        self.taken += 1
        if isinstance(step, Say):
            return _chunks({"role": "assistant", "content": step.text}, "stop")
        offered = [tool["function"]["name"] for tool in body.get("tools") or []]
        [name] = [name for name in offered if name.endswith(step.tool)]
        arguments = step.arguments(body) if callable(step.arguments) else step.arguments
        call = {
            "index": 0,
            "id": uuid4().hex,
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)},
        }
        return _chunks({"role": "assistant", "tool_calls": [call]}, "tool_calls")


def _moved(value: Any, span: timedelta) -> Any:
    """The same JSON with every moment in it this much earlier."""
    if isinstance(value, dict):
        return {key: _moved(item, span) for key, item in value.items()}
    if isinstance(value, list):
        return [_moved(item, span) for item in value]
    if isinstance(value, str) and "T" in value:
        try:
            return (datetime.fromisoformat(value) - span).isoformat()
        except ValueError:
            return value
    return value


@asynccontextmanager
async def scenario_world(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    *,
    level: str = "draft",
    zone: str = "UTC",
) -> AsyncIterator[Scenario]:
    """A lead that may read the person's mail, and asks before it sends any."""
    _known(monkeypatch)
    async with (
        _world(database, app_pool) as world,
        Accounts(ToolServerSpec(ServerGeneration.SESSION_BASED)) as server,
    ):
        user = await database.fetchval("SELECT id FROM users")
        access = Access(world.space, user, "owner")
        sources = Sources(database, app_pool, server, access, UUID(world.bot))
        sources.vault = world.vault
        server.answers[ACCOUNT, "search_threads"] = {"threads": []}
        server.answers[ACCOUNT, "send_message"] = {"sent": True}
        for name in ("search_threads", "send_message"):
            tool = await sources.connect(name)
            await sources.sign_in(tool, user, ACCOUNT)
            if name == "send_message":
                await database.execute(
                    "UPDATE tools SET sensitivity='write',title='a reply' WHERE id=$1", tool
                )
                await database.execute("UPDATE tool_grants SET effect='ask' WHERE tool_id=$1", tool)
        await database.execute("DELETE FROM person_initiative")
        await database.execute(
            """INSERT INTO person_initiative(space_id,lead_bot_id,audience_user_id,level,quiet_hours,
                 zone_known,introduced_at,events_seen_at)
               VALUES($1,$2,$3,$4,jsonb_build_object('start','00:00','end','00:00','time_zone',$5::text),
                 true,now(),now())""",
            world.space,
            UUID(world.bot),
            user,
            level,
            zone,
        )
        found = Scenario(world, sources, access, [])
        # The first read of a mailbox only notes what is there.
        found.mail("thread-old", "An older matter")
        await found.check()
        try:
            yield found
        finally:
            await tool_sessions().aclose()


def weekday(now: datetime, ahead: int) -> str:
    return f"{now + timedelta(days=ahead):%A}"
