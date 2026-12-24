"""A space with people, bots, conversations and a model that makes embeddings, for the tests of
search by meaning. The rows go in as the database's owner; what is tested reads them as the app."""

import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import asyncpg
from aiohttp import web
from aiohttp.test_utils import TestServer

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.ids import uuid7
from drover.vault import Vault
from drover.worker.ledger import Claim

EVERYONE = UUID(int=0)


async def add_person(database: asyncpg.Connection, name: str | None = None) -> UUID:
    person = uuid4()
    name = name or f"person-{person.hex}"
    await database.execute(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,
               email_confirmed,security_stamp,concurrency_stamp,phone_number_confirmed,
               two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,$2,$3,$4,$5,true,$6,$6,false,false,false,0)""",
        person,
        name,
        name.upper(),
        f"{name}@test",
        f"{name}@TEST".upper(),
        uuid4().hex,
    )
    return person


async def add_member(
    database: asyncpg.Connection, space: UUID, person: UUID, role: str = "member"
) -> None:
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,$4)",
        uuid4(),
        space,
        person,
        role,
    )


async def add_space(
    database: asyncpg.Connection, owner: UUID, settings: dict[str, object] | None = None
) -> UUID:
    space = uuid4()
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug,settings) VALUES($1,'shared','Space',$2,$3)",
        space,
        f"space-{space.hex}",
        json.dumps(settings or {}),
    )
    await add_member(database, space, owner, "owner")
    return space


async def add_connection(
    database: asyncpg.Connection,
    space: UUID,
    url: str | None,
    *,
    kind: str = "openai_compatible",
    key: tuple[DatabasePool, Vault, UUID, str] | None = None,
) -> UUID:
    connection = uuid4()
    secret = None
    if key is not None:
        pool, vault, person, value = key
        async with TenantScope(pool.raw_pool, TenantContext(space, person)).begin() as work:
            secret = await vault.store(work, space, person, "model_key", value)
            await work.commit()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,base_url,auth_kind,
               credential_scope,secret_id,default_model,status)
           VALUES($1,$2,'Models',$3,$4,$5,'space',$6,'chat-model','ready')""",
        connection,
        space,
        kind,
        url,
        "api_key" if secret else "none",
        secret,
    )
    return connection


async def add_model(
    database: asyncpg.Connection,
    space: UUID,
    connection: UUID,
    model: str = "local-embedder",
    *,
    capabilities: dict[str, object] | None = None,
    pricing: dict[str, object] | None = None,
) -> None:
    await database.execute(
        """INSERT INTO model_catalog(space_id,model_connection_id,model,display_name,capabilities,
               pricing,state,last_seen_at)
           VALUES($1,$2,$3,$3,$4,$5,'available',now())""",
        space,
        connection,
        model,
        json.dumps(capabilities or {}),
        json.dumps(pricing or {}),
    )


async def add_bot(
    database: asyncpg.Connection, space: UUID, connection: UUID, person: UUID
) -> UUID:
    bot = uuid4()
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
               model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Helper',$3,'','Help.',$4,'chat-model','none','active',0,$5)""",
        bot,
        space,
        f"helper-{bot.hex}",
        connection,
        person,
    )
    await database.execute(
        "INSERT INTO bot_ancestors(space_id,descendant_bot_id,ancestor_bot_id,distance) VALUES($1,$2,$2,0)",
        space,
        bot,
    )
    return bot


async def add_thread(
    database: asyncpg.Connection,
    space: UUID,
    bot: UUID,
    owner: UUID,
    *,
    shared: bool = False,
    title: str | None = None,
) -> UUID:
    thread = uuid4()
    await database.execute(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,title,origin)
           VALUES($1,$2,$3,$4,$5,$6,'chat')""",
        thread,
        space,
        EVERYONE if shared else owner,
        bot,
        owner,
        title,
    )
    return thread


async def add_message(
    database: asyncpg.Connection, thread: UUID, text: str, *, role: str = "user"
) -> UUID:
    """The next message of the conversation, from its owner or its bot."""
    message = uuid7()
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
               author_user_id,author_bot_id,parts,created_at)
           SELECT $1,t.space_id,t.audience_user_id,t.id,
                  1+(SELECT count(*) FROM messages m WHERE m.thread_id=t.id),$3::text,
                  CASE WHEN $3::text='user' THEN t.owner_user_id END,
                  CASE WHEN $3::text='assistant' THEN t.bot_id END,$4::jsonb,clock_timestamp()
             FROM threads t WHERE t.id=$2""",
        message,
        thread,
        role,
        json.dumps([{"type": "text", "text": text}]),
    )
    return message


async def add_note(
    database: asyncpg.Connection, space: UUID, person: UUID, bot: UUID | None, text: str
) -> UUID:
    """A note of one bot about the person, or of the person for every bot of theirs."""
    note = uuid7()
    await database.execute(
        """INSERT INTO memories(id,space_id,audience_user_id,bot_id,text,written_by_user_id)
           VALUES($1,$2,$3,$4,$5,$3)""",
        note,
        space,
        person,
        bot,
        text,
    )
    return note


async def add_run(database: asyncpg.Connection, thread: UUID, person: UUID) -> Claim:
    """A run of the conversation's bot for the person, held by a worker."""
    row = await database.fetchrow(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,
               depth,status,status_reason,tainted,attempt,lease_owner,lease_expires_at,
               last_event_seq,usage)
           SELECT i.id,t.space_id,t.id,t.bot_id,$3,'message',i.id,0,'running','working',false,1,
                  'test-worker',now()+interval '5 minutes',0,'{}'::jsonb
             FROM threads t CROSS JOIN (SELECT $1::uuid AS id) i WHERE t.id=$2
           RETURNING *,(SELECT audience_user_id FROM threads WHERE id=$2) AS audience""",
        uuid4(),
        thread,
        person,
    )
    assert row is not None
    return Claim(
        row["id"], row["space_id"], person, "test-worker", 1, thread, row["bot_id"], row["audience"]
    )


async def stand_in_for_the_extension(database: asyncpg.Connection) -> None:
    """A type, a cast and an operator of the same names as the vector extension's, on a server that
    does not have it, so everything but the extension itself can be tested there."""
    if await database.fetchval("SELECT to_regtype('public.vector') IS NOT NULL"):
        return
    await database.execute(
        """CREATE TYPE public.vector AS (numbers real[]);
           CREATE FUNCTION public.stand_in_vector(real[]) RETURNS public.vector
             LANGUAGE sql IMMUTABLE AS 'SELECT ROW($1)::public.vector';
           CREATE CAST (real[] AS public.vector) WITH FUNCTION public.stand_in_vector(real[]);
           CREATE FUNCTION public.stand_in_distance(public.vector,public.vector)
             RETURNS double precision LANGUAGE sql IMMUTABLE AS $$
             SELECT 1-sum(a*b)/sqrt(sum(a*a)*sum(b*b))
               FROM unnest(($1).numbers,($2).numbers) AS pair(a,b) $$;
           CREATE OPERATOR public.<=> (LEFTARG=public.vector,RIGHTARG=public.vector,
             FUNCTION=public.stand_in_distance)"""
    )


@dataclass
class Embeddings:
    """A compatible endpoint. A text's vector says which of ``subjects`` it is about: a stand-in
    for a model that places texts with the same meaning together, whatever their words."""

    subjects: tuple[tuple[str, ...], ...]
    url: str = ""
    requests: list[dict[str, object]] = field(default_factory=list)
    refuse: int | None = None
    refuse_text: str | None = None

    @property
    def texts(self) -> list[str]:
        return [text for request in self.requests for text in _inputs(request)]

    def vector(self, text: str) -> list[float]:
        lowered = text.lower()
        about = [float(any(word in lowered for word in words)) for words in self.subjects]
        return [*about, 0.1]


def _inputs(request: dict[str, object]) -> list[str]:
    inputs = request["input"]
    assert isinstance(inputs, list)
    return [str(text) for text in inputs]


@asynccontextmanager
async def embedding_server(*subjects: tuple[str, ...]) -> AsyncIterator[Embeddings]:
    served = Embeddings(subjects)

    async def embed(request: web.Request) -> web.Response:
        body = await request.json()
        served.requests.append(body)
        inputs = _inputs(body)
        if served.refuse is not None:
            return web.json_response({}, status=served.refuse)
        if served.refuse_text is not None and any(served.refuse_text in text for text in inputs):
            return web.json_response({}, status=400)
        data = [
            {"index": index, "embedding": served.vector(text)} for index, text in enumerate(inputs)
        ]
        return web.json_response({"data": data, "usage": {"prompt_tokens": 10 * len(inputs)}})

    app = web.Application(client_max_size=16 * 1024 * 1024)
    app.router.add_post("/v1/embeddings", embed)
    server = TestServer(app)
    await server.start_server()
    served.url = str(server.make_url("/v1"))
    try:
        yield served
    finally:
        await server.close()


def new_key() -> str:
    return f"embedding-test-{secrets.token_hex(16)}"
